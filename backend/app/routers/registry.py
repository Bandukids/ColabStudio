from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
import httpx
from starlette.concurrency import run_in_threadpool

from ..services.registry_service import list_hf_repo_files, search_hf_models, search_node_registry

router = APIRouter(prefix="/api", tags=["registry"])


@router.get("/hf/search")
async def hf_search(q: str = "", app: str = "", limit: int = 15) -> dict[str, object]:
    try:
        return await run_in_threadpool(search_hf_models, q, app, limit)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"HuggingFace 搜索失败: {exc}") from exc


@router.get("/hf/repo-files")
async def hf_repo_files(repo_id: str = Query(...)) -> dict[str, object]:
    try:
        return await run_in_threadpool(list_hf_repo_files, repo_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"获取仓库文件列表失败: {exc}") from exc


@router.get("/nodes/registry")
async def node_registry(q: str = "", limit: int = 40) -> dict[str, object]:
    try:
        return await run_in_threadpool(search_node_registry, q, limit)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"获取官方节点索引失败: {exc}") from exc
