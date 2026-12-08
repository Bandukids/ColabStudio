"""Unified silent colab-runner control API (wake / status / SSE / release / Drive cache)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..services import drive_cache
from ..services.comfy_proxy import proxy_manager
from ..services.lifecycle import lifecycle
from ..services.store import fetch_instance, upsert_settings

router = APIRouter(prefix="/api/runner", tags=["runner"])


class WakeRequest(BaseModel):
    gpu_type: str | None = None
    machine_shape: str | None = None
    remember_choice: bool = False
    instance_id: str | None = None
    use_drive_snapshot: bool | None = None
    required_nodes: list[dict[str, Any]] = Field(default_factory=list)
    required_models: list[dict[str, Any]] = Field(default_factory=list)


class ReleaseRequest(BaseModel):
    instance_id: str | None = None


class SnapshotRequest(BaseModel):
    instance_id: str | None = None


class BindProxyRequest(BaseModel):
    instance_id: str


class BackupModelRequest(BaseModel):
    instance_id: str | None = None
    src_path: str
    category: str = "checkpoints"
    filename: str = ""


@router.get("/status")
def runner_status() -> dict[str, Any]:
    return lifecycle.status()


@router.post("/wake")
def runner_wake(body: WakeRequest) -> dict[str, Any]:
    if body.remember_choice and body.gpu_type:
        updates = {"default_gpu_tier": body.gpu_type.strip().upper(), "remember_wake_gpu": "1"}
        if body.machine_shape:
            updates["default_machine_shape"] = body.machine_shape.strip()
        upsert_settings(updates)
    return lifecycle.ensure_ready(
        gpu_type=body.gpu_type,
        machine_shape=body.machine_shape,
        instance_id=body.instance_id,
        use_drive_snapshot=body.use_drive_snapshot,
        required_nodes=body.required_nodes,
        required_models=body.required_models,
    )


@router.post("/attach")
def runner_attach(body: BindProxyRequest) -> dict[str, Any]:
    return lifecycle.attach_ready_instance(body.instance_id)


@router.post("/release")
async def runner_release(body: ReleaseRequest | None = None) -> dict[str, Any]:
    return await lifecycle.release(instance_id=body.instance_id if body else None)


@router.get("/proxy")
def runner_proxy_info() -> dict[str, Any]:
    return proxy_manager.status()


@router.get("/events")
async def runner_events(request: Request) -> StreamingResponse:
    async def event_gen():
        last_sig = ""
        try:
            while True:
                if await request.is_disconnected():
                    break
                st = await run_in_threadpool(lifecycle.status)
                sig = json.dumps(
                    [
                        st["version"],
                        st["state"],
                        st["progress"],
                        st["message"],
                        st["proxy"]["upstream_bound"],
                        st["proxy"]["live_progress"].get("value"),
                        st["proxy"]["live_progress"].get("executing"),
                        st["watchdog"].get("running"),
                        (st.get("gpu") or {}).get("vram_used_mb"),
                        (st.get("drive") or {}).get("snapshot_status", {}).get("progress"),
                    ],
                    ensure_ascii=False,
                )
                if sig != last_sig:
                    last_sig = sig
                    yield f"data: {json.dumps(st, ensure_ascii=False)}\n\n"
                else:
                    yield ": keepalive\n\n"
                wait_s = 0.8 if st["busy"] or st["proxy"]["live_progress"].get("executing") else 4.0
                await run_in_threadpool(lifecycle.wait_for_change, st["version"], wait_s)
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/cache/overview")
def cache_overview(refresh: bool = Query(default=False)) -> dict[str, Any]:
    return drive_cache.get_cache_overview(force_refresh=refresh)


@router.post("/cache/snapshot/save")
async def cache_save_snapshot(body: SnapshotRequest | None = None) -> dict[str, Any]:
    st = lifecycle.status()
    inst_id = (body.instance_id if body and body.instance_id else None) or st.get("instance_id")
    if not inst_id:
        raise HTTPException(409, "当前没有在线的 Colab 实例")
    inst = fetch_instance(inst_id)
    if not inst:
        raise HTTPException(404, "实例不存在")
    return await drive_cache.trigger_save_snapshot(inst)


@router.post("/cache/snapshot/restore")
async def cache_restore_snapshot(body: SnapshotRequest | None = None) -> dict[str, Any]:
    st = lifecycle.status()
    inst_id = (body.instance_id if body and body.instance_id else None) or st.get("instance_id")
    if not inst_id:
        raise HTTPException(409, "当前没有在线的 Colab 实例")
    inst = fetch_instance(inst_id)
    if not inst:
        raise HTTPException(404, "实例不存在")
    return await drive_cache.trigger_restore_matching_snapshot(inst, auto_start=False)


@router.post("/cache/models/backup")
async def cache_backup_model(body: BackupModelRequest) -> dict[str, Any]:
    from ..services.agent_client import AgentClient

    st = lifecycle.status()
    inst_id = body.instance_id or st.get("instance_id")
    if not inst_id:
        raise HTTPException(409, "当前没有在线的 Colab 实例")
    inst = fetch_instance(inst_id)
    if not inst:
        raise HTTPException(404, "实例不存在")
    cat_folder_id = await run_in_threadpool(drive_cache.ensure_model_category_folder, body.category)
    tok = await run_in_threadpool(drive_cache.get_short_lived_access_token)
    client = AgentClient(inst["agent_url"], inst["agent_token"])
    res = await client.push_drive_model(
        src_path=body.src_path,
        folder_id=cat_folder_id,
        filename=body.filename,
        access_token=tok["access_token"],
        category=body.category,
    )
    drive_cache._record_cache_entry(
        "model", "", body.category, res["filename"], res["drive_file_id"], res["size_bytes"]
    )
    drive_cache.invalidate_cache_overview()
    return res
