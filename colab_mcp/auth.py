"""One-time OAuth2 login and live verification helper for Google Colab MCP."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from typing import Any
import uuid

IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parents[1]
PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from google_auth_oauthlib.flow import InstalledAppFlow
import httpx

from colab_mcp.colab_mcp_proxy import (
    COLAB_SCOPES,
    DATA_DIR,
    DEFAULT_MCP_URL,
    DEFAULT_TOKEN_PATH,
    TokenManager,
    atomic_write_json,
    iter_sse_events,
    resolve_httpx_proxy,
)

CLIENT_SECRET_PATH = Path(os.environ.get("COLAB_CLIENT_SECRET_PATH") or (DATA_DIR / "client_secret.json"))


def _save_token_bundle(
    token_path: Path, creds_dict: dict[str, Any], project_id: str, use_quota_project: bool
) -> None:
  bundle = {
      "credentials": creds_dict,
      "project_id": project_id,
      "use_quota_project": use_quota_project,
  }
  atomic_write_json(token_path, bundle)


def _extract_project_id(client_secret_path: Path) -> str:
  data = json.loads(client_secret_path.read_text(encoding="utf-8"))
  section = data.get("installed") or data.get("web") or {}
  return str(section.get("project_id") or "")


def _post_mcp(
    client: httpx.Client,
    mcp_url: str,
    token: str,
    quota_project: str | None,
    session_id: str | None,
    payload: dict[str, Any],
) -> tuple[int, str | None, dict[str, Any] | None, str]:
  headers = {
      "Content-Type": "application/json",
      "Accept": "application/json, text/event-stream",
      "Authorization": f"Bearer {token}",
  }
  if quota_project:
    headers["x-goog-user-project"] = quota_project
  if session_id:
    headers["Mcp-Session-Id"] = session_id

  for attempt in range(3):
    try:
      with client.stream("POST", mcp_url, json=payload, headers=headers) as resp:
        new_session_id = resp.headers.get("mcp-session-id") or session_id
        if resp.status_code >= 400:
          return resp.status_code, new_session_id, None, resp.read().decode("utf-8", errors="replace")

        if "id" not in payload or resp.status_code in (202, 204):
          resp.read()
          return resp.status_code, new_session_id, None, ""

        content_type = resp.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type:
          last_obj: dict[str, Any] | None = None
          for evt in iter_sse_events(resp):
            evt = evt.strip()
            if evt:
              last_obj = json.loads(evt)
          return resp.status_code, new_session_id, last_obj, ""

        body = resp.read().decode("utf-8", errors="replace").strip()
        return resp.status_code, new_session_id, (json.loads(body) if body else None), ""
    except (httpx.ConnectError, httpx.RemoteProtocolError):
      if attempt == 2:
        raise
      time.sleep(0.5)
  raise RuntimeError("unreachable")


def _probe_colab_mcp(
    mcp_url: str, token: str, project_id: str
) -> tuple[bool, list[str], dict[str, Any] | None]:
  """Verify Colab MCP access and detect whether x-goog-user-project should be sent."""
  use_quota_project = bool(project_id)
  with httpx.Client(proxy=resolve_httpx_proxy(mcp_url), timeout=30.0) as client:
    for attempt in range(2):
      quota = project_id if (use_quota_project and project_id) else None
      init_req = {
          "jsonrpc": "2.0",
          "id": 1,
          "method": "initialize",
          "params": {
              "protocolVersion": "2025-03-26",
              "capabilities": {},
              "clientInfo": {"name": "colab-mcp-auth-check", "version": "0.1.0"},
          },
      }
      status, session_id, _, err_text = _post_mcp(client, mcp_url, token, quota, None, init_req)
      if status == 403 and quota and attempt == 0:
        print("检测到 x-goog-user-project 返回 403，自动切换为不带 quota project header 重试...")
        use_quota_project = False
        continue
      if status >= 400:
        raise RuntimeError(f"initialize 失败 (HTTP {status}): {err_text}")

      _post_mcp(
          client,
          mcp_url,
          token,
          quota,
          session_id,
          {"jsonrpc": "2.0", "method": "notifications/initialized"},
      )

      status, session_id, tools_resp, err_text = _post_mcp(
          client,
          mcp_url,
          token,
          quota,
          session_id,
          {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
      )
      if status >= 400:
        raise RuntimeError(f"tools/list 失败 (HTTP {status}): {err_text}")

      tool_names: list[str] = []
      if tools_resp and isinstance(tools_resp.get("result"), dict):
        for item in tools_resp["result"].get("tools", []):
          if isinstance(item, dict) and "name" in item:
            tool_names.append(str(item["name"]))

      _, _, sub_resp, _ = _post_mcp(
          client,
          mcp_url,
          token,
          quota,
          session_id,
          {
              "jsonrpc": "2.0",
              "id": 3,
              "method": "tools/call",
              "params": {"name": "get_subscription", "arguments": {}},
          },
      )
      return use_quota_project, tool_names, sub_resp

  return use_quota_project, [], None


def run_oauth_login(
    client_secret_path: Path | None = None,
    token_path: Path | None = None,
    mcp_url: str | None = None,
    probe_only: bool = False,
) -> dict[str, Any]:
  """Run OAuth2 desktop browser login (or probe existing token) and return summary."""
  resolved_mcp_url = mcp_url or os.environ.get("COLAB_MCP_URL", DEFAULT_MCP_URL)
  resolved_token_path = token_path or Path(os.environ.get("COLAB_TOKEN_PATH", str(DEFAULT_TOKEN_PATH)))
  resolved_secret_path = client_secret_path or Path(
      os.environ.get("COLAB_CLIENT_SECRET_PATH") or str(CLIENT_SECRET_PATH)
  )

  if probe_only:
    tm = TokenManager(token_path=resolved_token_path)
    token, quota_project = tm.get_auth_context()
    project_id = quota_project or ""
    raw = json.loads(resolved_token_path.read_text(encoding="utf-8"))
    creds_dict = raw["credentials"] if isinstance(raw.get("credentials"), dict) else raw
    project_id = str(raw.get("project_id") or project_id)
  else:
    if not resolved_secret_path.exists():
      raise FileNotFoundError(f"未找到 OAuth 客户端凭据: {resolved_secret_path}")

    project_id = _extract_project_id(resolved_secret_path)
    flow = InstalledAppFlow.from_client_secrets_file(str(resolved_secret_path), scopes=COLAB_SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    creds_dict = json.loads(creds.to_json())
    token = creds.token
    # Persist immediately so a transient network/probe error never loses the granted token.
    _save_token_bundle(resolved_token_path, creds_dict, project_id, bool(project_id))

  use_quota_project, tool_names, sub_resp = _probe_colab_mcp(resolved_mcp_url, token, project_id)
  _save_token_bundle(resolved_token_path, creds_dict, project_id, use_quota_project)
  return {
      "token_path": str(resolved_token_path),
      "project_id": project_id,
      "use_quota_project": use_quota_project,
      "tools": tool_names,
      "subscription": sub_resp.get("result", sub_resp) if isinstance(sub_resp, dict) else sub_resp,
  }


def main(argv: list[str] | None = None) -> int:
  args = sys.argv[1:] if argv is None else argv
  probe_only = "--probe-only" in args
  mcp_url = os.environ.get("COLAB_MCP_URL", DEFAULT_MCP_URL)
  token_path = Path(os.environ.get("COLAB_TOKEN_PATH", str(DEFAULT_TOKEN_PATH)))
  secret_path = Path(os.environ.get("COLAB_CLIENT_SECRET_PATH") or str(CLIENT_SECRET_PATH))

  if not probe_only and not secret_path.exists():
    print(f"未找到 OAuth 客户端凭据: {secret_path}")
    print("请先在 Google Cloud Console 完成以下操作：")
    print("1. 创建/选择项目并启用 Colab API (colaboratory.googleapis.com)")
    print("2. 配置 OAuth consent screen，并在 Test users 中加入你的 Google 账号邮箱")
    print("3. 创建 OAuth client ID (Application type 选 Desktop app)")
    print(f"4. 下载 JSON 并保存为: {secret_path}")
    return 1

  if not probe_only:
    project_id = _extract_project_id(secret_path)
    print(f"读取到 GCP Project ID: {project_id or '(未指定)'}")
    print("即将打开浏览器进行 Google 账号 OAuth2 授权...")

  result = run_oauth_login(
      client_secret_path=secret_path,
      token_path=token_path,
      mcp_url=mcp_url,
      probe_only=probe_only,
  )
  tool_names = result["tools"]
  sub_resp = result["subscription"]

  print(f"\nToken 已保存到: {result['token_path']}")
  print(f"可用 Colab MCP 工具 ({len(tool_names)} 个): {', '.join(tool_names)}")
  if sub_resp:
    print(f"账号订阅查询结果: {json.dumps(sub_resp, ensure_ascii=False)}")
  print("\n全部就绪！在 Antigravity 里重新加载 MCP Servers 即可使用。")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
