"""External API Gateway engine: SHA-256 API keys, RPM rate limiting, HMAC signed file URLs,
SSRF protection, node override compiler, auto-wake job queue, and webhook delivery."""

from __future__ import annotations

import base64
from collections import defaultdict, deque
import copy
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import os
import random
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from fastapi import HTTPException
import httpx

from .. import config
from ..db import get_conn, now_iso
from .comfy_proxy import proxy_manager
from .gallery_store import (
    detect_mime,
    get_gallery_item,
    get_gallery_items_bulk,
    media_file_path,
    save_gallery_item,
    summarize_prompt_meta,
)
from .lifecycle import lifecycle
from .store import fetch_instance, get_setting_value, upsert_settings
from .workflow_inspector import is_api_prompt, is_ui_workflow

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

MAX_REMOTE_IMAGE_BYTES = 25 * 1024 * 1024
MAX_CONCURRENT_API_JOBS = 8
WEBHOOK_RETRY_DELAYS: tuple[float, ...] = (0.0, 2.0, 6.0)
IDEMPOTENCY_TTL_SEC = 24 * 3600
_IDEMP_KEY_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")

_rate_lock = threading.Lock()
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_job_events_lock = threading.Lock()
_job_events: dict[str, threading.Event] = {}
_signing_lock = threading.Lock()
_webhook_lock = threading.Lock()
_webhook_sent: set[str] = set()


# ---------------------------------------------------------------------------
# API Key CRUD, Constant-Time Auth & Per-Key Sliding-Window Rate Limiter
# ---------------------------------------------------------------------------


def _hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def create_api_key(name: str, rate_limit_rpm: int = 60) -> dict[str, Any]:
    clean_name = (name or "").strip()[:80] or "External API Key"
    rpm = max(1, min(int(rate_limit_rpm or 60), 6000))
    raw_key = f"cs_live_{secrets.token_urlsafe(24)}"
    prefix = f"{raw_key[:14]}...{raw_key[-4:]}"
    key_hash = _hash_key(raw_key)
    kid = f"key-{uuid4().hex[:10]}"
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO api_keys (id, name, key_prefix, key_hash, enabled, rate_limit_rpm, request_count, last_used_at, created_at)
            VALUES (?, ?, ?, ?, 1, ?, 0, '', ?)
            """,
            (kid, clean_name, prefix, key_hash, rpm, ts),
        )
    return {
        "id": kid,
        "name": clean_name,
        "key_prefix": prefix,
        "api_key": raw_key,  # Returned ONLY once at creation!
        "enabled": True,
        "rate_limit_rpm": rpm,
        "request_count": 0,
        "last_used_at": "",
        "created_at": ts,
    }


def list_api_keys() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, name, key_prefix, enabled, rate_limit_rpm, request_count, last_used_at, created_at
            FROM api_keys ORDER BY created_at DESC
            """
        ).fetchall()
    return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]


def has_active_api_keys() -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT 1 FROM api_keys WHERE enabled = 1 LIMIT 1").fetchone()
    return row is not None


def toggle_api_key(key_id: str, enabled: bool) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute("UPDATE api_keys SET enabled=? WHERE id=?", (1 if enabled else 0, key_id))
        if cur.rowcount == 0:
            raise HTTPException(404, "API Key 不存在")
        row = conn.execute(
            "SELECT id, name, key_prefix, enabled, rate_limit_rpm, request_count, last_used_at, created_at FROM api_keys WHERE id=?",
            (key_id,),
        ).fetchone()
    return {**dict(row), "enabled": bool(row["enabled"])}


def delete_api_key(key_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM api_keys WHERE id=?", (key_id,))
        if cur.rowcount == 0:
            raise HTTPException(404, "API Key 不存在")
    with _rate_lock:
        _rate_buckets.pop(key_id, None)
    return {"deleted": True, "id": key_id}


def verify_api_key(raw_key: str) -> dict[str, Any]:
    token = (raw_key or "").strip()
    if not token or not token.startswith("cs_"):
        raise HTTPException(
            status_code=401,
            detail="缺少或无效的 API Key（请在 Header 中传 Authorization: Bearer cs_live_...）",
            headers={"WWW-Authenticate": "Bearer"},
        )
    digest = _hash_key(token)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, name, key_prefix, key_hash, enabled, rate_limit_rpm FROM api_keys WHERE key_hash=?",
            (digest,),
        ).fetchone()
        if not row or not hmac.compare_digest(str(row["key_hash"]), digest):
            raise HTTPException(
                status_code=401,
                detail="API Key 无效或已删除",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not bool(row["enabled"]):
            raise HTTPException(status_code=403, detail="该 API Key 已被停用")

        # Sliding-window per-minute rate limit
        kid = str(row["id"])
        limit = max(1, int(row["rate_limit_rpm"] or 60))
        now_m = time.monotonic()
        with _rate_lock:
            bucket = _rate_buckets[kid]
            while bucket and now_m - bucket[0] >= 60.0:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(60.0 - (now_m - bucket[0])))
                raise HTTPException(
                    status_code=429,
                    detail=f"超出 API Key 速率限制 ({limit} req/min)",
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now_m)

        conn.execute(
            "UPDATE api_keys SET request_count = request_count + 1, last_used_at = ? WHERE id = ?",
            (now_iso(), kid),
        )
    return {"id": kid, "name": row["name"], "key_prefix": row["key_prefix"], "rate_limit_rpm": limit}


def reset_rate_limits() -> None:
    with _rate_lock:
        _rate_buckets.clear()


# ---------------------------------------------------------------------------
# Short-Lived HMAC-Signed File URLs (so OpenAI image clients load <img> safely)
# ---------------------------------------------------------------------------


def _get_signing_secret() -> bytes:
    with _signing_lock:
        val = get_setting_value("api_signing_secret", "")
        if not val or len(val) < 32:
            val = secrets.token_hex(32)
            upsert_settings({"api_signing_secret": val}, is_secret=True)
        return val.encode("utf-8")


def sign_file_url(base_url: str, item_id: str, ttl_sec: int = 3600) -> str:
    exp = int(time.time()) + max(60, min(ttl_sec, 86400))
    msg = f"{item_id}:{exp}".encode("utf-8")
    sig = hmac.new(_get_signing_secret(), msg, hashlib.sha256).hexdigest()[:32]
    clean_base = base_url.rstrip("/")
    return f"{clean_base}/v1/files/{item_id}?exp={exp}&sig={sig}"


def verify_file_signature(item_id: str, exp: int, sig: str) -> bool:
    if not item_id or not sig or exp < int(time.time()):
        return False
    msg = f"{item_id}:{exp}".encode("utf-8")
    expected = hmac.new(_get_signing_secret(), msg, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, sig.strip())


# ---------------------------------------------------------------------------
# Webhook HMAC-SHA256 Signatures (Stripe-style `t=<unix>,v1=<hex>`)
# ---------------------------------------------------------------------------


def _mask_secret(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if len(val) <= 10:
        return val[:2] + "..." + val[-2:]
    return f"{val[:10]}...{val[-4:]}"


def webhook_secret_status() -> tuple[bool, str]:
    raw = get_setting_value("api_webhook_secret", "").strip()
    return bool(raw), _mask_secret(raw)


def set_webhook_secret(raw_secret: str) -> dict[str, Any]:
    val = (raw_secret or "").strip()
    if val and len(val) < 8:
        raise HTTPException(422, "Webhook 签名密钥长度至少 8 个字符（留空可关闭签名）")
    upsert_settings({"api_webhook_secret": val}, is_secret=True)
    return {
        "has_webhook_secret": bool(val),
        "webhook_secret_prefix": _mask_secret(val),
    }


def rotate_webhook_secret() -> dict[str, Any]:
    new_secret = f"whsec_{secrets.token_hex(24)}"
    upsert_settings({"api_webhook_secret": new_secret}, is_secret=True)
    return {
        "webhook_secret": new_secret,  # Returned ONCE at rotation
        "has_webhook_secret": True,
        "webhook_secret_prefix": _mask_secret(new_secret),
    }


def sign_webhook_payload(secret: str, timestamp: int, body_bytes: bytes) -> str:
    signed = f"{int(timestamp)}.".encode("ascii") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={int(timestamp)},v1={digest}"


def verify_webhook_signature(
    secret: str,
    header_value: str,
    body_bytes: bytes,
    *,
    tolerance_sec: int = 300,
    now_ts: int | None = None,
) -> bool:
    if not secret or not header_value:
        return False
    parts: dict[str, str] = {}
    for seg in header_value.split(","):
        if "=" in seg:
            k, v = seg.split("=", 1)
            parts[k.strip()] = v.strip()
    raw_ts = parts.get("t", "")
    v1 = parts.get("v1", "")
    if not raw_ts.isdigit() or not v1:
        return False
    ts = int(raw_ts)
    cur = int(time.time()) if now_ts is None else int(now_ts)
    if tolerance_sec > 0 and abs(cur - ts) > tolerance_sec:
        return False
    signed = f"{ts}.".encode("ascii") + body_bytes
    expected = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)


def normalize_idempotency_key(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if not _IDEMP_KEY_RE.match(val):
        raise HTTPException(
            422,
            "Idempotency-Key 仅支持 1–128 位字母/数字及 . _ : @ / - 字符",
        )
    return val


def compute_idempotency_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Strict SSRF Validator (for image URLs & webhook callbacks)
# ---------------------------------------------------------------------------


def validate_public_http_url(url: str, *, field_name: str = "url") -> str:
    raw = (url or "").strip()
    if not raw:
        raise HTTPException(422, f"{field_name} 不能为空")
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(422, f"{field_name} 仅允许 http/https 协议")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
        raise HTTPException(422, f"{field_name} 禁止访问本机或内网域名")

    def _check_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise HTTPException(422, f"{field_name} 禁止访问私网/回环/元数据 IP 地址")

    try:
        _check_ip(ipaddress.ip_address(host))
        return raw
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(422, f"{field_name} 域名无法解析: {host}") from exc
    if not infos:
        raise HTTPException(422, f"{field_name} 域名未返回有效 IP")
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            _check_ip(ipaddress.ip_address(sockaddr[0]))
    return raw


# ---------------------------------------------------------------------------
# Workflow Lookup, Slug Helper & Node Override Introspection
# ---------------------------------------------------------------------------


def normalize_slug(raw: str, fallback: str = "workflow") -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    return (s or fallback)[:64]


def _safe_json(raw: str, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback


def describe_overridable_fields(prompt: dict[str, Any]) -> list[dict[str, Any]]:
    """Return all scalar (unlinked) ComfyUI API prompt inputs in `node_id.field` path format."""
    if not is_api_prompt(prompt):
        return []
    out: list[dict[str, Any]] = []
    sorted_items = sorted(
        prompt.items(),
        key=lambda kv: (0, int(kv[0])) if str(kv[0]).isdigit() else (1, str(kv[0])),
    )
    for nid, node in sorted_items:
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        title = str((node.get("_meta") or {}).get("title") or ctype)
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for field, val in inputs.items():
            if isinstance(val, list):
                continue  # skip linked node socket [src_node_id, slot_index]
            if isinstance(val, bool):
                vtype = "boolean"
            elif isinstance(val, int):
                vtype = "integer"
            elif isinstance(val, float):
                vtype = "number"
            elif isinstance(val, str):
                vtype = "image" if ("LoadImage" in ctype and field == "image") else "string"
            else:
                continue
            out.append(
                {
                    "path": f"{nid}.{field}",
                    "node_id": str(nid),
                    "title": title,
                    "class_type": ctype,
                    "field": field,
                    "type": vtype,
                    "default": val,
                }
            )
    return out


def row_to_workflow(row: Any, *, include_graphs: bool = True) -> dict[str, Any]:
    d = dict(row)
    deps = _safe_json(d.pop("deps_json", "{}"), {})
    wf = _safe_json(d.pop("workflow_json", "{}"), {})
    pr = _safe_json(d.pop("prompt_json", "{}"), {})
    d.pop("inputs_json", None)
    d.pop("outputs_json", None)
    d["is_builtin"] = bool(d.get("is_builtin"))
    d["slug"] = d.get("slug") or normalize_slug(d["id"].removeprefix("app-"), d["id"])
    d["deps"] = deps if isinstance(deps, dict) else {}
    d["has_workflow"] = bool(wf and is_ui_workflow(wf))
    d["has_prompt"] = bool(pr and is_api_prompt(pr))
    d["runnable"] = d["has_prompt"]
    d["node_count"] = len(pr) if d["has_prompt"] else len((wf or {}).get("nodes") or [])
    d["override_fields"] = describe_overridable_fields(pr) if d["has_prompt"] else []
    if include_graphs:
        d["workflow"] = wf if isinstance(wf, dict) else {}
        d["prompt"] = pr if isinstance(pr, dict) else {}
    return d


def fetch_workflow(id_or_slug: str, *, include_graphs: bool = True) -> dict[str, Any]:
    key = (id_or_slug or "").strip()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM hub_apps WHERE id = ? OR slug = ? LIMIT 1",
            (key, key.lower()),
        ).fetchone()
    if not row:
        raise HTTPException(404, f"工作流不存在：{id_or_slug}")
    return row_to_workflow(row, include_graphs=include_graphs)


def list_workflows(*, category: str = "", q: str = "", include_graphs: bool = False) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    cat = (category or "").strip()
    if cat == "我的工作流":
        clauses.append("is_builtin = 0")
    elif cat and cat != "全部":
        clauses.append("category = ?")
        params.append(cat)
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(name LIKE ? OR slug LIKE ? OR description LIKE ? OR category LIKE ? OR deps_json LIKE ?)")
        params.extend([like, like, like, like, like])
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM hub_apps {where} ORDER BY is_builtin ASC, updated_at DESC",
            params,
        ).fetchall()
    return [row_to_workflow(r, include_graphs=include_graphs) for r in rows]


# ---------------------------------------------------------------------------
# Smart Node Override Compiler (supports `node_id.field` AND shorthand aliases)
# ---------------------------------------------------------------------------


def _find_clip_nodes(prompt: dict[str, Any]) -> tuple[str | None, str | None]:
    pos_id: str | None = None
    neg_id: str | None = None
    # Prefer wiring from KSampler positive/negative sockets when present
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        ins = node.get("inputs") or {}
        if "Sampler" in ctype or "Guider" in ctype:
            p_link = ins.get("positive")
            n_link = ins.get("negative")
            if isinstance(p_link, list) and p_link and str(p_link[0]) in prompt and pos_id is None:
                cand = prompt[str(p_link[0])]
                if isinstance(cand.get("inputs"), dict) and isinstance(cand["inputs"].get("text"), str):
                    pos_id = str(p_link[0])
            if isinstance(n_link, list) and n_link and str(n_link[0]) in prompt and neg_id is None:
                cand = prompt[str(n_link[0])]
                if isinstance(cand.get("inputs"), dict) and isinstance(cand["inputs"].get("text"), str):
                    neg_id = str(n_link[0])
    # Fallback scan CLIPTextEncode nodes by title/order
    sorted_items = sorted(
        prompt.items(),
        key=lambda kv: (0, int(kv[0])) if str(kv[0]).isdigit() else (1, str(kv[0])),
    )
    for nid, node in sorted_items:
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        title = str((node.get("_meta") or {}).get("title") or "").lower()
        ins = node.get("inputs") or {}
        if ("CLIPTextEncode" in ctype or "Prompt" in ctype) and isinstance(ins.get("text"), str):
            is_neg = "neg" in title or "负" in title
            if is_neg and neg_id is None:
                neg_id = str(nid)
            elif not is_neg and pos_id is None:
                pos_id = str(nid)
            elif neg_id is None and str(nid) != pos_id:
                neg_id = str(nid)
    return pos_id, neg_id


def _find_first_node_with_field(
    prompt: dict[str, Any],
    fields: tuple[str, ...],
    class_hint: str = "",
) -> tuple[str, str] | None:
    sorted_items = sorted(
        prompt.items(),
        key=lambda kv: (0, int(kv[0])) if str(kv[0]).isdigit() else (1, str(kv[0])),
    )
    for nid, node in sorted_items:
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        if class_hint and class_hint.lower() not in ctype.lower():
            continue
        ins = node.get("inputs") or {}
        for f in fields:
            if f in ins and not isinstance(ins[f], list):
                return str(nid), f
    return None


def apply_overrides_to_prompt(
    base_prompt: dict[str, Any],
    overrides: dict[str, Any] | None = None,
    *,
    uploaded_images: dict[str, str] | None = None,
) -> tuple[dict[str, Any], str, str, bool]:
    """Apply `node_id.field` and shorthand overrides to a deep-cloned ComfyUI API prompt.

    Returns (compiled_prompt, resolved_seed, prompt_summary, model_was_overridden).
    """
    if not is_api_prompt(base_prompt):
        raise HTTPException(422, "工作流缺少可执行的 ComfyUI API prompt JSON")

    compiled = copy.deepcopy(base_prompt)
    resolved_seed = ""
    first_prompt = ""
    model_overridden = False
    pos_id, neg_id = _find_clip_nodes(compiled)

    merged: dict[str, Any] = dict(overrides or {})
    for k, remote_name in (uploaded_images or {}).items():
        merged[k] = remote_name

    def _assign(nid: str, field: str, val: Any) -> None:
        nonlocal resolved_seed, first_prompt, model_overridden
        node = compiled.get(nid)
        if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
            raise HTTPException(422, f"工作流中不存在节点 #{nid}")
        if field in ("seed", "noise_seed"):
            try:
                num = int(val)
            except (TypeError, ValueError):
                raise HTTPException(422, f"参数 {nid}.{field} 必须是整数")
            if num < 0:
                num = random.randint(1, 2_147_483_647)
            node["inputs"][field] = num
            if not resolved_seed:
                resolved_seed = str(num)
            return
        cur = node["inputs"].get(field)
        if isinstance(cur, bool):
            node["inputs"][field] = bool(val)
        elif isinstance(cur, int) and not isinstance(cur, bool):
            try:
                node["inputs"][field] = int(round(float(val)))
            except (TypeError, ValueError):
                raise HTTPException(422, f"参数 {nid}.{field} 必须是整数")
        elif isinstance(cur, float):
            try:
                node["inputs"][field] = float(val)
            except (TypeError, ValueError):
                raise HTTPException(422, f"参数 {nid}.{field} 必须是数字")
        else:
            node["inputs"][field] = val
        if field in ("ckpt_name", "unet_name"):
            model_overridden = True
        if field == "text" and nid == pos_id and isinstance(val, str) and val.strip():
            first_prompt = val.strip()[:240]

    for key, val in merged.items():
        if val is None:
            continue
        ks = str(key).strip()
        if "." in ks:
            nid, field = ks.split(".", 1)
            _assign(nid.strip(), field.strip(), val)
            continue
        low = ks.lower()
        if low in ("prompt", "positive"):
            if pos_id:
                _assign(pos_id, "text", str(val))
        elif low in ("negative", "negative_prompt"):
            if neg_id:
                _assign(neg_id, "text", str(val))
        elif low in ("seed", "noise_seed"):
            hit = _find_first_node_with_field(compiled, ("seed", "noise_seed"))
            if hit:
                _assign(hit[0], hit[1], val)
        elif low == "steps":
            hit = _find_first_node_with_field(compiled, ("steps",))
            if hit:
                _assign(hit[0], hit[1], max(1, min(150, int(round(float(val))))))
        elif low == "cfg":
            hit = _find_first_node_with_field(compiled, ("cfg",))
            if hit:
                _assign(hit[0], hit[1], max(0.5, min(30.0, float(val))))
        elif low == "denoise":
            hit = _find_first_node_with_field(compiled, ("denoise",))
            if hit:
                _assign(hit[0], hit[1], max(0.01, min(1.0, float(val))))
        elif low == "width":
            hit = _find_first_node_with_field(compiled, ("width",))
            if hit:
                _assign(hit[0], hit[1], max(64, min(4096, int(round(float(val))))))
        elif low == "height":
            hit = _find_first_node_with_field(compiled, ("height",))
            if hit:
                _assign(hit[0], hit[1], max(64, min(4096, int(round(float(val))))))
        elif low in ("batch_size", "n"):
            hit = _find_first_node_with_field(compiled, ("batch_size",))
            if hit:
                _assign(hit[0], hit[1], max(1, min(4, int(round(float(val))))))
        elif low in ("sampler", "sampler_name"):
            hit = _find_first_node_with_field(compiled, ("sampler_name",))
            if hit:
                _assign(hit[0], hit[1], str(val))
        elif low == "scheduler":
            hit = _find_first_node_with_field(compiled, ("scheduler",))
            if hit:
                _assign(hit[0], hit[1], str(val))
        elif low in ("model", "checkpoint", "ckpt_name"):
            hit = _find_first_node_with_field(compiled, ("ckpt_name", "unet_name"))
            if hit and str(val).strip():
                _assign(hit[0], hit[1], str(val).strip())
        elif low in ("image", "input_image", "ref_image", "start_frame"):
            hit = _find_first_node_with_field(compiled, ("image",), class_hint="LoadImage")
            if hit:
                _assign(hit[0], hit[1], str(val))
        elif low in ("frames", "video_frames", "length"):
            hit = _find_first_node_with_field(compiled, ("video_frames", "length"))
            if hit:
                _assign(hit[0], hit[1], max(1, min(256, int(round(float(val))))))
        elif low == "fps":
            hit = _find_first_node_with_field(compiled, ("fps",))
            if hit:
                _assign(hit[0], hit[1], max(1, min(60, int(round(float(val))))))
        elif low == "motion_bucket_id":
            hit = _find_first_node_with_field(compiled, ("motion_bucket_id",))
            if hit:
                _assign(hit[0], hit[1], max(1, min(255, int(round(float(val))))))

    # Validate required LoadImage nodes aren't left blank
    for nid, node in compiled.items():
        if isinstance(node, dict) and str(node.get("class_type") or "") == "LoadImage":
            ins = node.get("inputs") or {}
            img_v = ins.get("image")
            if isinstance(img_v, str) and not img_v.strip():
                raise HTTPException(422, f"节点 #{nid} (LoadImage) 缺少输入图片，请通过 images 传入 base64 / URL / gallery:<id>")

    # Auto-randomize any negative seed remaining in prompt
    for node in compiled.values():
        if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
            continue
        for sk in ("seed", "noise_seed"):
            sv = node["inputs"].get(sk)
            if isinstance(sv, (int, float)) and not isinstance(sv, bool) and int(sv) < 0:
                rnum = random.randint(1, 2_147_483_647)
                node["inputs"][sk] = rnum
                if not resolved_seed:
                    resolved_seed = str(rnum)

    auto_summary, auto_seed = summarize_prompt_meta(compiled)
    return compiled, (resolved_seed or auto_seed), (first_prompt or auto_summary), model_overridden


def _decode_image_input(raw_val: str) -> tuple[bytes, str, str]:
    """Decode `gallery:<id>`, `data:image/...;base64,...`, or SSRF-validated `http(s)://...` image bytes."""
    val = (raw_val or "").strip()
    if val.startswith("gallery:"):
        gid = val.split("gallery:", 1)[1].strip()
        item = get_gallery_item(gid, include_graphs=False)
        fpath = media_file_path(item["sha256"], item["mime"])
        if not fpath.is_file():
            raise HTTPException(422, f"作品库图片不存在：{item['filename']}")
        return fpath.read_bytes(), item["filename"], item["mime"]

    if val.startswith("data:") and ";base64," in val:
        head, b64_part = val.split(";base64,", 1)
        mime = head[5:].strip() or "image/png"
        try:
            data = base64.b64decode(b64_part, validate=True)
        except Exception as exc:
            raise HTTPException(422, f"base64 图片解码失败：{exc}") from exc
        if not data or len(data) > MAX_REMOTE_IMAGE_BYTES:
            raise HTTPException(422, "图片为空或超过 25 MB 上限")
        det = detect_mime(data)
        ext = ".jpg" if "jpeg" in det else ".webp" if "webp" in det else ".png"
        return data, f"api-input-{uuid4().hex[:8]}{ext}", (det if det.startswith("image/") else mime)

    if val.startswith(("http://", "https://")):
        safe_url = validate_public_http_url(val, field_name="images")
        with httpx.Client(
            proxy=resolve_httpx_proxy(safe_url),
            timeout=30.0,
            follow_redirects=False,
        ) as client:
            r = client.get(safe_url)
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("location") or ""
                safe_loc = validate_public_http_url(loc, field_name="images(redirect)")
                r = client.get(safe_loc)
            if r.status_code >= 400:
                raise HTTPException(422, f"拉取外部参考图失败 (HTTP {r.status_code})")
            data = r.content
        if not data or len(data) > MAX_REMOTE_IMAGE_BYTES:
            raise HTTPException(422, "外部参考图为空或超过 25 MB 上限")
        mime = detect_mime(data, urlsplit(safe_url).path)
        if not mime.startswith("image/"):
            raise HTTPException(422, f"外部 URL 不是有效图片格式 ({mime})")
        fname = os.path.basename(urlsplit(safe_url).path) or f"remote-{uuid4().hex[:8]}.png"
        return data, fname, mime

    raise HTTPException(422, "images 值必须是 data:image/...;base64,...、公网 http(s) URL 或 gallery:<id>")


# ---------------------------------------------------------------------------
# Unified Job Queue (Auto-Wake, Progress Mirroring, Gallery Capture & Webhook)
# ---------------------------------------------------------------------------


def _get_job_event(job_id: str) -> threading.Event:
    with _job_events_lock:
        ev = _job_events.get(job_id)
        if ev is None:
            ev = threading.Event()
            _job_events[job_id] = ev
        return ev


def _signal_job_done(job_id: str) -> None:
    with _job_events_lock:
        ev = _job_events.get(job_id)
        if ev is not None:
            ev.set()


def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    ts = now_iso()
    fields["updated_at"] = ts
    if fields.get("state") in ("done", "failed", "stopped") and "finished_at" not in fields:
        fields["finished_at"] = ts
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [job_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE hub_runs SET {cols} WHERE id=?", vals)


_JOB_LIST_COLS = (
    "id, app_id, app_name, instance_id, prompt_id, state, progress, "
    "step_current, step_total, message, params_json, output_ids_json, error, "
    "webhook_url, source, (raw_prompt_json != '') AS has_raw_prompt, "
    "idempotency_key, webhook_status, webhook_attempts, webhook_error, "
    "api_key_name, finished_at, retry_of, created_at, updated_at"
)


def format_job(
    row: Any,
    *,
    base_url: str = "",
    sign_urls: bool = False,
    include_base64: bool = False,
    gallery_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    if "raw_prompt_json" in d:
        has_raw_prompt = bool(str(d.pop("raw_prompt_json", "") or ""))
    else:
        has_raw_prompt = bool(d.pop("has_raw_prompt", False))
    d.pop("idempotency_scope", None)
    d.pop("idempotency_hash", None)
    d["params"] = _safe_json(d.pop("params_json", "{}"), {})
    out_ids = _safe_json(d.pop("output_ids_json", "[]"), [])
    d["output_ids"] = out_ids if isinstance(out_ids, list) else []
    outputs: list[dict[str, Any]] = []
    if d["output_ids"]:
        resolved_map = gallery_map if gallery_map is not None else get_gallery_items_bulk([str(o) for o in d["output_ids"]])
    else:
        resolved_map = {}
    for oid in d["output_ids"]:
        it = resolved_map.get(str(oid))
        if not it:
            continue
        if base_url:
            file_url = (
                sign_file_url(base_url, it["id"])
                if sign_urls
                else f"{base_url.rstrip('/')}/v1/files/{it['id']}"
            )
        else:
            file_url = f"/v1/files/{it['id']}"
        rec: dict[str, Any] = {
            "id": it["id"],
            "filename": it["filename"],
            "mime": it["mime"],
            "kind": it["kind"],
            "width": it["width"],
            "height": it["height"],
            "bytes": it["bytes"],
            "seed": it["seed"],
            "url": file_url,
        }
        if include_base64:
            fp = media_file_path(it["sha256"], it["mime"])
            if fp.is_file() and fp.stat().st_size <= MAX_REMOTE_IMAGE_BYTES:
                rec["b64_json"] = base64.b64encode(fp.read_bytes()).decode("ascii")
        outputs.append(rec)
    d["outputs"] = outputs
    d["workflow_id"] = d.get("app_id", "")
    d["workflow_name"] = d.get("app_name", "")
    clean_base = base_url.rstrip("/") if base_url else ""
    d["poll_url"] = f"{clean_base}/v1/jobs/{d['id']}" if clean_base else f"/v1/jobs/{d['id']}"
    d["events_url"] = f"{clean_base}/v1/jobs/{d['id']}/events" if clean_base else f"/v1/jobs/{d['id']}/events"
    d["cancel_url"] = f"{clean_base}/v1/jobs/{d['id']}/cancel" if clean_base else f"/v1/jobs/{d['id']}/cancel"
    d["retry_url"] = f"{clean_base}/v1/jobs/{d['id']}/retry" if clean_base else f"/v1/jobs/{d['id']}/retry"
    d["webhook_status"] = str(d.get("webhook_status") or "")
    d["webhook_attempts"] = int(d.get("webhook_attempts") or 0)
    d["webhook_error"] = str(d.get("webhook_error") or "")
    d["idempotency_key"] = str(d.get("idempotency_key") or "")
    d["api_key_name"] = str(d.get("api_key_name") or "")
    d["finished_at"] = str(d.get("finished_at") or "")
    d["retry_of"] = str(d.get("retry_of") or "")
    created_dt = _parse_iso_utc(str(d.get("created_at") or ""))
    end_dt = (
        _parse_iso_utc(d["finished_at"])
        or (_parse_iso_utc(str(d.get("updated_at") or "")) if d.get("state") in ("done", "failed", "stopped") else None)
        or datetime.now(timezone.utc)
    )
    d["duration_ms"] = max(0, int((end_dt - created_dt).total_seconds() * 1000)) if created_dt else 0
    is_terminal = d.get("state") in ("done", "failed", "stopped")
    d["can_retry"] = bool(is_terminal and (d["workflow_id"] != "raw" or has_raw_prompt))
    return d


def get_job(
    job_id: str,
    *,
    base_url: str = "",
    sign_urls: bool = False,
    include_base64: bool = False,
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(f"SELECT {_JOB_LIST_COLS} FROM hub_runs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"任务不存在：{job_id}")
    return format_job(row, base_url=base_url, sign_urls=sign_urls, include_base64=include_base64)


def list_jobs(*, workflow_id: str = "", state: str = "", limit: int = 40, base_url: str = "") -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if workflow_id:
        clauses.append("app_id = ?")
        params.append(workflow_id)
    if state:
        clauses.append("state = ?")
        params.append(state)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(limit, 200)))
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT {_JOB_LIST_COLS} FROM hub_runs {where} ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
    all_out_ids: list[str] = []
    for r in rows:
        raw_ids = r["output_ids_json"]
        if raw_ids and raw_ids != "[]":
            parsed = _safe_json(raw_ids, [])
            if isinstance(parsed, list):
                all_out_ids.extend(str(o) for o in parsed if o)
    gallery_map = get_gallery_items_bulk(all_out_ids) if all_out_ids else {}
    return [format_job(r, base_url=base_url, gallery_map=gallery_map) for r in rows]


def cancel_job(job_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM hub_runs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"任务不存在：{job_id}")
    prompt_id = row["prompt_id"] or ""
    _update_job(job_id, state="stopped", message="已取消任务")
    _signal_job_done(job_id)
    up, _ = proxy_manager.get_upstream()
    if up:
        try:
            with httpx.Client(proxy=resolve_httpx_proxy(up), timeout=6.0) as client:
                if prompt_id:
                    client.post(f"{up}/queue", json={"delete": [prompt_id]})
                client.post(f"{up}/interrupt", json={})
        except Exception:
            pass
    return {"id": job_id, "state": "stopped"}


def retry_job(
    job_id: str,
    *,
    base_url: str = "",
    auto_wake: bool = True,
    api_key_name: str = "",
) -> dict[str, Any]:
    """Create a fresh run from an existing finished/failed/stopped job (preserving original overrides)."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM hub_runs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"任务不存在：{job_id}")
    if row["state"] in ("waking", "queued", "running"):
        raise HTTPException(409, "该任务仍在执行中，无法重复重试")

    wf_id = str(row["app_id"] or "raw")
    wf_name = str(row["app_name"] or "Raw ComfyUI API")
    workflow_graph: dict[str, Any] | None = None
    if wf_id == "raw":
        raw_pr = _safe_json(row["raw_prompt_json"] or "", None)
        if not isinstance(raw_pr, dict) or not is_api_prompt(raw_pr):
            raise HTTPException(422, "该 Raw 任务未保存原始 Prompt，无法直接重试")
        base_prompt = raw_pr
    else:
        wf = fetch_workflow(wf_id, include_graphs=True)
        if not wf["runnable"]:
            raise HTTPException(422, f"工作流「{wf['name']}」当前缺少可执行的 API prompt")
        base_prompt = wf["prompt"]
        workflow_graph = wf.get("workflow") or None
        wf_name = wf["name"]

    raw_params = _safe_json(row["params_json"] or "{}", {})
    clean_overrides = (
        {k: v for k, v in raw_params.items() if not str(k).startswith("_")}
        if isinstance(raw_params, dict)
        else {}
    )
    return enqueue_workflow_job(
        base_prompt=base_prompt,
        workflow_graph=workflow_graph,
        workflow_id=wf_id,
        workflow_name=wf_name,
        overrides=clean_overrides,
        auto_wake=auto_wake,
        webhook_url=str(row["webhook_url"] or ""),
        base_url=base_url,
        source=str(row["source"] or "api"),
        api_key_name=api_key_name or str(row["api_key_name"] or ""),
        retry_of=job_id,
    )


def clear_finished_jobs() -> dict[str, Any]:
    """Delete terminal job rows from `hub_runs` without touching offline gallery media."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM hub_runs WHERE state IN ('done', 'failed', 'stopped')")
        return {"deleted": int(cur.rowcount or 0)}


def _format_comfy_error(record: dict[str, Any]) -> str:
    msgs = (record.get("status") or {}).get("messages") or []
    for item in msgs:
        if isinstance(item, list) and len(item) >= 2 and item[0] == "execution_error" and isinstance(item[1], dict):
            d = item[1]
            ntype = d.get("node_type") or "节点"
            emsg = d.get("exception_message") or "执行出错"
            return f"{ntype} 运行失败：{str(emsg).strip()[:300]}"
    return "ComfyUI 执行失败"


def _resolve_bound_upstream(instance_id: str | None = None) -> tuple[str, str]:
    up, bound_id = proxy_manager.get_upstream()
    if up and (not instance_id or instance_id == bound_id):
        return up, bound_id
    target_id = instance_id or lifecycle.status().get("instance_id") or ""
    if target_id:
        inst = fetch_instance(target_id)
        if inst and inst.get("status") == "online":
            m = inst.get("last_metrics") or {}
            pub = ((m.get("comfyui") or {}).get("public_url") or inst.get("comfy_url") or "").strip().rstrip("/")
            if pub:
                proxy_manager.set_upstream(pub, inst["id"])
                return pub, inst["id"]
    return "", ""


def _deliver_webhook(
    webhook_url: str,
    job_id: str,
    base_url: str,
    *,
    override_secret: str = "",
) -> None:
    if not webhook_url:
        return
    with _webhook_lock:
        if job_id in _webhook_sent:
            return
        _webhook_sent.add(job_id)
        if len(_webhook_sent) > 4096:
            _webhook_sent.clear()
            _webhook_sent.add(job_id)
    try:
        safe = validate_public_http_url(webhook_url, field_name="webhook_url")
    except HTTPException as exc:
        _update_job(job_id, webhook_status="failed", webhook_attempts=0, webhook_error=str(exc.detail)[:240])
        return

    payload = get_job(job_id, base_url=base_url, sign_urls=True)
    event_name = f"job.{payload['state']}"
    body_bytes = json.dumps(
        {"event": event_name, "job": payload},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    secret = (override_secret or get_setting_value("api_webhook_secret", "")).strip()
    delivery_id = uuid4().hex
    delays = WEBHOOK_RETRY_DELAYS or (0.0,)
    last_err = ""

    for idx, delay in enumerate(delays):
        if delay > 0:
            time.sleep(delay)
        ts_unix = int(time.time())
        headers: dict[str, str] = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "ColabStudio-Webhook/2.0",
            "X-ColabStudio-Event": event_name,
            "X-ColabStudio-Job-Id": job_id,
            "X-ColabStudio-Timestamp": str(ts_unix),
            "X-ColabStudio-Delivery": delivery_id,
            "X-ColabStudio-Attempt": str(idx + 1),
        }
        if secret:
            headers["X-ColabStudio-Signature"] = sign_webhook_payload(secret, ts_unix, body_bytes)
        try:
            with httpx.Client(proxy=resolve_httpx_proxy(safe), timeout=10.0, follow_redirects=False) as client:
                r = client.post(safe, content=body_bytes, headers=headers)
                if 200 <= r.status_code < 400:
                    _update_job(
                        job_id,
                        webhook_status="delivered",
                        webhook_attempts=idx + 1,
                        webhook_error="",
                    )
                    return
                last_err = f"HTTP {r.status_code}"
                # Do not retry permanent 4xx errors except 408 Request Timeout & 429 Too Many Requests
                if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
                    _update_job(
                        job_id,
                        webhook_status="failed",
                        webhook_attempts=idx + 1,
                        webhook_error=last_err,
                    )
                    return
        except Exception as exc:
            last_err = (str(exc) or type(exc).__name__)[:240]
        _update_job(
            job_id,
            webhook_status="pending" if idx + 1 < len(delays) else "failed",
            webhook_attempts=idx + 1,
            webhook_error=last_err[:240],
        )


def _lookup_existing_idempotent_job(
    scope: str,
    idemp_key: str,
    req_hash: str,
    *,
    base_url: str,
) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM hub_runs WHERE idempotency_scope=? AND idempotency_key=? LIMIT 1",
            (scope, idemp_key),
        ).fetchone()
        if not row:
            return None
        created_dt = _parse_iso_utc(str(row["created_at"] or ""))
        if created_dt and (datetime.now(timezone.utc) - created_dt).total_seconds() > IDEMPOTENCY_TTL_SEC:
            conn.execute("UPDATE hub_runs SET idempotency_key='' WHERE id=?", (row["id"],))
            return None
        existing_hash = str(row["idempotency_hash"] or "")
        if existing_hash and req_hash and not hmac.compare_digest(existing_hash, req_hash):
            raise HTTPException(
                409,
                "Idempotency-Key 已被不同请求参数占用，请更换新的 Key",
            )
    job = format_job(row, base_url=base_url)
    job["idempotency_replayed"] = True
    return job


def enqueue_workflow_job(
    *,
    base_prompt: dict[str, Any],
    workflow_graph: dict[str, Any] | None = None,
    workflow_id: str = "raw",
    workflow_name: str = "Raw ComfyUI Prompt",
    overrides: dict[str, Any] | None = None,
    images: dict[str, str] | None = None,
    auto_wake: bool = True,
    gpu_type: str | None = None,
    instance_id: str | None = None,
    webhook_url: str = "",
    webhook_secret: str = "",
    base_url: str = "",
    source: str = "api",
    wake_timeout_sec: int = 360,
    idempotency_key: str = "",
    idempotency_scope: str = "",
    idempotency_hash: str = "",
    api_key_name: str = "",
    retry_of: str = "",
) -> dict[str, Any]:
    """Validate overrides/images/webhook, honor Idempotency-Key dedup, create job row, and run in background."""
    if not is_api_prompt(base_prompt):
        raise HTTPException(422, "工作流缺少可执行的 ComfyUI API prompt JSON")

    clean_idemp = normalize_idempotency_key(idempotency_key)
    clean_scope = (idempotency_scope or f"default:{workflow_id}").strip()[:120] if clean_idemp else ""
    clean_hash = ""
    if clean_idemp:
        clean_hash = idempotency_hash or compute_idempotency_hash(
            {
                "workflow_id": workflow_id,
                "prompt": base_prompt if workflow_id == "raw" else None,
                "overrides": overrides or {},
                "images": {k: hashlib.sha256(str(v).encode("utf-8")).hexdigest()[:16] for k, v in (images or {}).items()},
                "gpu_type": gpu_type or "",
                "webhook_url": (webhook_url or "").strip(),
            }
        )
        replayed = _lookup_existing_idempotent_job(clean_scope, clean_idemp, clean_hash, base_url=base_url)
        if replayed is not None:
            return replayed

    clean_webhook = ""
    if webhook_url and webhook_url.strip():
        clean_webhook = validate_public_http_url(webhook_url.strip(), field_name="webhook_url")

    clean_wh_secret = (webhook_secret or "").strip()
    if clean_wh_secret and len(clean_wh_secret) < 8:
        raise HTTPException(422, "webhook_secret 长度至少 8 个字符")

    # Decode & validate any supplied images upfront so bad URLs/base64/SSRF fail fast with 422!
    decoded_images: dict[str, tuple[bytes, str, str]] = {}
    placeholder_names: dict[str, str] = {}
    for k, raw_img in (images or {}).items():
        if not raw_img:
            continue
        decoded_images[k] = _decode_image_input(str(raw_img))
        placeholder_names[k] = decoded_images[k][1]

    # Dry-run override compilation right now so parameter/LoadImage errors return synchronous 422!
    apply_overrides_to_prompt(base_prompt, overrides, uploaded_images=placeholder_names)

    # Guard against excessive concurrent queued/running API jobs
    with get_conn() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM hub_runs WHERE state IN ('waking', 'queued', 'running')"
        ).fetchone()["c"]
        if cnt >= MAX_CONCURRENT_API_JOBS:
            raise HTTPException(429, f"当前并发任务已达上限 ({MAX_CONCURRENT_API_JOBS})，请稍后重试")

    upstream, resolved_inst_id = _resolve_bound_upstream(instance_id)
    if not upstream and not auto_wake:
        raise HTTPException(409, "云端 ComfyUI 当前离线，请先唤醒算力或传 auto_wake=true")

    job_id = f"job-{uuid4().hex[:12]}"
    init_state = "queued" if upstream else "waking"
    init_msg = "准备提交至 ComfyUI 队列..." if upstream else "云端 GPU 离线，正在自动静默唤醒..."
    raw_prompt_blob = json.dumps(base_prompt, ensure_ascii=False) if workflow_id == "raw" else ""
    init_wh_status = "pending" if clean_webhook else ""
    ts = now_iso()
    _get_job_event(job_id).clear()

    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO hub_runs (
                    id, app_id, app_name, instance_id, prompt_id, state, progress,
                    step_current, step_total, message, params_json, output_ids_json, error,
                    webhook_url, source, raw_prompt_json, idempotency_key, idempotency_scope,
                    idempotency_hash, webhook_status, webhook_attempts, webhook_error,
                    api_key_name, finished_at, retry_of, created_at, updated_at
                ) VALUES (?, ?, ?, ?, '', ?, ?, 0, 0, ?, ?, '[]', '', ?, ?, ?, ?, ?, ?, ?, 0, '', ?, '', ?, ?, ?)
                """,
                (
                    job_id,
                    workflow_id,
                    workflow_name,
                    resolved_inst_id,
                    init_state,
                    5 if upstream else 2,
                    init_msg,
                    json.dumps(overrides or {}, ensure_ascii=False),
                    clean_webhook,
                    source,
                    raw_prompt_blob,
                    clean_idemp,
                    clean_scope,
                    clean_hash,
                    init_wh_status,
                    (api_key_name or "")[:80],
                    (retry_of or "")[:40],
                    ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM hub_runs WHERE id=?", (job_id,)).fetchone()
    except sqlite3.IntegrityError:
        if clean_idemp:
            replayed = _lookup_existing_idempotent_job(clean_scope, clean_idemp, clean_hash, base_url=base_url)
            if replayed is not None:
                return replayed
        raise

    threading.Thread(
        target=_execute_job_thread,
        kwargs={
            "job_id": job_id,
            "base_prompt": copy.deepcopy(base_prompt),
            "workflow_graph": copy.deepcopy(workflow_graph) if workflow_graph else None,
            "workflow_id": workflow_id,
            "workflow_name": workflow_name,
            "overrides": copy.deepcopy(overrides or {}),
            "decoded_images": decoded_images,
            "auto_wake": auto_wake,
            "gpu_type": gpu_type,
            "instance_id": instance_id,
            "webhook_url": clean_webhook,
            "webhook_secret": clean_wh_secret,
            "base_url": base_url,
            "source": source,
            "wake_timeout_sec": wake_timeout_sec,
        },
        name=f"api-job-{job_id}",
        daemon=True,
    ).start()

    out = format_job(row, base_url=base_url)
    out["idempotency_replayed"] = False
    return out


def wait_for_job(job_id: str, timeout_sec: float) -> bool:
    ev = _get_job_event(job_id)
    with get_conn() as conn:
        row = conn.execute("SELECT state FROM hub_runs WHERE id=?", (job_id,)).fetchone()
        if not row or row["state"] in ("done", "failed", "stopped"):
            ev.set()
            return True
    return ev.wait(timeout=max(1.0, min(timeout_sec, 600.0)))


def _is_job_cancelled(job_id: str) -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT state FROM hub_runs WHERE id=?", (job_id,)).fetchone()
    return (not row) or row["state"] in ("stopped", "done", "failed")


def _execute_job_thread(
    *,
    job_id: str,
    base_prompt: dict[str, Any],
    workflow_graph: dict[str, Any] | None,
    workflow_id: str,
    workflow_name: str,
    overrides: dict[str, Any],
    decoded_images: dict[str, tuple[bytes, str, str]],
    auto_wake: bool,
    gpu_type: str | None,
    instance_id: str | None,
    webhook_url: str,
    webhook_secret: str = "",
    base_url: str,
    source: str,
    wake_timeout_sec: int,
) -> None:
    try:
        upstream, resolved_inst_id = _resolve_bound_upstream(instance_id)
        if not upstream:
            if not auto_wake:
                _update_job(job_id, state="failed", error="云端 ComfyUI 未就绪", message="云端 ComfyUI 未就绪")
                return
            lifecycle.ensure_ready(gpu_type=gpu_type, instance_id=instance_id)
            wake_deadline = time.time() + max(30, wake_timeout_sec)
            while time.time() < wake_deadline:
                if _is_job_cancelled(job_id):
                    return
                upstream, resolved_inst_id = _resolve_bound_upstream(instance_id)
                if upstream:
                    break
                st = lifecycle.status()
                if st["state"] == "ERROR":
                    err = st.get("error") or st.get("message") or "唤醒云端 GPU 失败"
                    _update_job(job_id, state="failed", error=err, message=err)
                    return
                pct = round(min(25.0, max(2.0, (st.get("progress") or 0) * 0.25)), 1)
                _update_job(job_id, state="waking", progress=pct, message=f"唤醒算力：{st.get('message') or st['state']}")
                time.sleep(1.5)
            if not upstream:
                _update_job(job_id, state="failed", error="等待云端 GPU 唤醒超时", message="唤醒超时")
                return

        if _is_job_cancelled(job_id):
            return

        proxy_url = resolve_httpx_proxy(upstream)
        with httpx.Client(proxy=proxy_url, timeout=90.0, follow_redirects=True) as client:
            uploaded_names: dict[str, str] = {}
            for key, (img_bytes, fname, mime) in decoded_images.items():
                up_name = f"{hashlib.sha256(img_bytes).hexdigest()[:10]}-{os.path.basename(fname)}"
                r = client.post(
                    f"{upstream}/upload/image",
                    files={"image": (up_name, img_bytes, mime)},
                    data={"overwrite": "true"},
                )
                if r.status_code >= 400:
                    raise RuntimeError(f"上传参考图失败 (HTTP {r.status_code})")
                uploaded_names[key] = str(r.json().get("name") or up_name)

            compiled, resolved_seed, prompt_summary, model_overridden = apply_overrides_to_prompt(
                base_prompt, overrides, uploaded_images=uploaded_names
            )

            # Auto-fallback default checkpoint if missing on remote ComfyUI and caller didn't explicitly pick one
            if not model_overridden:
                for node in compiled.values():
                    if not isinstance(node, dict):
                        continue
                    ctype = str(node.get("class_type") or "")
                    ins = node.get("inputs") or {}
                    if ctype in ("CheckpointLoaderSimple", "ImageOnlyCheckpointLoader") and isinstance(ins.get("ckpt_name"), str):
                        cur_m = ins["ckpt_name"]
                        try:
                            oi = client.get(f"{upstream}/object_info/{ctype}", timeout=10.0)
                            if oi.status_code == 200:
                                opts = oi.json().get(ctype, {}).get("input", {}).get("required", {}).get("ckpt_name", [[]])[0]
                                valid_opts = [o for o in (opts or []) if isinstance(o, str) and not o.startswith("put_")]
                                if valid_opts and cur_m not in valid_opts:
                                    ins["ckpt_name"] = valid_opts[0]
                        except Exception:
                            pass

            payload = {
                "prompt": compiled,
                "client_id": f"cs-api-{job_id}",
                "extra_data": {
                    "extra_pnginfo": {
                        "workflow": workflow_graph or {},
                    }
                },
            }
            resp = client.post(f"{upstream}/prompt", json=payload, timeout=30.0)
            if resp.status_code >= 400:
                try:
                    ed = resp.json()
                    msg = (ed.get("error") or {}).get("message") or str(ed)
                except Exception:
                    msg = resp.text[:300]
                raise RuntimeError(f"ComfyUI 拒绝执行工作流：{msg}")
            prompt_id = str(resp.json().get("prompt_id") or "")

            proxy_manager.remember_prompt(
                prompt_id,
                prompt=compiled,
                workflow=workflow_graph,
                source="api",  # Tell WS auto-capturer this job is captured directly here
                app_id=workflow_id,
                app_name=workflow_name,
            )
            _update_job(
                job_id,
                instance_id=resolved_inst_id,
                prompt_id=prompt_id,
                state="running",
                progress=28,
                params_json=json.dumps({**overrides, "_resolved_seed": resolved_seed}, ensure_ascii=False),
                message="已提交至云端 ComfyUI 队列...",
            )

            deadline = time.time() + 1800.0
            miss_count = 0
            poll_round = 0
            done_evt = proxy_manager.get_prompt_done_event(prompt_id) if prompt_id else None
            try:
                while time.time() < deadline:
                    if _is_job_cancelled(job_id):
                        return
                    lp = proxy_manager.status().get("live_progress") or {}
                    if lp.get("prompt_id") == prompt_id and lp.get("max", 0) > 0:
                        val, mx = int(lp["value"]), int(lp["max"])
                        pct = round(min(96.0, 30.0 + (val / mx) * 65.0), 1)
                        _update_job(
                            job_id,
                            progress=pct,
                            step_current=val,
                            step_total=mx,
                            message=f"正在采样 Step {val}/{mx}...",
                        )
                    poll_round += 1
                    try:
                        hr = client.get(f"{upstream}/history/{prompt_id}", timeout=15.0)
                        if hr.status_code == 200:
                            hdata = hr.json()
                            record = hdata.get(prompt_id) if isinstance(hdata, dict) else None
                            if isinstance(record, dict):
                                st_str = str((record.get("status") or {}).get("status_str") or "")
                                if st_str == "error":
                                    emsg = _format_comfy_error(record)
                                    _update_job(job_id, state="failed", error=emsg, message=emsg)
                                    return
                                outputs_map = record.get("outputs") or {}
                                saved_ids: list[str] = []
                                for node_out in outputs_map.values():
                                    if not isinstance(node_out, dict):
                                        continue
                                    for bucket in ("images", "videos", "gifs"):
                                        for entry in node_out.get(bucket) or []:
                                            if not isinstance(entry, dict) or not entry.get("filename"):
                                                continue
                                            if entry.get("type") == "temp":
                                                continue
                                            qs = urlencode(
                                                {
                                                    "filename": entry["filename"],
                                                    "subfolder": entry.get("subfolder") or "",
                                                    "type": entry.get("type") or "output",
                                                }
                                            )
                                            vr = client.get(f"{upstream}/view?{qs}", timeout=120.0)
                                            if vr.status_code == 200 and vr.content:
                                                gallery_src = "api" if source in ("api", "openai", "raw") else source
                                                saved = save_gallery_item(
                                                    vr.content,
                                                    filename=entry["filename"],
                                                    source=gallery_src,
                                                    app_id=workflow_id,
                                                    app_name=workflow_name,
                                                    prompt_id=prompt_id,
                                                    prompt_summary=prompt_summary,
                                                    seed=resolved_seed,
                                                    workflow=workflow_graph,
                                                    prompt=compiled,
                                                )
                                                saved_ids.append(saved["id"])
                                if saved_ids or (record.get("status") or {}).get("completed"):
                                    if saved_ids and workflow_id != "raw":
                                        try:
                                            first = get_gallery_item(saved_ids[0], include_graphs=False)
                                            if first["kind"] == "image":
                                                with get_conn() as conn:
                                                    conn.execute(
                                                        "UPDATE hub_apps SET cover_url=? WHERE id=? AND cover_url='' AND cover_asset=''",
                                                        (first["url"], workflow_id),
                                                    )
                                        except Exception:
                                            pass
                                    _update_job(
                                        job_id,
                                        state="done",
                                        progress=100,
                                        output_ids_json=json.dumps(saved_ids),
                                        message=f"生成完成（{len(saved_ids)} 项，已存入作品库）",
                                    )
                                    return
                            elif poll_round == 1 or poll_round % 4 == 0 or miss_count > 0:
                                qr = client.get(f"{upstream}/queue", timeout=10.0)
                                if qr.status_code == 200:
                                    qd = qr.json() or {}
                                    in_q = any(
                                        isinstance(row, list) and len(row) >= 2 and str(row[1]) == prompt_id
                                        for row in (*(qd.get("queue_running") or []), *(qd.get("queue_pending") or []))
                                    )
                                    if not in_q:
                                        miss_count += 1
                                        if miss_count >= 3:
                                            _update_job(
                                                job_id,
                                                state="failed",
                                                error="远端 ComfyUI 队列中已找不到该任务（可能已重启或中断）",
                                                message="任务已中断",
                                            )
                                            return
                                    else:
                                        miss_count = 0
                    except Exception:
                        pass
                    wait_s = 0.35 if poll_round <= 3 else (2.0 if proxy_manager.has_ws_clients() else 1.0)
                    if done_evt is not None:
                        if done_evt.wait(timeout=wait_s):
                            done_evt.clear()
                    else:
                        time.sleep(wait_s)
            finally:
                if prompt_id:
                    proxy_manager.clear_prompt_done_event(prompt_id)
            _update_job(job_id, state="failed", error="生成超时（>30 分钟）", message="生成超时")
    except Exception as exc:
        msg = str(exc) or type(exc).__name__
        _update_job(job_id, state="failed", error=msg, message=msg)
    finally:
        _signal_job_done(job_id)
        if webhook_url:
            threading.Thread(
                target=_deliver_webhook,
                args=(webhook_url, job_id, base_url),
                kwargs={"override_secret": webhook_secret},
                daemon=True,
            ).start()
