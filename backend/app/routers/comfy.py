from __future__ import annotations

import json
import shlex
import sys
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
import httpx

from .. import config
from ..schemas import ComfyStartRequest
from ..services.agent_client import AgentClient, AgentClientError
from ..services.store import fetch_instance

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

router = APIRouter(prefix="/api/instances", tags=["comfy"])


def _parse_args(body: ComfyStartRequest | None) -> list[str]:
    if body is None:
        return []
    if body.args_text is not None:
        return shlex.split(body.args_text)
    return list(body.extra_args)


@router.post("/{instance_id}/comfy/install")
async def install_comfy(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).comfy_install()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/comfy/start")
async def start_comfy(instance_id: str, body: ComfyStartRequest | None = None) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).comfy_start(
            extra_args=_parse_args(body),
            launch_tunnel=body.launch_tunnel if body else True,
        )
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/comfy/stop")
async def stop_comfy(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).comfy_stop()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/comfy/restart")
async def restart_comfy(instance_id: str, body: ComfyStartRequest | None = None) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    args = _parse_args(body) if body else None
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).comfy_restart(
            extra_args=args,
            launch_tunnel=body.launch_tunnel if body else True,
        )
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/{instance_id}/nodes")
async def nodes_status(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).nodes_status()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/{instance_id}/logs")
async def get_logs(instance_id: str, tail: int = 200, source: str = "all") -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).logs(tail=tail, source=source)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/{instance_id}/logs/stream")
async def stream_logs(instance_id: str) -> StreamingResponse:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    url = f"{inst['agent_url'].rstrip('/')}/logs/stream"
    headers = {"X-Agent-Token": inst["agent_token"]}

    async def event_gen():
        try:
            async with httpx.AsyncClient(
                proxy=resolve_httpx_proxy(url),
                timeout=httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0),
            ) as client:
                async with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code != 200:
                        err = json.dumps({"seq": 0, "ts": "", "source": "agent", "message": f"日志流连接失败 (HTTP {resp.status_code})"}, ensure_ascii=False)
                        yield f"data: {err}\n\n".encode("utf-8")
                        return
                    async for chunk in resp.aiter_bytes():
                        yield chunk
        except Exception as exc:
            err = json.dumps({"seq": 0, "ts": "", "source": "agent", "message": f"日志流中断: {exc}"}, ensure_ascii=False)
            yield f"data: {err}\n\n".encode("utf-8")

    return StreamingResponse(event_gen(), media_type="text/event-stream")
