from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..schemas import MoveModelRequest, NodesInstallRequest, NodesUpdateRequest, ToggleNodeRequest
from ..services.agent_client import AgentClient, AgentClientError
from ..services.store import fetch_instance

router = APIRouter(prefix="/api/instances", tags=["remote_assets"])


@router.get("/{instance_id}/models")
async def list_remote_models(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).list_models()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/models/move")
async def move_remote_model(instance_id: str, body: MoveModelRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).move_model(
            body.src_path, body.target_app, body.target_category
        )
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/{instance_id}/models")
async def delete_remote_model(instance_id: str, path: str = Query(...)) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).delete_model(path)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/nodes/install")
async def install_remote_nodes(instance_id: str, body: NodesInstallRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    urls = [u.strip() for u in body.urls if u.strip()]
    if not urls:
        raise HTTPException(status_code=400, detail="请至少提供一个节点 Git URL")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).install_nodes(urls)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/nodes/update")
async def update_remote_nodes(instance_id: str, body: NodesUpdateRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).update_nodes(body.dir_names)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/nodes/toggle")
async def toggle_remote_node(instance_id: str, body: ToggleNodeRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).toggle_node(body.dir_name, body.enable)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/{instance_id}/nodes/{dir_name}")
async def delete_remote_node(instance_id: str, dir_name: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).delete_node(dir_name)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
