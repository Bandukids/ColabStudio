"""Local admin routers for ComfyUI workflow library (`/api/workflows/*`) & API gateway control (`/api/gateway/*`)."""

from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.parse import quote, unquote
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..db import get_conn, now_iso
from ..services import drive_cache
from ..services.agent_client import AgentClient, AgentClientError
from ..services.api_gateway import (
    cancel_job,
    clear_finished_jobs,
    create_api_key,
    delete_api_key,
    describe_overridable_fields,
    fetch_workflow,
    list_api_keys,
    list_jobs,
    list_workflows,
    normalize_slug,
    retry_job,
    rotate_webhook_secret,
    set_webhook_secret,
    toggle_api_key,
)
from ..services.comfy_proxy import proxy_manager
from ..services.gallery_store import extract_png_comfy_metadata, parse_multipart_or_raw
from ..services.lifecycle import lifecycle
from ..services.public_tunnel import gateway_manager, normalize_custom_public_url
from ..services.store import fetch_instance, get_tokens_dict, upsert_settings
from ..services.workflow_inspector import (
    extract_dependencies,
    inspect_dependencies,
    is_api_prompt,
    is_ui_workflow,
)

workflows_router = APIRouter(prefix="/api/workflows", tags=["workflows"])
gateway_admin_router = APIRouter(prefix="/api/gateway", tags=["gateway-admin"])

MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class WorkflowPayload(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(default="", max_length=64)
    category: str = Field(default="文生图", max_length=40)
    description: str = Field(default="", max_length=800)
    gpu_tier: str = Field(default="T4 / L4", max_length=40)
    cover_url: str = ""
    deps: dict[str, Any] = Field(default_factory=dict)
    workflow: dict[str, Any] = Field(default_factory=dict)
    prompt: dict[str, Any] = Field(default_factory=dict)


class InspectRequest(BaseModel):
    workflow_id: str | None = None
    prompt: dict[str, Any] | None = None
    workflow: dict[str, Any] | None = None
    declared_deps: dict[str, Any] | None = None
    instance_id: str | None = None
    lookup_registry: bool = True


class InstallDepsRequest(BaseModel):
    instance_id: str | None = None
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    models: list[dict[str, Any]] = Field(default_factory=list)
    auto_restart_comfy: bool = True


class CreateKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    rate_limit_rpm: int = Field(default=60, ge=1, le=6000)


class ToggleKeyRequest(BaseModel):
    enabled: bool


class GatewayConfigRequest(BaseModel):
    comfy_auto_wake: bool | None = None
    api_bind_lan: bool | None = None
    api_require_key_local: bool | None = None
    api_tunnel_provider: str | None = None
    api_custom_public_url: str | None = None
    api_tunnel_autostart: bool | None = None
    cloudflared_tunnel_token: str | None = None
    api_webhook_secret: str | None = None


class TunnelStartRequest(BaseModel):
    provider: str | None = None


def _ensure_unique_slug(desired: str, *, exclude_id: str = "") -> str:
    base = normalize_slug(desired, f"wf-{uuid4().hex[:6]}")
    cand = base
    idx = 2
    with get_conn() as conn:
        while True:
            row = conn.execute(
                "SELECT id FROM hub_apps WHERE slug = ? AND id != ? LIMIT 1",
                (cand, exclude_id),
            ).fetchone()
            if not row:
                return cand
            cand = f"{base[:56]}-{idx}"
            idx += 1


def _safe_file_slug(name: str, suffix: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (name or "workflow").strip()).strip(" ._") or "workflow"
    return f"{cleaned[:60]}{suffix}"


def _create_workflow_row(payload: WorkflowPayload) -> dict[str, Any]:
    wf_id = f"wf-{uuid4().hex[:10]}"
    slug = _ensure_unique_slug(payload.slug or payload.name)
    ts = now_iso()
    deps = dict(payload.deps or {})
    if not deps.get("models") and (payload.prompt or payload.workflow):
        extracted = extract_dependencies(
            prompt=payload.prompt or None,
            workflow=payload.workflow or None,
            declared_deps=deps,
        )
        deps.setdefault("nodes", extracted.get("declared_nodes") or [])
        deps["models"] = [
            {
                "filename": m["filename"],
                "category": m["category"],
                "url": m.get("url") or "",
                "size_hint": m.get("size_hint") or "",
            }
            for m in extracted.get("models") or []
        ]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO hub_apps (
                id, slug, name, category, description, gpu_tier, cover_asset, cover_url, is_builtin,
                inputs_json, outputs_json, deps_json, workflow_json, prompt_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, '', ?, 0, '[]', '[]', ?, ?, ?, ?, ?)
            """,
            (
                wf_id,
                slug,
                payload.name.strip(),
                (payload.category or "文生图").strip(),
                payload.description.strip(),
                (payload.gpu_tier or "T4 / L4").strip(),
                payload.cover_url.strip(),
                json.dumps(deps, ensure_ascii=False),
                json.dumps(payload.workflow, ensure_ascii=False),
                json.dumps(payload.prompt, ensure_ascii=False),
                ts,
                ts,
            ),
        )
    return fetch_workflow(wf_id, include_graphs=True)


def _parse_workflow_bytes(data: bytes, filename: str) -> dict[str, Any]:
    stem = os.path.splitext(os.path.basename(filename or "workflow"))[0]
    low = (filename or "").lower()

    if data.startswith(b"\x89PNG\r\n\x1a\n") or low.endswith(".png"):
        wf, pr = extract_png_comfy_metadata(data)
        if not wf and not pr:
            raise HTTPException(422, "该 PNG 未包含 ComfyUI 工作流元数据 (workflow / prompt)")
        deps_raw = extract_dependencies(prompt=pr, workflow=wf)
        return {
            "source_kind": "png",
            "draft": {
                "name": stem or "PNG 导入工作流",
                "slug": normalize_slug(stem, "png-workflow"),
                "category": "文生图",
                "description": f"从 PNG 成图 ({os.path.basename(filename)}) 自动解析",
                "gpu_tier": "T4 / L4",
                "deps": {"nodes": deps_raw["declared_nodes"], "models": deps_raw["models"]},
                "workflow": wf or {},
                "prompt": pr or {},
                "override_fields": describe_overridable_fields(pr) if pr else [],
            },
        }

    try:
        obj = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(422, f"无法解析 JSON：{exc}") from exc
    if not isinstance(obj, dict):
        raise HTTPException(422, "JSON 根节点必须是对象")

    # Bundle containing both workflow + prompt (also supports importing older .csapp.json cleanly)
    if ("prompt" in obj or "workflow" in obj) and (
        isinstance(obj.get("prompt"), dict) or isinstance(obj.get("workflow"), dict)
    ):
        pr = obj.get("prompt") if isinstance(obj.get("prompt"), dict) else {}
        wf = obj.get("workflow") if isinstance(obj.get("workflow"), dict) else {}
        deps_decl = obj.get("deps") if isinstance(obj.get("deps"), dict) else {}
        deps_raw = extract_dependencies(prompt=pr or None, workflow=wf or None, declared_deps=deps_decl)
        name = str(obj.get("name") or stem or "导入工作流")[:120]
        return {
            "source_kind": "bundle",
            "draft": {
                "name": name,
                "slug": normalize_slug(str(obj.get("slug") or name), "workflow"),
                "category": str(obj.get("category") or "文生图")[:40],
                "description": str(obj.get("description") or "")[:800],
                "gpu_tier": str(obj.get("gpu_tier") or "T4 / L4")[:40],
                "deps": {"nodes": deps_decl.get("nodes") or deps_raw["declared_nodes"], "models": deps_raw["models"]},
                "workflow": wf,
                "prompt": pr,
                "override_fields": describe_overridable_fields(pr) if pr else [],
            },
        }

    if is_api_prompt(obj):
        deps_raw = extract_dependencies(prompt=obj)
        return {
            "source_kind": "api_prompt",
            "draft": {
                "name": stem or "ComfyUI API 工作流",
                "slug": normalize_slug(stem, "api-workflow"),
                "category": "文生图",
                "description": "ComfyUI API Prompt JSON（可直接通过 /v1/workflows/{slug}/run 调用）",
                "gpu_tier": "T4 / L4",
                "deps": {"nodes": [], "models": deps_raw["models"]},
                "workflow": {},
                "prompt": obj,
                "override_fields": describe_overridable_fields(obj),
            },
        }

    if is_ui_workflow(obj):
        deps_raw = extract_dependencies(workflow=obj)
        return {
            "source_kind": "ui_workflow",
            "draft": {
                "name": stem or "ComfyUI 画布工作流",
                "slug": normalize_slug(stem, "ui-workflow"),
                "category": "文生图",
                "description": "UI 画布工作流：在 ComfyUI 中打开后点击「存为 API 工作流」即可开启 /v1 接口调用。",
                "gpu_tier": "T4 / L4",
                "deps": {"nodes": [], "models": deps_raw["models"]},
                "workflow": obj,
                "prompt": {},
                "override_fields": [],
            },
        }

    raise HTTPException(422, "未识别格式：请上传 ComfyUI workflow/prompt `.json` 或含工作流的 `.png`")


def _resolve_active_instance(instance_id: str | None) -> tuple[dict[str, Any] | None, str]:
    up, bound_id = proxy_manager.get_upstream()
    target_id = instance_id or bound_id or lifecycle.status().get("instance_id") or ""
    inst = fetch_instance(target_id) if target_id else None
    if not up and inst:
        m = inst.get("last_metrics") or {}
        up = ((m.get("comfyui") or {}).get("public_url") or inst.get("comfy_url") or "").strip().rstrip("/")
    return inst, up


# ---------------------------------------------------------------------------
# /api/workflows/*
# ---------------------------------------------------------------------------


@workflows_router.get("")
def api_list_workflows(
    category: str = Query(default=""),
    q: str = Query(default=""),
    include_graphs: bool = Query(default=False),
) -> list[dict[str, Any]]:
    return list_workflows(category=category, q=q, include_graphs=include_graphs)


@workflows_router.post("")
def api_create_workflow(body: WorkflowPayload) -> dict[str, Any]:
    return _create_workflow_row(body)


@workflows_router.post("/import")
async def api_import_workflow(
    request: Request,
    save_query: bool = Query(default=True, alias="save"),
    filename: str = Query(default=""),
) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        raise HTTPException(400, "请上传工作流文件")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "文件过大（上限 100 MB）")
    ct = request.headers.get("content-type", "")
    should_save = bool(save_query)
    if "multipart/form-data" in ct.lower():
        data, fname, _, fields = parse_multipart_or_raw(raw, ct, default_filename=filename or "workflow.json")
        if not data:
            raise HTTPException(400, "上传文件为空")
        if "save" in fields:
            should_save = fields["save"].strip().lower() in ("1", "true", "yes")
        parsed = _parse_workflow_bytes(data, fname)
    else:
        hdr_name = unquote(request.headers.get("x-filename", "")).strip()
        parsed = _parse_workflow_bytes(raw, filename or hdr_name or "workflow.json")

    draft = parsed["draft"]
    if should_save:
        created = _create_workflow_row(
            WorkflowPayload(
                name=draft["name"],
                slug=draft["slug"],
                category=draft["category"],
                description=draft["description"],
                gpu_tier=draft["gpu_tier"],
                deps=draft["deps"],
                workflow=draft["workflow"],
                prompt=draft["prompt"],
            )
        )
        return {"source_kind": parsed["source_kind"], "saved": True, "workflow": created, "draft": draft}
    return {"source_kind": parsed["source_kind"], "saved": False, "draft": draft}


@workflows_router.post("/inspect")
async def api_inspect_workflow_deps(body: InspectRequest) -> dict[str, Any]:
    prompt = body.prompt
    workflow = body.workflow
    declared_deps = body.declared_deps
    if body.workflow_id:
        wf_rec = fetch_workflow(body.workflow_id, include_graphs=True)
        prompt = prompt or wf_rec.get("prompt") or None
        workflow = workflow or wf_rec.get("workflow") or None
        declared_deps = declared_deps or wf_rec.get("deps") or None

    inst, upstream = _resolve_active_instance(body.instance_id)
    agent_models: list[dict[str, Any]] | None = None
    if inst and inst.get("agent_url") and inst.get("agent_token"):
        try:
            ac = AgentClient(inst["agent_url"], inst["agent_token"])
            res = await ac.list_models()
            items = res.get("models") if isinstance(res, dict) else res
            if isinstance(items, list):
                agent_models = items
        except Exception:
            agent_models = None

    report = await inspect_dependencies(
        prompt=prompt,
        workflow=workflow,
        declared_deps=declared_deps,
        upstream_url=upstream,
        agent_models=agent_models,
        lookup_registry=body.lookup_registry,
    )
    report["instance_id"] = inst["id"] if inst else ""
    report["upstream_bound"] = bool(upstream)
    return report


@workflows_router.post("/install-deps")
async def api_install_workflow_deps(body: InstallDepsRequest) -> dict[str, Any]:
    inst, _ = _resolve_active_instance(body.instance_id)
    if not inst or not inst.get("agent_url") or not inst.get("agent_token"):
        raise HTTPException(409, "当前没有在线的 Colab 实例，请先唤醒云端算力")

    ac = AgentClient(inst["agent_url"], inst["agent_token"])
    nodes_synced = 0
    drive_pulled: list[str] = []
    download_queued = 0
    skipped_models: list[str] = []
    restarted = False

    try:
        valid_nodes = [
            {
                "name": str(n.get("name") or "").strip()
                or str(n["repo_url"]).rstrip("/").split("/")[-1].removesuffix(".git"),
                "repo_url": str(n["repo_url"]).strip(),
                "branch": str(n.get("branch") or "").strip(),
                "enabled": True,
            }
            for n in body.nodes
            if isinstance(n, dict) and str(n.get("repo_url") or "").strip()
        ]
        if valid_nodes:
            await ac.sync_nodes(valid_nodes)
            nodes_synced = len(valid_nodes)

        direct_items: list[dict[str, Any]] = []
        access_token = ""
        for m in body.models:
            if not isinstance(m, dict):
                continue
            fn = str(m.get("filename") or "").strip()
            cat = str(m.get("category") or m.get("model_type") or "checkpoints").strip()
            drive_fid = str(m.get("drive_file_id") or "").strip()
            url = str(m.get("url") or "").strip()
            if not fn:
                continue
            if drive_fid:
                try:
                    if not access_token:
                        tok = await run_in_threadpool(drive_cache.get_short_lived_access_token)
                        access_token = tok["access_token"]
                    await ac.pull_drive_model(drive_fid, cat, fn, access_token)
                    drive_pulled.append(fn)
                    continue
                except Exception:
                    pass
            if url:
                direct_items.append(
                    {
                        "name": fn,
                        "filename": fn,
                        "url": url,
                        "model_type": cat,
                        "storage_strategy": "local_ssd",
                        "engine": "auto",
                        "enabled": True,
                    }
                )
            else:
                skipped_models.append(fn)

        if direct_items:
            await ac.enqueue_downloads(direct_items, get_tokens_dict())
            download_queued = len(direct_items)

        if body.auto_restart_comfy and nodes_synced > 0:
            try:
                await ac.request("POST", "/comfy/restart", {})
                restarted = True
            except Exception:
                pass
    except AgentClientError as exc:
        raise HTTPException(exc.status_code or 502, str(exc)) from exc

    return {
        "ok": True,
        "nodes_synced": nodes_synced,
        "drive_pulled": drive_pulled,
        "download_queued": download_queued,
        "skipped_models": skipped_models,
        "comfy_restarted": restarted,
    }


@workflows_router.get("/{id_or_slug}")
def api_get_workflow(id_or_slug: str) -> dict[str, Any]:
    return fetch_workflow(id_or_slug, include_graphs=True)


@workflows_router.put("/{id_or_slug}")
def api_update_workflow(id_or_slug: str, body: WorkflowPayload) -> dict[str, Any]:
    existing = fetch_workflow(id_or_slug, include_graphs=False)
    slug = _ensure_unique_slug(body.slug or existing["slug"] or body.name, exclude_id=existing["id"])
    ts = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE hub_apps SET
                slug=?, name=?, category=?, description=?, gpu_tier=?, cover_url=?,
                deps_json=?, workflow_json=?, prompt_json=?, updated_at=?
            WHERE id=?
            """,
            (
                slug,
                body.name.strip(),
                (body.category or "文生图").strip(),
                body.description.strip(),
                (body.gpu_tier or "T4 / L4").strip(),
                body.cover_url.strip(),
                json.dumps(body.deps, ensure_ascii=False),
                json.dumps(body.workflow, ensure_ascii=False),
                json.dumps(body.prompt, ensure_ascii=False),
                ts,
                existing["id"],
            ),
        )
    return fetch_workflow(existing["id"], include_graphs=True)


@workflows_router.delete("/{id_or_slug}")
def api_delete_workflow(id_or_slug: str) -> dict[str, Any]:
    existing = fetch_workflow(id_or_slug, include_graphs=False)
    if existing["is_builtin"]:
        raise HTTPException(400, "内置工作流不可删除，可点击「复制」后自由修改")
    with get_conn() as conn:
        conn.execute("DELETE FROM hub_apps WHERE id=?", (existing["id"],))
    return {"deleted": True, "id": existing["id"]}


@workflows_router.post("/{id_or_slug}/clone")
def api_clone_workflow(id_or_slug: str) -> dict[str, Any]:
    src = fetch_workflow(id_or_slug, include_graphs=True)
    return _create_workflow_row(
        WorkflowPayload(
            name=f"{src['name']} (副本)"[:120],
            slug=f"{src['slug']}-copy",
            category=src["category"],
            description=src["description"],
            gpu_tier=src["gpu_tier"],
            cover_url=src["cover_url"],
            deps=src["deps"],
            workflow=src["workflow"],
            prompt=src["prompt"],
        )
    )


@workflows_router.get("/{id_or_slug}/export")
def api_export_workflow(
    id_or_slug: str,
    fmt: str = Query(default="prompt", pattern="^(prompt|workflow|bundle)$"),
) -> JSONResponse:
    """Export standard ComfyUI API `prompt.json`, UI `workflow.json`, or dual `bundle.json`."""
    wf = fetch_workflow(id_or_slug, include_graphs=True)
    if fmt == "workflow":
        if not wf["has_workflow"]:
            raise HTTPException(404, "该工作流暂无 UI workflow JSON")
        content: Any = wf["workflow"]
        fname = _safe_file_slug(wf["slug"], ".workflow.json")
    elif fmt == "prompt":
        if not wf["has_prompt"]:
            raise HTTPException(404, "该工作流暂无 API prompt JSON")
        content = wf["prompt"]
        fname = _safe_file_slug(wf["slug"], ".api.json")
    else:
        content = {
            "name": wf["name"],
            "slug": wf["slug"],
            "category": wf["category"],
            "description": wf["description"],
            "gpu_tier": wf["gpu_tier"],
            "deps": wf["deps"],
            "workflow": wf["workflow"],
            "prompt": wf["prompt"],
        }
        fname = _safe_file_slug(wf["slug"], ".json")
    encoded = quote(fname)
    return JSONResponse(
        content=content,
        headers={
            "Content-Disposition": f"attachment; filename=\"workflow.json\"; filename*=UTF-8''{encoded}",
        },
    )


# ---------------------------------------------------------------------------
# /api/gateway/*  (Local Admin Only — NEVER mounted on :8788 public gateway!)
# ---------------------------------------------------------------------------


@gateway_admin_router.get("/status")
def api_gateway_status() -> dict[str, Any]:
    st = gateway_manager.status()
    st["keys_count"] = len([k for k in list_api_keys() if k["enabled"]])
    st["comfy_proxy"] = proxy_manager.status()
    return st


@gateway_admin_router.post("/config")
def api_gateway_config(body: GatewayConfigRequest) -> dict[str, Any]:
    updates: dict[str, str] = {}
    restart_gw = False
    if body.comfy_auto_wake is not None:
        updates["comfy_auto_wake"] = "1" if body.comfy_auto_wake else "0"
    if body.api_require_key_local is not None:
        updates["api_require_key_local"] = "1" if body.api_require_key_local else "0"
    if body.api_tunnel_provider is not None and body.api_tunnel_provider in (
        "cloudflared",
        "cloudflared_token",
        "ngrok",
    ):
        updates["api_tunnel_provider"] = body.api_tunnel_provider
    if body.api_custom_public_url is not None:
        try:
            updates["api_custom_public_url"] = normalize_custom_public_url(body.api_custom_public_url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if body.api_tunnel_autostart is not None:
        updates["api_tunnel_autostart"] = "1" if body.api_tunnel_autostart else "0"
    if body.api_bind_lan is not None:
        updates["api_bind_lan"] = "1" if body.api_bind_lan else "0"
        restart_gw = True
    if updates:
        upsert_settings(updates)
    if body.cloudflared_tunnel_token is not None:
        upsert_settings({"cloudflared_tunnel_token": body.cloudflared_tunnel_token.strip()}, is_secret=True)
    if body.api_webhook_secret is not None:
        set_webhook_secret(body.api_webhook_secret)
    if restart_gw:
        gateway_manager.start(bind_lan=body.api_bind_lan)
    return api_gateway_status()


@gateway_admin_router.post("/webhook-secret/rotate")
def api_rotate_webhook_secret() -> dict[str, Any]:
    res = rotate_webhook_secret()
    res["gateway"] = api_gateway_status()
    return res


@gateway_admin_router.get("/jobs")
def api_gateway_list_jobs(
    workflow_id: str = Query(default=""),
    state: str = Query(default=""),
    limit: int = Query(default=30, ge=1, le=200),
) -> dict[str, Any]:
    return {
        "items": list_jobs(workflow_id=workflow_id, state=state, limit=limit, base_url=""),
    }


@gateway_admin_router.post("/jobs/{job_id}/cancel")
def api_gateway_cancel_job(job_id: str) -> dict[str, Any]:
    return cancel_job(job_id)


@gateway_admin_router.post("/jobs/{job_id}/retry")
async def api_gateway_retry_job(job_id: str, auto_wake: bool = Query(default=True)) -> dict[str, Any]:
    new_job = await run_in_threadpool(
        retry_job,
        job_id,
        base_url="",
        auto_wake=auto_wake,
        api_key_name="本地控制台",
    )
    new_job.pop("idempotency_replayed", None)
    return new_job


@gateway_admin_router.delete("/jobs/finished")
def api_gateway_clear_finished_jobs() -> dict[str, Any]:
    return clear_finished_jobs()


@gateway_admin_router.post("/tunnel/start")
def api_gateway_tunnel_start(body: TunnelStartRequest | None = None) -> dict[str, Any]:
    try:
        gateway_manager.start_tunnel(provider=body.provider if body else None)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return api_gateway_status()


@gateway_admin_router.post("/tunnel/stop")
def api_gateway_tunnel_stop() -> dict[str, Any]:
    gateway_manager.stop_tunnel()
    return api_gateway_status()


@gateway_admin_router.get("/keys")
def api_list_keys() -> list[dict[str, Any]]:
    return list_api_keys()


@gateway_admin_router.post("/keys")
def api_create_key(body: CreateKeyRequest) -> dict[str, Any]:
    return create_api_key(body.name, rate_limit_rpm=body.rate_limit_rpm)


@gateway_admin_router.post("/keys/{key_id}/toggle")
def api_toggle_key(key_id: str, body: ToggleKeyRequest) -> dict[str, Any]:
    return toggle_api_key(key_id, body.enabled)


@gateway_admin_router.delete("/keys/{key_id}")
def api_delete_key(key_id: str) -> dict[str, Any]:
    return delete_api_key(key_id)
