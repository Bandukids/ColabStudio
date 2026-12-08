from __future__ import annotations

from collections import defaultdict
import json
import os
import threading
import time
from typing import Any, Iterable
import uuid

from .. import db as db_mod
from ..db import get_conn, now_iso

_settings_cache_lock = threading.Lock()
_settings_cache: dict[str, tuple[float, dict[str, tuple[str, bool, str]]]] = {}
_SETTINGS_CACHE_TTL_SEC = 2.0


def _db_cache_key() -> str:
    return os.path.abspath(str(db_mod.DB_PATH))


def invalidate_settings_cache() -> None:
    with _settings_cache_lock:
        _settings_cache.clear()


def _load_settings_map() -> dict[str, tuple[str, bool, str]]:
    key = _db_cache_key()
    now = time.monotonic()
    with _settings_cache_lock:
        hit = _settings_cache.get(key)
        if hit is not None and (now - hit[0]) < _SETTINGS_CACHE_TTL_SEC:
            return hit[1]
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value, is_secret, updated_at FROM settings ORDER BY key").fetchall()
    mapping = {
        str(r["key"]): (str(r["value"]), bool(r["is_secret"]), str(r["updated_at"]))
        for r in rows
    }
    with _settings_cache_lock:
        if len(_settings_cache) > 8:
            _settings_cache.clear()
        _settings_cache[key] = (now, mapping)
    return mapping


def get_all_settings(mask_secrets: bool = True) -> dict[str, Any]:
    mapping = _load_settings_map()
    result: dict[str, Any] = {}
    for key, (val, is_secret, updated_at) in mapping.items():
        if is_secret and mask_secrets:
            has_value = bool(val)
            masked = f"{val[:4]}...{val[-4:]}" if len(val) > 8 else ("****" if has_value else "")
            result[key] = {
                "value": masked,
                "is_set": has_value,
                "is_secret": True,
                "updated_at": updated_at,
            }
        else:
            result[key] = {
                "value": val,
                "is_set": bool(val),
                "is_secret": is_secret,
                "updated_at": updated_at,
            }
    return result


def get_tokens_dict() -> dict[str, str]:
    return get_settings_values(("hf_token", "civitai_api_key", "ngrok_token", "hf_endpoint"))


def get_settings_values(keys: Iterable[str], defaults: dict[str, str] | None = None) -> dict[str, str]:
    mapping = _load_settings_map()
    out: dict[str, str] = {}
    for k in keys:
        entry = mapping.get(k)
        if entry is not None:
            out[k] = entry[0]
        elif defaults and k in defaults:
            out[k] = defaults[k]
    return out


def get_setting_value(key: str, default: str = "") -> str:
    entry = _load_settings_map().get(key)
    return entry[0] if entry is not None else default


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
    invalidate_settings_cache()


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


_BUILTIN_PRESET_ORDER: dict[str, int] | None = None


def _builtin_preset_order() -> dict[str, int]:
    global _BUILTIN_PRESET_ORDER
    if _BUILTIN_PRESET_ORDER is None:
        from ..seed import DEFAULT_PRESETS

        _BUILTIN_PRESET_ORDER = {str(p["id"]): idx for idx, p in enumerate(DEFAULT_PRESETS)}
    return _BUILTIN_PRESET_ORDER


def list_all_presets() -> list[dict[str, Any]]:
    with get_conn() as conn:
        p_rows = conn.execute("SELECT * FROM presets ORDER BY created_at ASC").fetchall()
        if not p_rows:
            return []
        m_rows = conn.execute("SELECT * FROM preset_models ORDER BY sort_order, id").fetchall()
        n_rows = conn.execute("SELECT * FROM preset_nodes ORDER BY sort_order, id").fetchall()
    models_by_pid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in m_rows:
        md = dict(m)
        md["enabled"] = bool(md["enabled"])
        models_by_pid[str(md["preset_id"])].append(md)
    nodes_by_pid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in n_rows:
        nd = dict(n)
        nd["enabled"] = bool(nd["enabled"])
        nodes_by_pid[str(nd["preset_id"])].append(nd)
    order = _builtin_preset_order()
    fallback = len(order)
    out: list[dict[str, Any]] = []
    for p in p_rows:
        pd = dict(p)
        pid = str(pd["id"])
        pd["models"] = models_by_pid.get(pid, [])
        pd["nodes"] = nodes_by_pid.get(pid, [])
        out.append(pd)
    out.sort(key=lambda item: (0 if item["id"] in order else 1, order.get(str(item["id"]), fallback)))
    return out


def _row_to_instance(row: Any) -> dict[str, Any]:
    d = dict(row)
    try:
        d["last_metrics"] = json.loads(d.pop("last_metrics_json") or "{}")
    except json.JSONDecodeError:
        d["last_metrics"] = {}
    return d


def fetch_instance(instance_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM instances WHERE id = ?", (instance_id,)).fetchone()
    if not row:
        return None
    return _row_to_instance(row)


def public_instance(instance: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in instance.items() if key not in {"agent_token", "jupyter_token"}}


def list_all_instances() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM instances ORDER BY created_at DESC").fetchall()
    return [public_instance(_row_to_instance(r)) for r in rows]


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
