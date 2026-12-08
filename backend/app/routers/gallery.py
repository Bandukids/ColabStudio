"""Offline local media gallery API (auto-captured ComfyUI & AI App outputs + imports)."""

from __future__ import annotations

from typing import Any

from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..services.gallery_store import (
    delete_gallery_item,
    gc_orphan_gallery_files,
    get_gallery_item,
    list_gallery,
    media_file_path,
    parse_multipart_or_raw,
    save_gallery_item,
    toggle_favorite,
)

router = APIRouter(prefix="/api/gallery", tags=["gallery"])

MAX_IMPORT_BYTES = 150 * 1024 * 1024


class FavoriteBody(BaseModel):
    favorite: bool


@router.get("")
def api_list_gallery(
    kind: str = Query(default=""),
    source: str = Query(default=""),
    app_id: str = Query(default=""),
    favorites: bool = Query(default=False),
    q: str = Query(default=""),
    limit: int = Query(default=120, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    return list_gallery(
        kind=kind,
        source=source,
        app_id=app_id,
        favorites_only=favorites,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/gc")
def api_gc_gallery() -> dict[str, Any]:
    return gc_orphan_gallery_files()


@router.post("/import")
async def api_import_media(request: Request, filename: str = Query(default="")) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        raise HTTPException(400, "空文件")
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "文件过大（单文件上限 150 MB）")
    hdr_name = unquote(request.headers.get("x-filename", "")).strip()
    data, resolved_name, resolved_mime, _ = parse_multipart_or_raw(
        raw,
        request.headers.get("content-type", ""),
        default_filename=filename or hdr_name or "imported.png",
    )
    if not data:
        raise HTTPException(400, "空文件")
    return save_gallery_item(
        data,
        filename=resolved_name,
        mime=resolved_mime,
        source="import",
    )


@router.get("/{item_id}")
def api_get_gallery_item(item_id: str, include_graphs: bool = Query(default=True)) -> dict[str, Any]:
    return get_gallery_item(item_id, include_graphs=include_graphs)


@router.get("/{item_id}/file")
def api_get_gallery_file(item_id: str) -> FileResponse:
    item = get_gallery_item(item_id, include_graphs=False)
    path = media_file_path(item["sha256"], item["mime"])
    if not path.is_file():
        raise HTTPException(404, "本地媒体文件已缺失")
    return FileResponse(
        str(path),
        media_type=item["mime"] or "application/octet-stream",
        filename=item["filename"],
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.post("/{item_id}/favorite")
def api_toggle_favorite(item_id: str, body: FavoriteBody) -> dict[str, Any]:
    return toggle_favorite(item_id, body.favorite)


@router.delete("/{item_id}")
def api_delete_gallery_item(item_id: str) -> dict[str, Any]:
    return delete_gallery_item(item_id)
