"""External Public/LAN/Local API v1 (`/v1/*`).

Layer 2 — Headless Workflow-as-API:
  - GET  /v1/workflows, GET /v1/workflows/{id_or_slug}
  - POST /v1/workflows/{id_or_slug}/run   (node_id.field & shorthand overrides, sync/async, auto-wake, webhook)
  - POST /v1/comfy/run                    (execute raw ComfyUI API prompt JSON directly)
  - GET  /v1/jobs, GET /v1/jobs/{job_id}, GET /v1/jobs/{job_id}/events (SSE), POST /v1/jobs/{job_id}/cancel
  - GET  /v1/files/{item_id}              (Bearer API Key OR 1h HMAC signed `?exp=&sig=`)
  - GET  /v1/runner/status, POST /v1/runner/wake, POST /v1/runner/release

Layer 3 — OpenAI Images API Compatible:
  - GET  /v1/models                       (workflow slugs as OpenAI models)
  - POST /v1/images/generations           (drop-in for Cherry Studio, Chatbox, OpenWebUI, LangChain, OpenAI SDK)
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..services.api_gateway import (
    cancel_job,
    enqueue_workflow_job,
    fetch_workflow,
    get_job,
    list_jobs,
    list_workflows,
    retry_job,
    verify_api_key,
    verify_file_signature,
    wait_for_job,
)
from ..services.gallery_store import get_gallery_item, media_file_path
from ..services.lifecycle import lifecycle
from ..services.public_tunnel import normalize_custom_public_url
from ..services.store import get_setting_value

router = APIRouter(prefix="/v1", tags=["v1-external-api"])

# Safe margin below Cloudflare's hard 100s origin read timeout (HTTP 524)
CF_SAFE_SYNC_WAIT_SEC = 80


def _extract_raw_key(request: Request) -> str:
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    xkey = (request.headers.get("x-api-key") or "").strip()
    if xkey:
        return xkey
    return ""


def _is_direct_loopback(request: Request) -> bool:
    if request.headers.get("x-forwarded-for") or request.headers.get("cf-connecting-ip"):
        return False
    chost = request.client.host if request.client else ""
    return chost in ("127.0.0.1", "::1", "testclient", "localhost")


def require_v1_auth(request: Request) -> dict[str, Any]:
    """Enforce Bearer API Key on the isolated public/LAN gateway (:8788) and whenever required locally."""
    force_key = bool(getattr(request.app.state, "force_api_key", False))
    raw_key = _extract_raw_key(request)
    if raw_key:
        return verify_api_key(raw_key)
    if force_key or not _is_direct_loopback(request) or get_setting_value("api_require_key_local", "0") == "1":
        return verify_api_key("")  # Raises consistent 401 with WWW-Authenticate: Bearer
    return {"id": "local-loopback", "name": "local-dev", "key_prefix": "local", "rate_limit_rpm": 0}


def _extract_idempotency_key(request: Request, body_key: str = "") -> str:
    return (
        request.headers.get("idempotency-key")
        or request.headers.get("x-idempotency-key")
        or body_key
        or ""
    ).strip()


def _is_behind_cloudflare(request: Request) -> bool:
    if (
        request.headers.get("cf-ray")
        or request.headers.get("cf-connecting-ip")
        or request.headers.get("cf-visitor")
    ):
        return True
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
    host_only = host.split(":", 1)[0]
    return host_only.endswith(".trycloudflare.com")


def _effective_sync_timeout(requested_sec: int, request: Request) -> tuple[float, bool]:
    req_f = float(max(1, min(requested_sec, 600)))
    if _is_behind_cloudflare(request) and req_f > CF_SAFE_SYNC_WAIT_SEC:
        return float(CF_SAFE_SYNC_WAIT_SEC), True
    return req_f, False


def _external_base_url(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if not proto:
        cf_vis = request.headers.get("cf-visitor") or ""
        if cf_vis:
            try:
                proto = str(json.loads(cf_vis).get("scheme") or "").lower()
            except Exception:
                proto = ""
    if proto not in ("http", "https"):
        proto = (request.url.scheme or "http").lower()

    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    host_only = host.split(":", 1)[0].lower() if host else ""
    is_loopback_host = host_only in ("127.0.0.1", "localhost", "::1", "[::1]", "")
    is_proxied = bool(
        request.headers.get("x-forwarded-for")
        or request.headers.get("cf-connecting-ip")
        or request.headers.get("cf-ray")
    )
    if is_loopback_host and (is_proxied or bool(getattr(request.app.state, "force_api_key", False))):
        try:
            custom = normalize_custom_public_url(get_setting_value("api_custom_public_url", ""))
        except ValueError:
            custom = ""
        if custom and is_proxied:
            return custom
    if host:
        return f"{proto}://{host}"
    return str(request.base_url).rstrip("/")


def _job_response_headers(
    job_id: str,
    poll_url: str,
    *,
    replayed: bool = False,
    pending_202: bool = False,
    clamped: bool = False,
) -> dict[str, str]:
    headers: dict[str, str] = {"X-ColabStudio-Job-Id": job_id}
    if replayed:
        headers["Idempotency-Replayed"] = "true"
    if pending_202:
        headers["Retry-After"] = "3"
        headers["X-ColabStudio-Poll-Url"] = poll_url
    if clamped:
        headers["X-ColabStudio-Timeout-Clamped"] = "true"
    return headers


class WorkflowRunRequest(BaseModel):
    overrides: dict[str, Any] = Field(default_factory=dict)
    images: dict[str, str] = Field(default_factory=dict)
    auto_wake: bool = True
    gpu_type: str | None = None
    wait: bool = False
    timeout_sec: int = Field(default=90, ge=1, le=600)
    return_base64: bool = False
    sign_urls: bool = True
    webhook_url: str = ""
    webhook_secret: str = ""
    idempotency_key: str = ""


class RawComfyRunRequest(BaseModel):
    prompt: dict[str, Any]
    workflow: dict[str, Any] | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)
    images: dict[str, str] = Field(default_factory=dict)
    auto_wake: bool = True
    gpu_type: str | None = None
    wait: bool = False
    timeout_sec: int = Field(default=90, ge=1, le=600)
    return_base64: bool = False
    sign_urls: bool = True
    webhook_url: str = ""
    webhook_secret: str = ""
    idempotency_key: str = ""


class OpenAIImageRequest(BaseModel):
    model: str = Field(default="sdxl-txt2img")
    prompt: str = Field(min_length=1, max_length=4000)
    negative_prompt: str | None = None
    n: int = Field(default=1, ge=1, le=4)
    size: str | None = Field(default=None, description="e.g. 1024x576, 1024x1024, 576x1024")
    response_format: Literal["url", "b64_json"] = "url"
    seed: int | None = None
    steps: int | None = Field(default=None, ge=1, le=120)
    cfg: float | None = Field(default=None, ge=0.5, le=30.0)
    auto_wake: bool = True
    gpu_type: str | None = None
    timeout_sec: int = Field(default=300, ge=1, le=600)
    async_fallback: bool = True
    idempotency_key: str = ""


class V1WakeRequest(BaseModel):
    warm_z_image: bool = False
    gpu_type: str | None = None
    machine_shape: str | None = None
    use_drive_snapshot: bool | None = None


@router.get("/health")
def v1_health() -> dict[str, Any]:
    st = lifecycle.status()
    return {
        "status": "ok",
        "service": "colabstudio-v1",
        "runner_state": st["state"],
        "gpu_ready": st["state"] == "READY",
    }


@router.get("/models", dependencies=[Depends(require_v1_auth)])
def v1_openai_models() -> dict[str, Any]:
    """OpenAI-compatible `/v1/models` exposing every runnable ComfyUI workflow slug."""
    wfs = [w for w in list_workflows(include_graphs=False) if w["runnable"]]
    now_ts = int(time.time())
    return {
        "object": "list",
        "data": [
            {
                "id": w["slug"],
                "object": "model",
                "created": now_ts,
                "owned_by": "colabstudio",
                "name": w["name"],
                "category": w["category"],
                "gpu_tier": w["gpu_tier"],
            }
            for w in wfs
        ],
    }


@router.get("/workflows", dependencies=[Depends(require_v1_auth)])
def v1_list_workflows(category: str = Query(default=""), q: str = Query(default="")) -> dict[str, Any]:
    items = list_workflows(category=category, q=q, include_graphs=False)
    return {
        "object": "list",
        "data": [
            {
                "id": w["id"],
                "slug": w["slug"],
                "name": w["name"],
                "category": w["category"],
                "description": w["description"],
                "gpu_tier": w["gpu_tier"],
                "runnable": w["runnable"],
                "node_count": w["node_count"],
                "override_fields": w["override_fields"],
                "models": [m.get("filename") for m in (w.get("deps") or {}).get("models") or [] if m.get("filename")],
                "updated_at": w["updated_at"],
            }
            for w in items
        ],
    }


@router.get("/workflows/{id_or_slug}", dependencies=[Depends(require_v1_auth)])
def v1_get_workflow(id_or_slug: str) -> dict[str, Any]:
    w = fetch_workflow(id_or_slug, include_graphs=False)
    return {
        "id": w["id"],
        "slug": w["slug"],
        "name": w["name"],
        "category": w["category"],
        "description": w["description"],
        "gpu_tier": w["gpu_tier"],
        "runnable": w["runnable"],
        "node_count": w["node_count"],
        "override_fields": w["override_fields"],
        "deps": w["deps"],
        "updated_at": w["updated_at"],
    }


@router.post("/workflows/{id_or_slug}/run")
async def v1_run_workflow(
    id_or_slug: str,
    body: WorkflowRunRequest,
    request: Request,
    caller: dict[str, Any] = Depends(require_v1_auth),
) -> JSONResponse:
    wf = fetch_workflow(id_or_slug, include_graphs=True)
    if not wf["runnable"]:
        raise HTTPException(
            422,
            f"工作流「{wf['name']}」目前仅有 UI 画布 (workflow)，缺少 API prompt JSON。请在 ComfyUI 中打开后点击「存为 API 工作流」。",
        )
    base_url = _external_base_url(request)
    idemp_key = _extract_idempotency_key(request, body.idempotency_key)
    job = await run_in_threadpool(
        enqueue_workflow_job,
        base_prompt=wf["prompt"],
        workflow_graph=wf.get("workflow") or None,
        workflow_id=wf["id"],
        workflow_name=wf["name"],
        overrides=body.overrides,
        images=body.images,
        auto_wake=body.auto_wake,
        gpu_type=body.gpu_type,
        webhook_url=body.webhook_url,
        webhook_secret=body.webhook_secret,
        base_url=base_url,
        source="api",
        idempotency_key=idemp_key,
        idempotency_scope=f"{caller['id']}:wf:{wf['id']}",
        api_key_name=str(caller.get("name") or ""),
    )
    replayed = bool(job.pop("idempotency_replayed", False))
    if not body.wait:
        hdrs = _job_response_headers(job["id"], job["poll_url"], replayed=replayed, pending_202=True)
        return JSONResponse(status_code=202, content=job, headers=hdrs)

    eff_wait, clamped = _effective_sync_timeout(body.timeout_sec, request)
    finished = await run_in_threadpool(wait_for_job, job["id"], eff_wait)
    latest = get_job(
        job["id"],
        base_url=base_url,
        sign_urls=body.sign_urls,
        include_base64=body.return_base64,
    )
    if not finished:
        latest["still_running"] = True
        latest["timed_out"] = True
        latest["waited_sec"] = int(eff_wait)
        latest["timeout_clamped"] = clamped
        if clamped:
            latest["message"] = (
                f"{latest.get('message') or '任务执行中'}（已提前返回 202 以避免公网网关 524 超时，请轮询 poll_url）"
            )
        hdrs = _job_response_headers(
            latest["id"],
            latest["poll_url"],
            replayed=replayed,
            pending_202=True,
            clamped=clamped,
        )
        return JSONResponse(status_code=202, content=latest, headers=hdrs)
    hdrs = _job_response_headers(latest["id"], latest["poll_url"], replayed=replayed)
    if latest["state"] == "failed":
        return JSONResponse(status_code=502, content=latest, headers=hdrs)
    return JSONResponse(status_code=200, content=latest, headers=hdrs)


@router.post("/comfy/run")
async def v1_run_raw_comfy(
    body: RawComfyRunRequest,
    request: Request,
    caller: dict[str, Any] = Depends(require_v1_auth),
) -> JSONResponse:
    """Execute an arbitrary ComfyUI API `prompt` JSON without pre-saving it."""
    base_url = _external_base_url(request)
    idemp_key = _extract_idempotency_key(request, body.idempotency_key)
    job = await run_in_threadpool(
        enqueue_workflow_job,
        base_prompt=body.prompt,
        workflow_graph=body.workflow,
        workflow_id="raw",
        workflow_name="Raw ComfyUI API",
        overrides=body.overrides,
        images=body.images,
        auto_wake=body.auto_wake,
        gpu_type=body.gpu_type,
        webhook_url=body.webhook_url,
        webhook_secret=body.webhook_secret,
        base_url=base_url,
        source="raw",
        idempotency_key=idemp_key,
        idempotency_scope=f"{caller['id']}:raw",
        api_key_name=str(caller.get("name") or ""),
    )
    replayed = bool(job.pop("idempotency_replayed", False))
    if not body.wait:
        hdrs = _job_response_headers(job["id"], job["poll_url"], replayed=replayed, pending_202=True)
        return JSONResponse(status_code=202, content=job, headers=hdrs)

    eff_wait, clamped = _effective_sync_timeout(body.timeout_sec, request)
    finished = await run_in_threadpool(wait_for_job, job["id"], eff_wait)
    latest = get_job(
        job["id"],
        base_url=base_url,
        sign_urls=body.sign_urls,
        include_base64=body.return_base64,
    )
    if not finished:
        latest["still_running"] = True
        latest["timed_out"] = True
        latest["waited_sec"] = int(eff_wait)
        latest["timeout_clamped"] = clamped
        if clamped:
            latest["message"] = (
                f"{latest.get('message') or '任务执行中'}（已提前返回 202 以避免公网网关 524 超时，请轮询 poll_url）"
            )
        hdrs = _job_response_headers(
            latest["id"],
            latest["poll_url"],
            replayed=replayed,
            pending_202=True,
            clamped=clamped,
        )
        return JSONResponse(status_code=202, content=latest, headers=hdrs)
    hdrs = _job_response_headers(latest["id"], latest["poll_url"], replayed=replayed)
    if latest["state"] == "failed":
        return JSONResponse(status_code=502, content=latest, headers=hdrs)
    return JSONResponse(status_code=200, content=latest, headers=hdrs)


@router.post("/images/generations")
async def v1_openai_images_generations(
    body: OpenAIImageRequest,
    request: Request,
    caller: dict[str, Any] = Depends(require_v1_auth),
) -> JSONResponse:
    """OpenAI-compatible `/v1/images/generations` backed by any saved ComfyUI workflow slug."""
    model_key = (body.model or "sdxl-txt2img").strip()
    wf: dict[str, Any] | None = None
    try:
        wf = fetch_workflow(model_key, include_graphs=True)
    except HTTPException:
        # Map generic OpenAI default model names cleanly to default runnable text-to-image workflow
        if model_key.lower() in ("dall-e-3", "dall-e-2", "gpt-image-1", "default", "sdxl"):
            for fallback_slug in ("sdxl-txt2img", "flux-schnell"):
                try:
                    wf = fetch_workflow(fallback_slug, include_graphs=True)
                    break
                except HTTPException:
                    pass
    if not wf or not wf["runnable"]:
        avail = [w["slug"] for w in list_workflows(include_graphs=False) if w["runnable"]]
        raise HTTPException(
            404,
            f"未找到可用工作流模型 '{model_key}'。可用 slug：{', '.join(avail)}",
        )

    overrides: dict[str, Any] = {
        "prompt": body.prompt,
        "batch_size": body.n,
        "seed": -1 if body.seed is None else body.seed,
    }
    if body.negative_prompt is not None:
        overrides["negative"] = body.negative_prompt
    if body.steps is not None:
        overrides["steps"] = body.steps
    if body.cfg is not None:
        overrides["cfg"] = body.cfg
    if body.size:
        m = re.match(r"^\s*(\d{3,4})\s*[xX×]\s*(\d{3,4})\s*$", body.size)
        if not m:
            raise HTTPException(422, f"无效的 size 格式 '{body.size}'，示例：1024x576 或 1024x1024")
        overrides["width"] = int(m.group(1))
        overrides["height"] = int(m.group(2))

    base_url = _external_base_url(request)
    want_b64 = body.response_format == "b64_json"
    idemp_key = _extract_idempotency_key(request, body.idempotency_key)
    job = await run_in_threadpool(
        enqueue_workflow_job,
        base_prompt=wf["prompt"],
        workflow_graph=wf.get("workflow") or None,
        workflow_id=wf["id"],
        workflow_name=wf["name"],
        overrides=overrides,
        auto_wake=body.auto_wake,
        gpu_type=body.gpu_type,
        base_url=base_url,
        source="openai",
        idempotency_key=idemp_key,
        idempotency_scope=f"{caller['id']}:oai:{wf['id']}",
        api_key_name=str(caller.get("name") or ""),
    )
    replayed = bool(job.pop("idempotency_replayed", False))
    eff_wait, clamped = _effective_sync_timeout(body.timeout_sec, request)
    finished = await run_in_threadpool(wait_for_job, job["id"], eff_wait)
    latest = get_job(job["id"], base_url=base_url, sign_urls=True, include_base64=want_b64)
    if not finished:
        if not body.async_fallback:
            raise HTTPException(
                504,
                f"生成耗时超过 {int(eff_wait)}s（任务 ID: {job['id']}，可轮询 {latest['poll_url']}）",
            )
        hdrs = _job_response_headers(
            latest["id"],
            latest["poll_url"],
            replayed=replayed,
            pending_202=True,
            clamped=clamped,
        )
        return JSONResponse(
            status_code=202,
            headers=hdrs,
            content={
                "created": int(time.time()),
                "status": "pending",
                "still_running": True,
                "timed_out": True,
                "timeout_clamped": clamped,
                "waited_sec": int(eff_wait),
                "job_id": latest["id"],
                "model": wf["slug"],
                "state": latest["state"],
                "progress": latest["progress"],
                "poll_url": latest["poll_url"],
                "events_url": latest["events_url"],
                "cancel_url": latest["cancel_url"],
                "message": (
                    f"任务仍在后台执行（等待 {int(eff_wait)}s 后提前返回 202 避免公网网关 524 超时），请轮询 poll_url 获取结果。"
                ),
                "data": [],
            },
        )
    if latest["state"] != "done":
        raise HTTPException(502, latest.get("error") or latest.get("message") or "图像生成失败")

    data_rows: list[dict[str, Any]] = []
    for out in latest.get("outputs") or []:
        entry: dict[str, Any] = {"revised_prompt": body.prompt}
        if want_b64:
            entry["b64_json"] = out.get("b64_json", "")
        else:
            entry["url"] = out["url"]
        data_rows.append(entry)
    hdrs = _job_response_headers(job["id"], latest["poll_url"], replayed=replayed)
    return JSONResponse(
        status_code=200,
        headers=hdrs,
        content={"created": int(time.time()), "job_id": job["id"], "model": wf["slug"], "data": data_rows},
    )


@router.get("/jobs", dependencies=[Depends(require_v1_auth)])
def v1_list_jobs(
    request: Request,
    workflow_id: str = Query(default=""),
    state: str = Query(default=""),
    limit: int = Query(default=40, ge=1, le=200),
) -> dict[str, Any]:
    return {
        "object": "list",
        "data": list_jobs(
            workflow_id=workflow_id,
            state=state,
            limit=limit,
            base_url=_external_base_url(request),
        ),
    }


@router.get("/jobs/{job_id}", dependencies=[Depends(require_v1_auth)])
def v1_get_job(
    job_id: str,
    request: Request,
    return_base64: bool = Query(default=False),
    sign_urls: bool = Query(default=True),
) -> dict[str, Any]:
    return get_job(
        job_id,
        base_url=_external_base_url(request),
        sign_urls=sign_urls,
        include_base64=return_base64,
    )


@router.get("/jobs/{job_id}/events", dependencies=[Depends(require_v1_auth)])
async def v1_job_events(job_id: str, request: Request) -> StreamingResponse:
    base_url = _external_base_url(request)
    # Fail fast with 404 before streaming if job doesn't exist
    get_job(job_id, base_url=base_url)

    async def _stream():
        last_sig = ""
        try:
            while True:
                if await request.is_disconnected():
                    break
                cur = await run_in_threadpool(get_job, job_id, base_url=base_url, sign_urls=True)
                sig = f"{cur['state']}|{cur['progress']}|{cur['step_current']}|{cur['message']}|{len(cur['outputs'])}"
                if sig != last_sig:
                    last_sig = sig
                    yield f"data: {json.dumps(cur, ensure_ascii=False)}\n\n"
                else:
                    yield ": keepalive\n\n"
                if cur["state"] in ("done", "failed", "stopped"):
                    break
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/jobs/{job_id}/cancel", dependencies=[Depends(require_v1_auth)])
def v1_cancel_job(job_id: str) -> dict[str, Any]:
    return cancel_job(job_id)


@router.post("/jobs/{job_id}/retry")
async def v1_retry_job(
    job_id: str,
    request: Request,
    auto_wake: bool = Query(default=True),
    caller: dict[str, Any] = Depends(require_v1_auth),
) -> JSONResponse:
    base_url = _external_base_url(request)
    new_job = await run_in_threadpool(
        retry_job,
        job_id,
        base_url=base_url,
        auto_wake=auto_wake,
        api_key_name=str(caller.get("name") or ""),
    )
    new_job.pop("idempotency_replayed", None)
    hdrs = _job_response_headers(new_job["id"], new_job["poll_url"], pending_202=True)
    return JSONResponse(status_code=202, content=new_job, headers=hdrs)


@router.get("/files/{item_id}")
def v1_get_file(
    item_id: str,
    request: Request,
    exp: int = Query(default=0),
    sig: str = Query(default=""),
) -> FileResponse:
    """Serve generated output media via either Bearer API Key OR short-lived HMAC `?exp=&sig=`."""
    if not (sig and exp and verify_file_signature(item_id, exp, sig)):
        require_v1_auth(request)
    item = get_gallery_item(item_id, include_graphs=False)
    path = media_file_path(item["sha256"], item["mime"])
    if not path.is_file():
        raise HTTPException(404, "媒体文件已缺失")
    return FileResponse(
        str(path),
        media_type=item["mime"] or "application/octet-stream",
        filename=item["filename"],
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/runner/status", dependencies=[Depends(require_v1_auth)])
def v1_runner_status() -> dict[str, Any]:
    st = lifecycle.status()
    return {
        "state": st["state"],
        "busy": st["busy"],
        "progress": st["progress"],
        "message": st["message"],
        "error": st["error"],
        "gpu_tier": st["gpu_tier"],
        "gpu": st["gpu"],
        "uptime_sec": st["uptime_sec"],
        "has_live_gpu": st["has_live_gpu"],
        "watchdog_running": bool((st.get("watchdog") or {}).get("running")),
        "updated_at": st["updated_at"],
    }


@router.post("/runner/wake", dependencies=[Depends(require_v1_auth)])
def v1_runner_wake(body: V1WakeRequest | None = None) -> dict[str, Any]:
    warm = {}
    if body and body.warm_z_image:
        workflow = fetch_workflow("z-image-turbo", include_graphs=False)
        warm["required_models"] = (workflow.get("deps") or {}).get("models") or []
    st = lifecycle.ensure_ready(
        gpu_type=body.gpu_type if body else None,
        machine_shape=body.machine_shape if body else None,
        use_drive_snapshot=body.use_drive_snapshot if body else None,
        **warm,
    )
    return {
        "state": st["state"],
        "busy": st["busy"],
        "progress": st["progress"],
        "message": st["message"],
    }


@router.post("/runner/release", dependencies=[Depends(require_v1_auth)])
async def v1_runner_release() -> dict[str, Any]:
    res = await lifecycle.release()
    return {
        "released": res.get("released") or [],
        "errors": res.get("errors") or [],
        "state": (res.get("status") or {}).get("state", "COLD"),
    }
