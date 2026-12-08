from __future__ import annotations

import base64
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from ..db import get_conn
from ..schemas import (
    ConnectCodeRequest,
    ExecCommandRequest,
    InstanceCreate,
    JupyterBootstrapRequest,
    JupyterTestRequest,
)
from ..services.agent_client import AgentClient, AgentClientError
from ..services.jupyter_client import JupyterClientError, bootstrap_agent_via_jupyter, test_jupyter_connection
from ..services.mcp_bootstrap import get_mcp_client
from ..services.store import (
    create_instance_record,
    fetch_instance,
    get_setting_value,
    get_tokens_dict,
    list_all_instances,
    public_instance,
    update_instance_metrics,
)

router = APIRouter(prefix="/api/instances", tags=["instances"])


def _client_for(inst: dict[str, Any]) -> AgentClient:
    return AgentClient(inst["agent_url"], inst["agent_token"])


@router.get("")
def list_instances() -> dict[str, object]:
    return {"items": list_all_instances()}


@router.post("")
async def create_instance(body: InstanceCreate) -> dict[str, object]:
    inst = create_instance_record(
        name=body.name,
        mode=body.mode,
        runtime_name=body.runtime_name,
        agent_url=body.agent_url,
        agent_token=body.agent_token,
        jupyter_url=body.jupyter_url,
        jupyter_token=body.jupyter_token,
        preset_id=body.preset_id,
        drive_root=body.drive_root or get_setting_value("drive_root", "/content/drive/MyDrive/ColabStudio"),
        status="offline",
    )
    if inst["agent_url"]:
        try:
            metrics = await _client_for(inst).metrics()
            update_instance_metrics(inst["id"], metrics, status="online")
            inst = fetch_instance(inst["id"]) or inst
        except AgentClientError:
            pass
    return public_instance(inst)


@router.post("/connect-code")
async def connect_by_code(body: ConnectCodeRequest) -> dict[str, object]:
    raw_code = body.code.strip()
    if raw_code.startswith("COLABSTUDIO://"):
        b64_part = raw_code.split("COLABSTUDIO://", 1)[1].strip()
        try:
            padded = b64_part + "=" * (-len(b64_part) % 4)
            info = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"连接码格式无效: {exc}") from exc
    elif raw_code.startswith("{"):
        try:
            info = json.loads(raw_code)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"JSON 格式无效: {exc}") from exc
    else:
        raise HTTPException(status_code=400, detail="请粘贴 COLABSTUDIO:// 开头的连接码或 JSON")

    agent_url = (info.get("agent_url") or info.get("url") or "").strip().rstrip("/")
    agent_token = (info.get("agent_token") or info.get("token") or "").strip()
    drive_root = (info.get("drive_root") or get_setting_value("drive_root", "/content/drive/MyDrive/ColabStudio")).strip()
    preset_id = body.preset_id or info.get("preset_id") or None

    if not agent_url or not agent_token:
        raise HTTPException(status_code=400, detail="连接码缺少 agent_url 或 agent_token")

    client = AgentClient(agent_url, agent_token)
    try:
        metrics = await client.metrics()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    gpu_name = (metrics.get("gpu") or {}).get("name") or "CPU"
    inst_name = body.name or f"Colab ({gpu_name})"

    inst = create_instance_record(
        name=inst_name,
        mode="agent_tunnel",
        agent_url=agent_url,
        agent_token=agent_token,
        preset_id=preset_id,
        drive_root=drive_root,
        status="online",
    )
    update_instance_metrics(inst["id"], metrics, status="online")
    return public_instance(fetch_instance(inst["id"]) or inst)


@router.post("/jupyter/test")
async def jupyter_test(body: JupyterTestRequest) -> dict[str, object]:
    try:
        return await test_jupyter_connection(body.jupyter_url, body.jupyter_token)
    except JupyterClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/jupyter/bootstrap")
async def jupyter_bootstrap(body: JupyterBootstrapRequest) -> dict[str, object]:
    tokens = get_tokens_dict()
    try:
        boot = await bootstrap_agent_via_jupyter(
            jupyter_url=body.jupyter_url,
            jupyter_token=body.jupyter_token,
            drive_root=body.drive_root,
            mount_drive=body.mount_drive,
            tunnel_provider=body.tunnel_provider,
            ngrok_token=tokens.get("ngrok_token", ""),
        )
    except JupyterClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    inst = create_instance_record(
        name=body.name,
        mode="jupyter_proxy",
        agent_url=boot["agent_url"],
        agent_token=boot["agent_token"],
        jupyter_url=body.jupyter_url,
        jupyter_token=body.jupyter_token,
        preset_id=body.preset_id,
        drive_root=body.drive_root,
        status="online",
    )
    try:
        metrics = await _client_for(inst).metrics()
        update_instance_metrics(inst["id"], metrics, status="online")
    except AgentClientError:
        pass
    return {"instance": public_instance(fetch_instance(inst["id"]) or inst)}


@router.get("/{instance_id}/metrics")
async def get_instance_metrics(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        metrics = await _client_for(inst).metrics()
        update_instance_metrics(instance_id, metrics, status="online")
        return {"status": "online", "metrics": metrics, "instance": public_instance(fetch_instance(instance_id) or inst)}
    except AgentClientError as exc:
        with get_conn() as conn:
            conn.execute("UPDATE instances SET status = 'offline' WHERE id = ?", (instance_id,))
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/exec")
async def exec_instance_command(instance_id: str, body: ExecCommandRequest) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await _client_for(inst).exec_command(body.command, timeout=body.timeout)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/clean")
async def clean_instance_cache(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await _client_for(inst).clean_cache()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/{instance_id}")
async def delete_instance(instance_id: str, delete_remote: bool = Query(default=False)) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")

    remote_deleted = False
    if delete_remote and inst.get("runtime_name"):
        client = get_mcp_client()
        await run_in_threadpool(client.delete_runtime, inst["runtime_name"], True)
        remote_deleted = True

    with get_conn() as conn:
        conn.execute("DELETE FROM instances WHERE id = ?", (instance_id,))
    return {"deleted": True, "id": instance_id, "remote_deleted": remote_deleted}
