from __future__ import annotations

import uuid
from fastapi import APIRouter, HTTPException

from ..db import get_conn, now_iso
from ..schemas import PresetCreate, PresetModelIn, PresetNodeIn, PresetUpdate, UrlResolveRequest
from ..services.store import fetch_preset, get_tokens_dict, list_all_presets
from ..services.url_resolver import resolve_model_url

router = APIRouter(prefix="/api/presets", tags=["presets"])


def _replace_preset_children(conn: object, preset_id: str, models: list[PresetModelIn], nodes: list[PresetNodeIn]) -> None:
    conn.execute("DELETE FROM preset_models WHERE preset_id = ?", (preset_id,))  # type: ignore[attr-defined]
    conn.execute("DELETE FROM preset_nodes WHERE preset_id = ?", (preset_id,))  # type: ignore[attr-defined]
    for idx, m in enumerate(models):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO preset_models (
                id, preset_id, name, url, source, repo_id, repo_path, model_type,
                filename, storage_strategy, engine, size_hint, enabled, sort_order
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                m.id or uuid.uuid4().hex[:12],
                preset_id,
                m.name,
                m.url,
                m.source,
                m.repo_id,
                m.repo_path,
                m.model_type,
                m.filename,
                m.storage_strategy,
                m.engine,
                m.size_hint,
                1 if m.enabled else 0,
                idx,
            ),
        )
    for idx, n in enumerate(nodes):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO preset_nodes (id, preset_id, name, repo_url, branch, enabled, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                n.id or uuid.uuid4().hex[:12],
                preset_id,
                n.name,
                n.repo_url,
                n.branch,
                1 if n.enabled else 0,
                idx,
            ),
        )


@router.get("")
def get_presets() -> dict[str, object]:
    return {"items": list_all_presets()}


@router.post("/resolve-url")
async def resolve_url(req: UrlResolveRequest) -> dict[str, object]:
    if not req.url.strip():
        raise HTTPException(status_code=400, detail="URL 不能为空")
    tokens = get_tokens_dict()
    resolved = await resolve_model_url(req.url, civitai_api_key=tokens.get("civitai_api_key", ""))
    return resolved.model_dump()


@router.get("/{preset_id}")
def get_preset(preset_id: str) -> dict[str, object]:
    preset = fetch_preset(preset_id)
    if not preset:
        raise HTTPException(status_code=404, detail="预设不存在")
    return preset


@router.post("")
def create_preset(body: PresetCreate) -> dict[str, object]:
    preset_id = f"preset-{uuid.uuid4().hex[:10]}"
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO presets (id, name, description, gpu_tier, comfy_args, drive_strategy_default, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                preset_id,
                body.name,
                body.description,
                body.gpu_tier,
                body.comfy_args,
                body.drive_strategy_default,
                ts,
                ts,
            ),
        )
        _replace_preset_children(conn, preset_id, body.models, body.nodes)
    return fetch_preset(preset_id)  # type: ignore[return-value]


@router.put("/{preset_id}")
def update_preset(preset_id: str, body: PresetUpdate) -> dict[str, object]:
    existing = fetch_preset(preset_id)
    if not existing:
        raise HTTPException(status_code=404, detail="预设不存在")

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE presets
            SET name = ?, description = ?, gpu_tier = ?, comfy_args = ?, drive_strategy_default = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                body.name if body.name is not None else existing["name"],
                body.description if body.description is not None else existing["description"],
                body.gpu_tier if body.gpu_tier is not None else existing["gpu_tier"],
                body.comfy_args if body.comfy_args is not None else existing["comfy_args"],
                body.drive_strategy_default
                if body.drive_strategy_default is not None
                else existing["drive_strategy_default"],
                now_iso(),
                preset_id,
            ),
        )
        if body.models is not None or body.nodes is not None:
            models = (
                body.models
                if body.models is not None
                else [PresetModelIn(**m) for m in existing["models"]]
            )
            nodes = (
                body.nodes
                if body.nodes is not None
                else [PresetNodeIn(**n) for n in existing["nodes"]]
            )
            _replace_preset_children(conn, preset_id, models, nodes)

    return fetch_preset(preset_id)  # type: ignore[return-value]


@router.post("/{preset_id}/clone")
def clone_preset(preset_id: str) -> dict[str, object]:
    existing = fetch_preset(preset_id)
    if not existing:
        raise HTTPException(status_code=404, detail="预设不存在")
    body = PresetCreate(
        name=f"{existing['name']} (副本)",
        description=existing["description"],
        gpu_tier=existing["gpu_tier"],
        comfy_args=existing["comfy_args"],
        drive_strategy_default=existing["drive_strategy_default"],
        models=[PresetModelIn(**{k: v for k, v in m.items() if k not in ("id", "preset_id")}) for m in existing["models"]],
        nodes=[PresetNodeIn(**{k: v for k, v in n.items() if k not in ("id", "preset_id")}) for n in existing["nodes"]],
    )
    return create_preset(body)


@router.delete("/{preset_id}")
def delete_preset(preset_id: str) -> dict[str, object]:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM presets WHERE id = ?", (preset_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="预设不存在")
    return {"deleted": True, "id": preset_id}
