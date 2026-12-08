"""Content-addressed offline gallery storage with PNG ComfyUI metadata extraction."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
from typing import Any
from urllib.parse import unquote
from uuid import uuid4
import zlib

from fastapi import HTTPException

from .. import config
from ..db import get_conn, now_iso

MIME_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}


def gallery_dir() -> Path:
    path = config.DATA_DIR / "gallery"
    path.mkdir(parents=True, exist_ok=True)
    return path


def detect_mime(data: bytes, filename: str = "") -> str:
    head = data[:32]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    low = (filename or "").lower()
    for mime, ext in MIME_EXT.items():
        if low.endswith(ext):
            return mime
    return "application/octet-stream"


def extract_png_comfy_metadata(data: bytes) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Extract ComfyUI `workflow` and `prompt` JSON embedded in PNG tEXt / zTXt / iTXt chunks."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None, None
    workflow: dict[str, Any] | None = None
    prompt: dict[str, Any] | None = None
    pos = 8
    total = len(data)
    while pos + 12 <= total:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > total:
            break
        chunk = data[chunk_start:chunk_end]
        pos = chunk_end + 4
        key = ""
        text = ""
        try:
            if ctype == b"tEXt" and b"\x00" in chunk:
                raw_k, raw_v = chunk.split(b"\x00", 1)
                key = raw_k.decode("latin-1", errors="ignore").strip().lower()
                text = raw_v.decode("utf-8", errors="replace")
            elif ctype == b"zTXt" and b"\x00" in chunk:
                raw_k, rest = chunk.split(b"\x00", 1)
                if len(rest) >= 2 and rest[0] == 0:
                    key = raw_k.decode("latin-1", errors="ignore").strip().lower()
                    text = zlib.decompress(rest[1:]).decode("utf-8", errors="replace")
            elif ctype == b"iTXt" and b"\x00" in chunk:
                raw_k, rest = chunk.split(b"\x00", 1)
                key = raw_k.decode("latin-1", errors="ignore").strip().lower()
                if len(rest) >= 2:
                    comp_flag = rest[0]
                    after_flags = rest[2:]
                    parts = after_flags.split(b"\x00", 2)
                    if len(parts) == 3:
                        raw_t = zlib.decompress(parts[2]) if comp_flag == 1 else parts[2]
                        text = raw_t.decode("utf-8", errors="replace")
        except Exception:
            continue
        if key in ("workflow", "prompt") and text.startswith("{"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    if key == "workflow":
                        workflow = parsed
                    else:
                        prompt = parsed
            except json.JSONDecodeError:
                pass
        if ctype == b"IEND":
            break
    return workflow, prompt


def probe_image_dimensions(data: bytes, mime: str) -> tuple[int, int]:
    if mime == "image/png" and len(data) >= 24 and data.startswith(b"\x89PNG\r\n\x1a\n"):
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if mime.startswith("image/"):
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as im:
                return int(im.width), int(im.height)
        except Exception:
            pass
    return 0, 0


def summarize_prompt_meta(prompt_obj: dict[str, Any] | None) -> tuple[str, str]:
    """Pull a concise positive prompt summary and seed from a ComfyUI API prompt dict."""
    if not isinstance(prompt_obj, dict):
        return "", ""
    texts: list[str] = []
    seed = ""
    for node in prompt_obj.values():
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        if not seed:
            for sk in ("seed", "noise_seed"):
                sv = inputs.get(sk)
                if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                    seed = str(int(sv))
                    break
        if "CLIPTextEncode" in ctype or "Prompt" in ctype or "String" in ctype:
            tv = inputs.get("text") or inputs.get("prompt") or inputs.get("string")
            if isinstance(tv, str) and tv.strip():
                low = tv.lower()
                if any(neg in low for neg in ("blurry", "watermark", "worst quality", "lowres", "deformed")) and texts:
                    continue
                texts.append(tv.strip())
    summary = texts[0][:240] if texts else ""
    return summary, seed


def media_file_path(sha256: str, mime: str = "") -> Path:
    if not sha256 or len(sha256) < 16 or not all(c in "0123456789abcdef" for c in sha256):
        raise HTTPException(400, "非法素材哈希")
    ext = MIME_EXT.get(mime, "")
    root = gallery_dir()
    if ext:
        cand = root / f"{sha256}{ext}"
        if cand.is_file():
            return cand
    matches = list(root.glob(f"{sha256}*"))
    if matches:
        return matches[0]
    return root / f"{sha256}{ext or '.bin'}"


def save_gallery_item(
    data: bytes,
    *,
    filename: str = "",
    mime: str = "",
    source: str = "comfy",
    app_id: str = "",
    app_name: str = "",
    prompt_id: str = "",
    prompt_summary: str = "",
    seed: str = "",
    workflow: dict[str, Any] | None = None,
    prompt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not data:
        raise HTTPException(400, "空媒体文件")
    resolved_mime = mime or detect_mime(data, filename)
    if resolved_mime not in MIME_EXT:
        raise HTTPException(415, f"不支持的媒体格式: {resolved_mime}")
    ext = MIME_EXT[resolved_mime]
    sha = hashlib.sha256(data).hexdigest()
    target = gallery_dir() / f"{sha}{ext}"
    if not target.is_file():
        tmp = target.with_name(f"{target.name}.{uuid4().hex}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)

    # Extract embedded workflow/prompt from PNG if not explicitly supplied
    if resolved_mime == "image/png" and (workflow is None or prompt is None):
        emb_wf, emb_pr = extract_png_comfy_metadata(data)
        if workflow is None:
            workflow = emb_wf
        if prompt is None:
            prompt = emb_pr

    auto_summary, auto_seed = summarize_prompt_meta(prompt)
    final_summary = (prompt_summary or auto_summary)[:240]
    final_seed = str(seed or auto_seed)[:64]
    width, height = probe_image_dimensions(data, resolved_mime)
    kind = "video" if resolved_mime.startswith("video/") else "image"
    safe_name = os.path.basename(filename or f"output-{sha[:8]}{ext}")
    wf_str = json.dumps(workflow, ensure_ascii=False) if workflow else ""
    pr_str = json.dumps(prompt, ensure_ascii=False) if prompt else ""

    # Deduplicate same prompt_id + sha256 so proxy reconnects never double-insert
    with get_conn() as conn:
        if prompt_id:
            dup = conn.execute(
                "SELECT * FROM hub_gallery WHERE prompt_id=? AND sha256=?",
                (prompt_id, sha),
            ).fetchone()
            if dup:
                return _row_to_item(dup)
        gid = f"gal-{uuid4().hex[:12]}"
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO hub_gallery (
                id, sha256, filename, mime, kind, bytes, width, height,
                source, app_id, app_name, prompt_id, prompt_summary, seed,
                workflow_json, prompt_json, drive_file_id, favorite, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?)
            """,
            (
                gid,
                sha,
                safe_name,
                resolved_mime,
                kind,
                len(data),
                width,
                height,
                source,
                app_id,
                app_name,
                prompt_id,
                final_summary,
                final_seed,
                wf_str,
                pr_str,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM hub_gallery WHERE id=?", (gid,)).fetchone()
    return _row_to_item(row)


_GALLERY_META_COLS = (
    "id, sha256, filename, mime, kind, bytes, width, height, "
    "source, app_id, app_name, prompt_id, prompt_summary, seed, "
    "(workflow_json != '') AS has_workflow, (prompt_json != '') AS has_prompt, "
    "drive_file_id, favorite, created_at"
)


def _row_to_item(row: Any, include_graphs: bool = False) -> dict[str, Any]:
    d = dict(row)
    if "workflow_json" in d or "prompt_json" in d:
        wf_raw = d.pop("workflow_json", "")
        pr_raw = d.pop("prompt_json", "")
        d["has_workflow"] = bool(wf_raw)
        d["has_prompt"] = bool(pr_raw)
    else:
        wf_raw = ""
        pr_raw = ""
        d["has_workflow"] = bool(d.get("has_workflow"))
        d["has_prompt"] = bool(d.get("has_prompt"))
    d["favorite"] = bool(d.get("favorite"))
    d["url"] = f"/api/gallery/{d['id']}/file"
    if include_graphs:
        try:
            d["workflow"] = json.loads(wf_raw) if wf_raw else None
        except json.JSONDecodeError:
            d["workflow"] = None
        try:
            d["prompt"] = json.loads(pr_raw) if pr_raw else None
        except json.JSONDecodeError:
            d["prompt"] = None
    return d


def list_gallery(
    *,
    kind: str = "",
    source: str = "",
    app_id: str = "",
    favorites_only: bool = False,
    q: str = "",
    limit: int = 120,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if kind in ("image", "video"):
        clauses.append("kind = ?")
        params.append(kind)
    if source in ("comfy", "api", "app", "import"):
        if source == "api":
            clauses.append("source IN ('api', 'app')")
        else:
            clauses.append("source = ?")
            params.append(source)
    if app_id:
        clauses.append("app_id = ?")
        params.append(app_id)
    if favorites_only:
        clauses.append("favorite = 1")
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(prompt_summary LIKE ? OR filename LIKE ? OR app_name LIKE ? OR seed LIKE ?)")
        params.extend([like, like, like, like])
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.extend([max(1, min(limit, 500)), max(0, offset)])
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT {_GALLERY_META_COLS} FROM hub_gallery {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            params,
        ).fetchall()
    return [_row_to_item(r) for r in rows]


def get_gallery_items_bulk(item_ids: list[str]) -> dict[str, dict[str, Any]]:
    clean = [str(i) for i in dict.fromkeys(item_ids) if i]
    if not clean:
        return {}
    placeholders = ",".join("?" for _ in clean)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT {_GALLERY_META_COLS} FROM hub_gallery WHERE id IN ({placeholders})",
            clean,
        ).fetchall()
    return {str(r["id"]): _row_to_item(r) for r in rows}


def get_gallery_item(item_id: str, include_graphs: bool = True) -> dict[str, Any]:
    cols = "*" if include_graphs else _GALLERY_META_COLS
    with get_conn() as conn:
        row = conn.execute(f"SELECT {cols} FROM hub_gallery WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "作品不存在")
    return _row_to_item(row, include_graphs=include_graphs)


def toggle_favorite(item_id: str, favorite: bool) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE hub_gallery SET favorite=? WHERE id=?",
            (1 if favorite else 0, item_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "作品不存在")
        row = conn.execute(f"SELECT {_GALLERY_META_COLS} FROM hub_gallery WHERE id=?", (item_id,)).fetchone()
    return _row_to_item(row)


def delete_gallery_item(item_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT sha256, mime FROM hub_gallery WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(404, "作品不存在")
        sha, mime = row["sha256"], row["mime"]
        conn.execute("DELETE FROM hub_gallery WHERE id=?", (item_id,))
        still_used = conn.execute(
            "SELECT 1 FROM hub_gallery WHERE sha256=? LIMIT 1", (sha,)
        ).fetchone()
    if not still_used:
        try:
            p = media_file_path(sha, mime)
            if p.is_file():
                p.unlink()
        except Exception:
            pass
    return {"deleted": True, "id": item_id}


def parse_multipart_or_raw(
    raw: bytes,
    content_type: str,
    default_filename: str = "upload.bin",
) -> tuple[bytes, str, str, dict[str, str]]:
    """Binary-safe multipart/form-data parser (no python-multipart dependency) with raw-body fallback."""
    ct = (content_type or "").strip()
    low_ct = ct.lower()
    if "multipart/form-data" in low_ct:
        m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', ct, re.IGNORECASE)
        if not m:
            raise HTTPException(400, "multipart/form-data 缺少 boundary")
        boundary = (m.group(1) or m.group(2)).encode("latin-1")
        delim = b"--" + boundary
        file_bytes: bytes | None = None
        file_name = default_filename
        file_mime = ""
        fields: dict[str, str] = {}
        for part in raw.split(delim)[1:]:
            if part.startswith(b"--"):
                break
            if part.startswith(b"\r\n"):
                part = part[2:]
            if part.endswith(b"\r\n"):
                part = part[:-2]
            sep = part.find(b"\r\n\r\n")
            if sep < 0:
                continue
            head_txt = part[:sep].decode("utf-8", errors="replace")
            payload = part[sep + 4 :]
            hdrs: dict[str, str] = {}
            for line in head_txt.split("\r\n"):
                if ":" in line:
                    k, v = line.split(":", 1)
                    hdrs[k.strip().lower()] = v.strip()
            disp = hdrs.get("content-disposition", "")
            nm = re.search(r'name="([^"]*)"', disp)
            field_name = nm.group(1) if nm else ""
            fn_star = re.search(r"filename\*=(?:UTF-8''|utf-8'')([^;\r\n]+)", disp)
            fn_plain = re.search(r'filename="([^"]*)"', disp)
            if fn_star or fn_plain:
                if file_bytes is None:
                    file_bytes = payload
                    raw_fn = unquote(fn_star.group(1).strip()) if fn_star else (fn_plain.group(1) if fn_plain else "")
                    file_name = os.path.basename(raw_fn) or default_filename
                    pct = hdrs.get("content-type", "").split(";", 1)[0].strip()
                    file_mime = "" if pct == "application/octet-stream" else pct
            elif field_name:
                fields[field_name] = payload.decode("utf-8", errors="replace")
        if file_bytes is None:
            raise HTTPException(400, "未在表单中找到上传文件")
        return file_bytes, file_name, file_mime, fields

    base_ct = ct.split(";", 1)[0].strip()
    return raw, default_filename, ("" if base_ct == "application/octet-stream" else base_ct), {}


def gc_orphan_gallery_files() -> dict[str, Any]:
    root = gallery_dir()
    with get_conn() as conn:
        used = {r["sha256"] for r in conn.execute("SELECT DISTINCT sha256 FROM hub_gallery").fetchall()}
        app_covers = {
            r["cover_asset"]
            for r in conn.execute("SELECT DISTINCT cover_asset FROM hub_apps WHERE cover_asset != ''").fetchall()
        }
    keep = used | app_covers
    removed = 0
    freed = 0
    for f in root.iterdir():
        if not f.is_file():
            continue
        stem = f.stem.split(".", 1)[0]
        if stem not in keep:
            try:
                sz = f.stat().st_size
                f.unlink()
                removed += 1
                freed += sz
            except OSError:
                pass
    return {"removed_count": removed, "freed_bytes": freed}
