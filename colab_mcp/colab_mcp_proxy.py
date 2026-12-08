"""Local Stdio-to-Streamable-HTTP OAuth2 bridge for Google Colab's hosted MCP server."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse
import urllib.request
import uuid

IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parents[1]
PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
import httpx

COLAB_SCOPES = ["https://www.googleapis.com/auth/colaboratory"]
DEFAULT_MCP_URL = "https://colaboratory.googleapis.com/mcp"
BASE_DIR = APP_DIR
DATA_DIR = Path(os.environ.get("COLABSTUDIO_DATA_DIR") or (APP_DIR / "data"))
DEFAULT_TOKEN_PATH = DATA_DIR / "token.json"


class MissingTokenError(RuntimeError):
  """Raised when token.json has not been generated yet."""


def atomic_write_json(target_path: Path, payload: Any) -> None:
  """Write JSON atomically using a unique temp file with Windows-safe os.replace retries."""
  target_path.parent.mkdir(parents=True, exist_ok=True)
  tmp_path = target_path.with_name(f"{target_path.name}.{uuid.uuid4().hex}.tmp")
  encoded = json.dumps(payload, indent=2, ensure_ascii=False)
  try:
    tmp_path.write_text(encoded, encoding="utf-8")
    last_err: OSError | None = None
    for attempt in range(25):
      try:
        os.replace(tmp_path, target_path)
        return
      except PermissionError as exc:
        last_err = exc
        time.sleep(0.005 * (attempt + 1) + random.uniform(0.0, 0.005))
    if last_err is not None:
      raise last_err
  finally:
    tmp_path.unlink(missing_ok=True)


class TokenManager:
  """Loads, caches, refreshes, and atomically persists Colab OAuth2 tokens."""

  def __init__(self, token_path: Path, quota_project_override: str | None = None) -> None:
    self.token_path = token_path
    self.quota_project_override = quota_project_override
    self._lock = threading.Lock()
    self._creds: Credentials | None = None
    self._project_id: str = ""
    self._use_quota_project: bool = True

  def _load_unlocked(self) -> None:
    if not self.token_path.exists():
      raise MissingTokenError(
          f"Missing OAuth token at {self.token_path}. Run 'uv run python colab_mcp/auth.py' first."
      )
    raw = json.loads(self.token_path.read_text(encoding="utf-8"))
    if "credentials" in raw and isinstance(raw["credentials"], dict):
      cred_info = raw["credentials"]
      self._project_id = str(raw.get("project_id") or "")
      self._use_quota_project = bool(raw.get("use_quota_project", True))
    else:
      # Fallback if someone saved a plain google.oauth2.credentials.Credentials JSON.
      cred_info = raw
      self._project_id = str(raw.get("quota_project_id") or "")
      self._use_quota_project = bool(self._project_id)

    self._creds = Credentials.from_authorized_user_info(cred_info, scopes=COLAB_SCOPES)

  def _save_unlocked(self) -> None:
    if self._creds is None:
      return
    payload = {
        "credentials": json.loads(self._creds.to_json()),
        "project_id": self._project_id,
        "use_quota_project": self._use_quota_project,
    }
    atomic_write_json(self.token_path, payload)

  def get_auth_context(self, force_refresh: bool = False) -> tuple[str, str | None]:
    """Return (access_token, quota_project_id_or_none), refreshing if expired or forced."""
    with self._lock:
      if self._creds is None:
        self._load_unlocked()
      assert self._creds is not None

      needs_refresh = force_refresh or not self._creds.valid or self._creds.expired
      if needs_refresh:
        if not self._creds.refresh_token:
          raise MissingTokenError(
              "OAuth token expired and has no refresh_token. Re-run 'uv run python colab_mcp/auth.py'."
          )
        last_exc: Exception | None = None
        for attempt in range(3):
          try:
            self._creds.refresh(Request())
            last_exc = None
            break
          except RefreshError as exc:
            # Do not retry permanent OAuth grant errors; retry only transient transport issues.
            if "invalid_grant" in str(exc).lower():
              raise
            last_exc = exc
          except Exception as exc:
            last_exc = exc
          if attempt < 2:
            time.sleep(0.5)
        if last_exc is not None:
          raise last_exc
        self._save_unlocked()

      if not self._creds.token:
        raise MissingTokenError("OAuth credentials contain no access token.")

      if self.quota_project_override is not None:
        quota_project = self.quota_project_override or None
      elif self._use_quota_project and self._project_id:
        quota_project = self._project_id
      else:
        quota_project = None

      return self._creds.token, quota_project


def iter_sse_events(resp: httpx.Response):
  """Yield complete SSE event data payloads from a streaming httpx response."""
  data_lines: list[str] = []
  for line in resp.iter_lines():
    if line == "":
      if data_lines:
        yield "\n".join(data_lines)
        data_lines.clear()
      continue
    if line.startswith(":"):
      continue
    if line.startswith("data:"):
      value = line[5:]
      if value.startswith(" "):
        value = value[1:]
      data_lines.append(value)
  if data_lines:
    yield "\n".join(data_lines)


def compact_json(raw_text: str) -> str:
  """Normalize JSON text into a single compact line for stdio MCP framing."""
  parsed = json.loads(raw_text)
  return json.dumps(parsed, separators=(",", ":"), ensure_ascii=False)


_PROXY_CACHE_LOCK = threading.Lock()
_PROXY_CACHE_TS = 0.0
_PROXY_CACHE_VAL: str | None = None
_PROXY_CACHE_TTL_SEC = 5.0


def resolve_httpx_proxy(target_url: str) -> str | None:
  """Return Windows system proxy URL for remote targets when no env proxy is set."""
  global _PROXY_CACHE_TS, _PROXY_CACHE_VAL
  host = (urlparse(target_url).hostname or "").lower()
  if host in ("localhost", "127.0.0.1", "::1"):
    return None
  for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
    if os.environ.get(key):
      return None
  now = time.monotonic()
  with _PROXY_CACHE_LOCK:
    if now - _PROXY_CACHE_TS < _PROXY_CACHE_TTL_SEC:
      return _PROXY_CACHE_VAL
  proxies = urllib.request.getproxies()
  proxy = proxies.get("https") or proxies.get("http") or proxies.get("all")
  if proxy and "://" not in proxy:
    proxy = f"http://{proxy}"
  result = proxy or None
  with _PROXY_CACHE_LOCK:
    _PROXY_CACHE_VAL = result
    _PROXY_CACHE_TS = now
  return result


class McpBridge:
  """Bridges newline-delimited JSON-RPC over stdio to Streamable HTTP MCP."""

  def __init__(self, mcp_url: str, token_manager: TokenManager) -> None:
    self.mcp_url = mcp_url
    self.token_manager = token_manager
    self._client = httpx.Client(
        proxy=resolve_httpx_proxy(mcp_url),
        timeout=httpx.Timeout(connect=30.0, read=600.0, write=30.0, pool=30.0),
    )
    self._session_lock = threading.Lock()
    self._stdout_lock = threading.Lock()
    self._session_id: str | None = None
    self._protocol_version: str | None = None

  def close(self) -> None:
    self._client.close()

  def _log(self, message: str) -> None:
    sys.stderr.write(f"[colab-mcp-proxy] {message}\n")
    sys.stderr.flush()

  def _emit_line(self, line: str) -> None:
    with self._stdout_lock:
      sys.stdout.write(line + "\n")
      sys.stdout.flush()

  def _emit_error(self, req_id: Any, code: int, message: str) -> None:
    payload = {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }
    self._emit_line(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))

  def _build_headers(self, token: str, quota_project: str | None) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    if quota_project:
      headers["x-goog-user-project"] = quota_project
    with self._session_lock:
      if self._session_id:
        headers["Mcp-Session-Id"] = self._session_id
      if self._protocol_version:
        headers["MCP-Protocol-Version"] = self._protocol_version
    return headers

  def _capture_session_state(self, resp: httpx.Response, parsed_body: dict[str, Any] | None = None) -> None:
    new_session_id = resp.headers.get("mcp-session-id")
    proto = None
    if isinstance(parsed_body, dict):
      result = parsed_body.get("result")
      if isinstance(result, dict) and isinstance(result.get("protocolVersion"), str):
        proto = result["protocolVersion"]

    if new_session_id or proto:
      with self._session_lock:
        if new_session_id:
          self._session_id = new_session_id
        if proto:
          self._protocol_version = proto

  def _forward_message(self, msg: dict[str, Any]) -> None:
    is_notification = "id" not in msg
    req_id = msg.get("id")
    method = str(msg.get("method") or "")
    tool_name = str((msg.get("params") or {}).get("name") or "") if method == "tools/call" else ""
    read_only = method != "tools/call" or tool_name in {
        "list_runtimes", "list_runtime_specs", "get_subscription", "get_runtime", "list_sessions"
    }
    body_bytes = json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    for auth_attempt in range(2):
      try:
        token, quota_project = self.token_manager.get_auth_context(
            force_refresh=(auth_attempt == 1)
        )
      except MissingTokenError as exc:
        self._log(str(exc))
        if not is_notification:
          self._emit_error(req_id, -32001, str(exc))
        return
      except Exception as exc:
        self._log(f"OAuth token error: {exc}")
        if not is_notification:
          self._emit_error(req_id, -32001, f"OAuth token refresh failed: {exc}")
        return

      headers = self._build_headers(token, quota_project)
      retry_auth = False
      for net_attempt in range(3):
        try:
          with self._client.stream("POST", self.mcp_url, content=body_bytes, headers=headers) as resp:
            if resp.status_code == 401 and auth_attempt == 0:
              self._log("Received HTTP 401 from Colab MCP; refreshing OAuth token and retrying.")
              retry_auth = True
              break

            if resp.status_code >= 400:
              err_body = resp.read().decode("utf-8", errors="replace").strip()
              detail = f"HTTP {resp.status_code} from Colab MCP: {err_body[:500]}"
              self._log(detail)
              if not is_notification:
                self._emit_error(req_id, -32000, detail)
              return

            self._capture_session_state(resp)

            if is_notification or resp.status_code in (202, 204):
              resp.read()
              return

            content_type = resp.headers.get("content-type", "").lower()
            if "text/event-stream" in content_type:
              for event_data in iter_sse_events(resp):
                stripped = event_data.strip()
                if not stripped:
                  continue
                try:
                  parsed = json.loads(stripped)
                except json.JSONDecodeError:
                  self._log(f"Skipping non-JSON SSE event: {stripped[:200]}")
                  continue
                self._capture_session_state(resp, parsed)
                self._emit_line(json.dumps(parsed, separators=(",", ":"), ensure_ascii=False))
              return

            raw_body = resp.read().decode("utf-8", errors="replace").strip()
            if not raw_body:
              return
            try:
              parsed = json.loads(raw_body)
            except json.JSONDecodeError as exc:
              self._emit_error(req_id, -32000, f"Invalid JSON response from Colab MCP: {exc}")
              return
            self._capture_session_state(resp, parsed)
            self._emit_line(json.dumps(parsed, separators=(",", ":"), ensure_ascii=False))
            return
        except (httpx.ConnectError, httpx.RemoteProtocolError) as exc:
          can_retry = isinstance(exc, httpx.ConnectError) or read_only
          if can_retry and net_attempt < 2:
            self._log(f"Transient transport error ({exc}); retrying...")
            time.sleep(0.5)
            continue
          self._log(f"HTTP transport error: {exc}")
          if not is_notification:
            self._emit_error(req_id, -32000, f"HTTP transport error: {exc}")
          return
        except httpx.HTTPError as exc:
          self._log(f"HTTP transport error: {exc}")
          if not is_notification:
            self._emit_error(req_id, -32000, f"HTTP transport error: {exc}")
          return

      if not retry_auth:
        return

  def parse_raw_line(self, raw_line: str) -> dict[str, Any] | None:
    line = raw_line.strip()
    if not line:
      return None
    try:
      msg = json.loads(line)
    except json.JSONDecodeError as exc:
      self._log(f"Invalid JSON-RPC input: {exc}")
      self._emit_error(None, -32700, f"Parse error: {exc}")
      return None

    if not isinstance(msg, dict):
      self._emit_error(None, -32600, "Invalid Request: expected JSON object")
      return None
    return msg

  def handle_message(self, msg: dict[str, Any]) -> None:
    self._forward_message(msg)


def main() -> int:
  sys.stdin.reconfigure(encoding="utf-8", newline="\n")
  sys.stdout.reconfigure(encoding="utf-8", newline="\n")
  sys.stderr.reconfigure(encoding="utf-8", newline="\n")

  mcp_url = os.environ.get("COLAB_MCP_URL", DEFAULT_MCP_URL)
  token_path = Path(os.environ.get("COLAB_TOKEN_PATH", str(DEFAULT_TOKEN_PATH)))
  quota_override = os.environ.get("COLAB_QUOTA_PROJECT")

  token_manager = TokenManager(token_path=token_path, quota_project_override=quota_override)
  bridge = McpBridge(mcp_url=mcp_url, token_manager=token_manager)

  try:
    with ThreadPoolExecutor(max_workers=8) as executor:
      active_futures: set[Any] = set()
      futures_lock = threading.Lock()
      for raw_line in sys.stdin:
        msg = bridge.parse_raw_line(raw_line)
        if msg is None:
          continue
        # Ensure handshake completes in order before concurrent requests read session state.
        if msg.get("method") in ("initialize", "notifications/initialized"):
          bridge.handle_message(msg)
        else:
          fut = executor.submit(bridge.handle_message, msg)
          with futures_lock:
            active_futures.add(fut)
          def _release(done_fut: Any) -> None:
            with futures_lock:
              active_futures.discard(done_fut)
          fut.add_done_callback(_release)
      with futures_lock:
        pending_futures = list(active_futures)
      for fut in pending_futures:
        fut.result()
  finally:
    bridge.close()
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
