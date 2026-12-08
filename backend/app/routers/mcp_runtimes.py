from __future__ import annotations

import sys
from typing import Any

from fastapi import APIRouter, HTTPException
from starlette.concurrency import run_in_threadpool

from .. import config
from ..schemas import McpAttachRequest, McpCreateRuntimeRequest, McpLaunchRequest
from ..services.agent_client import AgentClient, AgentClientError
from ..services.mcp_bootstrap import (
    bootstrap_agent_via_mcp,
    get_mcp_client,
    wait_for_runtime_ready,
)
from ..services.store import (
    create_instance_record,
    fetch_instance,
    get_tokens_dict,
    mark_runtime_instances_offline,
    public_instance,
    update_instance_metrics,
)

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_client import (
    ColabMcpConnectionError,
    ColabMcpError,
    normalize_runtime_name,
    normalize_session_name,
)

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


def public_runtime(runtime: dict[str, Any]) -> dict[str, Any]:
    public = {key: value for key, value in runtime.items() if key != "connectionInfo"}
    if isinstance(public.get("runtime"), dict):
        public["runtime"] = public_runtime(public["runtime"])
    return public


@router.get("/overview")
async def mcp_overview() -> dict[str, Any]:
    from asyncio import gather

    client = get_mcp_client()
    token = await run_in_threadpool(client.check_token_status)
    overview = {"token": token, "subscription": None, "runtimes": [], "specs": []}
    errors = {}

    async def load(field, operation):
        try:
            result = await run_in_threadpool(operation)
            overview[field] = [public_runtime(rt) for rt in result] if field == "runtimes" else result
        except ColabMcpConnectionError as exc:
            errors[field] = str(exc)
        except ColabMcpError as exc:
            errors[field] = {
                401: "Google 要求重新授权 Colab。",
                403: "Google 拒绝了查询。请检查账号权限和 Colab API 设置。",
                429: "Colab 请求过于频繁，请等一分钟再刷新。",
            }.get(exc.status_code, "Colab 暂时无法返回数据，请稍后刷新。")

    if token["ok"]:
        await gather(
            load("specs", client.list_runtime_specs),
            load("runtimes", client.list_runtimes),
            load("subscription", client.get_subscription),
        )
    return {**overview, "errors": errors, "mcp_error": next(iter(errors.values()), None)}


@router.get("/specs")
async def mcp_specs() -> dict[str, Any]:
    client = get_mcp_client()
    specs = await run_in_threadpool(client.list_runtime_specs)
    return {"runtimeSpecs": specs}


@router.get("/runtimes")
async def mcp_list_runtimes() -> dict[str, Any]:
    client = get_mcp_client()
    runtimes = await run_in_threadpool(client.list_runtimes)
    return {"runtimes": [public_runtime(rt) for rt in runtimes]}


@router.post("/runtimes")
async def mcp_create_runtime(body: McpCreateRuntimeRequest) -> dict[str, Any]:
    client = get_mcp_client()
    result = await run_in_threadpool(
        client.create_runtime,
        body.variant,
        body.accelerator,
        body.shape,
        body.version,
    )
    return public_runtime(result)


@router.post("/runtimes/launch")
async def mcp_launch_runtime(body: McpLaunchRequest) -> dict[str, Any]:
    client = get_mcp_client()
    tokens = get_tokens_dict()

    def _create_and_boot() -> tuple[dict[str, Any], dict[str, Any]]:
        created = client.create_runtime(
            variant=body.variant,
            accelerator=body.accelerator,
            shape=body.shape,
            version=body.version,
        )
        rt_name = str(created.get("name") or (created.get("runtime") or {}).get("name") or "")
        if not rt_name:
            raise ColabMcpError("create_runtime 未返回有效的 runtime name", status_code=502, detail=created)
        rt_info = wait_for_runtime_ready(client, rt_name)
        boot = bootstrap_agent_via_mcp(
            client=client,
            runtime_name=rt_name,
            drive_root=body.drive_root,
            tunnel_provider=body.tunnel_provider,
            ngrok_token=tokens.get("ngrok_token", ""),
        )
        return rt_info, boot

    rt_info, boot = await run_in_threadpool(_create_and_boot)
    inst_name = body.name or f"Colab MCP ({body.accelerator})"
    inst = create_instance_record(
        name=inst_name,
        mode="mcp_managed",
        runtime_name=boot["runtime_name"],
        agent_url=boot["agent_url"],
        agent_token=boot["agent_token"],
        preset_id=body.preset_id,
        drive_root=body.drive_root,
        status="online",
    )
    try:
        metrics = await AgentClient(inst["agent_url"], inst["agent_token"]).metrics()
        update_instance_metrics(inst["id"], metrics, status="online")
    except AgentClientError:
        pass
    return {
        "runtime": public_runtime(rt_info),
        "instance": public_instance(fetch_instance(inst["id"]) or inst),
    }


@router.post("/runtimes/{runtime_id}/attach")
async def mcp_attach_runtime(runtime_id: str, body: McpAttachRequest) -> dict[str, Any]:
    client = get_mcp_client()
    tokens = get_tokens_dict()
    rt = normalize_runtime_name(runtime_id)

    boot = await run_in_threadpool(
        bootstrap_agent_via_mcp,
        client,
        rt,
        body.drive_root,
        body.tunnel_provider,
        tokens.get("ngrok_token", ""),
    )

    metrics: dict[str, Any] = {}
    try:
        metrics = await AgentClient(boot["agent_url"], boot["agent_token"]).metrics()
    except AgentClientError:
        pass

    gpu_name = (metrics.get("gpu") or {}).get("name") or runtime_id
    inst_name = body.name or f"Colab MCP ({gpu_name})"
    inst = create_instance_record(
        name=inst_name,
        mode="mcp_managed",
        runtime_name=boot["runtime_name"],
        agent_url=boot["agent_url"],
        agent_token=boot["agent_token"],
        preset_id=body.preset_id,
        drive_root=body.drive_root,
        status="online",
    )
    if metrics:
        update_instance_metrics(inst["id"], metrics, status="online")
    return {
        "instance": public_instance(fetch_instance(inst["id"]) or inst),
    }


@router.delete("/runtimes/{runtime_id}")
async def mcp_delete_runtime(runtime_id: str) -> dict[str, Any]:
    client = get_mcp_client()
    rt = normalize_runtime_name(runtime_id)
    res = await run_in_threadpool(client.delete_runtime, rt, True)
    mark_runtime_instances_offline(rt)
    return res


@router.get("/runtimes/{runtime_id}/sessions")
async def mcp_list_sessions(runtime_id: str) -> dict[str, Any]:
    client = get_mcp_client()
    sessions = await run_in_threadpool(client.list_sessions, runtime_id)
    return {"sessions": sessions}


@router.delete("/runtimes/{runtime_id}/sessions/{session_id}")
async def mcp_delete_session(runtime_id: str, session_id: str) -> dict[str, Any]:
    client = get_mcp_client()
    session_name = normalize_session_name(runtime_id, session_id)
    return await run_in_threadpool(client.delete_session, session_name)
