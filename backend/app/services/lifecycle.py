"""Idempotent silent Colab backend lifecycle state machine (ensure_ready / release)."""

from __future__ import annotations

import asyncio
import shlex
import sys
import threading
import time
from typing import Any

from fastapi import HTTPException
import httpx

from .. import config
from ..db import get_conn, now_iso
from . import drive_cache
from .agent_client import AgentClient, AgentClientError
from .comfy_proxy import proxy_manager
from .mcp_bootstrap import bootstrap_agent_via_mcp, get_mcp_client, wait_for_runtime_ready
from .store import (
    create_instance_record,
    delete_instance_record,
    fetch_instance,
    get_setting_value,
    list_instances,
    update_instance_metrics,
    update_instance_status,
)

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy
from watchdog.watchdog_manager import WatchdogManager


_wd_cache_lock = threading.Lock()
_wd_cache_key: tuple[str, str, str] | None = None
_wd_cache_inst: WatchdogManager | None = None


def _watchdog_mgr() -> WatchdogManager:
    global _wd_cache_key, _wd_cache_inst
    key = (str(config.WATCHDOG_LOG_PATH), str(config.WATCHDOG_PID_PATH), str(config.TOKEN_PATH))
    with _wd_cache_lock:
        if _wd_cache_inst is None or _wd_cache_key != key:
            _wd_cache_inst = WatchdogManager(
                log_path=config.WATCHDOG_LOG_PATH,
                pid_path=config.WATCHDOG_PID_PATH,
                token_path=config.TOKEN_PATH,
            )
            _wd_cache_key = key
        return _wd_cache_inst

STAGES = [
    ("COLD", "待命中", 0),
    ("ALLOCATING", "申请云端 GPU", 15),
    ("BOOTSTRAPPING", "初始化后台 Agent", 32),
    ("RESTORING_SNAPSHOT", "恢复 Drive 环境快照", 52),
    ("SYNCING_DEPS", "安装 ComfyUI / 依赖", 68),
    ("STARTING_COMFY", "启动 ComfyUI 引擎", 86),
    ("READY", "就绪", 100),
]


class LifecycleManager:
    """Single-flight background orchestrator turning COLD Colab into a ready :8188 ComfyUI proxy."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._state: str = "COLD"
        self._progress: int = 0
        self._message: str = "云端算力待命中（离线零费用）"
        self._error: str = ""
        self._instance_id: str = ""
        self._gpu_tier: str = ""
        self._started_at: float = 0.0
        self._updated_at: str = now_iso()
        self._version: int = 1
        self._cancel_flag = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._snapshot_used: bool = False
        self._logs: list[dict[str, str]] = []

    def _set(
        self,
        *,
        state: str | None = None,
        progress: int | None = None,
        message: str | None = None,
        error: str | None = None,
        instance_id: str | None = None,
        gpu_tier: str | None = None,
        snapshot_used: bool | None = None,
    ) -> None:
        with self._lock:
            if state is not None:
                self._state = state
            if progress is not None:
                self._progress = max(0, min(100, int(progress)))
            if message is not None:
                self._message = message
                self._logs.append({"ts": now_iso(), "stage": self._state, "message": message})
                if len(self._logs) > 60:
                    self._logs = self._logs[-60:]
            if error is not None:
                self._error = error
            if instance_id is not None:
                self._instance_id = instance_id
            if gpu_tier is not None:
                self._gpu_tier = gpu_tier
            if snapshot_used is not None:
                self._snapshot_used = snapshot_used
            self._updated_at = now_iso()
            self._version += 1
            self._cond.notify_all()

    def wait_for_change(self, seen_version: int, timeout_sec: float = 3.0) -> int:
        with self._cond:
            if self._version != seen_version:
                return self._version
            self._cond.wait(timeout=max(0.05, timeout_sec))
            return self._version

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def _sync_from_existing_instance(self) -> dict[str, Any] | None:
        """Bind any already-online instance that has a live ComfyUI URL."""
        with self._lock:
            if self._worker_thread and self._worker_thread.is_alive():
                return fetch_instance(self._instance_id) if self._instance_id else None
        candidates = list_instances()
        preferred = None
        with self._lock:
            cur_id = self._instance_id
        for inst in candidates:
            if cur_id and inst["id"] == cur_id and inst.get("status") == "online":
                preferred = inst
                break
        if preferred is None:
            preferred = next((i for i in candidates if i.get("status") == "online"), None)
        if preferred:
            m = preferred.get("last_metrics") or {}
            comfy = m.get("comfyui") or {}
            pub = (comfy.get("public_url") or preferred.get("comfy_url") or "").strip().rstrip("/")
            if comfy.get("running") and pub:
                proxy_manager.set_upstream(pub, preferred["id"])
                with self._lock:
                    if self._state != "READY" or self._instance_id != preferred["id"]:
                        self._state = "READY"
                        self._progress = 100
                        self._instance_id = preferred["id"]
                        self._gpu_tier = (m.get("gpu") or {}).get("name") or preferred.get("name", "")
                        self._message = "ComfyUI 云端引擎已就绪"
                        self._error = ""
                        self._updated_at = now_iso()
                        self._version += 1
        return preferred

    def status(self) -> dict[str, Any]:
        inst = self._sync_from_existing_instance()
        with self._lock:
            inst_id = self._instance_id or (inst["id"] if inst else "")
            if inst is not None and inst.get("id") == inst_id:
                snap_inst = inst
            else:
                snap_inst = fetch_instance(inst_id) if inst_id else None
            metrics = (snap_inst.get("last_metrics") or {}) if snap_inst else {}
            gpu = metrics.get("gpu") or None
            comfy = metrics.get("comfyui") or {}
            drive = metrics.get("drive") or {}
            dl = metrics.get("downloads") or {}
            snapshot = metrics.get("snapshot") or {}
            busy = bool(self._worker_thread and self._worker_thread.is_alive())
            try:
                wd = _watchdog_mgr().status()
            except Exception:
                wd = {"running": False}
            has_live_gpu = bool(
                (snap_inst and snap_inst.get("status") == "online")
                or self._state in ("ALLOCATING", "BOOTSTRAPPING", "RESTORING_SNAPSHOT", "SYNCING_DEPS", "STARTING_COMFY", "READY")
            )
            return {
                "state": self._state,
                "busy": busy,
                "progress": self._progress,
                "message": self._message,
                "error": self._error,
                "instance_id": inst_id,
                "instance_name": snap_inst.get("name", "") if snap_inst else "",
                "instance_mode": snap_inst.get("mode", "") if snap_inst else "",
                "runtime_name": snap_inst.get("runtime_name", "") if snap_inst else "",
                "gpu_tier": self._gpu_tier,
                "gpu": gpu,
                "uptime_sec": metrics.get("uptime_sec"),
                "comfy": {
                    "installed": bool(comfy.get("installed")),
                    "installing": bool(comfy.get("installing")),
                    "running": bool(comfy.get("running")),
                    "ready": bool(comfy.get("ready")),
                    "public_url": comfy.get("public_url") or (snap_inst.get("comfy_url") if snap_inst else "") or "",
                },
                "drive": {
                    "mounted": bool(drive.get("mounted")),
                    "snapshot_used": self._snapshot_used,
                    "snapshot_status": snapshot,
                },
                "downloads": dl,
                "proxy": proxy_manager.status(),
                "watchdog": wd,
                "has_live_gpu": has_live_gpu,
                "updated_at": self._updated_at,
                "version": self._version,
                "logs": list(self._logs[-15:]),
            }

    def attach_ready_instance(self, instance_id: str) -> dict[str, Any]:
        """Bind an already-running instance (e.g. .ipynb notebook mode) to the proxy."""
        inst = fetch_instance(instance_id)
        if not inst:
            raise HTTPException(404, "实例不存在")
        m = inst.get("last_metrics") or {}
        pub = ((m.get("comfyui") or {}).get("public_url") or inst.get("comfy_url") or "").strip().rstrip("/")
        if pub:
            proxy_manager.set_upstream(pub, inst["id"])
            self._set(
                state="READY",
                progress=100,
                instance_id=inst["id"],
                gpu_tier=(m.get("gpu") or {}).get("name") or inst["name"],
                message=f"已接入 {inst['name']}，ComfyUI 就绪",
                error="",
            )
        else:
            return self.ensure_ready(instance_id=instance_id)
        return self.status()

    def ensure_ready(
        self,
        *,
        gpu_type: str | None = None,
        machine_shape: str | None = None,
        instance_id: str | None = None,
        use_drive_snapshot: bool | None = None,
        required_nodes: list[dict[str, Any]] | None = None,
        required_models: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Start (or join) the idempotent background wake pipeline."""
        with self._lock:
            if self._worker_thread and self._worker_thread.is_alive():
                return self.status()
            self._cancel_flag.clear()
            resolved_gpu = (gpu_type or get_setting_value("default_gpu_tier") or "T4").strip().upper()
            resolved_shape = (machine_shape or get_setting_value("default_machine_shape") or "SHAPE_STANDARD").strip()
            resolved_snap = (
                (get_setting_value("auto_drive_snapshot") != "0")
                if use_drive_snapshot is None
                else bool(use_drive_snapshot)
            )
            self._started_at = time.time()
            self._error = ""
            self._snapshot_used = False
            self._logs = []
            self._set(
                state="ALLOCATING",
                progress=5,
                gpu_tier=resolved_gpu,
                message="正在检查现有云端实例...",
                error="",
            )

            t = threading.Thread(
                target=self._run_sync,
                kwargs={
                    "gpu_type": resolved_gpu,
                    "machine_shape": resolved_shape,
                    "instance_id": instance_id,
                    "use_drive_snapshot": resolved_snap,
                    "required_nodes": required_nodes or [],
                    "required_models": required_models or [],
                },
                name="colab-lifecycle-wake",
                daemon=True,
            )
            self._worker_thread = t
            t.start()
        return self.status()

    def _run_sync(self, **kwargs: Any) -> None:
        try:
            asyncio.run(self._pipeline(**kwargs))
        except Exception as exc:
            if self._cancel_flag.is_set():
                self._set(state="COLD", progress=0, message="已取消启动", error="")
            else:
                self._set(state="ERROR", message=f"启动失败：{exc}", error=str(exc))

    def _auto_start_watchdog(self, inst: dict[str, Any]) -> None:
        rt = inst.get("runtime_name") or ""
        agent_url = inst.get("agent_url") or ""
        if not rt or not agent_url:
            return
        try:
            mgr = _watchdog_mgr()
            st = mgr.status()
            if st.get("running") and st.get("runtime") == rt:
                return
            try:
                idle_min = float(get_setting_value("default_idle_minutes") or 15.0)
            except (TypeError, ValueError):
                idle_min = 15.0
            mgr.start(
                mode="agent",
                runtime=rt,
                target_url=agent_url,
                idle_minutes=max(3.0, idle_min),
                poll_seconds=30.0,
                agent_token=inst.get("agent_token") or "",
            )
            self._set(message=f"已自动开启空闲看门狗（空闲 {int(idle_min)} 分钟自动释放）")
        except Exception:
            pass

    async def _probe_comfy_ready(self, url: str) -> bool:
        target = f"{url.rstrip('/')}/system_stats"
        try:
            async with httpx.AsyncClient(
                proxy=resolve_httpx_proxy(target), timeout=8.0, follow_redirects=True
            ) as client:
                r = await client.get(target)
                if r.status_code != 200:
                    return False
                if "application/json" not in (r.headers.get("content-type") or "").lower():
                    return False
                data = r.json()
                return isinstance(data, dict) and "system" in data
        except Exception:
            return False

    async def _pipeline(
        self,
        *,
        gpu_type: str,
        machine_shape: str,
        instance_id: str | None,
        use_drive_snapshot: bool,
        required_nodes: list[dict[str, Any]],
        required_models: list[dict[str, Any]],
    ) -> None:
        def _check_cancel() -> None:
            if self._cancel_flag.is_set():
                raise RuntimeError("cancelled")

        inst: dict[str, Any] | None = None
        if instance_id:
            inst = fetch_instance(instance_id)
        if inst is None:
            online_cands = [
                cand
                for cand_pub in list_instances()
                if cand_pub.get("status") == "online"
                and (cand := fetch_instance(cand_pub["id"])) is not None
                and cand.get("agent_url")
            ]
            if online_cands:
                async def _probe_cand(cand: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
                    try:
                        c = AgentClient(cand["agent_url"], cand["agent_token"], timeout=6.0)
                        return cand, await c.metrics()
                    except Exception:
                        update_instance_status(cand["id"], "offline")
                        return cand, None

                results = await asyncio.gather(*(_probe_cand(c) for c in online_cands))
                for cand, m in results:
                    if m is not None:
                        update_instance_metrics(cand["id"], m)
                        inst = fetch_instance(cand["id"])
                        break

        # 1. Reuse existing remote Colab MCP GPU runtime if present, else allocate (with HIGHMEM fallback)
        if inst is None:
            _check_cancel()
            mcp = get_mcp_client()
            rt_name = ""
            actual_shape = machine_shape
            try:
                existing_rts = mcp.list_runtimes() or []
                for er in existing_rts:
                    spec = er.get("runtimeSpec") or {}
                    if spec.get("variant") == "VARIANT_GPU" and er.get("name"):
                        rt_name = str(er["name"])
                        gpu_type = str(spec.get("accelerator") or gpu_type)
                        actual_shape = str(spec.get("shape") or machine_shape)
                        self._set(
                            state="ALLOCATING",
                            progress=20,
                            message=f"发现已有云端 {gpu_type} 实例，直接复用...",
                        )
                        break
            except Exception:
                pass

            if not rt_name:
                self._set(
                    state="ALLOCATING",
                    progress=14,
                    message=f"正在向 Google Colab 申请 {gpu_type} GPU 实例...",
                )
                shapes_to_try = [machine_shape]
                if gpu_type in ("T4", "A100"):
                    alt_shape = "SHAPE_HIGHMEM" if machine_shape == "SHAPE_STANDARD" else "SHAPE_STANDARD"
                    if alt_shape not in shapes_to_try:
                        shapes_to_try.append(alt_shape)
                created: dict[str, Any] | None = None
                last_exc: Exception | None = None
                for idx, shp in enumerate(shapes_to_try):
                    _check_cancel()
                    try:
                        if idx > 0:
                            self._set(
                                progress=16,
                                message=f"{gpu_type} ({shapes_to_try[idx - 1]}) 暂无库存，自动尝试 {gpu_type} ({shp})...",
                            )
                        created = mcp.create_runtime(
                            variant="VARIANT_GPU",
                            accelerator=gpu_type,
                            shape=shp,
                        )
                        actual_shape = shp
                        break
                    except Exception as exc:
                        last_exc = exc
                        low = str(exc).lower()
                        if "precondition" in low and idx + 1 < len(shapes_to_try):
                            continue
                        if "precondition" in low:
                            raise RuntimeError(
                                f"Google Colab 暂时无法分配 {gpu_type}（库存不足、算力余额不足或并发已满），请切换 L4 / T4 重试或改用 .ipynb 模式"
                            ) from exc
                        raise
                assert created is not None
                rt_name = str(
                    created.get("name")
                    or (created.get("runtime") or {}).get("name")
                    or created.get("runtimeName")
                    or ""
                )
                if not rt_name:
                    raise RuntimeError(f"Colab MCP 未返回有效的 runtime 名称: {created}")
                self._set(progress=22, message=f"实例已创建（{gpu_type} / {actual_shape}），等待虚拟机就绪...")
            wait_for_runtime_ready(mcp, rt_name, timeout_sec=180.0)
            _check_cancel()

            # 2. Bootstrap Agent + tunnel
            self._set(
                state="BOOTSTRAPPING",
                progress=34,
                message="正在静默注入后台 Agent 与加密隧道...",
            )
            drive_root = get_setting_value("drive_root") or "/content/drive/MyDrive/ColabStudio"
            tunnel_provider = get_setting_value("tunnel_provider") or "cloudflared"
            ngrok_token = get_setting_value("ngrok_token") or ""
            boot = bootstrap_agent_via_mcp(
                mcp,
                rt_name,
                drive_root=drive_root,
                tunnel_provider=tunnel_provider,
                ngrok_token=ngrok_token,
            )
            inst = create_instance_record(
                name=f"Colab ({gpu_type})",
                mode="mcp_managed",
                runtime_name=rt_name,
                agent_url=boot["agent_url"],
                agent_token=boot["agent_token"],
                drive_root=drive_root,
            )
            update_instance_status(inst["id"], "online")

        assert inst is not None
        self._set(instance_id=inst["id"])
        self._auto_start_watchdog(inst)
        _check_cancel()

        client = AgentClient(inst["agent_url"], inst["agent_token"], timeout=20.0)
        # Fresh trycloudflare.com / lhr.life subdomains often need 2-15s for DNS & edge registration.
        metrics: dict[str, Any] | None = None
        last_m_err: Exception | None = None
        for warmup_attempt in range(12):
            _check_cancel()
            try:
                metrics = await client.metrics()
                break
            except Exception as exc:
                last_m_err = exc
                if warmup_attempt == 0:
                    self._set(progress=38, message="隧道已创建，等待公网 DNS 生效并握手 Agent...")
                await asyncio.sleep(min(1.6, 0.5 + warmup_attempt * 0.2))
        if metrics is None:
            assert last_m_err is not None
            raise last_m_err
        update_instance_metrics(inst["id"], metrics)
        gpu_name = (metrics.get("gpu") or {}).get("name") or gpu_type
        self._set(gpu_tier=gpu_name)
        comfy = metrics.get("comfyui") or {}

        # Fast-path: ComfyUI already running & reachable
        existing_pub = (comfy.get("public_url") or inst.get("comfy_url") or "").strip().rstrip("/")
        if comfy.get("running") and existing_pub and await self._probe_comfy_ready(existing_pub):
            proxy_manager.set_upstream(existing_pub, inst["id"])
            self._set(
                state="READY",
                progress=100,
                message=f"{gpu_name} · ComfyUI 已就绪",
                error="",
            )
            return

        # 3. Restore Drive environment snapshot (when enabled & ComfyUI not yet installed)
        restored_ok = False
        if not comfy.get("installed") and not comfy.get("installing") and use_drive_snapshot:
            _check_cancel()
            self._set(
                state="RESTORING_SNAPSHOT",
                progress=46,
                message="正在检查 Google Drive 环境快照缓存...",
            )
            try:
                res = await drive_cache.trigger_restore_matching_snapshot(inst, auto_start=False)
                if res.get("restored"):
                    self._set(
                        progress=52,
                        message=f"命中快照 {res['snapshot']['filename']}，正在极速恢复...",
                        snapshot_used=True,
                    )
                    deadline = time.time() + 360.0
                    while time.time() < deadline:
                        _check_cancel()
                        await asyncio.sleep(1.0)
                        st = await client.snapshot_status()
                        pct = float(st.get("progress") or 0)
                        self._set(
                            progress=int(48 + pct * 0.22),
                            message=st.get("message") or "正在恢复 Drive 环境快照...",
                        )
                        if not st.get("running"):
                            if st.get("mode") == "restored":
                                restored_ok = True
                            break
                else:
                    self._set(message="未找到匹配的 Drive 环境快照，将自动安装全新 ComfyUI")
            except Exception as exc:
                self._set(message=f"Drive 快照跳过（{exc}），改用标准安装")

        # 4. Install ComfyUI if still not installed (skip redundant /metrics when snapshot just succeeded)
        if not restored_ok and not comfy.get("installed"):
            metrics = await client.metrics()
            update_instance_metrics(inst["id"], metrics)
            comfy = metrics.get("comfyui") or {}
        if not restored_ok and not comfy.get("installed"):
            _check_cancel()
            self._set(
                state="SYNCING_DEPS",
                progress=60,
                message="正在安装 ComfyUI 核心程序与依赖（uv 极速安装中）...",
            )
            if not comfy.get("installing"):
                await client.request("POST", "/comfy/install", {"auto_start": False})
            deadline = time.time() + 420.0
            while time.time() < deadline:
                _check_cancel()
                await asyncio.sleep(1.2)
                metrics = await client.metrics()
                update_instance_metrics(inst["id"], metrics)
                comfy = metrics.get("comfyui") or {}
                if comfy.get("installed") and not comfy.get("installing"):
                    break
            if not comfy.get("installed"):
                raise RuntimeError("等待 ComfyUI 安装完成超时，请在算力抽屉查看远端日志")

        # 4b. Optional required custom nodes sync
        if required_nodes:
            _check_cancel()
            self._set(
                state="SYNCING_DEPS",
                progress=74,
                message=f"正在同步 {len(required_nodes)} 个必需自定义节点...",
            )
            await client.request("POST", "/nodes/sync", {"nodes": required_nodes})
            deadline = time.time() + 360.0
            while time.time() < deadline:
                _check_cancel()
                await asyncio.sleep(1.0)
                ns = await client.request("GET", "/nodes/status")
                sync_info = ns.get("sync") or {}
                if not sync_info.get("running"):
                    break

        # 4c. Optional required models pull (Drive cache first -> direct URL fallback)
        if required_models:
            _check_cancel()
            self._set(
                state="SYNCING_DEPS",
                progress=79,
                message=f"正在准备 {len(required_models)} 个模型权重...",
            )
            drive_models = []
            short_tok = ""
            if use_drive_snapshot:
                try:
                    drive_models = drive_cache.list_remote_cached_models()
                    if drive_models:
                        short_tok = drive_cache.get_short_lived_access_token()["access_token"]
                except Exception:
                    drive_models = []
            by_name = {m["filename"].lower(): m for m in drive_models}
            drive_pulls: list[tuple[dict[str, Any], str, str, dict[str, Any]]] = []
            fallback_batch = []
            for rm in required_models:
                fname = str(rm.get("filename") or "").strip()
                cat = str(rm.get("category") or rm.get("model_type") or "checkpoints").strip()
                if not fname:
                    continue
                hit = by_name.get(fname.lower())
                if hit and short_tok:
                    drive_pulls.append((hit, cat, fname, rm))
                    continue
                if rm.get("url"):
                    fallback_batch.append(
                        {
                            "url": rm["url"],
                            "filename": fname,
                            "model_type": cat,
                            "storage_strategy": "local_ssd",
                            "engine": "auto",
                        }
                    )
            if drive_pulls:
                sem = asyncio.Semaphore(3)

                async def _pull_one(item_tuple: tuple[dict[str, Any], str, str, dict[str, Any]]) -> None:
                    hit, cat, fname, rm = item_tuple
                    async with sem:
                        try:
                            await client.pull_drive_model(hit["id"], cat, fname, short_tok)
                            return
                        except Exception:
                            if rm.get("url"):
                                fallback_batch.append(
                                    {
                                        "url": rm["url"],
                                        "filename": fname,
                                        "model_type": cat,
                                        "storage_strategy": "local_ssd",
                                        "engine": "auto",
                                    }
                                )

                await asyncio.gather(*(_pull_one(t) for t in drive_pulls))
            if fallback_batch:
                tokens = {
                    "hf_token": get_setting_value("hf_token") or "",
                    "civitai_api_key": get_setting_value("civitai_api_key") or "",
                    "hf_endpoint": get_setting_value("hf_endpoint") or "https://huggingface.co",
                }
                await client.enqueue_downloads(fallback_batch, tokens)

        # 5. Start ComfyUI & wait for public tunnel + /system_stats 200
        _check_cancel()
        self._set(
            state="STARTING_COMFY",
            progress=86,
            message="正在启动 ComfyUI 引擎并建立本地 :8188 反代...",
        )
        raw_args = get_setting_value("default_comfy_args") or "--fp8_e4m3fn-unet --preview-method auto"
        try:
            extra_args = shlex.split(raw_args)
        except ValueError:
            extra_args = raw_args.split()
        await client.request(
            "POST",
            "/comfy/start",
            {"extra_args": extra_args, "launch_tunnel": True},
            timeout=30.0,
        )

        pub_url = ""
        deadline = time.time() + 180.0
        while time.time() < deadline:
            _check_cancel()
            await asyncio.sleep(0.9)
            metrics = await client.metrics()
            update_instance_metrics(inst["id"], metrics)
            comfy = metrics.get("comfyui") or {}
            cand_url = str(comfy.get("public_url") or "").strip().rstrip("/")
            if cand_url and (comfy.get("ready") or await self._probe_comfy_ready(cand_url)):
                pub_url = cand_url
                break
            if not comfy.get("running") and time.time() - self._started_at > 20:
                raise RuntimeError("ComfyUI 启动后意外退出，请打开算力抽屉查看远端日志")

        if not pub_url:
            raise RuntimeError("等待 ComfyUI 隧道就绪超时")

        with get_conn() as conn:
            conn.execute("UPDATE instances SET comfy_url=? WHERE id=?", (pub_url, inst["id"]))
        proxy_manager.set_upstream(pub_url, inst["id"])
        self._set(
            state="READY",
            progress=100,
            message=f"{gpu_name} · ComfyUI 已就绪（本地端口 :{proxy_manager.port}）",
            error="",
        )

    async def release(self, instance_id: str | None = None) -> dict[str, Any]:
        """Stop watchdog, delete active Colab MCP runtime (or stop ComfyUI), and unbind proxy."""
        self._cancel_flag.set()
        proxy_manager.clear_upstream()
        self._set(state="RELEASING", progress=0, message="正在释放云端 GPU 实例...")
        try:
            _watchdog_mgr().stop()
        except Exception:
            pass

        target_id = instance_id or self._instance_id
        targets: list[dict[str, Any]] = []
        if target_id:
            found = fetch_instance(target_id)
            if found:
                targets.append(found)
        else:
            targets = [
                full
                for i in list_instances()
                if i.get("status") == "online" and (full := fetch_instance(i["id"])) is not None
            ]

        released: list[str] = []
        errors: list[str] = []
        for inst in targets:
            rt = inst.get("runtime_name") or ""
            if inst.get("mode") == "mcp_managed" and rt:
                try:
                    get_mcp_client().delete_runtime(rt, allow_missing=True)
                    delete_instance_record(inst["id"])
                    released.append(rt)
                except Exception as exc:
                    errors.append(f"{rt}: {exc}")
            else:
                try:
                    if inst.get("agent_url"):
                        await AgentClient(inst["agent_url"], inst["agent_token"], timeout=8.0).request(
                            "POST", "/comfy/stop", {}
                        )
                except Exception:
                    pass
                update_instance_status(inst["id"], "offline")
                released.append(inst["id"])

        self._set(
            state="COLD",
            progress=0,
            instance_id="",
            gpu_tier="",
            message="云端算力已释放（零费用待命中）",
            error="; ".join(errors),
        )
        return {"released": released, "errors": errors, "status": self.status()}


lifecycle = LifecycleManager()
