from __future__ import annotations

import sys
import time
from typing import Any

from fastapi import APIRouter, HTTPException
import httpx

from .. import config
from ..schemas import LlamaChatTestRequest, LlamaStartRequest
from ..services.agent_client import AgentClient, AgentClientError
from ..services.store import fetch_instance

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

router = APIRouter(prefix="/api/instances", tags=["llamacpp"])


@router.post("/{instance_id}/llama/install")
async def install_llama(instance_id: str) -> dict[str, Any]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).llama_install()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/llama/start")
async def start_llama(instance_id: str, body: LlamaStartRequest) -> dict[str, Any]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).llama_start(body.model_dump())
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/llama/stop")
async def stop_llama(instance_id: str) -> dict[str, Any]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).llama_stop()
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/llama/chat-test")
async def chat_test_llama(instance_id: str, body: LlamaChatTestRequest) -> dict[str, Any]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    allowed_targets = {
        u.strip().rstrip("/")
        for u in (
            ((inst.get("last_metrics") or {}).get("llamacpp") or {}).get("public_url") or "",
            inst.get("llama_url") or "",
        )
        if u and u.strip()
    }
    requested = (body.target_url or "").strip().rstrip("/")
    if requested:
        if requested not in allowed_targets:
            raise HTTPException(status_code=400, detail="仅允许向当前实例已绑定的 llama.cpp 公网地址发起测试")
        target = requested
    else:
        target = next(iter(allowed_targets), "")
    if not target:
        raise HTTPException(status_code=400, detail="缺少 llama.cpp 公网服务地址，请先开启隧道启动服务")

    messages: list[dict[str, str]] = []
    if body.system_prompt and body.system_prompt.strip():
        messages.append({"role": "system", "content": body.system_prompt.strip()})
    messages.append({"role": "user", "content": body.prompt})

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            proxy=resolve_httpx_proxy(target),
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=15.0, pool=10.0),
        ) as client:
            resp = await client.post(
                f"{target}/v1/chat/completions",
                json={
                    "messages": messages,
                    "max_tokens": body.max_tokens,
                    "temperature": body.temperature,
                    "stream": False,
                },
            )
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"对话测试请求失败: {exc}") from exc

    latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    choices = data.get("choices") or []
    reply = ""
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        reply = str(msg.get("content") or choices[0].get("text") or "")

    return {
        "reply": reply,
        "model": data.get("model"),
        "usage": data.get("usage"),
        "latency_ms": latency_ms,
    }
