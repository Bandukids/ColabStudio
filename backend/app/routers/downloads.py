from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..schemas import DeployPresetRequest, QuickDownloadRequest
from ..services.agent_client import AgentClient, AgentClientError
from ..services.store import fetch_instance, fetch_preset, get_tokens_dict
from ..services.url_resolver import resolve_model_url

router = APIRouter(prefix="/api/instances", tags=["downloads"])


@router.post("/{instance_id}/deploy-preset")
async def deploy_preset_to_instance(instance_id: str, body: DeployPresetRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    preset = fetch_preset(body.preset_id)
    if not preset:
        raise HTTPException(status_code=404, detail="预设不存在")

    client = AgentClient(inst["agent_url"], inst["agent_token"])
    tokens = get_tokens_dict()
    report: dict[str, object] = {"preset_id": preset["id"], "preset_name": preset["name"]}

    try:
        if body.setup_drive:
            report["drive"] = await client.setup_drive(inst["drive_root"])

        if body.sync_nodes:
            enabled_nodes = [n for n in preset["nodes"] if n.get("enabled", True)]
            report["nodes"] = await client.sync_nodes(enabled_nodes)

        if body.download_models:
            enabled_models = [m for m in preset["models"] if m.get("enabled", True)]
            if enabled_models:
                report["downloads"] = await client.enqueue_downloads(enabled_models, tokens)
            else:
                report["downloads"] = {"queued": 0, "items": []}
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return report


@router.get("/{instance_id}/downloads")
async def list_instance_downloads(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).get_downloads()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/downloads/quick")
async def quick_download(instance_id: str, body: QuickDownloadRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    tokens = get_tokens_dict()
    resolved = await resolve_model_url(body.url, civitai_api_key=tokens.get("civitai_api_key", ""))
    item = {
        "name": body.name or resolved.filename,
        "url": resolved.normalized_url,
        "filename": body.filename or resolved.filename,
        "model_type": body.model_type or resolved.model_type,
        "storage_strategy": body.storage_strategy,
        "engine": body.engine if body.engine != "auto" else resolved.engine,
    }
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).enqueue_downloads([item], tokens)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/{instance_id}/downloads/{job_id}")
async def cancel_instance_download(instance_id: str, job_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).cancel_download(job_id)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
