from __future__ import annotations

import json
from typing import Any
import uuid

from ..db import get_conn, now_iso


def get_all_settings(mask_secrets: bool = True) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value, is_secret, updated_at FROM settings ORDER BY key").fetchall()
    result: dict[str, Any] = {}
    for row in rows:
        key = row["key"]
        val = row["value"]
        is_secret = bool(row["is_secret"])
        if is_secret and mask_secrets:
            has_value = bool(val)
            masked = f"{val[:4]}...{val[-4:]}" if len(val) > 8 else ("****" if has_value else "")
            result[key] = {
                "value": masked,
                "is_set": has_value,
                "is_secret": True,
                "updated_at": row["updated_at"],
            }
        else:
            result[key] = {
                "value": val,
                "is_set": bool(val),
                "is_secret": is_secret,
                "updated_at": row["updated_at"],
            }
    return result


def get_tokens_dict() -> dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE key IN ('hf_token', 'civitai_api_key', 'ngrok_token', 'hf_endpoint')"
        ).fetchall()
    return {r["key"]: r["value"] for r in rows}


def get_setting_value(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def upsert_settings(values: dict[str, str], *, is_secret: bool = False) -> None:
    if not values:
        return
    ts = now_iso()
    with get_conn() as conn:
        for key, val in values.items():
            existing = conn.execute("SELECT is_secret FROM settings WHERE key = ?", (key,)).fetchone()
            secret_flag = int(existing["is_secret"]) if existing is not None else (1 if is_secret else 0)
            conn.execute(
                """
                INSERT INTO settings (key, value, is_secret, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (str(key), "" if val is None else str(val), secret_flag, ts),
            )


def fetch_preset(preset_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM presets WHERE id = ?", (preset_id,)).fetchone()
        if not p:
            return None
        models = conn.execute(
            "SELECT * FROM preset_models WHERE preset_id = ? ORDER BY sort_order, id", (preset_id,)
        ).fetchall()
        nodes = conn.execute(
            "SELECT * FROM preset_nodes WHERE preset_id = ? ORDER BY sort_order, id", (preset_id,)
        ).fetchall()

    return {
        **dict(p),
        "models": [{**dict(m), "enabled": bool(m["enabled"])} for m in models],
        "nodes": [{**dict(n), "enabled": bool(n["enabled"])} for n in nodes],
    }


def list_all_presets() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM presets ORDER BY created_at ASC").fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        p = fetch_preset(r["id"])
        if p:
            out.append(p)
    return out


def fetch_instance(instance_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM instances WHERE id = ?", (instance_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["last_metrics"] = json.loads(d.pop("last_metrics_json") or "{}")
    except json.JSONDecodeError:
        d["last_metrics"] = {}
    return d


def public_instance(instance: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in instance.items() if key not in {"agent_token", "jupyter_token"}}


def list_all_instances() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM instances ORDER BY created_at DESC").fetchall()
    return [public_instance(inst) for r in rows if (inst := fetch_instance(r["id"])) is not None]


list_instances = list_all_instances


def update_instance_status(instance_id: str, status: str) -> None:
    if not instance_id:
        return
    with get_conn() as conn:
        conn.execute(
            "UPDATE instances SET status = ?, last_seen_at = CASE WHEN ? = 'online' THEN ? ELSE last_seen_at END WHERE id = ?",
            (status, status, now_iso(), instance_id),
        )


def delete_instance_record(instance_id: str) -> bool:
    if not instance_id:
        return False
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM instances WHERE id = ?", (instance_id,))
    return cur.rowcount > 0


def update_instance_metrics(instance_id: str, metrics: dict[str, Any], status: str = "online") -> None:
    comfy_url = (metrics.get("comfyui") or {}).get("public_url") or ""
    llama_url = (metrics.get("llamacpp") or {}).get("public_url") or ""
    with get_conn() as conn:
        sets = ["last_metrics_json = ?", "status = ?", "last_seen_at = ?"]
        params: list[Any] = [json.dumps(metrics, ensure_ascii=False), status, now_iso()]
        if comfy_url:
            sets.append("comfy_url = ?")
            params.append(comfy_url)
        if llama_url:
            sets.append("llama_url = ?")
            params.append(llama_url)
        params.append(instance_id)
        conn.execute(f"UPDATE instances SET {', '.join(sets)} WHERE id = ?", params)


def mark_runtime_instances_offline(runtime_name: str) -> None:
    if not runtime_name:
        return
    with get_conn() as conn:
        conn.execute(
            "UPDATE instances SET status = 'offline' WHERE runtime_name = ?",
            (runtime_name,),
        )


def create_instance_record(
    name: str,
    mode: str,
    runtime_name: str = "",
    agent_url: str = "",
    agent_token: str = "",
    jupyter_url: str = "",
    jupyter_token: str = "",
    preset_id: str | None = None,
    drive_root: str = "/content/drive/MyDrive/ColabStudio",
    status: str = "offline",
) -> dict[str, Any]:
    inst_id = f"inst-{uuid.uuid4().hex[:10]}"
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO instances (
                id, name, mode, runtime_name, agent_url, agent_token, jupyter_url, jupyter_token,
                preset_id, comfy_url, llama_url, drive_root, last_metrics_json, status, last_seen_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, '{}', ?, ?, ?)
            """,
            (
                inst_id,
                name,
                mode,
                runtime_name,
                agent_url.rstrip("/"),
                agent_token,
                jupyter_url.rstrip("/"),
                jupyter_token,
                preset_id,
                drive_root,
                status,
                ts if status == "online" else "",
                ts,
            ),
        )
    return fetch_instance(inst_id)  # type: ignore[return-value]
