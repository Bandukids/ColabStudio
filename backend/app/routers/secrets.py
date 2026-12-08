from __future__ import annotations

from fastapi import APIRouter

from ..db import get_conn, now_iso
from ..schemas import SettingsUpdateRequest
from ..services.store import get_all_settings, invalidate_settings_cache

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def read_settings() -> dict[str, object]:
    return {"items": get_all_settings(mask_secrets=True)}


@router.put("")
def update_settings(body: SettingsUpdateRequest) -> dict[str, object]:
    ts = now_iso()
    updates = dict(body.values)
    if body.raw:
        for k, v in body.raw.items():
            if isinstance(v, str):
                updates[k] = v

    with get_conn() as conn:
        for key, val in updates.items():
            row = conn.execute("SELECT is_secret FROM settings WHERE key = ?", (key,)).fetchone()
            is_secret = bool(row["is_secret"]) if row else key in ("hf_token", "civitai_api_key", "ngrok_token")
            # 密钥字段传空字符串默认保持原值（除非在 clear_keys 里显式清空）
            if is_secret and val == "":
                continue
            conn.execute(
                """
                INSERT INTO settings (key, value, is_secret, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, val, 1 if is_secret else 0, ts),
            )
        for key in body.clear_keys:
            conn.execute(
                "UPDATE settings SET value = '', updated_at = ? WHERE key = ?",
                (ts, key),
            )

    invalidate_settings_cache()
    return {"items": get_all_settings(mask_secrets=True)}
