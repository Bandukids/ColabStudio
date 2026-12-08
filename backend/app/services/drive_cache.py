"""Google Drive full cache manager: py/torch/cuda-tagged env snapshots + model cache index.

Security rule: NEVER sends refresh_token or client_secret to remote Colab containers.
Only issues short-lived OAuth access tokens (drive.file scope) held transiently in memory.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from typing import Any

from fastapi import HTTPException
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from ..db import get_conn, now_iso
from . import drive_oauth
from .agent_client import AgentClient

DRIVE_API = "https://www.googleapis.com/drive/v3"
MIN_FREE_BYTES_FOR_SNAPSHOT = 3 * 1024**3  # 3 GB safe headroom
OVERVIEW_CACHE_TTL_SEC = 30.0

_overview_lock = threading.Lock()
_overview_cache: tuple[float, dict[str, Any]] | None = None
_folder_lock = threading.Lock()
_folder_cache: dict[str, str] = {}


def invalidate_cache_overview() -> None:
    global _overview_cache
    with _overview_lock:
        _overview_cache = None


def _load_valid_creds() -> Credentials:
    path = drive_oauth.token_path()
    if not path.is_file():
        raise HTTPException(401, "尚未连接 Google Drive，请先在授权向导中授权 Drive")
    with drive_oauth.credential_lock:
        info = json.loads(path.read_text(encoding="utf-8"))
        creds = Credentials.from_authorized_user_info(info, [drive_oauth.SCOPE])
        if not creds.valid or creds.expired:
            if not creds.refresh_token:
                raise HTTPException(401, "Google Drive 授权已失效，请重新连接")
            for attempt in range(3):
                try:
                    creds.refresh(Request())
                    drive_oauth.save_credentials(creds)
                    break
                except TransportError as exc:
                    if attempt == 2:
                        raise HTTPException(503, "暂时无法连接 Google 刷新 Drive 令牌") from exc
                    time.sleep(0.6 * (attempt + 1))
                except RefreshError as exc:
                    if exc.retryable:
                        raise HTTPException(503, "Google 暂时无法刷新 Drive 会话") from exc
                    raise HTTPException(401, "Drive 授权已过期，请重新授权") from exc
    if not creds.token:
        raise HTTPException(401, "Drive 凭据缺少 access_token")
    return creds


def get_short_lived_access_token() -> dict[str, Any]:
    """Return ONLY a short-lived Bearer access_token (never refresh_token or client_secret)."""
    creds = _load_valid_creds()
    expires_in = 3000
    if creds.expiry is not None:
        try:
            import calendar
            exp_ts = calendar.timegm(creds.expiry.timetuple())
            expires_in = max(60, int(exp_ts - time.time()))
        except Exception:
            pass
    return {"access_token": str(creds.token), "expires_in": expires_in}


def _find_or_create_folder(http: Any, name: str, role: str, parent_id: str | None = None) -> str:
    q = f"appProperties has {{ key='csRole' and value='{role}' }}"
    if parent_id:
        q += f" and '{parent_id}' in parents"
    found = drive_oauth.files(http, q)
    if found:
        return str(found[0]["id"])
    body: dict[str, Any] = {
        "name": name,
        "mimeType": "application/vnd.google-apps.folder",
        "appProperties": {"csRole": role},
    }
    if parent_id:
        body["parents"] = [parent_id]
    resp = drive_oauth.checked(http.post(DRIVE_API + "/files", json=body, timeout=30))
    return str(resp.json()["id"])


def ensure_cache_folders(http: Any | None = None) -> dict[str, str]:
    with _folder_lock:
        if all(k in _folder_cache for k in ("root", "snapshots", "models")):
            return {
                "root": _folder_cache["root"],
                "snapshots": _folder_cache["snapshots"],
                "models": _folder_cache["models"],
            }
    if http is not None:
        root = _find_or_create_folder(http, "ColabStudio Cache", "cache-root-v1")
        snaps = _find_or_create_folder(http, "snapshots", "snapshots-v1", root)
        models = _find_or_create_folder(http, "models", "models-v1", root)
        with _folder_lock:
            _folder_cache.update({"root": root, "snapshots": snaps, "models": models})
        return {"root": root, "snapshots": snaps, "models": models}
    with drive_oauth.session() as sess:
        return ensure_cache_folders(sess)


def ensure_model_category_folder(category: str, http: Any | None = None) -> str:
    """Ensure official ComfyUI model subdirectory exists under `ColabStudio Cache/models/<category>/`."""
    clean = (category or "checkpoints").strip().strip("/")
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        clean = "checkpoints"
    cache_key = f"model_cat:{clean}"
    with _folder_lock:
        cached = _folder_cache.get(cache_key)
        if cached:
            return cached

    def _run(sess: Any) -> str:
        models_root = ensure_cache_folders(sess)["models"]
        fid = _find_or_create_folder(sess, clean, f"models-cat-{clean}-v1", models_root)
        with _folder_lock:
            _folder_cache[cache_key] = fid
        return fid

    if http is not None:
        return _run(http)
    with drive_oauth.session() as sess:
        return _run(sess)


def get_quota() -> dict[str, Any]:
    if not drive_oauth.connected().get("connected"):
        return {
            "connected": False,
            "limit_gb": 0.0,
            "usage_gb": 0.0,
            "free_gb": 0.0,
            "enough_for_snapshot": False,
        }
    with drive_oauth.session() as http:
        resp = drive_oauth.checked(
            drive_oauth._drive_get_with_retry(
                http, DRIVE_API + "/about", params={"fields": "storageQuota"}, timeout=20
            )
        )
        sq = (resp.json() or {}).get("storageQuota") or {}
    limit_b = int(sq.get("limit") or 0)
    usage_b = int(sq.get("usage") or 0)
    free_b = max(0, limit_b - usage_b) if limit_b > 0 else 0
    return {
        "connected": True,
        "unlimited": limit_b == 0,
        "limit_gb": round(limit_b / (1024**3), 2),
        "usage_gb": round(usage_b / (1024**3), 2),
        "free_gb": round(free_b / (1024**3), 2),
        "enough_for_snapshot": (limit_b == 0) or (free_b >= MIN_FREE_BYTES_FOR_SNAPSHOT),
    }


def _record_cache_entry(role: str, env_tag: str, category: str, filename: str, file_id: str, size_bytes: int) -> None:
    key = f"{role}:{env_tag}:{category}:{filename}"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO hub_drive_cache (cache_key, role, env_tag, category, filename, drive_file_id, size_bytes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                drive_file_id=excluded.drive_file_id,
                size_bytes=excluded.size_bytes,
                updated_at=excluded.updated_at
            """,
            (key, role, env_tag, category, filename, file_id, int(size_bytes or 0), now_iso()),
        )


def list_remote_snapshots(http: Any | None = None) -> list[dict[str, Any]]:
    def _run(sess: Any) -> list[dict[str, Any]]:
        params = {
            "q": "trashed=false and appProperties has { key='csRole' and value='env-snapshot-v1' }",
            "fields": "files(id,name,size,modifiedTime,appProperties)",
            "orderBy": "modifiedTime desc",
            "pageSize": 30,
            "spaces": "drive",
        }
        data = drive_oauth.checked(
            drive_oauth._drive_get_with_retry(sess, DRIVE_API + "/files", params=params, timeout=25)
        ).json()
        out = []
        for f in data.get("files", []):
            props = f.get("appProperties") or {}
            size_b = int(f.get("size") or 0)
            tag = str(props.get("envTag") or "")
            if size_b <= 0:
                continue
            _record_cache_entry("snapshot", tag, "", f["name"], f["id"], size_b)
            out.append(
                {
                    "id": f["id"],
                    "filename": f["name"],
                    "env_tag": tag,
                    "size_bytes": size_b,
                    "size_mb": round(size_b / (1024**2), 1),
                    "updated_at": f.get("modifiedTime", ""),
                }
            )
        return out

    if http is not None:
        return _run(http)
    with drive_oauth.session() as sess:
        return _run(sess)


def find_matching_snapshot(env_tag: str) -> dict[str, Any] | None:
    if not drive_oauth.connected().get("connected"):
        return None
    try:
        snaps = list_remote_snapshots()
    except HTTPException:
        return None
    for s in snaps:
        if s["env_tag"] == env_tag:
            return s
    return None


def list_remote_cached_models(http: Any | None = None) -> list[dict[str, Any]]:
    def _run(sess: Any) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "q": "trashed=false and appProperties has { key='csRole' and value='model-cache-v1' }",
            "fields": "nextPageToken,files(id,name,size,modifiedTime,appProperties)",
            "orderBy": "modifiedTime desc",
            "pageSize": 200,
            "spaces": "drive",
        }
        out: list[dict[str, Any]] = []
        batch_rows: list[tuple[str, str, str, str, str, str, int, str]] = []
        ts = now_iso()
        while True:
            data = drive_oauth.checked(
                drive_oauth._drive_get_with_retry(sess, DRIVE_API + "/files", params=params, timeout=25)
            ).json()
            for f in data.get("files", []):
                props = f.get("appProperties") or {}
                size_b = int(f.get("size") or 0)
                if size_b <= 0:
                    continue
                cat = str(props.get("category") or "checkpoints")
                fname = str(props.get("filename") or f["name"])
                batch_rows.append((f"model::{cat}:{fname}", "model", "", cat, fname, f["id"], size_b, ts))
                out.append(
                    {
                        "id": f["id"],
                        "filename": fname,
                        "category": cat,
                        "size_bytes": size_b,
                        "size_gb": round(size_b / (1024**3), 2),
                        "updated_at": f.get("modifiedTime", ""),
                    }
                )
            token = data.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        if batch_rows:
            with get_conn() as conn:
                conn.executemany(
                    """
                    INSERT INTO hub_drive_cache (cache_key, role, env_tag, category, filename, drive_file_id, size_bytes, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        drive_file_id=excluded.drive_file_id,
                        size_bytes=excluded.size_bytes,
                        updated_at=excluded.updated_at
                    """,
                    batch_rows,
                )
        return out

    if http is not None:
        return _run(http)
    with drive_oauth.session() as sess:
        return _run(sess)


def get_cache_overview(*, force_refresh: bool = False) -> dict[str, Any]:
    global _overview_cache
    if not drive_oauth.connected().get("connected"):
        invalidate_cache_overview()
        return {
            "connected": False,
            "quota": get_quota(),
            "snapshots": [],
            "models": [],
        }
    now = time.monotonic()
    if not force_refresh:
        with _overview_lock:
            if _overview_cache is not None and (now - _overview_cache[0]) < OVERVIEW_CACHE_TTL_SEC:
                return _overview_cache[1]

    def _fetch_quota() -> dict[str, Any]:
        with drive_oauth.session() as sess:
            resp = drive_oauth.checked(
                drive_oauth._drive_get_with_retry(
                    sess, DRIVE_API + "/about", params={"fields": "storageQuota"}, timeout=20
                )
            )
            sq = (resp.json() or {}).get("storageQuota") or {}
        limit_b = int(sq.get("limit") or 0)
        usage_b = int(sq.get("usage") or 0)
        free_b = max(0, limit_b - usage_b) if limit_b > 0 else 0
        return {
            "connected": True,
            "unlimited": limit_b == 0,
            "limit_gb": round(limit_b / (1024**3), 2),
            "usage_gb": round(usage_b / (1024**3), 2),
            "free_gb": round(free_b / (1024**3), 2),
            "enough_for_snapshot": (limit_b == 0) or (free_b >= MIN_FREE_BYTES_FOR_SNAPSHOT),
        }

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_quota = pool.submit(_fetch_quota)
        f_snaps = pool.submit(list_remote_snapshots)
        f_models = pool.submit(list_remote_cached_models)
        quota = f_quota.result()
        snaps = f_snaps.result()
        models = f_models.result()

    overview = {"connected": True, "quota": quota, "snapshots": snaps, "models": models}
    with _overview_lock:
        _overview_cache = (time.monotonic(), overview)
    return overview


async def trigger_save_snapshot(instance: dict[str, Any]) -> dict[str, Any]:
    quota = get_quota()
    if not quota.get("connected"):
        raise HTTPException(401, "请先连接 Google Drive")
    if not quota.get("enough_for_snapshot"):
        raise HTTPException(
            507,
            f"Google Drive 剩余空间不足（剩余 {quota.get('free_gb', 0)} GB，建议至少保留 3 GB），已取消快照上传",
        )
    folders = ensure_cache_folders()
    token_info = get_short_lived_access_token()
    client = AgentClient(instance["agent_url"], instance["agent_token"])
    fp = await client.env_fingerprint()
    tag = str(fp.get("tag") or "default")
    ext = str(fp.get("ext") or ".tar.gz")
    filename = f"comfy-env-{tag}{ext}"
    res = await client.save_snapshot(
        folder_id=folders["snapshots"],
        filename=filename,
        access_token=token_info["access_token"],
        tag=tag,
    )
    invalidate_cache_overview()
    return {"env": fp, "filename": filename, "result": res}


async def trigger_restore_matching_snapshot(
    instance: dict[str, Any], *, auto_start: bool = False, extra_args: list[str] | None = None
) -> dict[str, Any]:
    if not drive_oauth.connected().get("connected"):
        return {"restored": False, "reason": "drive_not_connected"}
    client = AgentClient(instance["agent_url"], instance["agent_token"])
    fp = await client.env_fingerprint()
    tag = str(fp.get("tag") or "")
    match = find_matching_snapshot(tag)
    if not match:
        return {"restored": False, "reason": "no_matching_snapshot", "env_tag": tag}
    token_info = get_short_lived_access_token()
    res = await client.restore_snapshot(
        file_id=match["id"],
        filename=match["filename"],
        access_token=token_info["access_token"],
        auto_start=auto_start,
        extra_args=extra_args or [],
    )
    return {"restored": True, "snapshot": match, "result": res}
