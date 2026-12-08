"""Reusable thread-safe Colab MCP client built on top of colab_mcp_proxy."""

from __future__ import annotations

import importlib.util
import itertools
import json
from pathlib import Path
import ssl
import sys
import threading
import time
from typing import Any
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

import httpx
from google.auth.exceptions import RefreshError, TransportError

from colab_mcp.colab_mcp_proxy import (
    DEFAULT_MCP_URL,
    DEFAULT_TOKEN_PATH,
    MissingTokenError,
    TokenManager,
    iter_sse_events,
    resolve_httpx_proxy,
)


class ColabMcpError(RuntimeError):
  """Raised when a Colab MCP call fails or returns an error payload."""

  def __init__(
      self,
      message: str,
      status_code: int | None = None,
      detail: Any = None,
  ) -> None:
    super().__init__(message)
    self.status_code = status_code
    self.detail = detail


class ColabMcpConnectionError(ColabMcpError):
  """A transport delay or disconnect, independent of OAuth authorization."""

  def __init__(self) -> None:
    super().__init__("连接 Google Colab 时中断，请检查网络或代理后刷新。", status_code=502)


def normalize_runtime_name(runtime_name: str) -> str:
  """Normalize either 'r-xxx' or 'runtimes/r-xxx' to 'runtimes/r-xxx'."""
  cleaned = runtime_name.strip().strip("/")
  if not cleaned:
    raise ValueError("runtime_name cannot be empty")
  if cleaned.startswith("runtimes/"):
    return cleaned
  return f"runtimes/{cleaned}"


def normalize_session_name(runtime_name: str, session_id: str) -> str:
  """Normalize a session ID or full path to 'runtimes/{rt}/sessions/{sid}'."""
  rt = normalize_runtime_name(runtime_name)
  sid = session_id.strip().strip("/")
  if "/sessions/" in sid:
    return sid
  if sid.startswith("sessions/"):
    sid = sid[len("sessions/") :]
  return f"{rt}/sessions/{sid}"


_HAS_H2 = importlib.util.find_spec("h2") is not None


class ColabMcpClient:
  """Thread-safe Streamable HTTP JSON-RPC client for Google Colab MCP."""

  def __init__(
      self,
      mcp_url: str = DEFAULT_MCP_URL,
      token_path: Path = DEFAULT_TOKEN_PATH,
      quota_project_override: str | None = None,
  ) -> None:
    self.mcp_url = mcp_url
    self.token_manager = TokenManager(
        token_path=token_path,
        quota_project_override=quota_project_override,
    )
    self._client = httpx.Client(
        proxy=resolve_httpx_proxy(mcp_url),
        http2=_HAS_H2,
        timeout=httpx.Timeout(connect=20.0, read=300.0, write=30.0, pool=20.0),
    )
    self._session_lock = threading.Lock()
    self._init_lock = threading.Lock()
    self._req_counter = itertools.count(1)
    self._session_id: str | None = None
    self._protocol_version: str | None = None
    self._initialized = False

  def close(self) -> None:
    self._client.close()

  def _next_id(self) -> int:
    return next(self._req_counter)

  def _build_headers(
      self,
      token: str,
      quota_project: str | None,
      include_session: bool = True,
  ) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    if quota_project:
      headers["x-goog-user-project"] = quota_project
    if include_session:
      with self._session_lock:
        if self._session_id:
          headers["Mcp-Session-Id"] = self._session_id
        if self._protocol_version:
          headers["MCP-Protocol-Version"] = self._protocol_version
    return headers

  def _capture_session(
      self,
      resp: httpx.Response,
      parsed_body: dict[str, Any] | None = None,
  ) -> None:
    new_sid = resp.headers.get("mcp-session-id")
    proto = None
    if isinstance(parsed_body, dict):
      result = parsed_body.get("result")
      if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
        proto = result["protocolVersion"]
    if new_sid or proto:
      with self._session_lock:
        if new_sid:
          self._session_id = new_sid
        if proto:
          self._protocol_version = proto

  def _post_jsonrpc(
      self,
      payload: dict[str, Any],
      *,
      include_session: bool = True,
  ) -> tuple[int, dict[str, Any] | None, str]:
    is_notification = "id" not in payload
    read_only = payload.get("method") != "tools/call" or payload.get("params", {}).get("name") in {
        "list_runtimes", "list_runtime_specs", "get_subscription", "get_runtime", "list_sessions"
    }
    timeout = httpx.Timeout(8.0) if read_only else self._client.timeout
    for auth_attempt in range(2):
      try:
        token, quota_project = self.token_manager.get_auth_context(
            force_refresh=(auth_attempt == 1)
        )
      except MissingTokenError as exc:
        raise ColabMcpError(str(exc), status_code=401) from exc
      except TransportError as exc:
        raise ColabMcpConnectionError() from exc
      except RefreshError as exc:
        if exc.retryable:
          raise ColabMcpConnectionError() from exc
        raise ColabMcpError("Colab 授权需要更新，请重新登录。", status_code=401) from exc
      except Exception as exc:
        raise ColabMcpError(f"OAuth 令牌刷新失败: {exc}", status_code=401) from exc

      headers = self._build_headers(token, quota_project, include_session=include_session)
      retry_auth = False
      for net_attempt in range(3):
        try:
          with self._client.stream("POST", self.mcp_url, json=payload, headers=headers, timeout=timeout) as resp:
            if resp.status_code == 401 and auth_attempt == 0:
              retry_auth = True
              break

            if read_only and resp.status_code in (502, 503, 504) and net_attempt < 2:
              time.sleep(1.5 * (net_attempt + 1))
              continue
            if resp.status_code >= 400:
              err_text = resp.read().decode("utf-8", errors="replace").strip()
              return resp.status_code, None, err_text

            self._capture_session(resp)

            if is_notification or resp.status_code in (202, 204):
              resp.read()
              return resp.status_code, None, ""

            content_type = resp.headers.get("content-type", "").lower()
            if "text/event-stream" in content_type:
              last_obj: dict[str, Any] | None = None
              for evt in iter_sse_events(resp):
                stripped = evt.strip()
                if not stripped:
                  continue
                try:
                  parsed = json.loads(stripped)
                except json.JSONDecodeError:
                  continue
                self._capture_session(resp, parsed)
                if isinstance(parsed, dict):
                  last_obj = parsed
              return resp.status_code, last_obj, ""

            raw_body = resp.read().decode("utf-8", errors="replace").strip()
            if not raw_body:
              return resp.status_code, None, ""
            parsed = json.loads(raw_body)
            self._capture_session(resp, parsed)
            return resp.status_code, parsed, ""
        except (
            httpx.TransportError,
            ssl.SSLError,
            OSError,
        ) as exc:
          # After an interrupted write, a mutating call may already have been accepted.
          if net_attempt < 2 and (read_only or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))):
            time.sleep(1.5 * (net_attempt + 1))
            continue
          raise ColabMcpConnectionError() from exc
        except httpx.HTTPError as exc:
          raise ColabMcpError(f"Colab MCP HTTP 异常: {exc}", status_code=502) from exc

      if not retry_auth:
        break

    raise ColabMcpError("Colab MCP 认证重试失败", status_code=401)

  def _ensure_initialized(self, force_reset: bool = False) -> None:
    with self._init_lock:
      if self._initialized and not force_reset:
        return
      with self._session_lock:
        self._session_id = None
        self._protocol_version = None
        self._initialized = False

      init_payload = {
          "jsonrpc": "2.0",
          "id": self._next_id(),
          "method": "initialize",
          "params": {
              "protocolVersion": "2025-03-26",
              "capabilities": {},
              "clientInfo": {"name": "colab-studio", "version": "1.0.0"},
          },
      }
      status, parsed, err = self._post_jsonrpc(init_payload, include_session=False)
      if status >= 400 or (isinstance(parsed, dict) and "error" in parsed):
        detail = err or (parsed.get("error") if isinstance(parsed, dict) else "")
        raise ColabMcpError(
            f"Colab MCP 初始化失败 (HTTP {status}): {detail}",
            status_code=status,
            detail=detail,
        )

      self._post_jsonrpc(
          {"jsonrpc": "2.0", "method": "notifications/initialized"},
          include_session=True,
      )
      self._initialized = True

  def _rpc_call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
    for session_attempt in range(2):
      self._ensure_initialized(force_reset=(session_attempt == 1))
      payload = {
          "jsonrpc": "2.0",
          "id": self._next_id(),
          "method": method,
          "params": params,
      }
      status, parsed, err = self._post_jsonrpc(payload, include_session=True)
      if status in (400, 404) and session_attempt == 0:
        # Session expired or invalid on server; re-initialize once.
        continue
      if status >= 400:
        detail_msg = err[:400]
        try:
          err_json = json.loads(err)
          if isinstance(err_json, dict):
            content = (err_json.get("result") or {}).get("content") or []
            if content and isinstance(content[0], dict) and content[0].get("text"):
              detail_msg = str(content[0]["text"])
            elif isinstance(err_json.get("error"), dict) and err_json["error"].get("message"):
              detail_msg = str(err_json["error"]["message"])
        except Exception:
          pass
        if status == 429:
          msg = f"触发 Google Colab 请求频率限制 (HTTP 429)，请等待约 1 分钟后重试: {detail_msg}"
        else:
          msg = f"Colab MCP 请求失败 (HTTP {status}): {detail_msg}"
        raise ColabMcpError(
            msg,
            status_code=status,
            detail=err,
        )
      if not isinstance(parsed, dict):
        raise ColabMcpError("Colab MCP 返回空或非 JSON 响应", status_code=502)
      if "error" in parsed:
        err_obj = parsed["error"]
        msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
        raise ColabMcpError(f"Colab MCP 错误: {msg}", status_code=500, detail=err_obj)
      result = parsed.get("result")
      if not isinstance(result, dict):
        return {"value": result}
      return result

    raise ColabMcpError("Colab MCP 会话重建失败", status_code=502)

  def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call an MCP tool and extract its structured JSON result."""
    result = self._rpc_call(
        "tools/call",
        {"name": name, "arguments": arguments or {}},
    )
    if result.get("isError"):
      text_parts = []
      for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("text"):
          text_parts.append(str(item["text"]))
      err_msg = "\n".join(text_parts) or f"Tool {name} failed"
      raise ColabMcpError(err_msg, status_code=400, detail=result)

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
      return structured

    content = result.get("content") or []
    text_chunks = [
        str(item["text"])
        for item in content
        if isinstance(item, dict) and "text" in item and item["text"] is not None
    ]
    joined = "\n".join(text_chunks).strip()
    if not joined:
      return {}
    try:
      decoded = json.loads(joined)
      if isinstance(decoded, dict):
        return decoded
      return {"data": decoded}
    except json.JSONDecodeError:
      return {"text": joined}

  def check_token_status(self) -> dict[str, Any]:
    """Return local token readiness without failing the entire dashboard if offline."""
    try:
      _, quota = self.token_manager.get_auth_context(force_refresh=False)
      return {"ok": True, "quota_project": quota, "error": None}
    except (TransportError, RefreshError) as exc:
      retryable = isinstance(exc, TransportError) or exc.retryable
      error = ("暂时无法连接 Google 验证授权。点击刷新重试。" if retryable
               else "Google 要求重新授权 Colab。")
      return {"ok": False, "quota_project": None, "error": error, "retryable": retryable}
    except Exception:
      return {"ok": False, "quota_project": None, "error": "请在「设置与看门狗」连接 Google Colab。"}

  def get_subscription(self) -> dict[str, Any]:
    return self.call_tool("get_subscription")

  def list_runtime_specs(self) -> list[dict[str, Any]]:
    res = self.call_tool("list_runtime_specs")
    specs = res.get("runtimeSpecs")
    return specs if isinstance(specs, list) else []

  def list_runtimes(self) -> list[dict[str, Any]]:
    res = self.call_tool("list_runtimes")
    runtimes = res.get("runtimes")
    return runtimes if isinstance(runtimes, list) else []

  def get_runtime(self, runtime_name: str) -> dict[str, Any]:
    return self.call_tool("get_runtime", {"name": normalize_runtime_name(runtime_name)})

  def create_runtime(
      self,
      variant: str,
      accelerator: str,
      shape: str,
      version: str | None = None,
  ) -> dict[str, Any]:
    runtime_spec = {
        "variant": variant,
        "accelerator": accelerator,
        "shape": shape,
    }
    runtime_obj: dict[str, Any] = {"runtimeSpec": runtime_spec}
    if version:
      runtime_obj["version"] = version
    args = {
        "requestId": str(uuid.uuid4()),
        "runtime": runtime_obj,
    }
    return self.call_tool("create_runtime", args)

  def delete_runtime(self, runtime_name: str, allow_missing: bool = True) -> dict[str, Any]:
    return self.call_tool(
        "delete_runtime",
        {"name": normalize_runtime_name(runtime_name), "allowMissing": allow_missing},
    )

  def list_sessions(self, runtime_name: str) -> list[dict[str, Any]]:
    res = self.call_tool("list_sessions", {"parent": normalize_runtime_name(runtime_name)})
    sessions = res.get("sessions")
    return sessions if isinstance(sessions, list) else []

  def create_session(
      self,
      runtime_name: str,
      session_id: str | None = None,
  ) -> dict[str, Any]:
    args: dict[str, Any] = {"parent": normalize_runtime_name(runtime_name)}
    if session_id:
      args["sessionId"] = session_id
    return self.call_tool("create_session", args)

  def delete_session(self, session_name: str) -> dict[str, Any]:
    return self.call_tool("delete_session", {"name": session_name})

  def execute_code(
      self,
      code: str,
      *,
      runtime: str | None = None,
      session: str | None = None,
      execution_id: str | None = None,
  ) -> dict[str, Any]:
    if bool(runtime) == bool(session):
      raise ValueError("Provide exactly one of 'runtime' or 'session'")
    args: dict[str, Any] = {"code": code}
    if session:
      args["session"] = session
      args["executionId"] = execution_id or str(uuid.uuid4())
    else:
      assert runtime is not None
      args["runtime"] = normalize_runtime_name(runtime)
    return self.call_tool("execute_code", args)

  def run_studio_script(
      self,
      runtime_name: str,
      code: str,
      session_suffix: str = "studio-ctrl",
  ) -> dict[str, Any]:
    """Execute a studio control script in a dedicated reusable session and parse JSON output."""
    rt = normalize_runtime_name(runtime_name)
    session_name = f"{rt}/sessions/{session_suffix}"
    try:
      res = self.execute_code(code, session=session_name)
    except ColabMcpError as exc:
      msg = str(exc).upper()
      if "NOT_FOUND" in msg and "SESSION" in msg:
        self.create_session(rt, session_id=session_suffix)
        res = self.execute_code(code, session=session_name)
      else:
        raise

    exec_err = res.get("executionError")
    if exec_err:
      raise ColabMcpError(
          f"Colab 远端脚本执行异常: {exec_err}",
          status_code=500,
          detail=res,
      )

    stdout = str(res.get("stdout") or "")
    stderr = str(res.get("stderr") or "")
    prefix = "COLAB_STUDIO_JSON:"
    for line in reversed(stdout.splitlines()):
      if line.startswith(prefix):
        raw_json = line[len(prefix) :].strip()
        try:
          decoded = json.loads(raw_json)
          if isinstance(decoded, dict):
            return decoded
          return {"data": decoded}
        except json.JSONDecodeError as exc:
          raise ColabMcpError(
              f"解析远端脚本 JSON 输出失败: {exc}",
              status_code=500,
              detail={"stdout": stdout[-1000:], "stderr": stderr[-1000:]},
          ) from exc

    raise ColabMcpError(
        "远端脚本未返回 COLAB_STUDIO_JSON 结果",
        status_code=500,
        detail={"stdout": stdout[-1000:], "stderr": stderr[-1000:]},
    )
