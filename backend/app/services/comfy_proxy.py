"""Dedicated root-path reverse proxy (default http://127.0.0.1:8188) for native ComfyUI.

Why a dedicated local port instead of /comfy/ subpath?
Many third-party ComfyUI custom nodes (rgthree, Impact Pack, VHS, Manager) hardcode root-relative
paths like `fetch('/api/...')`, `new WebSocket('/ws')`, and `/extensions/...`. Binding a dedicated
local root port eliminates all subpath rewriting bugs and also lets external tools (Krita AI / PS)
point straight at 127.0.0.1:8188 transparently.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
import httpx
import uvicorn
import websockets

from .. import config
from .gallery_store import save_gallery_item
from .store import get_setting_value

_HAS_H2 = importlib.util.find_spec("h2") is not None
_HASHED_ASSET_RE = re.compile(
    r"^assets/.+[-_.][a-z0-9_-]{6,}\.(js|mjs|css|woff2?|ttf|eot|svg|png|webp|ico|wasm)$",
    re.IGNORECASE,
)
_VIEW_CACHE_TTL_SEC = 120.0
_DISK_CACHE_MAX_BYTES = 192 * 1024 * 1024
_DISK_CACHE_MAX_ITEM_BYTES = 20 * 1024 * 1024

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "x-frame-options",
    "content-security-policy",
    "content-security-policy-report-only",
}

BRIDGE_JS = r"""
(function () {
  if (window.__COLABSTUDIO_BRIDGE__) return;
  window.__COLABSTUDIO_BRIDGE__ = true;

  function isLocalOrigin(origin) {
    try {
      const u = new URL(origin);
      return (u.protocol === "http:" || u.protocol === "https:") &&
        (u.hostname === "127.0.0.1" || u.hostname === "localhost" || u.hostname === "[::1]");
    } catch (_) {
      return false;
    }
  }

  function getComfyAppSync() {
    if (window.comfyAPI && window.comfyAPI.app && window.comfyAPI.app.app) {
      return window.comfyAPI.app.app;
    }
    if (window.app && typeof window.app.graphToPrompt === "function") {
      return window.app;
    }
    return null;
  }

  async function resolveComfyApp() {
    const direct = getComfyAppSync();
    if (direct) return direct;
    // Wait briefly if ComfyUI frontend v1.61+ is finishing module evaluation
    if (window.comfyAPI && window.comfyAPI.app) {
      try {
        const mod = await Promise.race([
          import("/scripts/app.js"),
          new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), 2000)),
        ]);
        if (mod && mod.app) return mod.app;
      } catch (_) {}
    }
    return getComfyAppSync();
  }

  window.addEventListener("message", async function (evt) {
    if (!isLocalOrigin(evt.origin)) return;
    const msg = evt.data;
    if (!msg || typeof msg !== "object" || !msg.type) return;
    const reply = function (payload) {
      if (evt.source && typeof evt.source.postMessage === "function") {
        evt.source.postMessage({ ...payload, requestId: msg.requestId }, evt.origin);
      }
    };
    try {
      if (msg.type === "CS_PING") {
        const app = await resolveComfyApp();
        reply({ type: "CS_PONG", ready: Boolean(app) });
      } else if (msg.type === "CS_EXPORT_GRAPH") {
        const app = await resolveComfyApp();
        if (!app || typeof app.graphToPrompt !== "function") {
          reply({ type: "CS_GRAPH_EXPORTED", ok: false, error: "ComfyUI 尚未完成前端初始化，请稍候 2 秒重试" });
          return;
        }
        const res = await app.graphToPrompt();
        reply({
          type: "CS_GRAPH_EXPORTED",
          ok: true,
          workflow: res.workflow || (app.graph ? app.graph.serialize() : {}),
          prompt: res.output || {},
        });
      } else if (msg.type === "CS_LOAD_WORKFLOW") {
        const app = await resolveComfyApp();
        if (!app || typeof app.loadGraphData !== "function") {
          reply({ type: "CS_WORKFLOW_LOADED", ok: false, error: "ComfyUI 前端尚未就绪" });
          return;
        }
        await app.loadGraphData(msg.workflow, true, true);
        reply({ type: "CS_WORKFLOW_LOADED", ok: true });
      } else if (msg.type === "CS_QUEUE_PROMPT") {
        const app = await resolveComfyApp();
        if (app && typeof app.queuePrompt === "function") {
          await app.queuePrompt(0, msg.batchCount || 1);
          reply({ type: "CS_PROMPT_QUEUED", ok: true });
        }
      }
    } catch (err) {
      reply({ type: msg.type + "_ERROR", ok: false, error: String(err && err.message ? err.message : err) });
    }
  });

  if (window.parent && window.parent !== window) {
    try {
      window.parent.postMessage({ type: "CS_BRIDGE_READY" }, "*");
    } catch (_) {}
    var _csPollCount = 0;
    var _csReadySince = 0;
    var _csTimer = setInterval(function () {
      _csPollCount++;
      var a = getComfyAppSync();
      if (a && typeof a.graphToPrompt === "function" && typeof a.loadGraphData === "function" && a.graph) {
        var hasNodes = Boolean(a.graph._nodes && a.graph._nodes.length > 0);
        if (!_csReadySince) _csReadySince = Date.now();
        // Wait briefly until ComfyUI finishes mounting its initial default graph (or 600ms after app appears)
        if (hasNodes || Date.now() - _csReadySince >= 600) {
          clearInterval(_csTimer);
          setTimeout(function () {
            try {
              window.parent.postMessage({ type: "CS_APP_READY" }, "*");
            } catch (_) {}
          }, 100);
        }
      } else if (_csPollCount > 1500) {
        clearInterval(_csTimer);
      }
    }, 100);
  }
})();
""".strip()

WAITING_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>ColabStudio · ComfyUI 待命中</title>
<style>
  html, body { height: 100%; margin: 0; font-family: "Microsoft YaHei UI", "PingFang SC", system-ui, sans-serif;
    background: #f4f5ef; color: #19211d; display: grid; place-items: center; }
  .box { text-align: center; padding: 32px 36px; border-radius: 18px; background: #fff;
    border: 1px solid #dfe4da; box-shadow: 0 12px 32px rgba(20, 42, 30, 0.06); max-width: 420px; }
  h2 { margin: 0 0 8px; font-size: 18px; }
  p { margin: 0; font-size: 13px; color: #5b6861; line-height: 1.6; }
</style>
</head>
<body>
  <div class="box">
    <h2>云端 ComfyUI 尚未连接</h2>
    <p>请在 ColabStudio 主界面启动云端算力后自动接入本地反代端口。</p>
  </div>
</body>
</html>"""


class ComfyProxyManager:
    """Tracks the bound remote ComfyUI URL, live denoising progress, prompt metadata, and proxy server."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._upstream_url: str = ""
        self._instance_id: str = ""
        self._port: int = 8188
        self._running: bool = False
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._submitted_prompts: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._captured_keys: OrderedDict[str, float] = OrderedDict()
        self._live_progress: dict[str, Any] = {
            "executing": False,
            "prompt_id": "",
            "node": "",
            "value": 0,
            "max": 0,
            "updated_at": 0.0,
        }
        self._ws_connected_clients: int = 0
        self._prompt_done_events: dict[str, threading.Event] = {}
        # In-memory LRU cache for static ComfyUI frontend assets (hashed /assets/*, fonts, icons, extensions)
        self._asset_cache: OrderedDict[str, tuple[int, dict[str, str], bytes]] = OrderedDict()
        self._asset_cache_bytes: int = 0
        self._asset_cache_max_bytes: int = 160 * 1024 * 1024
        # Short-lived LRU cache for /view media already fetched by WS auto-capture (avoids double cross-ocean download)
        self._view_cache: OrderedDict[str, tuple[float, str, bytes]] = OrderedDict()
        self._view_cache_bytes: int = 0
        self._view_cache_max_bytes: int = 64 * 1024 * 1024
        self._disk_evict_counter: int = 0
        self._app: FastAPI = create_proxy_app(self)

    @property
    def app(self) -> FastAPI:
        return self._app

    @property
    def port(self) -> int:
        with self._lock:
            return self._port

    @property
    def local_url(self) -> str:
        with self._lock:
            return f"http://127.0.0.1:{self._port}"

    def set_upstream(self, url: str, instance_id: str = "") -> None:
        clean = (url or "").strip().rstrip("/")
        with self._lock:
            changed = clean != self._upstream_url
            self._upstream_url = clean
            self._instance_id = instance_id if clean else ""
            if changed:
                # Keep immutable hashed asset entries (keyed by "immutable|...") across Colab restarts!
                kept: OrderedDict[str, tuple[int, dict[str, str], bytes]] = OrderedDict()
                kept_bytes = 0
                for k, v in self._asset_cache.items():
                    if k.startswith("immutable|"):
                        kept[k] = v
                        kept_bytes += len(v[2])
                self._asset_cache = kept
                self._asset_cache_bytes = kept_bytes
                self._view_cache.clear()
                self._view_cache_bytes = 0

    def has_ws_clients(self) -> bool:
        with self._lock:
            return self._ws_connected_clients > 0

    def get_prompt_done_event(self, prompt_id: str) -> threading.Event:
        with self._lock:
            ev = self._prompt_done_events.get(prompt_id)
            if ev is None:
                ev = threading.Event()
                self._prompt_done_events[prompt_id] = ev
            return ev

    def notify_prompt_done(self, prompt_id: str) -> None:
        if not prompt_id:
            return
        with self._lock:
            ev = self._prompt_done_events.get(prompt_id)
            if ev is not None:
                ev.set()

    def clear_prompt_done_event(self, prompt_id: str) -> None:
        with self._lock:
            self._prompt_done_events.pop(prompt_id, None)

    def _disk_cache_dir(self) -> Path:
        return config.DATA_DIR / "proxy_asset_cache"

    def _disk_cache_paths(self, full_path: str) -> tuple[Path, Path]:
        digest = hashlib.sha256(full_path.encode("utf-8")).hexdigest()
        root = self._disk_cache_dir()
        return root / f"{digest}.bin", root / f"{digest}.meta"

    def get_disk_cached_asset(self, full_path: str) -> tuple[int, dict[str, str], bytes] | None:
        try:
            bin_p, meta_p = self._disk_cache_paths(full_path)
            if not (bin_p.is_file() and meta_p.is_file()):
                return None
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            if meta.get("path") != full_path:
                return None
            data = bin_p.read_bytes()
            if not data:
                return None
            try:
                os.utime(bin_p, None)
            except OSError:
                pass
            return int(meta.get("status") or 200), dict(meta.get("headers") or {}), data
        except Exception:
            return None

    def put_disk_cached_asset(self, full_path: str, status: int, headers: dict[str, str], data: bytes) -> None:
        sz = len(data)
        if status != 200 or sz == 0 or sz > _DISK_CACHE_MAX_ITEM_BYTES:
            return
        try:
            root = self._disk_cache_dir()
            root.mkdir(parents=True, exist_ok=True)
            bin_p, meta_p = self._disk_cache_paths(full_path)
            if bin_p.is_file() and meta_p.is_file() and bin_p.stat().st_size == sz:
                return
            tok = uuid4().hex[:8]
            tmp_bin = bin_p.with_name(f"{bin_p.name}.{tok}.tmp")
            tmp_meta = meta_p.with_name(f"{meta_p.name}.{tok}.tmp")
            try:
                tmp_bin.write_bytes(data)
                tmp_meta.write_text(
                    json.dumps({"path": full_path, "status": status, "headers": headers}, ensure_ascii=False),
                    encoding="utf-8",
                )
                os.replace(tmp_bin, bin_p)
                os.replace(tmp_meta, meta_p)
            finally:
                tmp_bin.unlink(missing_ok=True)
                tmp_meta.unlink(missing_ok=True)
            self._disk_evict_counter += 1
            if self._disk_evict_counter % 24 == 0:
                self._evict_disk_cache_if_needed(root)
        except Exception:
            pass

    def _evict_disk_cache_if_needed(self, root: Path) -> None:
        try:
            entries: list[tuple[float, int, Path]] = []
            total = 0
            with os.scandir(root) as it:
                for de in it:
                    if de.name.endswith(".bin") and de.is_file():
                        st = de.stat()
                        entries.append((st.st_mtime, st.st_size, Path(de.path)))
                        total += st.st_size
            if total <= _DISK_CACHE_MAX_BYTES:
                return
            entries.sort(key=lambda x: x[0])
            target = int(_DISK_CACHE_MAX_BYTES * 0.8)
            for _mt, sz, bp in entries:
                if total <= target:
                    break
                bp.unlink(missing_ok=True)
                bp.with_suffix(".meta").unlink(missing_ok=True)
                total -= sz
        except OSError:
            pass

    def get_cached_view(self, key: str) -> tuple[str, bytes] | None:
        now = time.monotonic()
        with self._lock:
            hit = self._view_cache.get(key)
            if hit is None:
                return None
            exp, ctype, data = hit
            if now > exp:
                self._view_cache.pop(key, None)
                self._view_cache_bytes -= len(data)
                return None
            self._view_cache.move_to_end(key)
            return ctype, data

    def put_cached_view(self, key: str, ctype: str, data: bytes) -> None:
        sz = len(data)
        if sz == 0 or sz > 24 * 1024 * 1024:
            return
        exp = time.monotonic() + _VIEW_CACHE_TTL_SEC
        with self._lock:
            old = self._view_cache.pop(key, None)
            if old is not None:
                self._view_cache_bytes -= len(old[2])
            while self._view_cache and (self._view_cache_bytes + sz > self._view_cache_max_bytes or len(self._view_cache) >= 32):
                _, evicted = self._view_cache.popitem(last=False)
                self._view_cache_bytes -= len(evicted[2])
            self._view_cache[key] = (exp, ctype, data)
            self._view_cache_bytes += sz

    def get_cached_asset(self, key: str) -> tuple[int, dict[str, str], bytes] | None:
        with self._lock:
            hit = self._asset_cache.get(key)
            if hit is not None:
                self._asset_cache.move_to_end(key)
            return hit

    def put_cached_asset(self, key: str, status: int, headers: dict[str, str], data: bytes) -> None:
        sz = len(data)
        if sz == 0 or sz > 24 * 1024 * 1024:
            return
        with self._lock:
            old = self._asset_cache.pop(key, None)
            if old is not None:
                self._asset_cache_bytes -= len(old[2])
            while self._asset_cache and (self._asset_cache_bytes + sz > self._asset_cache_max_bytes or len(self._asset_cache) >= 512):
                _, evicted = self._asset_cache.popitem(last=False)
                self._asset_cache_bytes -= len(evicted[2])
            self._asset_cache[key] = (status, headers, data)
            self._asset_cache_bytes += sz

    def clear_upstream(self) -> None:
        self.set_upstream("", "")
        with self._lock:
            self._live_progress = {
                "executing": False,
                "prompt_id": "",
                "node": "",
                "value": 0,
                "max": 0,
                "updated_at": time.time(),
            }

    def get_upstream(self) -> tuple[str, str]:
        with self._lock:
            return self._upstream_url, self._instance_id

    def remember_prompt(
        self,
        prompt_id: str,
        prompt: dict[str, Any] | None = None,
        workflow: dict[str, Any] | None = None,
        source: str = "comfy",
        app_id: str = "",
        app_name: str = "",
    ) -> None:
        if not prompt_id:
            return
        with self._lock:
            self._submitted_prompts[prompt_id] = {
                "prompt": prompt,
                "workflow": workflow,
                "source": source,
                "app_id": app_id,
                "app_name": app_name,
            }
            while len(self._submitted_prompts) > 80:
                self._submitted_prompts.popitem(last=False)

    def get_prompt_meta(self, prompt_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._submitted_prompts.get(prompt_id) or {})

    def update_progress(self, patch: dict[str, Any]) -> None:
        with self._lock:
            self._live_progress.update(patch)
            self._live_progress["updated_at"] = time.time()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "port": self._port,
                "local_url": f"http://127.0.0.1:{self._port}",
                "upstream_bound": bool(self._upstream_url),
                "instance_id": self._instance_id,
                "ws_clients": self._ws_connected_clients,
                "live_progress": dict(self._live_progress),
            }

    def mark_captured(self, dedup_key: str) -> bool:
        with self._lock:
            if dedup_key in self._captured_keys:
                return False
            self._captured_keys[dedup_key] = time.time()
            while len(self._captured_keys) > 400:
                self._captured_keys.popitem(last=False)
            return True

    def start(self, preferred_port: int | None = None) -> int:
        if os.environ.get("COLABSTUDIO_DISABLE_PROXY_SERVER") == "1":
            return self._port
        with self._lock:
            if self._running and self._thread and self._thread.is_alive():
                return self._port
            try:
                base = preferred_port or int(get_setting_value("comfy_proxy_port") or 8188)
            except (TypeError, ValueError):
                base = 8188
            chosen = _find_free_port(base, span=12)
            self._port = chosen
            cfg = uvicorn.Config(
                self._app,
                host="127.0.0.1",
                port=chosen,
                log_level="warning",
                access_log=False,
                ws="auto",
            )
            server = uvicorn.Server(cfg)
            server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
            self._server = server
            self._running = True

            def _serve() -> None:
                try:
                    asyncio.run(server.serve())
                finally:
                    with self._lock:
                        self._running = False

            t = threading.Thread(target=_serve, name=f"comfy-proxy-{chosen}", daemon=True)
            t.start()
            self._thread = t
            return chosen

    def stop(self) -> None:
        with self._lock:
            srv = self._server
            t = self._thread
        if srv is not None:
            srv.should_exit = True
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        with self._lock:
            self._running = False
            self._server = None
            self._thread = None


def _find_free_port(start: int, span: int = 12) -> int:
    for cand in range(start, start + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _is_local_host(request_host: str, client_host: str | None) -> bool:
    allowed = {"127.0.0.1", "localhost", "::1"}
    parsed = (urlsplit(f"//{request_host}").hostname or "").lower()
    if parsed in allowed:
        return True
    return parsed == "testserver" and client_host == "testclient"


async def _capture_executed_outputs(
    manager: ComfyProxyManager,
    upstream: str,
    prompt_id: str,
    output: dict[str, Any],
    http_client: httpx.AsyncClient | None = None,
) -> None:
    try:
        if get_setting_value("auto_save_gallery") == "0":
            return
    except Exception:
        pass
    entries: list[dict[str, Any]] = []
    for bucket in ("images", "videos", "gifs"):
        vals = output.get(bucket)
        if isinstance(vals, list):
            for item in vals:
                if isinstance(item, dict) and item.get("filename"):
                    if item.get("type") == "temp":
                        continue
                    entries.append(item)
    if not entries:
        return
    meta = manager.get_prompt_meta(prompt_id)
    # If this run was submitted by api_gateway, it captures outputs with workflow metadata directly.
    if meta.get("source") in ("api", "app"):
        return

    async def _run(client: httpx.AsyncClient) -> None:
        for item in entries:
            fname = str(item.get("filename") or "")
            sub = str(item.get("subfolder") or "")
            ftype = str(item.get("type") or "output")
            dedup = f"{prompt_id}:{ftype}:{sub}:{fname}"
            if not manager.mark_captured(dedup):
                continue
            qs = urlencode({"filename": fname, "subfolder": sub, "type": ftype})
            try:
                resp = await client.get(f"{upstream}/view?{qs}", timeout=90.0)
                if resp.status_code != 200 or not resp.content:
                    continue
                ctype = resp.headers.get("content-type") or "application/octet-stream"
                # Warm /view LRU cache so browser viewing the same output hits localhost memory at 0ms!
                manager.put_cached_view(f"{upstream}|{fname}|{sub}|{ftype}", ctype, resp.content)
                await asyncio.to_thread(
                    save_gallery_item,
                    resp.content,
                    filename=fname,
                    source=meta.get("source") or "comfy",
                    app_id=meta.get("app_id") or "",
                    app_name=meta.get("app_name") or "",
                    prompt_id=prompt_id,
                    workflow=meta.get("workflow"),
                    prompt=meta.get("prompt"),
                )
            except Exception:
                continue

    if http_client is not None and not http_client.is_closed:
        await _run(http_client)
        return
    proxy_url = resolve_httpx_proxy(upstream)
    async with httpx.AsyncClient(proxy=proxy_url, http2=_HAS_H2, timeout=90.0, follow_redirects=True) as client:
        await _run(client)


def _inject_bridge_into_html(raw: bytes) -> bytes:
    tag = '<script src="/__colabstudio_bridge.js" defer></script>'
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    if "/__colabstudio_bridge.js" in text:
        return raw
    idx = text.lower().rfind("</body>")
    if idx != -1:
        text = text[:idx] + tag + text[idx:]
    else:
        text = text + tag
    return text.encode("utf-8")


def _is_immutable_hashed_asset(full_path: str) -> bool:
    return bool(_HASHED_ASSET_RE.match(full_path))


def _is_cacheable_static_path(full_path: str) -> bool:
    low = full_path.lower()
    if low.startswith(("assets/", "fonts/", "lib/", "scripts/", "extensions/")):
        return low.endswith((".js", ".mjs", ".css", ".woff", ".woff2", ".ttf", ".eot", ".svg", ".png", ".webp", ".ico", ".wasm", ".json"))
    if low in ("materialdesignicons.min.css", "favicon.ico") or low.endswith((".woff2", ".woff", ".ttf")):
        return True
    return False


def create_proxy_app(manager: ComfyProxyManager) -> FastAPI:
    proxy_app = FastAPI(title="ColabStudio ComfyUI Proxy", docs_url=None, redoc_url=None)
    # Persistent per-(event_loop, proxy_url) keep-alive pools (HTTP/2 when h2 is installed)
    http_pools: dict[tuple[int, str | None], httpx.AsyncClient] = {}
    inflight_assets: dict[tuple[int, str], asyncio.Future[tuple[int, dict[str, str], bytes]]] = {}

    def _get_http_client(proxy_url: str | None) -> httpx.AsyncClient:
        loop_id = id(asyncio.get_running_loop())
        key = (loop_id, proxy_url)
        client = http_pools.get(key)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                proxy=proxy_url,
                http2=_HAS_H2,
                limits=httpx.Limits(
                    max_connections=64,
                    max_keepalive_connections=32,
                    keepalive_expiry=60.0,
                ),
                timeout=httpx.Timeout(connect=15.0, read=120.0, write=120.0, pool=20.0),
                follow_redirects=False,
            )
            http_pools[key] = client
        return client

    @proxy_app.middleware("http")
    async def host_and_frame_guard(request: Request, call_next: Any) -> Response:
        raw_host = (request.headers.get("host") or "").strip()
        client_host = request.client.host if request.client else None
        if raw_host and not _is_local_host(raw_host, client_host):
            return JSONResponse({"detail": "只接受本机 Host 访问"}, status_code=403)
        resp: Response = await call_next(request)
        resp.headers["Content-Security-Policy"] = (
            "frame-ancestors 'self' http://127.0.0.1:* http://localhost:*"
        )
        return resp

    @proxy_app.get("/__colabstudio_bridge.js")
    async def bridge_script() -> Response:
        return Response(content=BRIDGE_JS, media_type="application/javascript; charset=utf-8")

    @proxy_app.get("/__colabstudio_proxy_status")
    async def proxy_status() -> dict[str, Any]:
        return manager.status()

    @proxy_app.websocket("/ws")
    async def proxy_ws(websocket: WebSocket) -> None:
        raw_host = (websocket.headers.get("host") or "").strip()
        client_host = websocket.client.host if websocket.client else None
        if raw_host and not _is_local_host(raw_host, client_host):
            await websocket.close(code=1008)
            return
        upstream, _ = manager.get_upstream()
        if not upstream:
            await websocket.close(code=1013, reason="ComfyUI upstream not connected")
            return
        await websocket.accept()
        with manager._lock:
            manager._ws_connected_clients += 1

        ws_base = upstream.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        qs = websocket.url.query
        target = f"{ws_base}/ws" + (f"?{qs}" if qs else "")
        ws_proxy = resolve_httpx_proxy(upstream)
        try:
            ws_kwargs: dict[str, Any] = {
                "max_size": 32 * 1024 * 1024,
                "open_timeout": 25,
                "proxy": ws_proxy if ws_proxy else None,
            }
            async with websockets.connect(target, **ws_kwargs) as remote_ws:
                async def c2r() -> None:
                    while True:
                        msg = await websocket.receive()
                        if msg["type"] == "websocket.disconnect":
                            break
                        if msg.get("text") is not None:
                            await remote_ws.send(msg["text"])
                        elif msg.get("bytes") is not None:
                            await remote_ws.send(msg["bytes"])

                async def r2c() -> None:
                    async for frame in remote_ws:
                        if isinstance(frame, bytes):
                            await websocket.send_bytes(frame)
                        else:
                            await websocket.send_text(frame)
                            try:
                                evt = json.loads(frame)
                                etype = evt.get("type")
                                data = evt.get("data") or {}
                                if etype == "progress":
                                    manager.update_progress(
                                        {
                                            "executing": True,
                                            "prompt_id": str(data.get("prompt_id") or manager._live_progress.get("prompt_id") or ""),
                                            "node": str(data.get("node") or ""),
                                            "value": int(data.get("value") or 0),
                                            "max": int(data.get("max") or 0),
                                        }
                                    )
                                elif etype == "executing":
                                    node_id = data.get("node")
                                    pid = str(data.get("prompt_id") or "")
                                    manager.update_progress(
                                        {
                                            "executing": node_id is not None,
                                            "prompt_id": pid,
                                            "node": str(node_id or ""),
                                            "value": 0 if node_id is None else manager._live_progress.get("value", 0),
                                            "max": 0 if node_id is None else manager._live_progress.get("max", 0),
                                        }
                                    )
                                    if node_id is None and pid:
                                        manager.notify_prompt_done(pid)
                                elif etype == "executed" and isinstance(data.get("output"), dict):
                                    pid = str(data.get("prompt_id") or "")
                                    manager.notify_prompt_done(pid)
                                    shared_client = _get_http_client(resolve_httpx_proxy(upstream))
                                    asyncio.create_task(
                                        _capture_executed_outputs(
                                            manager, upstream, pid, data["output"], http_client=shared_client
                                        )
                                    )
                                elif etype == "execution_error":
                                    pid = str(data.get("prompt_id") or "")
                                    if pid:
                                        manager.notify_prompt_done(pid)
                            except Exception:
                                pass

                done, pending = await asyncio.wait(
                    [asyncio.create_task(c2r()), asyncio.create_task(r2c())],
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    _ = task.exception() if not task.cancelled() else None
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            with manager._lock:
                manager._ws_connected_clients = max(0, manager._ws_connected_clients - 1)
            try:
                await websocket.close()
            except Exception:
                pass

    @proxy_app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    )
    async def proxy_http(full_path: str, request: Request) -> Response:
        upstream, _ = manager.get_upstream()
        if not upstream:
            # L1 Native ComfyUI Auto-Wake: external plugins (Krita AI / PS / n8n / scripts) posting /prompt
            # transparently wake the Colab GPU and forward once ready!
            is_prompt_post = request.method == "POST" and full_path in ("prompt", "api/prompt")
            auto_wake_enabled = True
            try:
                auto_wake_enabled = get_setting_value("comfy_auto_wake", "1") != "0"
            except Exception:
                auto_wake_enabled = False
            if is_prompt_post and auto_wake_enabled:
                from .lifecycle import lifecycle

                lifecycle.ensure_ready()
                wake_deadline = time.time() + 300.0
                while time.time() < wake_deadline:
                    upstream, _ = manager.get_upstream()
                    if upstream:
                        break
                    st = lifecycle.status()
                    if st["state"] == "ERROR":
                        return JSONResponse(
                            {"detail": f"自动唤醒云端 GPU 失败：{st.get('error') or st.get('message')}"},
                            status_code=502,
                        )
                    await asyncio.sleep(1.5)
            if not upstream:
                if full_path in ("", "index.html") and request.method == "GET":
                    return HTMLResponse(WAITING_HTML, status_code=200)
                return JSONResponse(
                    {"detail": "云端 ComfyUI 尚未启动（开启懒唤醒后 POST /prompt 将自动开机）"},
                    status_code=503,
                )

        qs = request.url.query
        target = f"{upstream}/{full_path}" + (f"?{qs}" if qs else "")

        # Fast-path 1: /view media hit in short-lived memory cache (already pulled by WS gallery capture)
        is_view_get = request.method == "GET" and full_path in ("view", "api/view")
        if is_view_get and not request.headers.get("range"):
            qp = request.query_params
            if not qp.get("preview") and not qp.get("channel"):
                vkey = f"{upstream}|{qp.get('filename', '')}|{qp.get('subfolder', '')}|{qp.get('type', 'output')}"
                vhit = manager.get_cached_view(vkey)
                if vhit is not None:
                    v_ctype, v_bytes = vhit
                    return Response(
                        content=v_bytes,
                        status_code=200,
                        media_type=v_ctype,
                        headers={"Cache-Control": "private, max-age=300", "X-CS-Cache": "view-hit"},
                    )

        # Fast-path 2: Static asset LRU (memory + persistent disk cache for content-hashed Vite bundles)
        cacheable = request.method == "GET" and _is_cacheable_static_path(full_path)
        immutable = cacheable and (not qs) and _is_immutable_hashed_asset(full_path)
        cache_key = f"immutable|{full_path}" if immutable else f"{upstream}|{full_path}?{qs}"
        loop_id = id(asyncio.get_running_loop())
        sf_key = (loop_id, cache_key)
        sf_owner: asyncio.Future[tuple[int, dict[str, str], bytes]] | None = None
        if cacheable:
            hit = manager.get_cached_asset(cache_key)
            if hit is not None:
                c_status, c_headers, c_bytes = hit
                return Response(content=c_bytes, status_code=c_status, headers=dict(c_headers))
            if immutable:
                disk_hit = await asyncio.to_thread(manager.get_disk_cached_asset, full_path)
                if disk_hit is not None:
                    d_status, d_headers, d_bytes = disk_hit
                    manager.put_cached_asset(cache_key, d_status, d_headers, d_bytes)
                    return Response(content=d_bytes, status_code=d_status, headers=dict(d_headers))
            # Singleflight dedup for concurrent requests hitting the exact same static asset
            pending_fut = inflight_assets.get(sf_key)
            if pending_fut is not None and not pending_fut.done():
                try:
                    c_status, c_headers, c_bytes = await pending_fut
                    return Response(content=c_bytes, status_code=c_status, headers=dict(c_headers))
                except Exception:
                    pass
            sf_owner = asyncio.get_running_loop().create_future()
            inflight_assets[sf_key] = sf_owner

        req_headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in HOP_BY_HOP
            and k.lower() not in ("host", "accept-encoding", "content-length", "if-none-match", "if-modified-since")
        }
        # Always request gzip/deflate from upstream so Cloudflare shrinks multi-MB ComfyUI JS/CSS bundles ~4-5x.
        # For /view media streaming, keep identity encoding so Content-Length and byte Range offsets stay exact.
        req_headers["Accept-Encoding"] = "identity" if is_view_get else "gzip, deflate"

        # Fast-path 3: Stream /view media responses (instant TTFB + Range seeking for large MP4/PNG)
        if is_view_get:
            proxy_url = resolve_httpx_proxy(target)
            client = _get_http_client(proxy_url)
            stream_timeout = httpx.Timeout(connect=12.0, read=180.0, write=60.0, pool=20.0)
            try:
                up_req = client.build_request("GET", target, headers=req_headers, timeout=stream_timeout)
                up_resp = await client.send(up_req, stream=True)
            except httpx.RequestError as exc:
                return JSONResponse(
                    {"detail": f"无法转发请求到远端 ComfyUI: {exc or type(exc).__name__}"},
                    status_code=502,
                )
            has_ce = bool((up_resp.headers.get("content-encoding") or "").strip())
            skip_hdrs = {"content-encoding", "etag"} | ({"content-length"} if has_ce else set())
            out_headers = {
                k: v
                for k, v in up_resp.headers.items()
                if k.lower() not in HOP_BY_HOP and k.lower() not in skip_hdrs
            }

            async def _iter_stream():
                try:
                    async for chunk in up_resp.aiter_bytes(131072):
                        yield chunk
                finally:
                    await up_resp.aclose()

            return StreamingResponse(_iter_stream(), status_code=up_resp.status_code, headers=out_headers)

        body = await request.body()
        is_idempotent = request.method in ("GET", "HEAD", "OPTIONS")
        attempts = 3 if is_idempotent else 1
        resp: httpx.Response | None = None
        last_err: Exception | None = None
        proxy_url = resolve_httpx_proxy(target)
        req_timeout = httpx.Timeout(
            connect=12.0,
            read=45.0 if cacheable else 180.0,
            write=120.0,
            pool=20.0,
        )
        try:
            for attempt in range(attempts):
                try:
                    client = _get_http_client(proxy_url)
                    resp = await client.request(
                        request.method,
                        target,
                        headers=req_headers,
                        content=body if body else None,
                        timeout=req_timeout,
                    )
                    last_err = None
                    break
                except httpx.RequestError as exc:
                    last_err = exc
                    if attempt + 1 < attempts:
                        await asyncio.sleep(0.25 * (attempt + 1))

            if resp is None:
                err_msg = f"无法转发请求到远端 ComfyUI: {last_err or type(last_err).__name__}"
                if sf_owner is not None and not sf_owner.done():
                    sf_owner.set_exception(RuntimeError(err_msg))
                return JSONResponse({"detail": err_msg}, status_code=502)

            # Record prompt_id -> prompt/workflow metadata when user clicks Queue Prompt in native ComfyUI
            if full_path in ("prompt", "api/prompt") and request.method == "POST" and resp.status_code == 200:
                try:
                    req_json = json.loads(body.decode("utf-8"))
                    res_json = resp.json()
                    pid = str(res_json.get("prompt_id") or "")
                    extra_png = (req_json.get("extra_data") or {}).get("extra_pnginfo") or {}
                    wf = extra_png.get("workflow") if isinstance(extra_png, dict) else None
                    pr = req_json.get("prompt") if isinstance(req_json.get("prompt"), dict) else None
                    if pid:
                        manager.remember_prompt(pid, prompt=pr, workflow=wf, source="comfy")
                except Exception:
                    pass

            out_headers = {
                k: v
                for k, v in resp.headers.items()
                if k.lower() not in HOP_BY_HOP and k.lower() not in ("content-encoding", "content-length", "etag")
            }
            content = resp.content
            ctype = (resp.headers.get("content-type") or "").lower()
            if request.method == "GET" and full_path in ("", "index.html") and "text/html" in ctype:
                content = _inject_bridge_into_html(content)
            elif cacheable and resp.status_code == 200:
                if immutable:
                    out_headers["Cache-Control"] = "public, max-age=31536000, immutable"
                elif full_path.lower().startswith("assets/"):
                    out_headers["Cache-Control"] = "public, max-age=86400"
                else:
                    out_headers["Cache-Control"] = "public, max-age=3600"
                hdr_copy = dict(out_headers)
                manager.put_cached_asset(cache_key, resp.status_code, hdr_copy, content)
                if immutable:
                    asyncio.create_task(
                        asyncio.to_thread(manager.put_disk_cached_asset, full_path, resp.status_code, hdr_copy, content)
                    )
            if sf_owner is not None and not sf_owner.done():
                sf_owner.set_result((resp.status_code, dict(out_headers), content))

            return Response(content=content, status_code=resp.status_code, headers=out_headers)
        finally:
            if sf_owner is not None:
                if inflight_assets.get(sf_key) is sf_owner:
                    inflight_assets.pop(sf_key, None)
                if not sf_owner.done():
                    sf_owner.cancel()

    return proxy_app


proxy_manager = ComfyProxyManager()
