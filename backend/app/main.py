from __future__ import annotations

from contextlib import asynccontextmanager
import os
import sys
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import FRONTEND_DIST, PROJECT_ROOT
from .db import init_db
from .routers import (
    comfy,
    desktop,
    downloads,
    drive,
    gallery,
    gateway_v1,
    instances,
    llamacpp,
    mcp_runtimes,
    notebook,
    presets,
    registry,
    remote_assets,
    runner,
    secrets,
    watchdog,
    workflows,
)
from .seed import seed_missing_builtin_presets, seed_presets_if_empty
from .services.comfy_proxy import proxy_manager
from .services.hub_seed import seed_builtin_workflows
from .services.public_tunnel import gateway_manager

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from colab_mcp.colab_client import ColabMcpError


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_presets_if_empty()
    seed_missing_builtin_presets()
    seed_builtin_workflows()
    disable_proxy = (
        os.environ.get("COLABSTUDIO_DISABLE_PROXY_SERVER") == "1"
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
    )
    if not disable_proxy:
        proxy_manager.start()
        gateway_manager.start()
        gateway_manager.maybe_autostart_tunnel()
    try:
        yield
    finally:
        if not disable_proxy:
            gateway_manager.stop(stop_tunnel=True)
            proxy_manager.stop()


app = FastAPI(title="ColabStudio", version="2.0.0", lifespan=lifespan)

app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def local_browser_origin(request: Request, call_next):
    from urllib.parse import urlsplit

    allowed_hosts = {"localhost", "127.0.0.1", "::1"}
    raw_host = (request.headers.get("host") or "").strip()
    if raw_host:
        parsed_host = (urlsplit(f"//{raw_host}").hostname or "").lower()
        is_testclient = (
            parsed_host == "testserver"
            and request.client is not None
            and request.client.host == "testclient"
        )
        if parsed_host not in allowed_hosts and not is_testclient:
            return JSONResponse({"detail": "只接受本机 Host 访问"}, status_code=403)

    origin = request.headers.get("origin")
    if request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
        if (urlsplit(origin).hostname or "").lower() not in allowed_hosts:
            return JSONResponse({"detail": "只接受本机界面发起的操作"}, status_code=403)
    return await call_next(request)


@app.exception_handler(ColabMcpError)
def handle_colab_mcp_error(_request: Any, exc: ColabMcpError) -> JSONResponse:
    code = exc.status_code if exc.status_code and 400 <= exc.status_code < 600 else 502
    return JSONResponse(status_code=code, content={"detail": str(exc)})


app.include_router(presets.router)
app.include_router(instances.router)
app.include_router(mcp_runtimes.router)
app.include_router(notebook.router)
app.include_router(downloads.router)
app.include_router(comfy.router)
app.include_router(llamacpp.router)
app.include_router(remote_assets.router)
app.include_router(registry.router)
app.include_router(watchdog.router)
app.include_router(secrets.router)
app.include_router(drive.router)
app.include_router(drive.oauth_router)
app.include_router(desktop.router)
app.include_router(runner.router)
app.include_router(workflows.workflows_router)
app.include_router(workflows.gateway_admin_router)
app.include_router(gateway_v1.router)
app.include_router(gallery.router)


@app.get("/api/health")
def api_health() -> dict[str, str]:
    return {"status": "ok", "service": "colabstudio"}


if FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith(("api/", "v1/")) or full_path in ("api", "v1"):
            raise HTTPException(status_code=404, detail="API route not found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_relative_to(FRONTEND_DIST.resolve()) and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
