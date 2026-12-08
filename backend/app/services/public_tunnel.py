"""Dedicated isolated Public API Gateway server (:8788, ONLY /v1/*) + one-click public HTTPS tunnel.

Security guarantee:
- Exposes ONLY `/v1/*` and `/healthz` — NEVER `/api/*` admin routes, NEVER SPA HTML, NEVER raw `:8188` ComfyUI.
- ALWAYS requires Bearer API Key authentication (or HMAC-signed short-lived `/v1/files/{id}` URL).
- Public tunnels (cloudflared quick tunnel, cloudflared named tunnel token, or ngrok) point strictly at
  `http://127.0.0.1:<gateway_port>`.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import httpx
import uvicorn

from .. import config
from .store import get_setting_value, get_settings_values

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

CLOUDFLARED_WIN_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
)
CLOUDFLARED_LINUX_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
)


def normalize_custom_public_url(raw: str) -> str:
    """Validate and normalize an operator-configured fixed public origin (e.g. Cloudflare Zero Trust domain).

    Accepts `https://comfy.example.com`, `https://comfy.example.com/v1`, or bare `comfy.example.com`
    (auto-prefixed with `https://`). Raises `ValueError` for invalid schemes, whitespace, or query/fragment.
    """
    val = (raw or "").strip()
    if not val:
        return ""
    if any(ch.isspace() for ch in val):
        raise ValueError("固定公网域名不能包含空格或换行")
    if "://" not in val:
        val = f"https://{val}"
    parsed = urlsplit(val)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("固定公网域名仅支持 http:// 或 https://")
    host = (parsed.hostname or "").strip().lower()
    if not host or "." not in host and host != "localhost":
        raise ValueError("请输入有效的公网域名（例如 https://comfy.example.com）")
    if parsed.username or parsed.password:
        raise ValueError("固定公网域名不能包含用户名或密码")
    if parsed.query or parsed.fragment:
        raise ValueError("固定公网域名不能包含查询参数或锚点")
    path = parsed.path.rstrip("/")
    if path.lower() == "/v1":
        path = ""
    elif path.lower().endswith("/v1"):
        path = path[:-3].rstrip("/")
    port_str = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{host}{port_str}{path}"


_lan_ip_cache: tuple[float, str] = (0.0, "")
_cf_bin_cache: tuple[float, str, Path | None] = (0.0, "", None)


def _detect_lan_ip() -> str:
    global _lan_ip_cache
    now = time.monotonic()
    if now - _lan_ip_cache[0] < 30.0:
        return _lan_ip_cache[1]
    ip = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            cand = s.getsockname()[0]
            if cand and not cand.startswith("127."):
                ip = cand
    except OSError:
        pass
    _lan_ip_cache = (now, ip)
    return ip


def _find_free_port(host: str, start: int, span: int = 12) -> int:
    for cand in range(start, start + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, cand))
                return cand
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def create_public_gateway_app() -> FastAPI:
    """Create the isolated FastAPI instance serving strictly `/v1/*` with mandatory API key auth."""
    from ..routers import gateway_v1

    gw = FastAPI(
        title="ColabStudio Public API Gateway",
        version="2.0.0",
        docs_url="/v1/docs",
        openapi_url="/v1/openapi.json",
        redoc_url=None,
    )
    gw.state.force_api_key = True
    gw.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "X-API-Key", "Content-Type", "Idempotency-Key", "X-Idempotency-Key"],
        expose_headers=[
            "Idempotency-Replayed",
            "Retry-After",
            "X-ColabStudio-Job-Id",
            "X-ColabStudio-Poll-Url",
            "X-ColabStudio-Timeout-Clamped",
        ],
    )

    @gw.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "colabstudio-gateway"}

    gw.include_router(gateway_v1.router)
    return gw


def find_local_cloudflared(*, use_cache: bool = False) -> Path | None:
    global _cf_bin_cache
    data_dir_str = str(config.DATA_DIR)
    now = time.monotonic()
    if use_cache and _cf_bin_cache[1] == data_dir_str and (now - _cf_bin_cache[0]) < 10.0:
        return _cf_bin_cache[2]
    bin_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    local_bin = config.DATA_DIR / "bin" / bin_name
    found_path: Path | None = None
    if local_bin.is_file() and local_bin.stat().st_size > 1_000_000:
        found_path = local_bin
    else:
        found = shutil.which("cloudflared")
        if found and Path(found).is_file():
            found_path = Path(found)
    _cf_bin_cache = (now, data_dir_str, found_path)
    return found_path


class PublicGatewayManager:
    """Manages the isolated `/v1/*` HTTP listener (:8788) and optional public HTTPS tunnel process."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._running = False
        self._host = "127.0.0.1"
        self._port = 8788
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

        # Public tunnel state
        self._tunnel_state = "stopped"  # stopped | downloading | starting | running | error
        self._tunnel_provider = "cloudflared"
        self._tunnel_url = ""
        self._tunnel_message = "公网隧道未开启（仅本机可访问）"
        self._tunnel_error = ""
        self._tunnel_proc: subprocess.Popen[str] | None = None
        self._tunnel_stop = threading.Event()
        self._tunnel_thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        with self._lock:
            return self._port

    def start(self, *, bind_lan: bool | None = None, preferred_port: int | None = None) -> int:
        if os.environ.get("COLABSTUDIO_DISABLE_PROXY_SERVER") == "1":
            return self._port
        lan = (get_setting_value("api_bind_lan", "0") == "1") if bind_lan is None else bool(bind_lan)
        host = "0.0.0.0" if lan else "127.0.0.1"
        try:
            base_port = preferred_port or int(get_setting_value("api_gateway_port", "8788") or 8788)
        except (TypeError, ValueError):
            base_port = 8788

        with self._lock:
            if self._running and self._host == host and self._thread and self._thread.is_alive():
                return self._port
        if self._running:
            self.stop(stop_tunnel=False)

        with self._lock:
            chosen = _find_free_port(host, base_port, span=12)
            self._host = host
            self._port = chosen
            gw_app = create_public_gateway_app()
            cfg = uvicorn.Config(
                gw_app,
                host=host,
                port=chosen,
                log_level="warning",
                access_log=False,
            )
            srv = uvicorn.Server(cfg)
            srv.install_signal_handlers = lambda: None  # type: ignore[method-assign]
            self._server = srv
            self._running = True

            def _serve() -> None:
                try:
                    asyncio.run(srv.serve())
                finally:
                    with self._lock:
                        self._running = False

            t = threading.Thread(target=_serve, name=f"api-gateway-{chosen}", daemon=True)
            t.start()
            self._thread = t
            return chosen

    def stop(self, *, stop_tunnel: bool = True) -> None:
        if stop_tunnel:
            self.stop_tunnel()
        with self._lock:
            srv = self._server
            t = self._thread
        if srv is not None:
            srv.should_exit = True
        if t is not None and t.is_alive():
            t.join(timeout=2.5)
        with self._lock:
            self._running = False
            self._server = None
            self._thread = None

    def _set_tunnel(
        self,
        *,
        state: str | None = None,
        provider: str | None = None,
        url: str | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            if state is not None:
                self._tunnel_state = state
            if provider is not None:
                self._tunnel_provider = provider
            if url is not None:
                self._tunnel_url = url
            if message is not None:
                self._tunnel_message = message
            if error is not None:
                self._tunnel_error = error

    def start_tunnel(self, provider: str | None = None) -> dict[str, Any]:
        from .api_gateway import has_active_api_keys

        if not has_active_api_keys():
            raise RuntimeError("开启公网 API 隧道前，请至少先创建 1 个启用中的 API Key")
        if not self._running:
            self.start()

        chosen_provider = (provider or get_setting_value("api_tunnel_provider", "cloudflared") or "cloudflared").strip()
        if chosen_provider not in ("cloudflared", "cloudflared_token", "ngrok"):
            chosen_provider = "cloudflared"

        if chosen_provider == "cloudflared_token" and not get_setting_value("cloudflared_tunnel_token", "").strip():
            raise RuntimeError("请先填写 Cloudflare Zero Trust Tunnel Token")
        if chosen_provider == "ngrok" and not get_setting_value("ngrok_token", "").strip():
            raise RuntimeError("请先在设置中填写 ngrok Authtoken")

        self.stop_tunnel()
        self._tunnel_stop.clear()
        self._set_tunnel(
            state="starting",
            provider=chosen_provider,
            url="",
            error="",
            message="正在准备公网 HTTPS 隧道（仅暴露 /v1/* 鉴权接口）...",
        )
        t = threading.Thread(
            target=self._run_tunnel_worker,
            args=(chosen_provider,),
            name="public-api-tunnel",
            daemon=True,
        )
        with self._lock:
            self._tunnel_thread = t
        t.start()
        return self.status()

    def maybe_autostart_tunnel(self) -> bool:
        """Auto-start public tunnel on desktop/server boot when `api_tunnel_autostart == '1'`."""
        if os.environ.get("COLABSTUDIO_DISABLE_PROXY_SERVER") == "1":
            return False
        if get_setting_value("api_tunnel_autostart", "0") != "1":
            return False
        with self._lock:
            if self._tunnel_state in ("running", "starting", "downloading"):
                return True
        try:
            self.start_tunnel()
            return True
        except RuntimeError as exc:
            self._set_tunnel(
                state="stopped",
                url="",
                error="",
                message=f"已开启自启但暂未拉起：{exc}",
            )
            return False

    def stop_tunnel(self) -> dict[str, Any]:
        self._tunnel_stop.set()
        with self._lock:
            proc = self._tunnel_proc
            self._tunnel_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._set_tunnel(
            state="stopped",
            url="",
            error="",
            message="公网隧道已关闭",
        )
        return self.status()

    def _ensure_cloudflared_binary(self) -> Path:
        existing = find_local_cloudflared()
        if existing:
            return existing
        dl_url = CLOUDFLARED_WIN_URL if os.name == "nt" else CLOUDFLARED_LINUX_URL
        bin_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
        target_dir = config.DATA_DIR / "bin"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / bin_name
        tmp = target.with_name(f"{bin_name}.{uuid4().hex[:8]}.tmp")
        self._set_tunnel(
            state="downloading",
            message="首次开启：正在自动下载官方 cloudflared 客户端（约 38 MB）...",
        )
        try:
            with httpx.Client(
                proxy=resolve_httpx_proxy(dl_url),
                timeout=httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=20.0),
                follow_redirects=True,
            ) as client:
                with client.stream("GET", dl_url) as r:
                    if r.status_code >= 400:
                        raise RuntimeError(f"下载 cloudflared 失败 (HTTP {r.status_code})")
                    total = int(r.headers.get("content-length") or 0)
                    done = 0
                    with tmp.open("wb") as fh:
                        for chunk in r.iter_bytes(256 * 1024):
                            if self._tunnel_stop.is_set():
                                raise RuntimeError("已取消下载")
                            fh.write(chunk)
                            done += len(chunk)
                            if total > 0:
                                pct = int(done * 100 / total)
                                self._set_tunnel(
                                    message=f"正在下载官方 cloudflared 客户端 ({pct}% · {done // (1024*1024)}/{total // (1024*1024)} MB)..."
                                )
            if os.name != "nt":
                os.chmod(tmp, 0o755)
            os.replace(tmp, target)
            return target
        finally:
            tmp.unlink(missing_ok=True)

    def _run_tunnel_worker(self, provider: str) -> None:
        target_url = f"http://127.0.0.1:{self.port}"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            if provider == "ngrok":
                ngrok_bin = shutil.which("ngrok")
                tok = get_setting_value("ngrok_token", "").strip()
                if not ngrok_bin:
                    raise RuntimeError("本机未检测到 ngrok CLI（请安装 ngrok 或切换 cloudflared 自动模式）")
                env = dict(os.environ)
                env["NGROK_AUTHTOKEN"] = tok
                proc = subprocess.Popen(
                    [ngrok_bin, "http", target_url, "--log=stdout", "--log-format=logfmt"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=env,
                    creationflags=creationflags,
                )
                with self._lock:
                    self._tunnel_proc = proc
                url_re = re.compile(r"url=(https://[^\s]+)")
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._tunnel_stop.is_set():
                        return
                    m = url_re.search(line)
                    if m:
                        pub = m.group(1).rstrip("/")
                        self._set_tunnel(
                            state="running",
                            url=pub,
                            error="",
                            message=f"ngrok 公网网关已就绪（仅暴露 /v1/*）",
                        )
                if not self._tunnel_stop.is_set():
                    self._set_tunnel(state="error", url="", error="ngrok 隧道进程已退出", message="ngrok 已断开")
                return

            cf_bin = self._ensure_cloudflared_binary()
            if self._tunnel_stop.is_set():
                return

            if provider == "cloudflared_token":
                # Pass token strictly via env var (TUNNEL_TOKEN) so it never appears in process cmdline!
                tok = get_setting_value("cloudflared_tunnel_token", "").strip()
                env = dict(os.environ)
                env["TUNNEL_TOKEN"] = tok
                self._set_tunnel(state="starting", message="正在连接 Cloudflare Zero Trust 固定域名隧道...")
                proc = subprocess.Popen(
                    [str(cf_bin), "tunnel", "--no-autoupdate", "run"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=env,
                    creationflags=creationflags,
                )
                with self._lock:
                    self._tunnel_proc = proc
                last_line = ""
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._tunnel_stop.is_set():
                        return
                    clean = line.strip()
                    if clean:
                        last_line = clean[:240]
                    if "registered tunnel connection" in clean.lower():
                        try:
                            custom_pub = normalize_custom_public_url(get_setting_value("api_custom_public_url", ""))
                        except ValueError:
                            custom_pub = ""
                        self._set_tunnel(
                            state="running",
                            url=custom_pub,
                            error="",
                            message=(
                                f"固定域名隧道已连通 → {custom_pub}/v1"
                                if custom_pub
                                else f"固定域名隧道已连通 → 请在设置中填写固定域名，并在 CF 后台指向 {target_url}"
                            ),
                        )
                if not self._tunnel_stop.is_set():
                    self._set_tunnel(
                        state="error",
                        url="",
                        error=last_line or "cloudflared 固定隧道退出",
                        message="固定隧道已断开",
                    )
                return

            # Default: account-less trycloudflare.com quick tunnel with 429 retry
            url_re = re.compile(r"(https://[a-z0-9-]+\.trycloudflare\.com)")
            last_err = ""
            for attempt in range(4):
                if self._tunnel_stop.is_set():
                    return
                self._set_tunnel(
                    state="starting",
                    message=f"正在向 Cloudflare 申请临时公网 HTTPS 地址（第 {attempt + 1}/4 次）...",
                )
                proc = subprocess.Popen(
                    [str(cf_bin), "tunnel", "--url", target_url, "--no-autoupdate"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    creationflags=creationflags,
                )
                with self._lock:
                    self._tunnel_proc = proc
                found = False
                rate_limited = False
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._tunnel_stop.is_set():
                        return
                    clean = line.strip()
                    m = url_re.search(clean)
                    if m and not found:
                        found = True
                        pub = m.group(1).rstrip("/")
                        self._set_tunnel(
                            state="running",
                            url=pub,
                            error="",
                            message="公网 HTTPS 网关已就绪（强制 Bearer API Key，仅暴露 /v1/*）",
                        )
                    elif not found and ("429" in clean or "provisioning failed" in clean.lower()):
                        last_err = clean[:220]
                        rate_limited = True
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break
                    elif clean:
                        last_err = clean[:220]
                if found:
                    if not self._tunnel_stop.is_set():
                        self._set_tunnel(state="error", url="", error="公网隧道意外断开，请重新开启", message="公网隧道已断开")
                    return
                if not rate_limited and attempt >= 1:
                    break
                for _ in range((attempt + 1) * 3):
                    if self._tunnel_stop.is_set():
                        return
                    time.sleep(1.0)
            if not self._tunnel_stop.is_set():
                self._set_tunnel(
                    state="error",
                    url="",
                    error=last_err or "申请临时公网隧道失败（可改用 Cloudflare Tunnel Token 固定域名）",
                    message="公网隧道启动失败",
                )
        except Exception as exc:
            if not self._tunnel_stop.is_set():
                msg = str(exc) or type(exc).__name__
                self._set_tunnel(state="error", url="", error=msg, message=f"公网隧道失败：{msg}")

    def status(self) -> dict[str, Any]:
        from .api_gateway import _mask_secret

        cfg_vals = get_settings_values(
            (
                "api_custom_public_url",
                "api_tunnel_provider",
                "api_webhook_secret",
                "api_tunnel_autostart",
                "comfy_auto_wake",
                "api_require_key_local",
                "cloudflared_tunnel_token",
                "ngrok_token",
            )
        )
        try:
            custom_pub = normalize_custom_public_url(cfg_vals.get("api_custom_public_url", ""))
        except ValueError:
            custom_pub = ""
        cfg_provider = (cfg_vals.get("api_tunnel_provider", "cloudflared") or "cloudflared").strip()
        if cfg_provider not in ("cloudflared", "cloudflared_token", "ngrok"):
            cfg_provider = "cloudflared"
        raw_wh = cfg_vals.get("api_webhook_secret", "").strip()
        has_wh_secret, wh_prefix = bool(raw_wh), _mask_secret(raw_wh)
        with self._lock:
            running = self._running
            host = self._host
            port = self._port
            lan_enabled = host == "0.0.0.0"
            lan_ip = _detect_lan_ip() if lan_enabled else ""
            active_provider = cfg_provider if self._tunnel_state == "stopped" else self._tunnel_provider
            pub_url = self._tunnel_url
            if self._tunnel_state == "running" and active_provider == "cloudflared_token" and custom_pub:
                pub_url = custom_pub
            v1_pub = f"{pub_url}/v1" if pub_url.startswith("http") else ""
            return {
                "running": running,
                "host": host,
                "port": port,
                "local_url": f"http://127.0.0.1:{port}",
                "v1_local_url": f"http://127.0.0.1:{port}/v1",
                "lan_enabled": lan_enabled,
                "lan_ip": lan_ip,
                "lan_url": f"http://{lan_ip}:{port}/v1" if (lan_enabled and lan_ip) else "",
                "custom_public_url": custom_pub,
                "v1_custom_public_url": f"{custom_pub}/v1" if custom_pub else "",
                "tunnel_autostart": cfg_vals.get("api_tunnel_autostart", "0") == "1",
                "comfy_auto_wake": cfg_vals.get("comfy_auto_wake", "1") != "0",
                "require_key_local": cfg_vals.get("api_require_key_local", "0") == "1",
                "cloudflared_installed": find_local_cloudflared(use_cache=True) is not None,
                "has_cf_tunnel_token": bool(cfg_vals.get("cloudflared_tunnel_token", "").strip()),
                "has_ngrok_token": bool(cfg_vals.get("ngrok_token", "").strip()),
                "has_webhook_secret": has_wh_secret,
                "webhook_secret_prefix": wh_prefix,
                "tunnel": {
                    "state": self._tunnel_state,
                    "provider": active_provider,
                    "public_url": pub_url,
                    "v1_public_url": v1_pub,
                    "using_custom_domain": bool(custom_pub and pub_url == custom_pub),
                    "message": self._tunnel_message,
                    "error": self._tunnel_error,
                },
            }


gateway_manager = PublicGatewayManager()
