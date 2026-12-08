"""Google Drive OAuth2 (`drive.file` scope) & resilient REST session helpers.

Used locally by `drive_cache.py` for environment snapshot / model cache management
without requiring a live Colab GPU runtime.
"""

from __future__ import annotations

import os
from pathlib import Path
import threading
import time
from typing import Any
from uuid import uuid4
import webbrowser

from fastapi import HTTPException
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from .. import config

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.file"

auth_lock = threading.Lock()
credential_lock = threading.Lock()
auth_error = ""
pending_url = ""
auth_started_at = 0.0
auth_generation = 0


class _ConsentBrowser:
    def open(self, url: str, *args: Any, **kwargs: Any) -> bool:
        global pending_url
        pending_url = url
        return webbrowser.open_new_tab(url)


def token_path() -> Path:
    return Path(
        os.environ.get("COLABSTUDIO_DRIVE_TOKEN_PATH")
        or (config.DATA_DIR / "drive-token.json")
    )


def connected() -> dict[str, Any]:
    return {
        "connected": token_path().is_file(),
        "authorizing": auth_lock.locked(),
        "error": auth_error,
    }


def save_credentials(creds: Credentials) -> None:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        temp.write_text(creds.to_json(), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def authorize() -> dict[str, Any]:
    global auth_error, auth_started_at, auth_generation, pending_url
    if not config.CLIENT_SECRET_PATH.is_file():
        raise HTTPException(
            409,
            "请先导入 Google 桌面 OAuth 客户端 JSON，并启用 Google Drive API。",
        )
    if not auth_lock.acquire(blocking=False):
        if pending_url and (time.time() - auth_started_at) < 45:
            webbrowser.open_new_tab(pending_url)
            return connected()
    else:
        auth_lock.release()

    auth_generation += 1
    my_gen = auth_generation
    auth_error = ""
    auth_started_at = time.time()

    def _login() -> None:
        global auth_error, pending_url
        acquired = auth_lock.acquire(blocking=False)
        try:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(config.CLIENT_SECRET_PATH), [SCOPE]
            )
            webbrowser.register("colabstudio-consent", None, _ConsentBrowser())
            creds = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                open_browser=True,
                browser="colabstudio-consent",
                timeout_seconds=180,
                authorization_prompt_message="",
                success_message="Drive connected. You can return to ColabStudio.",
                access_type="offline",
                prompt="consent",
            )
            with credential_lock:
                save_credentials(creds)
            if my_gen == auth_generation:
                auth_error = ""
        except Exception:
            if my_gen == auth_generation:
                auth_error = "Drive 授权未完成，请检查 OAuth 设置并重新连接。"
        finally:
            if my_gen == auth_generation:
                pending_url = ""
            if acquired:
                auth_lock.release()

    threading.Thread(target=_login, daemon=True).start()
    return connected()


def session() -> AuthorizedSession:
    if not token_path().is_file():
        raise HTTPException(401, "请先连接 Google Drive。")
    with credential_lock:
        creds = Credentials.from_authorized_user_file(str(token_path()), [SCOPE])
        for attempt in range(3):
            if creds.valid:
                break
            try:
                creds.refresh(Request())
                save_credentials(creds)
                break
            except TransportError as exc:
                if attempt == 2:
                    raise HTTPException(
                        503, "暂时无法连接 Google，请恢复网络后重试。"
                    ) from exc
                time.sleep(1 + attempt)
            except RefreshError as exc:
                if exc.retryable:
                    raise HTTPException(
                        503, "Google 暂时无法刷新会话，请稍后重试。"
                    ) from exc
                raise HTTPException(401, "Drive 授权需要更新，请重新连接。") from exc
    return AuthorizedSession(creds)


def checked(resp: Any) -> Any:
    if not resp.ok:
        if resp.status_code == 403:
            try:
                body = resp.json()
                reasons = body.get("error", {}).get("details", []) if isinstance(body, dict) else []
            except ValueError:
                reasons = []
            if any(
                isinstance(d, dict) and d.get("reason") == "SERVICE_DISABLED"
                for d in reasons
            ):
                raise HTTPException(
                    403,
                    "账号已授权。请在该 OAuth 客户端的 Google Cloud 项目中启用 Google Drive API，再重试。",
                )
        raise HTTPException(502, f"Google Drive 返回 HTTP {resp.status_code}。")
    return resp


def _drive_get_with_retry(
    http: Any,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout: int = 30,
    stream: bool = False,
) -> Any:
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            if stream:
                return http.get(url, params=params, timeout=timeout, stream=True)
            return http.get(url, params=params, timeout=timeout)
        except Exception as exc:
            if isinstance(exc, HTTPException):
                raise
            mod = type(exc).__module__
            is_net = isinstance(exc, (ConnectionError, TimeoutError, OSError)) or mod.startswith(
                ("requests.", "urllib3.", "google.auth.exceptions")
            )
            if not is_net:
                raise
            last_exc = exc
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    raise HTTPException(
        502,
        f"连接 Google Drive 失败（网络/代理握手中断），请稍后重试。（{type(last_exc).__name__}）",
    ) from last_exc


def files(http: Any, query: str) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "q": "trashed=false and " + query,
        "fields": "nextPageToken,files(id,name,appProperties,modifiedTime)",
        "pageSize": 100,
        "spaces": "drive",
    }
    found: list[dict[str, Any]] = []
    while True:
        page = checked(_drive_get_with_retry(http, API + "/files", params=params, timeout=30)).json()
        found.extend(page.get("files", []))
        if not page.get("nextPageToken"):
            return found
        params["pageToken"] = page["nextPageToken"]
