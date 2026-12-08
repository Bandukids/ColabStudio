from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

router = APIRouter(prefix="/api/desktop", tags=["desktop"])

_focus_callback: Callable[[], None] | None = None
_oauth_lock = threading.Lock()
_oauth_state: dict[str, Any] = {
    "running": False,
    "ok": None,
    "message": "",
    "error": None,
    "updated_at": None,
}


def register_focus_callback(fn: Callable[[], None] | None) -> None:
    """Register callback used by second-instance launchers to raise the main window."""
    global _focus_callback
    _focus_callback = fn


class ClientSecretUploadRequest(BaseModel):
    content: str


def _resolve_cli_executable() -> Path | None:
    if config.IS_FROZEN:
        cli = Path(sys.executable).resolve().parent / "ColabStudioCLI.exe"
        return cli if cli.exists() else Path(sys.executable).resolve()
    return None


@router.get("/info")
def desktop_info() -> dict[str, Any]:
    cli_exe = _resolve_cli_executable()
    if config.IS_FROZEN and cli_exe is not None:
        mcp_command = str(cli_exe)
        mcp_args = ["mcp-proxy"]
    else:
        mcp_command = sys.executable
        mcp_args = [str(config.PROJECT_ROOT / "colab_mcp" / "colab_mcp_proxy.py")]

    mcp_config_snippet = json.dumps(
        {
            "colab": {
                "command": mcp_command,
                "args": mcp_args,
                "env": {"PYTHONUTF8": "1"},
            }
        },
        indent=2,
        ensure_ascii=False,
    )

    return {
        "frozen": config.IS_FROZEN,
        "app_dir": str(config.APP_DIR),
        "data_dir": str(config.DATA_DIR),
        "executable": str(Path(sys.executable).resolve()),
        "cli_executable": str(cli_exe) if cli_exe else None,
        "has_client_secret": config.CLIENT_SECRET_PATH.exists(),
        "has_token": config.TOKEN_PATH.exists(),
        "mcp_command": mcp_command,
        "mcp_args": mcp_args,
        "mcp_config_snippet": mcp_config_snippet,
    }


@router.post("/focus")
def desktop_focus() -> dict[str, bool]:
    cb = _focus_callback
    if cb is not None:
        cb()
    return {"focused": cb is not None}


@router.post("/open-data-dir")
def desktop_open_data_dir() -> dict[str, Any]:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = str(config.DATA_DIR)
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])
    return {"opened": True, "path": target}


@router.post("/client-secret")
def upload_client_secret(body: ClientSecretUploadRequest) -> dict[str, Any]:
    raw_text = (body.content or "").strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="文件内容为空")
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"无效的 JSON 文件: {exc}") from exc

    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="client_secret.json 必须是 JSON 对象")

    section = parsed.get("installed") or parsed.get("web")
    if not isinstance(section, dict) or not section.get("client_id"):
        raise HTTPException(
            status_code=400,
            detail="缺少 installed.client_id 或 web.client_id，请确认上传的是 Google Cloud OAuth Desktop 凭据 JSON",
        )

    from colab_mcp.colab_mcp_proxy import atomic_write_json

    atomic_write_json(config.CLIENT_SECRET_PATH, parsed)

    return {
        "saved": True,
        "project_id": str(section.get("project_id") or ""),
        "path": str(config.CLIENT_SECRET_PATH),
    }


@router.get("/oauth/status")
def oauth_status() -> dict[str, Any]:
    with _oauth_lock:
        return dict(_oauth_state)


@router.post("/oauth/start")
def oauth_start() -> dict[str, Any]:
    if not config.CLIENT_SECRET_PATH.exists():
        raise HTTPException(
            status_code=400,
            detail=f"未找到 {config.CLIENT_SECRET_PATH.name}，请先导入 Google Cloud OAuth Desktop 凭据 JSON",
        )

    with _oauth_lock:
        if _oauth_state["running"]:
            return {"started": False, "status": dict(_oauth_state)}
        _oauth_state.update(
            {
                "running": True,
                "ok": None,
                "message": "正在打开浏览器进行 Google OAuth2 授权，请在浏览器中完成登录并同意权限...",
                "error": None,
                "updated_at": time.time(),
            }
        )

    def _worker() -> None:
        try:
            from colab_mcp.auth import run_oauth_login

            result = run_oauth_login(
                client_secret_path=config.CLIENT_SECRET_PATH,
                token_path=config.TOKEN_PATH,
            )
            tools = result.get("tools") or []
            with _oauth_lock:
                _oauth_state.update(
                    {
                        "running": False,
                        "ok": True,
                        "message": f"授权成功！已检测到 {len(tools)} 个 Colab MCP 工具，凭证已保存。",
                        "error": None,
                        "updated_at": time.time(),
                    }
                )
        except Exception as exc:
            with _oauth_lock:
                _oauth_state.update(
                    {
                        "running": False,
                        "ok": False,
                        "message": "OAuth2 授权失败",
                        "error": str(exc),
                        "updated_at": time.time(),
                    }
                )

    threading.Thread(target=_worker, name="colabstudio-oauth", daemon=True).start()
    with _oauth_lock:
        return {"started": True, "status": dict(_oauth_state)}
