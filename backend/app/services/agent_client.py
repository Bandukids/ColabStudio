from __future__ import annotations

import asyncio
import importlib.util
import sys
from typing import Any
from urllib.parse import quote
import weakref

import httpx

from .. import config

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_HAS_H2 = importlib.util.find_spec("h2") is not None
_LOOP_POOLS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str | None, httpx.AsyncClient]] = (
    weakref.WeakKeyDictionary()
)


def _get_pooled_async_client(proxy_url: str | None) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    per_loop = _LOOP_POOLS.get(loop)
    if per_loop is None:
        per_loop = {}
        _LOOP_POOLS[loop] = per_loop
    client = per_loop.get(proxy_url)
    if client is None or client.is_closed:
        client = _ORIG_ASYNC_CLIENT(
            proxy=proxy_url,
            http2=_HAS_H2,
            limits=httpx.Limits(
                max_connections=32,
                max_keepalive_connections=16,
                keepalive_expiry=60.0,
            ),
            follow_redirects=True,
        )
        per_loop[proxy_url] = client
    return client


class AgentClientError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class AgentClient:
    """与远端 ColabStudio Agent 通信的异步 HTTP 客户端（支持跨请求 Keep-Alive / HTTP/2 连接池）。"""

    def __init__(self, base_url: str, token: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "X-Agent-Token": self.token,
            "Accept-Encoding": "gzip, deflate",
        }

    async def request(self, method: str, path: str, json_body: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        if not self.base_url:
            raise AgentClientError("该实例尚未配置 Agent URL，请先通过 MCP 托管、连接码或 Jupyter 注入拉起 Agent", status_code=400)
        url = f"{self.base_url}{path}"
        is_idempotent = method.upper() in ("GET", "HEAD", "OPTIONS")
        max_attempts = 3 if is_idempotent else 1
        req_timeout = timeout or self.timeout
        proxy_url = resolve_httpx_proxy(url)
        use_pool = httpx.AsyncClient is _ORIG_ASYNC_CLIENT
        resp: httpx.Response | None = None
        for attempt in range(max_attempts):
            try:
                if use_pool:
                    client = _get_pooled_async_client(proxy_url)
                    resp = await client.request(
                        method,
                        url,
                        headers=self._headers(),
                        json=json_body,
                        timeout=req_timeout,
                    )
                else:
                    async with httpx.AsyncClient(
                        proxy=proxy_url,
                        timeout=req_timeout,
                        follow_redirects=True,
                    ) as client:
                        resp = await client.request(method, url, headers=self._headers(), json=json_body)
                break
            except httpx.TimeoutException as exc:
                if attempt + 1 >= max_attempts:
                    detail = str(exc) or type(exc).__name__
                    raise AgentClientError(f"连接远端 Agent 超时 ({self.base_url}): {detail}", status_code=504) from exc
            except httpx.RequestError as exc:
                if attempt + 1 >= max_attempts:
                    detail = str(exc) or type(exc).__name__
                    raise AgentClientError(f"无法连接远端 Agent ({self.base_url})，请确认 Colab 隧道仍在运行: {detail}", status_code=502) from exc
            await asyncio.sleep(0.25 * (attempt + 1))
        assert resp is not None

        if resp.status_code == 401:
            raise AgentClientError("Agent Token 校验失败 (401)，请检查连接码或 Token", status_code=401)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error") or resp.text
            except Exception:
                detail = resp.text
            raise AgentClientError(f"远端 Agent 返回错误 ({resp.status_code}): {detail}", status_code=resp.status_code)

        return resp.json()

    async def health(self) -> dict[str, Any]:
        return await self.request("GET", "/health")

    async def metrics(self) -> dict[str, Any]:
        return await self.request("GET", "/metrics")

    async def setup_drive(self, drive_root: str) -> dict[str, Any]:
        return await self.request("POST", "/drive/setup", {"drive_root": drive_root, "write_extra_yaml": True})

    async def get_downloads(self) -> dict[str, Any]:
        return await self.request("GET", "/downloads")

    async def enqueue_downloads(self, items: list[dict[str, Any]], tokens: dict[str, str]) -> dict[str, Any]:
        return await self.request("POST", "/downloads/batch", {"items": items, "tokens": tokens})

    async def cancel_download(self, job_id: str) -> dict[str, Any]:
        return await self.request("DELETE", f"/downloads/{job_id}")

    async def list_models(self) -> dict[str, Any]:
        return await self.request("GET", "/models")

    async def move_model(self, src_path: str, target_app: str, target_category: str) -> dict[str, Any]:
        return await self.request(
            "POST",
            "/models/move",
            {"src_path": src_path, "target_app": target_app, "target_category": target_category},
        )

    async def delete_model(self, path: str) -> dict[str, Any]:
        return await self.request("DELETE", f"/models?path={quote(path, safe='')}")

    async def env_fingerprint(self) -> dict[str, Any]:
        return await self.request("GET", "/env/fingerprint", timeout=25.0)

    async def snapshot_status(self) -> dict[str, Any]:
        return await self.request("GET", "/snapshot/status")

    async def save_snapshot(self, folder_id: str, filename: str, access_token: str, tag: str = "") -> dict[str, Any]:
        return await self.request(
            "POST",
            "/snapshot/save",
            {"folder_id": folder_id, "filename": filename, "access_token": access_token, "tag": tag},
            timeout=30.0,
        )

    async def restore_snapshot(
        self,
        file_id: str,
        filename: str,
        access_token: str,
        auto_start: bool = False,
        extra_args: list[str] | None = None,
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            "/snapshot/restore",
            {
                "file_id": file_id,
                "filename": filename,
                "access_token": access_token,
                "auto_start": auto_start,
                "extra_args": extra_args or [],
            },
            timeout=30.0,
        )

    async def pull_drive_model(self, file_id: str, category: str, filename: str, access_token: str) -> dict[str, Any]:
        return await self.request(
            "POST",
            "/drive_api/pull",
            {"file_id": file_id, "category": category, "filename": filename, "access_token": access_token},
            timeout=600.0,
        )

    async def push_drive_model(
        self, src_path: str, folder_id: str, filename: str, access_token: str, category: str = ""
    ) -> dict[str, Any]:
        return await self.request(
            "POST",
            "/drive_api/push",
            {
                "src_path": src_path,
                "folder_id": folder_id,
                "filename": filename,
                "access_token": access_token,
                "category": category,
            },
            timeout=600.0,
        )

    async def sync_nodes(self, nodes: list[dict[str, Any]]) -> dict[str, Any]:
        return await self.request("POST", "/nodes/sync", {"nodes": nodes})

    async def nodes_status(self) -> dict[str, Any]:
        return await self.request("GET", "/nodes/status")

    async def install_nodes(self, urls: list[str]) -> dict[str, Any]:
        return await self.request("POST", "/nodes/install", {"urls": urls})

    async def update_nodes(self, dir_names: list[str]) -> dict[str, Any]:
        return await self.request("POST", "/nodes/update", {"dir_names": dir_names})

    async def toggle_node(self, dir_name: str, enable: bool) -> dict[str, Any]:
        return await self.request("POST", "/nodes/toggle", {"dir_name": dir_name, "enable": enable})

    async def delete_node(self, dir_name: str) -> dict[str, Any]:
        return await self.request("DELETE", f"/nodes/{quote(dir_name, safe='')}")

    async def comfy_install(self) -> dict[str, Any]:
        return await self.request("POST", "/comfy/install", {})

    async def comfy_start(self, extra_args: list[str], launch_tunnel: bool = True) -> dict[str, Any]:
        return await self.request("POST", "/comfy/start", {"extra_args": extra_args, "launch_tunnel": launch_tunnel})

    async def comfy_stop(self) -> dict[str, Any]:
        return await self.request("POST", "/comfy/stop", {})

    async def comfy_restart(self, extra_args: list[str] | None = None, launch_tunnel: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {"launch_tunnel": launch_tunnel}
        if extra_args is not None:
            payload["extra_args"] = extra_args
        return await self.request("POST", "/comfy/restart", payload)

    async def llama_install(self) -> dict[str, Any]:
        return await self.request("POST", "/llama/install", {})

    async def llama_start(self, cfg: dict[str, Any]) -> dict[str, Any]:
        return await self.request("POST", "/llama/start", cfg, timeout=30.0)

    async def llama_stop(self) -> dict[str, Any]:
        return await self.request("POST", "/llama/stop", {})

    async def clean_cache(self) -> dict[str, Any]:
        return await self.request("POST", "/maintenance/clean", {}, timeout=60.0)

    async def logs(self, tail: int = 200, source: str = "all") -> dict[str, Any]:
        return await self.request("GET", f"/logs?tail={tail}&source={source}")

    async def exec_command(self, command: str, timeout: int = 30) -> dict[str, Any]:
        return await self.request("POST", "/exec", {"command": command, "timeout": timeout}, timeout=float(timeout + 10))
