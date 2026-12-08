#!/usr/bin/env python3
"""ColabStudio 独立远端控制 Agent（纯 Python 标准库，零第三方依赖）。"""

from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import gzip
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urlparse
from urllib.request import Request, urlopen
import uuid
import zipfile

AGENT_VERSION = "2.1.0"

MODEL_SUBDIRS = [
    "checkpoints",
    "diffusion_models",
    "unet",
    "clip",
    "text_encoders",
    "vae",
    "vae_approx",
    "loras",
    "controlnet",
    "upscale_models",
    "latent_upscale_models",
    "model_patches",
    "clip_vision",
    "audio_encoders",
    "LLM",
    "sams",
    "embeddings",
    "style_models",
    "diffusers",
    "gligen",
    "hypernetworks",
    "photomaker",
    "ultralytics",
    "ipadapter",
]

CACHE_MIN_BYTES = 10 * 1024  # 10 KB


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe_disk_usage(path: Path) -> dict[str, Any] | None:
    try:
        probe = path
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        if not probe.exists():
            return None
        usage = shutil.disk_usage(probe)
        total_gb = round(usage.total / (1024**3), 2)
        used_gb = round(usage.used / (1024**3), 2)
        free_gb = round(usage.free / (1024**3), 2)
        percent = round((usage.used / usage.total) * 100, 1) if usage.total > 0 else 0.0
        return {
            "path": str(path),
            "total_gb": total_gb,
            "used_gb": used_gb,
            "free_gb": free_gb,
            "percent": percent,
        }
    except OSError:
        return None


def _parse_meminfo() -> dict[str, Any] | None:
    meminfo = Path("/proc/meminfo")
    if not meminfo.exists():
        return None
    try:
        values: dict[str, int] = {}
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split(":", 1)
            if len(parts) != 2:
                continue
            num_match = re.search(r"(\d+)", parts[1])
            if num_match:
                values[parts[0].strip()] = int(num_match.group(1))
        total_kb = values.get("MemTotal", 0)
        avail_kb = values.get("MemAvailable", values.get("MemFree", 0))
        if total_kb <= 0:
            return None
        used_kb = max(0, total_kb - avail_kb)
        return {
            "total_gb": round(total_kb / (1024**2), 2),
            "used_gb": round(used_kb / (1024**2), 2),
            "free_gb": round(avail_kb / (1024**2), 2),
            "percent": round((used_kb / total_kb) * 100, 1),
        }
    except OSError:
        return None


def _query_gpu() -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"available": False}
        first_line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        if len(parts) < 5:
            return {"available": False}
        vram_used = float(parts[1])
        vram_total = float(parts[2])
        util = float(parts[3]) if parts[3].replace(".", "", 1).isdigit() else 0.0
        temp = float(parts[4]) if parts[4].replace(".", "", 1).isdigit() else None
        return {
            "available": True,
            "name": parts[0],
            "vram_used_mb": round(vram_used, 1),
            "vram_total_mb": round(vram_total, 1),
            "vram_percent": round((vram_used / vram_total) * 100, 1) if vram_total > 0 else 0.0,
            "utilization_gpu": round(util, 1),
            "temperature_c": temp,
        }
    except (FileNotFoundError, subprocess.SubprocessError, ValueError):
        return {"available": False}


def _parse_size_to_mb(val_str: str, unit: str) -> float:
    val = float(val_str)
    u = unit.lower()
    if u.startswith("g"):
        return val * 1024.0
    if u.startswith("m"):
        return val
    if u.startswith("k"):
        return val / 1024.0
    return val / (1024.0 * 1024.0)


def _parse_eta_seconds(eta_str: str) -> int | None:
    total = 0
    matched = False
    for num, unit in re.findall(r"(\d+)([hms])", eta_str.lower()):
        matched = True
        n = int(num)
        if unit == "h":
            total += n * 3600
        elif unit == "m":
            total += n * 60
        elif unit == "s":
            total += n
    return total if matched else None


def _is_huggingface_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return "huggingface.co" in host or "hf.co" in host or "hf-mirror" in host


def _rewrite_hf_url(url: str, hf_endpoint: str) -> str:
    endpoint = (hf_endpoint or "").strip().rstrip("/")
    if not endpoint or endpoint == "https://huggingface.co":
        return url
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host in ("huggingface.co", "www.huggingface.co", "hf.co"):
        ep = urlparse(endpoint)
        if ep.scheme and ep.netloc:
            return parsed._replace(scheme=ep.scheme, netloc=ep.netloc).geturl()
    return url


def _is_civitai_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return "civitai.com" in host


def _extract_hf_repo_and_path(url: str) -> tuple[str, str, str] | None:
    parsed = urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    for marker in ("resolve", "blob"):
        if marker in parts:
            idx = parts.index(marker)
            if idx >= 2 and idx + 1 < len(parts):
                repo_id = "/".join(parts[:idx])
                revision = parts[idx + 1]
                file_path = "/".join(parts[idx + 2 :])
                if file_path:
                    return repo_id, revision, file_path
    return None


def _has_hf_transfer() -> bool:
    try:
        return (
            importlib.util.find_spec("huggingface_hub") is not None
            and (
                importlib.util.find_spec("hf_transfer") is not None
                or importlib.util.find_spec("hf_xet") is not None
            )
        )
    except Exception:
        return False


def _pip_install_requirements(req_files: list[Path]) -> subprocess.CompletedProcess[str] | None:
    valid = [r for r in req_files if r.exists()]
    if not valid:
        return None
    uv_bin = shutil.which("uv")
    args: list[str] = []
    for rf in valid:
        args.extend(["-r", str(rf)])
    cmd = (
        [uv_bin, "pip", "install", "--system", "-q", *args]
        if uv_bin
        else [sys.executable, "-m", "pip", "install", "-q", *args]
    )
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _missing_simple_requirements(req_file: Path) -> bool:
    """Fast local check via importlib.metadata: returns False when every plain package in requirements.txt is installed."""
    try:
        installed = {
            re.sub(r"[-_.]+", "-", str(d.metadata.get("Name") or "")).lower()
            for d in importlib.metadata.distributions()
        }
        for raw in req_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith(("-", "git+", "http://", "https://")):
                return True
            if ";" in line:
                # Marker expression: play safe and let uv/pip verify only if pkg itself is missing
                line = line.split(";", 1)[0].strip()
            m = re.match(r"^([A-Za-z0-9_.-]+)", line)
            if not m:
                return True
            pkg = re.sub(r"[-_.]+", "-", m.group(1)).lower()
            if pkg not in installed:
                return True
        return False
    except Exception:
        return True


def _wait_for_binary(bin_name: str, max_wait_sec: float = 20.0) -> str | None:
    found = shutil.which(bin_name)
    if found:
        return found
    if not Path("/tmp/colabstudio_tools_install.log").exists():
        return None
    deadline = time.time() + max_wait_sec
    while time.time() < deadline:
        found = shutil.which(bin_name)
        if found:
            return found
        time.sleep(0.4)
    return shutil.which(bin_name)


def _sanitize_filename(name: str) -> str:
    clean = os.path.basename(name.strip().split("?")[0])
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", clean)
    return clean or f"model_{uuid.uuid4().hex[:8]}.safetensors"


def _create_symlink_or_copy(src: Path, dst: Path) -> str:
    """将 dst 链接到 src；若文件系统/权限不允许符号链接则回退为拷贝。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink():
        try:
            if dst.resolve() == src.resolve():
                return "symlink"
        except OSError:
            pass
        dst.unlink(missing_ok=True)
    elif dst.exists():
        if dst.is_file() and src.exists() and dst.stat().st_size == src.stat().st_size:
            return "existing"
        dst.unlink(missing_ok=True)

    try:
        os.symlink(str(src), str(dst))
        return "symlink"
    except OSError:
        shutil.copy2(str(src), str(dst))
        return "copy_fallback"


def _find_cloudflared() -> str | None:
    for cand in ("/usr/local/bin/cloudflared", shutil.which("cloudflared")):
        if cand and Path(cand).exists():
            return str(cand)
    return None


def _http_get_json_quick(url: str, timeout: float = 1.0) -> Any:
    req = Request(url, method="GET")
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_get_text_quick(url: str, timeout: float = 1.0) -> str:
    req = Request(url, method="GET")
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


class AgentState:
    """集中管理 Agent 的下载、节点同步、ComfyUI、llama.cpp、Drive 与日志。"""

    def __init__(
        self,
        workspace: Path,
        drive_root: Path,
        comfy_dir: Path,
        comfy_port: int,
    ) -> None:
        self.start_time = time.time()
        self.workspace = workspace.resolve()
        self.drive_root = drive_root
        self._initial_drive_root = Path(os.path.abspath(str(drive_root)))
        self.comfy_dir = comfy_dir
        self._initial_comfy_dir = Path(os.path.abspath(str(comfy_dir)))
        self.comfy_port = comfy_port
        self.llama_dir = self.workspace / "llama.cpp"

        self.workspace.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._logs: deque[dict[str, Any]] = deque(maxlen=2000)
        self._log_seq = 0

        self._jobs: dict[str, dict[str, Any]] = {}
        self._job_procs: dict[str, subprocess.Popen[Any]] = {}
        self._download_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="dl")

        self._node_sync_status: dict[str, Any] = {
            "running": False,
            "total": 0,
            "completed": 0,
            "current": None,
            "results": [],
            "error": None,
            "updated_at": _now_iso(),
        }
        self._snapshot_status: dict[str, Any] = {
            "running": False,
            "mode": "idle",
            "progress": 0.0,
            "message": "",
            "drive_file_id": None,
            "filename": "",
            "size_bytes": 0,
            "error": None,
            "updated_at": _now_iso(),
        }

        self._comfy_proc: subprocess.Popen[Any] | None = None
        self._comfy_args: list[str] = []
        self._tunnel_proc: subprocess.Popen[Any] | None = None
        self._comfy_public_url: str | None = None
        self._comfy_installing = False

        self._llama_proc: subprocess.Popen[Any] | None = None
        self._llama_tunnel_proc: subprocess.Popen[Any] | None = None
        self._llama_public_url: str | None = None
        self._llama_port: int = 18080
        self._llama_model_path: str = ""
        self._llama_mmproj_path: str = ""
        self._llama_installing: bool = False
        self._llama_install_status: dict[str, Any] = {
            "status": "idle",
            "message": "",
            "progress": 0,
            "updated_at": _now_iso(),
        }
        # Short-lived caches to keep /metrics fast under polling (especially with Drive FUSE & nvidia-smi)
        self._gpu_cache: tuple[float, dict[str, Any]] | None = None
        self._symlink_cache: tuple[float, int] | None = None
        self._disk_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._llama_bin_cache: tuple[float, str | None] | None = None
        self._env_fp_cache: dict[str, Any] | None = None

        self.log("agent", f"ColabStudio Agent v{AGENT_VERSION} 已启动 (workspace={self.workspace})")

    def log(self, source: str, message: str) -> None:
        msg = message.rstrip("\r\n")
        if not msg:
            return
        with self._lock:
            self._log_seq += 1
            self._logs.append(
                {
                    "seq": self._log_seq,
                    "ts": _now_iso(),
                    "source": source,
                    "message": msg,
                }
            )

    def get_logs(self, tail: int = 200, after_seq: int = 0, source: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._logs)
        if after_seq > 0:
            items = [x for x in items if x["seq"] > after_seq]
        if source and source != "all":
            items = [x for x in items if x["source"] == source]
        if tail > 0 and after_seq == 0:
            items = items[-tail:]
        return items

    def is_drive_mounted(self) -> bool:
        drive_mount = Path("/content/drive")
        if self.drive_root.is_relative_to(drive_mount):
            return os.path.ismount(drive_mount)
        return self.drive_root.exists()

    def _invalidate_symlink_cache(self) -> None:
        self._symlink_cache = None

    def count_symlinks(self, *, use_cache: bool = True) -> int:
        now = time.monotonic()
        if use_cache and self._symlink_cache is not None and (now - self._symlink_cache[0]) < 10.0:
            return self._symlink_cache[1]
        models_dir = self.comfy_dir / "models"
        if not models_dir.exists():
            self._symlink_cache = (now, 0)
            return 0
        count = 0
        stack = [str(models_dir)]
        while stack:
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        try:
                            if entry.is_symlink():
                                count += 1
                            elif entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                        except OSError:
                            pass
            except OSError:
                pass
        self._symlink_cache = (now, count)
        return count

    def _cached_disk_usage(self, path: Path, ttl_sec: float = 5.0) -> dict[str, Any] | None:
        key = str(path)
        now = time.monotonic()
        hit = self._disk_cache.get(key)
        if hit is not None and (now - hit[0]) < ttl_sec:
            return hit[1]
        val = _safe_disk_usage(path)
        self._disk_cache[key] = (now, val)
        return val

    def _cached_query_gpu(self, ttl_sec: float = 2.0) -> dict[str, Any]:
        now = time.monotonic()
        hit = self._gpu_cache
        if hit is not None and (now - hit[0]) < ttl_sec:
            return hit[1]
        val = _query_gpu()
        self._gpu_cache = (now, val)
        return val

    def setup_drive(
        self,
        drive_root: str | None = None,
        write_extra_yaml: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if drive_root:
                raw_norm = str(drive_root).replace("\\", "/")
                if ".." in Path(raw_norm).parts:
                    raise ValueError(f"非法的 Drive 路径（包含路径穿越）: {drive_root}")
                cand = Path(os.path.abspath(str(drive_root)))
                drive_mount = Path(os.path.abspath("/content/drive"))
                allowed_drive = (
                    cand == self._initial_drive_root
                    or cand.is_relative_to(self._initial_drive_root)
                    or cand.is_relative_to(drive_mount)
                )
                if not allowed_drive:
                    raise ValueError(f"拒绝设置越界的 Drive 根目录: {drive_root}")
                self.drive_root = cand

        mounted = self.is_drive_mounted()
        created_dirs: list[str] = []
        if mounted or not str(self.drive_root).replace("\\", "/").startswith("/content/drive"):
            try:
                (self.drive_root / "models").mkdir(parents=True, exist_ok=True)
                for sub in [*MODEL_SUBDIRS, "gguf"]:
                    d = self.drive_root / "models" / sub
                    if not d.exists():
                        d.mkdir(parents=True, exist_ok=True)
                        created_dirs.append(sub)
                mounted = True
            except OSError as exc:
                self.log("agent", f"创建 Drive 目录失败: {exc}")
                mounted = False

        yaml_path = self.comfy_dir / "extra_model_paths.yaml"
        yaml_written = False
        if write_extra_yaml and mounted and self.comfy_dir.exists():
            lines = ["colabstudio:", f"  base_path: {self.drive_root}"]
            for sub in MODEL_SUBDIRS:
                lines.append(f"  {sub}: models/{sub}/")
            # Also register sibling `ColabStudio Cache` (used by silent MCP Drive API cache) when present
            cache_sibling = self.drive_root.parent / "ColabStudio Cache"
            if cache_sibling != self.drive_root and (cache_sibling / "models").exists():
                lines.append("")
                lines.append("colabstudio_cache:")
                lines.append(f"  base_path: {cache_sibling}")
                for sub in MODEL_SUBDIRS:
                    lines.append(f"  {sub}: models/{sub}/")
            try:
                yaml_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                yaml_written = True
            except OSError as exc:
                self.log("agent", f"写入 extra_model_paths.yaml 失败: {exc}")

        self._invalidate_symlink_cache()
        self.log("agent", f"Drive 初始化完成 (mounted={mounted}, root={self.drive_root})")
        return {
            "mounted": mounted,
            "drive_root": str(self.drive_root),
            "created_dirs": created_dirs,
            "yaml_written": yaml_written,
            "symlink_count": self.count_symlinks(use_cache=False),
        }

    def get_drive_status(self) -> dict[str, Any]:
        return {
            "mounted": self.is_drive_mounted(),
            "drive_root": str(self.drive_root),
            "symlink_count": self.count_symlinks(),
            "disk": _safe_disk_usage(self.drive_root) if self.is_drive_mounted() else None,
        }

    def resolve_storage_paths(
        self,
        model_type: str,
        filename: str,
        strategy: str,
    ) -> tuple[Path, Path | None, str, str | None]:
        """返回 (download_dest, symlink_or_copy_dest, effective_strategy, warning)。"""
        if model_type == "gguf":
            comfy_target = self.workspace / "models" / "gguf" / filename
            drive_cache = self.drive_root / "models" / "gguf" / filename
        else:
            subdir = model_type if model_type in MODEL_SUBDIRS else "checkpoints"
            comfy_target = self.comfy_dir / "models" / subdir / filename
            drive_cache = self.drive_root / "models" / subdir / filename

        if strategy in ("drive_symlink", "drive_copy"):
            if not self.is_drive_mounted():
                if not str(self.drive_root).replace("\\", "/").startswith("/content/drive"):
                    drive_cache.parent.mkdir(parents=True, exist_ok=True)
                else:
                    return (
                        comfy_target,
                        None,
                        "local_ssd",
                        "Google Drive 未挂载，已自动回退到 local_ssd",
                    )

        if strategy == "drive_symlink":
            return drive_cache, comfy_target, "drive_symlink", None
        if strategy == "drive_copy":
            return drive_cache, comfy_target, "drive_copy", None
        return comfy_target, None, "local_ssd", None

    def _find_llama_server(self, *, use_cache: bool = False) -> str | None:
        now = time.monotonic()
        if use_cache and self._llama_bin_cache is not None and (now - self._llama_bin_cache[0]) < 10.0:
            return self._llama_bin_cache[1]
        candidates = [
            self.llama_dir / "llama-server",
            self.llama_dir / "build" / "bin" / "llama-server",
            Path("/content/llama.cpp/llama-server"),
            Path("/content/llama.cpp/build/bin/llama-server"),
        ]
        found: str | None = None
        for cand in candidates:
            if cand.exists():
                found = str(cand)
                break
        if found is None:
            which = shutil.which("llama-server")
            if which and Path(which).exists():
                found = which
        self._llama_bin_cache = (now, found)
        return found

    def _probe_comfy_health(self) -> dict[str, Any]:
        health = {"ready": False, "queue_running": 0, "queue_pending": 0}
        try:
            qdata = _http_get_json_quick(f"http://127.0.0.1:{self.comfy_port}/queue", timeout=0.8)
            health["ready"] = True
            health["queue_running"] = len(qdata.get("queue_running") or [])
            health["queue_pending"] = len(qdata.get("queue_pending") or [])
        except Exception:
            pass
        return health

    def _probe_llama_health(self, port: int) -> dict[str, Any]:
        health: dict[str, Any] = {
            "ready": False,
            "loading": False,
            "busy_slots": 0,
            "total_slots": 0,
            "prompt_tokens": 0,
            "pred_tokens": 0,
        }
        try:
            req = Request(f"http://127.0.0.1:{port}/slots", method="GET")
            try:
                with urlopen(req, timeout=0.8) as resp:
                    slots = json.loads(resp.read().decode("utf-8", errors="replace"))
                    if isinstance(slots, list):
                        health["ready"] = True
                        health["total_slots"] = len(slots)
                        health["busy_slots"] = sum(
                            1 for s in slots if isinstance(s, dict) and s.get("is_processing")
                        )
            except HTTPError as he:
                if he.code == 503:
                    health["loading"] = True
        except Exception:
            pass

        try:
            mtext = _http_get_text_quick(f"http://127.0.0.1:{port}/metrics", timeout=0.8)
            for mline in mtext.splitlines():
                s = mline.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split()
                if len(parts) < 2:
                    continue
                mname = parts[0].split("{", 1)[0]
                try:
                    mval = int(float(parts[1]))
                except ValueError:
                    continue
                if mname in ("llamacpp:prompt_tokens_total", "llamacpp_prompt_tokens_total"):
                    health["prompt_tokens"] += mval
                elif mname in ("llamacpp:tokens_predicted_total", "llamacpp_tokens_predicted_total"):
                    health["pred_tokens"] += mval
        except Exception:
            pass
        return health

    def get_metrics(self) -> dict[str, Any]:
        with self._lock:
            comfy_running = self._comfy_proc is not None and self._comfy_proc.poll() is None
            if not comfy_running:
                self._comfy_proc = None
            comfy_pid = self._comfy_proc.pid if comfy_running and self._comfy_proc else None
            public_url = self._comfy_public_url if comfy_running else None
            args = list(self._comfy_args)

            llama_running = self._llama_proc is not None and self._llama_proc.poll() is None
            if not llama_running:
                self._llama_proc = None
            llama_pid = self._llama_proc.pid if llama_running and self._llama_proc else None
            llama_url = self._llama_public_url if llama_running else None
            llama_port = self._llama_port
            llama_model = self._llama_model_path if llama_running else ""
            llama_mmproj = self._llama_mmproj_path if llama_running else ""
            llama_installing = self._llama_installing
            llama_install_status = dict(self._llama_install_status)

            jobs = list(self._jobs.values())
            dl_summary = {
                "active_count": sum(1 for j in jobs if j["status"] in ("downloading", "copying")),
                "queued_count": sum(1 for j in jobs if j["status"] == "queued"),
                "completed_count": sum(1 for j in jobs if j["status"] in ("completed", "cached")),
                "failed_count": sum(1 for j in jobs if j["status"] == "failed"),
            }

        comfy_health = self._probe_comfy_health() if comfy_running else None
        llama_health = self._probe_llama_health(llama_port) if llama_running else None
        llama_bin = self._find_llama_server(use_cache=True)
        drive_mounted = self.is_drive_mounted()

        return {
            "agent_version": AGENT_VERSION,
            "uptime_sec": round(time.time() - self.start_time, 1),
            "hostname": socket.gethostname(),
            "gpu": self._cached_query_gpu(),
            "ram": _parse_meminfo(),
            "disk": {
                "workspace": self._cached_disk_usage(self.workspace),
                "drive": self._cached_disk_usage(self.drive_root, ttl_sec=10.0) if drive_mounted else None,
            },
            "drive": {
                "mounted": drive_mounted,
                "drive_root": str(self.drive_root),
                "symlink_count": self.count_symlinks(use_cache=True),
            },
            "comfyui": {
                "installed": (self.comfy_dir / "main.py").exists() and not self._comfy_installing,
                "installing": self._comfy_installing,
                "running": comfy_running,
                "ready": bool(comfy_running and comfy_health is not None and comfy_health.get("ready")),
                "pid": comfy_pid,
                "port": self.comfy_port,
                "public_url": public_url,
                "args": args,
                "health": comfy_health,
            },
            "snapshot": dict(self._snapshot_status),
            "llamacpp": {
                "installed": bool(llama_bin),
                "binary_path": llama_bin,
                "installing": llama_installing,
                "install_status": llama_install_status,
                "running": llama_running,
                "pid": llama_pid,
                "port": llama_port,
                "public_url": llama_url,
                "model_path": llama_model,
                "mmproj_path": llama_mmproj,
                "health": llama_health,
            },
            "downloads": dl_summary,
            "nodes_sync": dict(self._node_sync_status),
        }

    # --- 下载引擎 ---

    def _update_job(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(fields)
                job["updated_at"] = _now_iso()

    def list_downloads(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(j) for j in self._jobs.values()]

    def enqueue_downloads(
        self,
        items: list[dict[str, Any]],
        tokens: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        tokens = tokens or {}
        created: list[dict[str, Any]] = []
        for item in items:
            url = (item.get("url") or "").strip()
            if not url:
                continue
            model_type = (item.get("model_type") or "checkpoints").strip()
            filename = _sanitize_filename(item.get("filename") or item.get("name") or url.split("/")[-1])
            strategy = (item.get("storage_strategy") or "drive_symlink").strip()
            engine = (item.get("engine") or "auto").strip()
            name = item.get("name") or filename
            job_id = uuid.uuid4().hex[:12]

            dl_dest, link_dest, eff_strategy, warn = self.resolve_storage_paths(model_type, filename, strategy)
            job = {
                "id": job_id,
                "name": name,
                "url": url,
                "model_type": model_type,
                "filename": filename,
                "strategy": eff_strategy,
                "engine": engine,
                "status": "queued",
                "progress": 0.0,
                "downloaded_mb": 0.0,
                "total_mb": 0.0,
                "speed_mbps": 0.0,
                "eta_sec": None,
                "target_path": str(link_dest or dl_dest),
                "cache_path": str(dl_dest),
                "warning": warn,
                "error": None,
                "created_at": _now_iso(),
                "updated_at": _now_iso(),
            }
            with self._lock:
                self._jobs[job_id] = job
            created.append(dict(job))
            self._download_executor.submit(self._run_download_job, job_id, dict(item), tokens)
        return created

    def cancel_download(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            job["status"] = "cancelled"
            job["updated_at"] = _now_iso()
            proc = self._job_procs.pop(job_id, None)
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self.log("download", f"已取消下载任务: {job['name']} ({job_id})")
        with self._lock:
            return dict(self._jobs[job_id])

    def _is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return job is None or job["status"] == "cancelled"

    def _finalize_storage(self, job_id: str, dl_dest: Path, link_dest: Path | None, strategy: str) -> None:
        if link_dest is None or dl_dest == link_dest:
            return
        if strategy == "drive_symlink":
            mode = _create_symlink_or_copy(dl_dest, link_dest)
            self._invalidate_symlink_cache()
            self.log("download", f"软链建立完成 ({mode}): {link_dest} -> {dl_dest}")
        elif strategy == "drive_copy":
            self._update_job(job_id, status="copying")
            link_dest.parent.mkdir(parents=True, exist_ok=True)
            if not (link_dest.exists() and link_dest.stat().st_size == dl_dest.stat().st_size):
                shutil.copy2(str(dl_dest), str(link_dest))
            self.log("download", f"已从 Drive 缓存高速拷贝到 SSD: {link_dest}")

    def _run_download_job(self, job_id: str, item: dict[str, Any], tokens: dict[str, Any]) -> None:
        with self._lock:
            job = dict(self._jobs.get(job_id) or {})
        if not job or job["status"] == "cancelled":
            return

        dl_dest = Path(job["cache_path"])
        link_dest = Path(job["target_path"]) if job["target_path"] != job["cache_path"] else None
        strategy = job["strategy"]
        url = job["url"]

        dl_dest.parent.mkdir(parents=True, exist_ok=True)
        aria2_sidecar = Path(str(dl_dest) + ".aria2")

        # 1. 缓存检查（排除截断标记与 HTML 错误页）
        part_sidecar = dl_dest.with_suffix(dl_dest.suffix + ".part")
        is_valid_cache = False
        if (
            dl_dest.exists()
            and dl_dest.stat().st_size > CACHE_MIN_BYTES
            and not aria2_sidecar.exists()
            and not part_sidecar.exists()
        ):
            try:
                with dl_dest.open("rb") as _fh:
                    head = _fh.read(256).lstrip().lower()
                if not head.startswith((b"<!doctype", b"<html", b"<?xml")):
                    is_valid_cache = True
                else:
                    self.log("download", f"检测到疑似错误页面缓存，将重新下载: {job['filename']}")
                    dl_dest.unlink(missing_ok=True)
            except OSError:
                is_valid_cache = False
        if is_valid_cache:
            size_mb = round(dl_dest.stat().st_size / (1024 * 1024), 2)
            self.log("download", f"命中缓存，跳过下载: {job['filename']} ({size_mb} MB)")
            try:
                self._finalize_storage(job_id, dl_dest, link_dest, strategy)
                self._update_job(
                    job_id,
                    status="cached",
                    progress=100.0,
                    downloaded_mb=size_mb,
                    total_mb=size_mb,
                    speed_mbps=0.0,
                    eta_sec=0,
                    engine="cache_hit",
                )
            except Exception as exc:
                self._update_job(job_id, status="failed", error=f"缓存挂载失败: {exc}")
            return

        # 2. 选择下载引擎
        hf_token = (tokens.get("hf_token") or os.environ.get("HF_TOKEN") or "").strip()
        hf_endpoint = (tokens.get("hf_endpoint") or os.environ.get("HF_ENDPOINT") or "https://huggingface.co").strip().rstrip("/")
        civitai_key = (tokens.get("civitai_api_key") or os.environ.get("CIVITAI_API_KEY") or "").strip()
        requested_engine = job["engine"]
        aria2_bin = shutil.which("aria2c")

        try:
            if (
                _is_huggingface_url(url)
                and requested_engine in ("hf_transfer", "auto")
                and _has_hf_transfer()
                and _extract_hf_repo_and_path(url) is not None
            ):
                self._download_via_hf_transfer(job_id, url, dl_dest, hf_token, hf_endpoint)
            elif aria2_bin:
                self._download_via_aria2(job_id, _rewrite_hf_url(url, hf_endpoint), dl_dest, aria2_bin, hf_token, civitai_key)
            else:
                self._download_via_urllib(job_id, _rewrite_hf_url(url, hf_endpoint), dl_dest, hf_token, civitai_key)

            if self._is_cancelled(job_id):
                return

            if not dl_dest.exists() or dl_dest.stat().st_size == 0:
                raise RuntimeError("下载完成后目标文件为空或不存在")

            self._finalize_storage(job_id, dl_dest, link_dest, strategy)
            final_mb = round(dl_dest.stat().st_size / (1024 * 1024), 2)
            self._update_job(
                job_id,
                status="completed",
                progress=100.0,
                downloaded_mb=final_mb,
                total_mb=final_mb,
                speed_mbps=0.0,
                eta_sec=0,
            )
            self.log("download", f"下载完成: {job['filename']} ({final_mb} MB)")
        except Exception as exc:
            if not self._is_cancelled(job_id):
                self._update_job(job_id, status="failed", error=str(exc))
                self.log("download", f"下载失败 [{job['filename']}]: {exc}")

    def _download_via_hf_transfer(
        self,
        job_id: str,
        url: str,
        dl_dest: Path,
        hf_token: str,
        hf_endpoint: str = "https://huggingface.co",
    ) -> None:
        parsed = _extract_hf_repo_and_path(url)
        assert parsed is not None
        repo_id, revision, repo_path = parsed
        self._update_job(job_id, status="downloading", engine="hf_transfer")
        self.log("download", f"使用 hf_transfer 下载 {repo_id}/{repo_path}")

        env = dict(os.environ)
        env["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
        if hf_token:
            env["HF_TOKEN"] = hf_token
        if hf_endpoint and hf_endpoint != "https://huggingface.co":
            env["HF_ENDPOINT"] = hf_endpoint

        # Stage on fast local SSD instead of Drive FUSE when free space allows (avoids 5-10x random-write FUSE penalty)
        use_ssd_stage = False
        if str(dl_dest).replace("\\", "/").startswith("/content/drive"):
            ws_disk = _safe_disk_usage(self.workspace)
            if ws_disk and ws_disk.get("free_gb", 0) >= 35.0:
                use_ssd_stage = True
        staging_dir = (
            (self.workspace / f".hf_stage_{job_id}")
            if use_ssd_stage
            else (dl_dest.parent / f".hf_stage_{job_id}")
        )
        staging_dir.mkdir(parents=True, exist_ok=True)
        script = (
            "import os, shutil; "
            "from pathlib import Path; "
            "from huggingface_hub import hf_hub_download; "
            f"p = hf_hub_download(repo_id={repo_id!r}, filename={repo_path!r}, revision={revision!r}, "
            f"local_dir={str(staging_dir)!r}, token=os.environ.get('HF_TOKEN') or None); "
            f"shutil.move(p, {str(dl_dest)!r})"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        with self._lock:
            self._job_procs[job_id] = proc

        stop_poll = threading.Event()
        t0 = time.time()

        def _poll_staging() -> None:
            while not stop_poll.wait(0.8):
                try:
                    total_sz = sum(
                        f.stat().st_size
                        for f in staging_dir.rglob("*")
                        if f.is_file()
                    )
                    if dl_dest.exists():
                        total_sz = max(total_sz, dl_dest.stat().st_size)
                    if total_sz > 0:
                        elapsed = max(0.1, time.time() - t0)
                        dl_mb = round(total_sz / (1024 * 1024), 2)
                        self._update_job(
                            job_id,
                            downloaded_mb=dl_mb,
                            speed_mbps=round(dl_mb / elapsed, 2),
                        )
                except OSError:
                    pass

        poller = threading.Thread(target=_poll_staging, daemon=True)
        poller.start()
        output_lines: list[str] = []
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                output_lines.append(line.strip())
                if self._is_cancelled(job_id):
                    proc.terminate()
                    break
            rc = proc.wait()
        finally:
            stop_poll.set()
            poller.join(timeout=1.5)
            with self._lock:
                self._job_procs.pop(job_id, None)
            shutil.rmtree(staging_dir, ignore_errors=True)
        if rc != 0 and not self._is_cancelled(job_id):
            raise RuntimeError("hf_transfer 失败: " + " | ".join(output_lines[-5:]))

    def _download_via_aria2(
        self,
        job_id: str,
        url: str,
        dl_dest: Path,
        aria2_bin: str,
        hf_token: str,
        civitai_key: str,
    ) -> None:
        self._update_job(job_id, status="downloading", engine="aria2c_16x")
        target_url = url
        input_lines: list[str] = []
        headers_to_pass: list[str] = []
        if _is_huggingface_url(url) and hf_token:
            headers_to_pass.append(f"Authorization: Bearer {hf_token}")
        elif _is_civitai_url(url) and civitai_key:
            parsed = urlparse(url)
            qs = parse_qs(parsed.query)
            if "token" not in qs:
                sep = "&" if parsed.query else "?"
                target_url = f"{url}{sep}{urlencode({'token': civitai_key})}"
            headers_to_pass.append(f"Authorization: Bearer {civitai_key}")

        input_lines.append(target_url)
        input_lines.append(f"  dir={dl_dest.parent}")
        input_lines.append(f"  out={dl_dest.name}")
        for hdr in headers_to_pass:
            input_lines.append(f"  header={hdr}")

        tmp_fd, tmp_input_path = tempfile.mkstemp(prefix="cs_aria2_", suffix=".txt")
        try:
            os.chmod(tmp_input_path, 0o600)
        except OSError:
            pass
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fp:
            fp.write("\n".join(input_lines) + "\n")

        cmd = [
            aria2_bin,
            "-x",
            "16",
            "-s",
            "16",
            "-k",
            "4M",
            "--min-split-size=4M",
            "--file-allocation=none",
            "-c",
            "--allow-overwrite=true",
            "--summary-interval=1",
            "--console-log-level=warn",
            "-i",
            tmp_input_path,
        ]

        self.log("download", f"启动 aria2c 16线程下载: {dl_dest.name}")
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            with self._lock:
                self._job_procs[job_id] = proc

            tail_lines: deque[str] = deque(maxlen=15)
            assert proc.stdout is not None
            progress_re = re.compile(
                r"([0-9.]+)(B|KiB|MiB|GiB)/([0-9.]+)(B|KiB|MiB|GiB)\((\d+)%\).*?DL:([0-9.]+)(B|KiB|MiB|GiB)(?:.*?ETA:([0-9hms]+))?"
            )
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if line:
                    tail_lines.append(line)
                if self._is_cancelled(job_id):
                    proc.terminate()
                    break
                m = progress_re.search(line)
                if m:
                    dl_mb = round(_parse_size_to_mb(m.group(1), m.group(2)), 2)
                    tot_mb = round(_parse_size_to_mb(m.group(3), m.group(4)), 2)
                    pct = float(m.group(5))
                    spd_mb = round(_parse_size_to_mb(m.group(6), m.group(7)), 2)
                    eta = _parse_eta_seconds(m.group(8)) if m.group(8) else None
                    self._update_job(
                        job_id,
                        progress=pct,
                        downloaded_mb=dl_mb,
                        total_mb=tot_mb,
                        speed_mbps=spd_mb,
                        eta_sec=eta,
                    )
            rc = proc.wait()
            with self._lock:
                self._job_procs.pop(job_id, None)
            if rc != 0 and not self._is_cancelled(job_id):
                raise RuntimeError(f"aria2c 退出码 {rc}: {' | '.join(tail_lines)}")
        finally:
            try:
                Path(tmp_input_path).unlink(missing_ok=True)
            except OSError:
                pass

    def _download_via_urllib(
        self,
        job_id: str,
        url: str,
        dl_dest: Path,
        hf_token: str,
        civitai_key: str,
    ) -> None:
        self._update_job(job_id, status="downloading", engine="urllib_stream")
        headers = {"User-Agent": "ColabStudio-Agent/1.1"}
        target_url = url
        if _is_huggingface_url(url) and hf_token:
            headers["Authorization"] = f"Bearer {hf_token}"
        elif _is_civitai_url(url) and civitai_key:
            parsed = urlparse(url)
            if "token=" not in parsed.query:
                sep = "&" if parsed.query else "?"
                target_url = f"{url}{sep}{urlencode({'token': civitai_key})}"
            headers["Authorization"] = f"Bearer {civitai_key}"

        req = Request(target_url, headers=headers)
        tmp_path = dl_dest.with_suffix(dl_dest.suffix + ".part")
        t0 = time.time()
        downloaded = 0
        try:
            with urlopen(req, timeout=60) as resp:
                total_header = resp.headers.get("Content-Length")
                total_bytes = int(total_header) if total_header and total_header.isdigit() else 0
                total_mb = round(total_bytes / (1024 * 1024), 2) if total_bytes > 0 else 0.0
                with open(tmp_path, "wb") as fp:
                    last_tick = time.time()
                    while True:
                        if self._is_cancelled(job_id):
                            raise RuntimeError("cancelled")
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        fp.write(chunk)
                        downloaded += len(chunk)
                        now = time.time()
                        if now - last_tick >= 0.4:
                            elapsed = max(0.05, now - t0)
                            dl_mb = round(downloaded / (1024 * 1024), 2)
                            speed_mbps = round(dl_mb / elapsed, 2)
                            pct = round((downloaded / total_bytes) * 100, 1) if total_bytes > 0 else 0.0
                            eta = (
                                int((total_bytes - downloaded) / (downloaded / elapsed))
                                if total_bytes > 0 and downloaded > 0
                                else None
                            )
                            self._update_job(
                                job_id,
                                progress=pct,
                                downloaded_mb=dl_mb,
                                total_mb=total_mb,
                                speed_mbps=speed_mbps,
                                eta_sec=eta,
                            )
                            last_tick = now
            shutil.move(str(tmp_path), str(dl_dest))
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    # --- 远端模型资产管理 ---

    def _allowed_model_roots(self) -> list[Path]:
        return [
            (self.workspace / "models").resolve(),
            (self.comfy_dir / "models").resolve(),
            (self.drive_root / "models").resolve(),
        ]

    def _is_under_allowed_model_root(self, candidate: Path) -> bool:
        try:
            if candidate.is_symlink():
                parent_resolved = candidate.parent.resolve()
                return any(
                    parent_resolved == root or parent_resolved.is_relative_to(root)
                    for root in self._allowed_model_roots()
                )
            resolved = candidate.resolve()
            return any(
                resolved != root and resolved.is_relative_to(root)
                for root in self._allowed_model_roots()
            )
        except OSError:
            return False

    def list_models(self) -> dict[str, Any]:
        def _scan_dir(base_dir: Path, app: str, default_cat: str) -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            if not base_dir.exists():
                return found
            base_str = str(base_dir)
            stack: list[tuple[str, str]] = [(base_str, default_cat)]
            while stack:
                cur_dir, cur_cat = stack.pop()
                try:
                    with os.scandir(cur_dir) as it:
                        for entry in it:
                            name = entry.name
                            if name.startswith("."):
                                continue
                            try:
                                is_sym = entry.is_symlink()
                                if not is_sym and entry.is_dir(follow_symlinks=False):
                                    next_cat = name if cur_dir == base_str else cur_cat
                                    stack.append((entry.path, next_cat))
                                    continue
                                if name.endswith((".part", ".tmp", ".aria2")):
                                    continue
                                if not is_sym and not entry.is_file(follow_symlinks=False):
                                    continue
                                try:
                                    st = entry.stat(follow_symlinks=True)
                                except OSError:
                                    st = entry.stat(follow_symlinks=False)
                                found.append(
                                    {
                                        "path": entry.path,
                                        "filename": name,
                                        "app": app,
                                        "category": cur_cat,
                                        "size_bytes": st.st_size,
                                        "mtime": st.st_mtime,
                                        "is_mmproj": "mmproj" in name.lower(),
                                        "is_symlink": is_sym,
                                    }
                                )
                            except OSError:
                                pass
                except OSError:
                    pass
            return found

        roots: list[tuple[Path, str, str]] = [
            (self.workspace / "models" / "gguf", "llamacpp", "gguf"),
            (self.comfy_dir / "models", "comfyui", "checkpoints"),
        ]
        if self.is_drive_mounted():
            roots.append((self.drive_root / "models", "drive", "drive"))

        models: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=len(roots)) as pool:
            for chunk in pool.map(lambda r: _scan_dir(r[0], r[1], r[2]), roots):
                models.extend(chunk)

        models.sort(key=lambda x: (x["app"], x["category"], x["filename"].lower()))
        return {"models": models}

    def move_model(self, src_path: str, target_app: str, target_category: str) -> dict[str, Any]:
        src = Path(os.path.abspath(src_path))
        if not self._is_under_allowed_model_root(src):
            raise ValueError(f"不允许移动模型目录外的文件: {src}")
        if not (src.exists() or src.is_symlink()) or src.is_dir():
            raise FileNotFoundError(f"源文件不存在: {src}")

        cat = (target_category or "").strip()
        if not cat or "/" in cat or "\\" in cat or ".." in cat or cat.startswith("."):
            raise ValueError(f"非法的目标目录名: {cat}")

        drive_models_root = (self.drive_root / "models").resolve()
        is_drive_real = False
        try:
            is_drive_real = (not src.is_symlink()) and src.resolve().is_relative_to(drive_models_root)
        except OSError:
            is_drive_real = False

        if is_drive_real:
            # Keep the real model file persisted inside Google Drive; move between Drive categories and symlink to runtime dir.
            drive_dest_dir = self.drive_root / "models" / ("gguf" if target_app == "llamacpp" else cat)
            drive_dest_dir.mkdir(parents=True, exist_ok=True)
            drive_dest = Path(os.path.abspath(str(drive_dest_dir / src.name)))
            if drive_dest != src:
                if drive_dest.exists() or drive_dest.is_symlink():
                    raise FileExistsError(f"Drive 目标目录已存在同名文件: {drive_dest}")
                shutil.move(str(src), str(drive_dest))
            runtime_dir = (self.workspace / "models" / "gguf") if target_app == "llamacpp" else (self.comfy_dir / "models" / cat)
            runtime_dest = Path(os.path.abspath(str(runtime_dir / drive_dest.name)))
            if target_app != "drive":
                _create_symlink_or_copy(drive_dest, runtime_dest)
            self.log("agent", f"已在 Drive 内移动并同步软链: {src} -> {drive_dest}")
            return {"moved": True, "src": str(src), "dest": str(drive_dest), "preserved_in_drive": True}

        if target_app == "llamacpp":
            dest_dir = self.workspace / "models" / "gguf"
        else:
            dest_dir = self.comfy_dir / "models" / cat

        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = Path(os.path.abspath(str(dest_dir / src.name)))
        if dest == src:
            return {"moved": False, "src": str(src), "dest": str(dest), "reason": "same_path"}
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(f"目标目录已存在同名文件: {dest}")

        shutil.move(str(src), str(dest))
        self.log("agent", f"已移动模型: {src} -> {dest}")
        return {"moved": True, "src": str(src), "dest": str(dest)}

    def delete_model(self, path_str: str) -> dict[str, Any]:
        target = Path(os.path.abspath(path_str))
        if not self._is_under_allowed_model_root(target):
            raise ValueError(f"拒绝删除模型目录外的路径: {target}")
        deleted = False
        if (target.is_symlink() or target.exists()) and not target.is_dir():
            target.unlink()
            deleted = True
            self._invalidate_symlink_cache()
            self.log("agent", f"已删除模型文件: {target}")
        return {"deleted": deleted, "path": str(target)}

    # --- ComfyUI & 节点 ---

    def _ensure_comfy_installed_sync(self) -> dict[str, Any]:
        if (self.comfy_dir / "main.py").exists():
            return {"installed": True, "already_existed": True}
        self._comfy_installing = True
        try:
            self.log("comfy", f"正在克隆 ComfyUI 到 {self.comfy_dir} ...")
            self.comfy_dir.parent.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", "https://github.com/comfyanonymous/ComfyUI.git", str(self.comfy_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr or proc.stdout or "git clone ComfyUI 失败")
            req_file = self.comfy_dir / "requirements.txt"
            if req_file.exists():
                self.log("comfy", "正在安装 ComfyUI 核心依赖 (uv 优先)...")
                pip_proc = _pip_install_requirements([req_file])
                if pip_proc is not None and pip_proc.returncode != 0:
                    self.log("comfy", f"pip 安装警告: {pip_proc.stderr[-300:]}")
            self.log("comfy", "ComfyUI 安装完成")
            return {"installed": True, "already_existed": False}
        finally:
            self._comfy_installing = False

    def install_comfy_async(self, auto_start: bool = False, extra_args: list[str] | None = None, launch_tunnel: bool = True) -> dict[str, Any]:
        if self._comfy_installing:
            return {"started": False, "message": "ComfyUI 正在安装中"}

        def _worker() -> None:
            self._ensure_comfy_installed_sync()
            if auto_start and (self.comfy_dir / "main.py").exists():
                try:
                    self.start_comfy(extra_args=extra_args or [], launch_tunnel=launch_tunnel)
                except Exception as exc:
                    self.log("comfy", f"安装后自动启动失败: {exc}")

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True, "message": "已启动 ComfyUI 安装任务", "auto_start": auto_start}

    def sync_nodes_async(self, nodes: list[dict[str, Any]], comfy_dir: str | None = None) -> dict[str, Any]:
        if comfy_dir:
            cand = Path(os.path.abspath(str(comfy_dir)))
            if not (cand == self._initial_comfy_dir or cand.is_relative_to(self.workspace)):
                raise ValueError(f"拒绝设置工作区外的 ComfyUI 目录: {comfy_dir}")
            self.comfy_dir = cand
        enabled_nodes = [n for n in nodes if n.get("enabled", True) and n.get("repo_url")]
        validated_nodes: list[dict[str, Any]] = []
        for node in enabled_nodes:
            repo_url = str(node["repo_url"]).strip()
            raw_name = str(node.get("name") or repo_url.rstrip("/").split("/")[-1].removesuffix(".git")).strip()
            safe_name = self._validate_node_dirname(raw_name)
            validated_nodes.append({**node, "repo_url": repo_url, "name": safe_name})
        with self._lock:
            if self._node_sync_status.get("running"):
                return {"started": False, "status": dict(self._node_sync_status)}
            self._node_sync_status = {
                "running": True,
                "total": len(validated_nodes),
                "completed": 0,
                "current": "检查 ComfyUI",
                "results": [],
                "error": None,
                "updated_at": _now_iso(),
            }
        threading.Thread(target=self._run_nodes_sync, args=(validated_nodes,), daemon=True).start()
        return {"started": True, "total": len(validated_nodes)}

    def _run_nodes_sync(self, nodes: list[dict[str, Any]]) -> None:
        results: list[dict[str, Any]] = []
        try:
            self._ensure_comfy_installed_sync()
            custom_dir = self.comfy_dir / "custom_nodes"
            custom_dir.mkdir(parents=True, exist_ok=True)
            req_files: list[Path] = []

            def _sync_one(node: dict[str, Any]) -> tuple[dict[str, Any], Path | None]:
                repo_url = node["repo_url"].strip()
                name = node.get("name") or repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
                branch = (node.get("branch") or "").strip()
                target_dir = custom_dir / name
                disabled_dir = custom_dir / f"{name}.disabled"
                with self._lock:
                    self._node_sync_status["current"] = name
                    self._node_sync_status["updated_at"] = _now_iso()

                if target_dir.exists() and (target_dir / ".git").exists():
                    self.log("nodes", f"更新节点 {name} ...")
                    p = subprocess.run(["git", "-C", str(target_dir), "pull", "--ff-only"], capture_output=True, text=True)
                elif disabled_dir.exists():
                    self.log("nodes", f"节点 {name} 已处于禁用状态，跳过安装")
                    return {"name": name, "ok": True, "message": "disabled"}, None
                else:
                    self.log("nodes", f"克隆节点 {name} ({repo_url}) ...")
                    cmd = ["git", "clone", "--depth", "1", "--filter=blob:none"]
                    if branch:
                        cmd.extend(["-b", branch])
                    cmd.extend([repo_url, str(target_dir)])
                    p = subprocess.run(cmd, capture_output=True, text=True)
                    if p.returncode != 0 and "filter" in (p.stderr or "").lower():
                        cmd_fb = ["git", "clone", "--depth", "1"]
                        if branch:
                            cmd_fb.extend(["-b", branch])
                        cmd_fb.extend([repo_url, str(target_dir)])
                        p = subprocess.run(cmd_fb, capture_output=True, text=True)

                ok = p.returncode == 0
                req_hit: Path | None = None
                if not ok:
                    self.log("nodes", f"节点 {name} 同步失败: {p.stderr.strip()}")
                else:
                    req = target_dir / "requirements.txt"
                    if req.exists() and _missing_simple_requirements(req):
                        req_hit = req
                return {"name": name, "ok": ok, "message": "ok" if ok else p.stderr.strip()[-200:]}, req_hit

            if nodes:
                with ThreadPoolExecutor(max_workers=min(6, len(nodes))) as pool:
                    for res_item, req_hit in pool.map(_sync_one, nodes):
                        results.append(res_item)
                        if req_hit is not None:
                            req_files.append(req_hit)
                        with self._lock:
                            self._node_sync_status["completed"] = len(results)
                            self._node_sync_status["results"] = list(results)
                            self._node_sync_status["updated_at"] = _now_iso()

            if req_files:
                self.log("nodes", f"合并安装 {len(req_files)} 个节点的依赖 (uv 优先)...")
                _pip_install_requirements(req_files)

            with self._lock:
                self._node_sync_status["running"] = False
                self._node_sync_status["current"] = None
                self._node_sync_status["updated_at"] = _now_iso()
            self.log("nodes", f"全部自定义节点同步完成 ({len(nodes)} 个)")
        except Exception as exc:
            self.log("nodes", f"节点同步异常: {exc}")
            with self._lock:
                self._node_sync_status["running"] = False
                self._node_sync_status["error"] = str(exc)
                self._node_sync_status["updated_at"] = _now_iso()

    def update_nodes_async(self, dir_names: list[str] | None = None) -> dict[str, Any]:
        custom_dir = self.comfy_dir / "custom_nodes"
        if not custom_dir.exists():
            return {"started": False, "total": 0, "message": "custom_nodes 目录不存在"}

        targets = [self._validate_node_dirname(d) for d in (dir_names or []) if str(d).strip()]
        if not targets:
            targets = [
                p.name
                for p in sorted(custom_dir.iterdir(), key=lambda x: x.name.lower())
                if p.is_dir() and not p.name.startswith(".") and not p.name.endswith(".disabled") and (p / ".git").exists()
            ]
        with self._lock:
            if self._node_sync_status.get("running"):
                return {"started": False, "status": dict(self._node_sync_status)}
            self._node_sync_status = {
                "running": True,
                "total": len(targets),
                "completed": 0,
                "current": "准备更新节点",
                "results": [],
                "error": None,
                "updated_at": _now_iso(),
            }
        threading.Thread(target=self._run_nodes_update, args=(targets,), daemon=True).start()
        return {"started": True, "total": len(targets)}

    def _run_nodes_update(self, targets: list[str]) -> None:
        custom_dir = self.comfy_dir / "custom_nodes"
        results: list[dict[str, Any]] = []
        try:
            req_files: list[Path] = []

            def _update_one(dname: str) -> tuple[dict[str, Any], Path | None]:
                dest = custom_dir / dname
                with self._lock:
                    self._node_sync_status["current"] = dname
                    self._node_sync_status["updated_at"] = _now_iso()
                if not dest.exists() or not (dest / ".git").exists():
                    return {"name": dname, "ok": False, "message": "非 Git 仓库或不存在"}, None
                self.log("nodes", f"更新节点 {dname} ...")
                p = subprocess.run(["git", "-C", str(dest), "pull", "--ff-only"], capture_output=True, text=True)
                ok = p.returncode == 0
                req_hit: Path | None = None
                req = dest / "requirements.txt"
                if ok and req.exists() and "Already up to date." not in (p.stdout or ""):
                    req_hit = req
                return {"name": dname, "ok": ok, "message": "ok" if ok else p.stderr.strip()[-200:]}, req_hit

            if targets:
                with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
                    for res_item, req_hit in pool.map(_update_one, targets):
                        results.append(res_item)
                        if req_hit is not None:
                            req_files.append(req_hit)
                        with self._lock:
                            self._node_sync_status["completed"] = len(results)
                            self._node_sync_status["results"] = list(results)
                            self._node_sync_status["updated_at"] = _now_iso()
            if req_files:
                _pip_install_requirements(req_files)
            with self._lock:
                self._node_sync_status["running"] = False
                self._node_sync_status["current"] = None
                self._node_sync_status["updated_at"] = _now_iso()
            self.log("nodes", f"节点更新完成 ({len(targets)} 个)")
        except Exception as exc:
            self.log("nodes", f"节点更新异常: {exc}")
            with self._lock:
                self._node_sync_status["running"] = False
                self._node_sync_status["error"] = str(exc)
                self._node_sync_status["updated_at"] = _now_iso()

    def _validate_node_dirname(self, dir_name: str) -> str:
        raw = (dir_name or "").strip()
        if not raw or "/" in raw or "\\" in raw or ".." in raw or raw.startswith("."):
            raise ValueError(f"非法的节点目录名: {raw}")
        return raw

    def toggle_node(self, dir_name: str, enable: bool) -> dict[str, Any]:
        raw_name = self._validate_node_dirname(dir_name)
        nodes_dir = self.comfy_dir / "custom_nodes"
        base_name = raw_name[:-9] if raw_name.endswith(".disabled") else raw_name
        target_name = base_name if enable else f"{base_name}.disabled"

        src = nodes_dir / raw_name
        if not src.exists():
            alt = nodes_dir / (f"{base_name}.disabled" if enable else base_name)
            if alt.exists():
                src = alt
        if not src.exists() or not src.is_dir():
            raise FileNotFoundError(f"节点目录不存在: {raw_name}")

        dest = nodes_dir / target_name
        if src.name == dest.name:
            return {"toggled": False, "old_name": src.name, "new_name": dest.name, "enabled": enable}
        if dest.exists():
            raise FileExistsError(f"目标目录已存在，无法切换: {dest.name}")
        src.rename(dest)
        self.log("nodes", f"节点状态切换: {src.name} -> {dest.name}")
        return {"toggled": True, "old_name": src.name, "new_name": dest.name, "enabled": enable}

    def delete_node(self, dir_name: str) -> dict[str, Any]:
        raw_name = self._validate_node_dirname(dir_name)
        nodes_dir = self.comfy_dir / "custom_nodes"
        nodes_dir_abs = Path(os.path.abspath(str(nodes_dir)))
        target = Path(os.path.abspath(str(nodes_dir / raw_name)))
        if target.parent != nodes_dir_abs:
            raise ValueError("非法路径")
        deleted = False
        if target.exists() and target.is_dir():
            shutil.rmtree(target)
            deleted = True
            self.log("nodes", f"已删除自定义节点: {raw_name}")
        return {"deleted": deleted, "dir_name": raw_name}

    def get_nodes_status(self) -> dict[str, Any]:
        custom_dir = self.comfy_dir / "custom_nodes"
        installed: list[str] = []
        node_dirs: list[Path] = []
        if custom_dir.exists():
            try:
                with os.scandir(custom_dir) as it:
                    for entry in it:
                        dname = entry.name
                        if dname.startswith(".") or dname == "__pycache__":
                            continue
                        if entry.is_dir():
                            node_dirs.append(Path(entry.path))
            except OSError:
                pass
        node_dirs.sort(key=lambda x: x.name.lower())
        installed = [p.name for p in node_dirs]

        def _inspect_node(p: Path) -> dict[str, Any]:
            dir_name = p.name
            enabled = not dir_name.endswith(".disabled")
            display_name = dir_name if enabled else dir_name[:-9]
            git_dir = p / ".git"
            has_git = git_dir.exists()
            repo_url = ""
            branch = ""
            commit = ""
            updated_at: int | None = None
            if has_git:
                # Parse .git/config and .git/HEAD directly (zero subprocess overhead!)
                try:
                    cfg_p = git_dir / "config"
                    if cfg_p.is_file():
                        cfg_txt = cfg_p.read_text(encoding="utf-8", errors="ignore")
                        m_orig = re.search(r'\[remote\s+"origin"\][^\[]*?url\s*=\s*(.+)', cfg_txt, re.DOTALL)
                        if m_orig:
                            repo_url = m_orig.group(1).splitlines()[0].strip()
                    head_p = git_dir / "HEAD"
                    if head_p.is_file():
                        head_txt = head_p.read_text(encoding="utf-8", errors="ignore").strip()
                        if head_txt.startswith("ref: refs/heads/"):
                            branch = head_txt[len("ref: refs/heads/") :].strip()
                        elif head_txt:
                            branch = "HEAD"
                            commit = head_txt[:7]
                except OSError:
                    pass
                # Single git log call instead of 4 sequential subprocesses
                try:
                    out = subprocess.check_output(
                        ["git", "-C", str(p), "log", "-1", "--format=%h%x00%ct"],
                        stderr=subprocess.DEVNULL,
                        text=True,
                        timeout=2,
                    ).strip()
                    if "\x00" in out:
                        c_short, c_ts = out.split("\x00", 1)
                        if c_short:
                            commit = c_short.strip()
                        if c_ts.strip().isdigit():
                            updated_at = int(c_ts.strip())
                except Exception:
                    pass
            return {
                "dir_name": dir_name,
                "display_name": display_name,
                "enabled": enabled,
                "has_git": has_git,
                "repo_url": repo_url,
                "branch": branch,
                "commit": commit,
                "updated_at": updated_at,
                "has_requirements": (p / "requirements.txt").exists(),
            }

        nodes_detail: list[dict[str, Any]] = []
        if node_dirs:
            with ThreadPoolExecutor(max_workers=min(8, len(node_dirs))) as pool:
                nodes_detail = list(pool.map(_inspect_node, node_dirs))
        nodes_detail.sort(key=lambda x: x["display_name"].lower())
        with self._lock:
            sync_state = dict(self._node_sync_status)
        return {"installed_nodes": installed, "nodes_detail": nodes_detail, "sync": sync_state}

    def start_comfy(self, extra_args: list[str] | None = None, launch_tunnel: bool = True) -> dict[str, Any]:
        if self._comfy_installing:
            raise BlockingIOError("ComfyUI 正在后台安装依赖或恢复快照，请等待完成后再启动")
        if not (self.comfy_dir / "main.py").exists():
            raise FileNotFoundError(f"ComfyUI 未安装（未找到 {self.comfy_dir / 'main.py'}），请先点击安装 ComfyUI 或同步预设")

        with self._lock:
            if self._comfy_proc is not None and self._comfy_proc.poll() is None:
                return {
                    "started": False,
                    "message": "ComfyUI 已在运行中",
                    "pid": self._comfy_proc.pid,
                    "public_url": self._comfy_public_url,
                }

        args = [a for a in (extra_args or []) if a.strip()]
        cmd = [
            sys.executable,
            str(self.comfy_dir / "main.py"),
            "--listen",
            "0.0.0.0",
            "--port",
            str(self.comfy_port),
            *args,
        ]
        self.log("comfy", f"启动 ComfyUI: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            cwd=str(self.comfy_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with self._lock:
            self._comfy_proc = proc
            self._comfy_args = args
            self._comfy_public_url = None

        threading.Thread(target=self._stream_process_logs, args=(proc, "comfy"), daemon=True).start()

        if launch_tunnel:
            self._start_comfy_tunnel()

        return {
            "started": True,
            "pid": proc.pid,
            "port": self.comfy_port,
            "public_url": self._comfy_public_url,
        }

    def _start_comfy_tunnel(self, attempt: int = 0) -> None:
        if self._tunnel_proc is not None and self._tunnel_proc.poll() is None:
            self._tunnel_proc.terminate()
        cf_bin = _find_cloudflared()
        if not cf_bin:
            self.log("comfy", "未找到 cloudflared，跳过 ComfyUI 公网隧道创建")
            return
        t_proc = subprocess.Popen(
            [cf_bin, "tunnel", "--url", f"http://127.0.0.1:{self.comfy_port}", "--no-autoupdate"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with self._lock:
            self._tunnel_proc = t_proc
        threading.Thread(
            target=self._watch_tunnel_output,
            args=(t_proc, "comfy", attempt),
            daemon=True,
        ).start()

    def _watch_tunnel_output(
        self,
        proc: subprocess.Popen[str],
        target: str,
        attempt: int = 0,
    ) -> None:
        url_re = re.compile(r"(https://[a-z0-9-]+\.trycloudflare\.com)")
        if proc.stdout is None:
            return
        found_url = False
        rate_limited = False
        for line in proc.stdout:
            clean = line.strip()
            m = url_re.search(clean)
            if m and not found_url:
                found_url = True
                url = m.group(1)
                with self._lock:
                    if target == "llama":
                        self._llama_public_url = url
                    else:
                        self._comfy_public_url = url
                self.log(target, f"{target} 公网隧道就绪: {url}")
            elif not found_url and ("429" in clean or "provisioning failed" in clean.lower()):
                rate_limited = True
                self.log(target, f"{target} cloudflared 临时限流 (尝试 {attempt + 1}/6): {clean[:180]}")
                try:
                    proc.terminate()
                except Exception:
                    pass
                break
        if not found_url and rate_limited and target == "comfy" and attempt < 5:
            wait_s = min(12, 2 + attempt * 2)
            time.sleep(wait_s)
            with self._lock:
                still_running = self._comfy_proc is not None and self._comfy_proc.poll() is None
                same_tunnel = self._tunnel_proc is proc
            if still_running and same_tunnel:
                self._start_comfy_tunnel(attempt=attempt + 1)

    def _stream_process_logs(self, proc: subprocess.Popen[str], source: str) -> None:
        if proc.stdout is None:
            return
        for line in proc.stdout:
            self.log(source, line)

    def stop_comfy(self) -> dict[str, Any]:
        with self._lock:
            c_proc = self._comfy_proc
            t_proc = self._tunnel_proc
            self._comfy_proc = None
            self._tunnel_proc = None
            self._comfy_public_url = None
        for p in (c_proc, t_proc):
            if p is not None and p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        self.log("comfy", "ComfyUI 及隧道已停止")
        return {"stopped": True}

    def restart_comfy(self, extra_args: list[str] | None = None, launch_tunnel: bool = True) -> dict[str, Any]:
        prev_args = extra_args if extra_args is not None else list(self._comfy_args)
        self.stop_comfy()
        time.sleep(0.5)
        return self.start_comfy(extra_args=prev_args, launch_tunnel=launch_tunnel)

    # --- llama.cpp 管控 ---

    def _set_llama_install(self, status: str, message: str, progress: int) -> None:
        with self._lock:
            self._llama_install_status = {
                "status": status,
                "message": message,
                "progress": progress,
                "updated_at": _now_iso(),
            }
        self.log("llama", f"[安装 {progress}%] {message}")

    def install_llama_async(self) -> dict[str, Any]:
        with self._lock:
            if self._llama_installing:
                return {"started": False, "message": "llama.cpp 正在安装中", "status": dict(self._llama_install_status)}
            self._llama_installing = True
        self._set_llama_install("running", "正在初始化 llama.cpp 安装任务...", 5)
        threading.Thread(target=self._run_install_llama, daemon=True).start()
        return {"started": True, "message": "已启动 llama.cpp 安装任务"}

    def _run_install_llama(self) -> None:
        try:
            try:
                has_gpu = (
                    subprocess.run(["nvidia-smi"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
                )
            except FileNotFoundError:
                has_gpu = False
            self.llama_dir.mkdir(parents=True, exist_ok=True)
            (self.workspace / "models" / "gguf").mkdir(parents=True, exist_ok=True)

            prebuilt_ok = False
            self._set_llama_install("running", "正在查询 llama.cpp 最新预编译版本...", 20)
            try:
                req = Request(
                    "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest",
                    headers={"User-Agent": "ColabStudio/1.1"},
                )
                with urlopen(req, timeout=20) as resp:
                    rel = json.loads(resp.read().decode("utf-8"))
                # Official stable releases can point to the binary build by tag.
                if any(a.get("name") == "nightly-tag.txt" for a in rel.get("assets", [])):
                    pointer = "https://github.com/ggml-org/llama.cpp/releases/latest/download/nightly-tag.txt"
                    with urlopen(Request(pointer, headers={"User-Agent":"ColabStudio/1.1"}), timeout=20) as resp:
                        build_tag = resp.read(40).decode("ascii").strip()
                    if re.fullmatch(r"b[0-9]+", build_tag):
                        tag_url = "https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/" + build_tag
                        with urlopen(Request(tag_url, headers={"User-Agent":"ColabStudio/1.1"}), timeout=20) as resp:
                            rel = json.loads(resp.read().decode("utf-8"))
                assets = rel.get("assets") or []
                candidates: list[tuple[int, dict[str, Any]]] = []
                for a in assets:
                    name = str(a.get("name") or "").lower()
                    if name.startswith("cudart-"):
                        continue
                    if ("ubuntu" in name or "linux" in name) and "x64" in name and name.endswith((".tar.gz", ".zip")):
                        score = 0
                        if has_gpu and "cuda" in name:
                            score += 10
                        if "vulkan" not in name and "sycl" not in name:
                            score += 2
                        candidates.append((score, a))
                candidates.sort(key=lambda x: x[0], reverse=True)
                if candidates:
                    asset = candidates[0][1]
                    dl_url = asset["browser_download_url"]
                    dl_name = asset["name"]
                    if (not has_gpu) or ("cuda" in dl_name.lower()):
                        archive_path = Path("/tmp") / dl_name
                        self._set_llama_install("running", f"正在下载预编译包 {dl_name}...", 45)
                        req_dl = Request(dl_url, headers={"User-Agent": "ColabStudio/1.1"})
                        with urlopen(req_dl, timeout=180) as r, open(archive_path, "wb") as fp:
                            shutil.copyfileobj(r, fp)
                        extract_dir = Path("/tmp/llama_prebuilt")
                        if extract_dir.exists():
                            shutil.rmtree(extract_dir)
                        extract_dir.mkdir(parents=True, exist_ok=True)
                        if dl_name.endswith(".tar.gz"):
                            with tarfile.open(archive_path, "r:gz") as tf:
                                if hasattr(tarfile, "data_filter"):
                                    tf.extractall(extract_dir, filter="data")
                                else:
                                    root_res = extract_dir.resolve()
                                    for member in tf.getmembers():
                                        dest_m = (extract_dir / member.name).resolve()
                                        if not dest_m.is_relative_to(root_res):
                                            raise ValueError(f"不安全的压缩包路径: {member.name}")
                                    tf.extractall(extract_dir)
                        else:
                            with zipfile.ZipFile(archive_path, "r") as zf:
                                root_res = extract_dir.resolve()
                                for member in zf.namelist():
                                    dest_m = (extract_dir / member).resolve()
                                    if not dest_m.is_relative_to(root_res):
                                        raise ValueError(f"不安全的压缩包路径: {member}")
                                zf.extractall(extract_dir)
                        found_bin = list(extract_dir.rglob("llama-server"))
                        if found_bin:
                            bin_dir = found_bin[0].parent
                            for item in bin_dir.iterdir():
                                if item.is_file() or item.is_symlink():
                                    shutil.copy2(item, self.llama_dir / item.name)
                            srv = self.llama_dir / "llama-server"
                            os.chmod(str(srv), 0o755)
                            env = dict(os.environ)
                            env["LD_LIBRARY_PATH"] = f"{self.llama_dir}:{env.get('LD_LIBRARY_PATH', '')}"
                            chk = subprocess.run([str(srv), "--version"], env=env, capture_output=True, text=True)
                            if chk.returncode == 0:
                                prebuilt_ok = True
                                self._set_llama_install("completed", f"预编译 llama-server 安装完成 ({dl_name})", 100)
                                return
            except Exception as exc:
                self.log("llama", f"预编译包拉取失败，将回退源码编译: {exc}")

            if not prebuilt_ok:
                self._set_llama_install("running", "正在从源码编译 llama-server（首次编译约 3-6 分钟）...", 50)
                src_dir = Path("/tmp/llama_src")
                if not (src_dir / ".git").exists():
                    p = subprocess.run(
                        ["git", "clone", "--depth", "1", "https://github.com/ggml-org/llama.cpp.git", str(src_dir)],
                        capture_output=True,
                        text=True,
                    )
                    if p.returncode != 0:
                        raise RuntimeError(p.stderr or p.stdout)
                else:
                    subprocess.run(["git", "-C", str(src_dir), "pull", "--ff-only"], check=False)
                cuda_flag = "-DGGML_CUDA=ON" if has_gpu else "-DGGML_CUDA=OFF"
                self._set_llama_install("running", f"CMake 配置中 ({cuda_flag})...", 65)
                c1 = subprocess.run(
                    [
                        "cmake",
                        "-S",
                        str(src_dir),
                        "-B",
                        str(src_dir / "build"),
                        cuda_flag,
                        "-DLLAMA_CURL=OFF",
                        "-DCMAKE_BUILD_TYPE=Release",
                    ],
                    capture_output=True,
                    text=True,
                )
                if c1.returncode != 0:
                    raise RuntimeError(c1.stderr[-500:] or c1.stdout[-500:])
                self._set_llama_install("running", "正在编译 llama-server...", 80)
                nproc = str(os.cpu_count() or 2)
                c2 = subprocess.run(
                    ["cmake", "--build", str(src_dir / "build"), "--target", "llama-server", "-j", nproc],
                    capture_output=True,
                    text=True,
                )
                if c2.returncode != 0:
                    raise RuntimeError(c2.stderr[-500:] or c2.stdout[-500:])
                build_bin = src_dir / "build" / "bin"
                for item in build_bin.iterdir():
                    if item.is_file() or item.is_symlink():
                        shutil.copy2(item, self.llama_dir / item.name)
                os.chmod(str(self.llama_dir / "llama-server"), 0o755)
                self._set_llama_install("completed", "llama-server 编译安装完成", 100)
        except Exception as exc:
            self._set_llama_install("failed", f"安装失败: {exc}", 0)
        finally:
            with self._lock:
                self._llama_installing = False

    def start_llama(self, cfg: dict[str, Any]) -> dict[str, Any]:
        model_path = str(cfg.get("model_path") or "").strip()
        if not model_path or not Path(model_path).exists():
            raise FileNotFoundError(f"GGUF 模型文件不存在: {model_path or '(空)'}")

        llama_bin = self._find_llama_server()
        if not llama_bin:
            raise FileNotFoundError("未找到 llama-server，请先点击安装 llama.cpp")

        self.stop_llama()

        port = int(cfg.get("port") or 18080)
        if port == 8080:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    port = 18080
                    self.log("llama", "8080 已被占用，分镜服务使用 18080。")
        env = dict(os.environ)
        bin_dir = str(Path(llama_bin).parent)
        env["LD_LIBRARY_PATH"] = f"{bin_dir}:{self.llama_dir}:{env.get('LD_LIBRARY_PATH', '')}"

        help_out = ""
        try:
            hp = subprocess.run([llama_bin, "--help"], env=env, capture_output=True, text=True, timeout=10)
            help_out = (hp.stdout or "") + (hp.stderr or "")
        except Exception:
            pass

        gpu_layers = cfg.get("gpu_layers")
        ngl = int(gpu_layers) if gpu_layers is not None else 99
        cmd = [
            llama_bin,
            "-m",
            model_path,
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
            "-c",
            str(int(cfg.get("ctx_size") or 8192)),
            "-ngl",
            str(ngl),
            "-np",
            str(int(cfg.get("parallel") or 2)),
        ]

        mmproj = str(cfg.get("mmproj_path") or "").strip()
        if mmproj and Path(mmproj).exists():
            cmd.extend(["--mmproj", mmproj])

        if cfg.get("flash_attn", True):
            if "--flash-attn" in help_out and ("on" in help_out or "auto" in help_out):
                cmd.extend(["--flash-attn", "on"])
            else:
                cmd.append("-fa")

        ctk = str(cfg.get("cache_type_k") or "").strip()
        ctv = str(cfg.get("cache_type_v") or "").strip()
        if ctk and ctk != "f16":
            cmd.extend(["-ctk", ctk])
        if ctv and ctv != "f16":
            cmd.extend(["-ctv", ctv])

        if cfg.get("jinja", True):
            cmd.append("--jinja")
        if "--metrics" in help_out or not help_out:
            cmd.append("--metrics")
        if "--slots" in help_out:
            cmd.append("--slots")

        extra_args = str(cfg.get("extra_args") or "").strip()
        if extra_args:
            cmd.extend(shlex.split(extra_args))

        self.log("llama", f"启动 llama-server: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with self._lock:
            self._llama_proc = proc
            self._llama_port = port
            self._llama_model_path = model_path
            self._llama_mmproj_path = mmproj
            self._llama_public_url = None

        threading.Thread(target=self._stream_process_logs, args=(proc, "llama"), daemon=True).start()

        if cfg.get("enable_tunnel", True):
            cf_bin = _find_cloudflared()
            if cf_bin:
                t_proc = subprocess.Popen(
                    [cf_bin, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                with self._lock:
                    self._llama_tunnel_proc = t_proc
                threading.Thread(target=self._watch_tunnel_output, args=(t_proc, "llama"), daemon=True).start()
            else:
                self.log("llama", "未找到 cloudflared，跳过 llama.cpp 公网隧道创建")

        deadline = time.time() + 6.0
        while time.time() < deadline:
            if proc.poll() is not None:
                recent = "\n".join(x["message"] for x in self.get_logs(tail=15, source="llama"))
                self.stop_llama()
                raise RuntimeError(f"llama-server 启动后立即退出 (code={proc.returncode}): {recent[-400:]}")
            if not cfg.get("enable_tunnel", True) or self._llama_public_url:
                break
            time.sleep(0.3)

        return {
            "started": True,
            "pid": proc.pid,
            "port": port,
            "public_url": self._llama_public_url,
            "model_path": model_path,
            "mmproj_path": mmproj or None,
        }

    def stop_llama(self) -> dict[str, Any]:
        with self._lock:
            l_proc = self._llama_proc
            t_proc = self._llama_tunnel_proc
            self._llama_proc = None
            self._llama_tunnel_proc = None
            self._llama_public_url = None
            self._llama_model_path = ""
            self._llama_mmproj_path = ""
        for p in (l_proc, t_proc):
            if p is not None and p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        self.log("llama", "llama.cpp 及隧道已停止")
        return {"stopped": True}

    def clean_cache(self) -> dict[str, Any]:
        targets = [
            self.comfy_dir / "temp",
            Path.home() / ".cache" / "pip",
            Path("/tmp"),
        ]
        freed_bytes = 0
        cleaned_paths: list[str] = []
        for t in targets:
            if not t.exists() or not t.is_dir():
                continue
            if str(t) == "/tmp":
                for item in t.iterdir():
                    if item.name.endswith((".tmp", ".part", ".tar", ".zip")) or item.name.startswith("pip-"):
                        try:
                            if item.is_file():
                                sz = item.stat().st_size
                                item.unlink(missing_ok=True)
                                freed_bytes += sz
                            elif item.is_dir():
                                sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                                shutil.rmtree(item, ignore_errors=True)
                                freed_bytes += sz
                        except OSError:
                            pass
                cleaned_paths.append("/tmp (temp files)")
            else:
                try:
                    sz = sum(f.stat().st_size for f in t.rglob("*") if f.is_file())
                    shutil.rmtree(t, ignore_errors=True)
                    t.mkdir(parents=True, exist_ok=True)
                    freed_bytes += sz
                    cleaned_paths.append(str(t))
                except OSError:
                    pass
        freed_mb = round(freed_bytes / (1024 * 1024), 2)
        self.log("agent", f"缓存清理完成，释放 {freed_mb} MB")
        return {"freed_mb": freed_mb, "cleaned": cleaned_paths}

    # --- Drive API 直接缓存 & 环境快照（仅接收短期 access_token，绝不落盘或打印） ---

    def get_env_fingerprint(self) -> dict[str, Any]:
        has_zstd = bool(shutil.which("zstd"))
        if self._env_fp_cache is not None:
            cached = dict(self._env_fp_cache)
            cached["has_zstd"] = has_zstd
            cached["ext"] = ".tar.zst" if has_zstd else ".tar.gz"
            return cached

        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}"
        torch_ver = "unknown"
        cuda_ver = "cpu"
        # Fast-path: read dist-info metadata (<2ms) instead of spawning `import torch` (3-8s cold!)
        try:
            raw_ver = importlib.metadata.version("torch")
            if "+" in raw_ver:
                base_v, local_tag = raw_ver.split("+", 1)
                torch_ver = base_v
                mc = re.match(r"cu(\d{2})(\d+)", local_tag.lower())
                if mc:
                    cuda_ver = f"{mc.group(1)}.{mc.group(2)}"
                elif local_tag.lower() == "cpu":
                    cuda_ver = "cpu"
            else:
                torch_ver = raw_ver
        except importlib.metadata.PackageNotFoundError:
            pass
        except Exception:
            pass

        if torch_ver != "unknown" and cuda_ver == "cpu":
            # Only spawn subprocess if metadata didn't carry a +cuXXX tag (e.g. PyPI CUDA wheels)
            try:
                proc = subprocess.run(
                    [sys.executable, "-c", "import torch; print(torch.__version__); print(torch.version.cuda or 'cpu')"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                lines = [x.strip() for x in proc.stdout.splitlines() if x.strip()]
                if lines:
                    torch_ver = lines[0].split("+", 1)[0]
                if len(lines) > 1:
                    cuda_ver = lines[1]
            except Exception:
                pass

        py_tag = f"py{py_ver.replace('.', '')}"
        t_parts = torch_ver.split(".")
        t_tag = f"torch{''.join(t_parts[:2])}" if len(t_parts) >= 2 and t_parts[0].isdigit() else "torchx"
        c_parts = cuda_ver.split(".")
        c_tag = f"cu{''.join(c_parts[:2])}" if len(c_parts) >= 2 and c_parts[0].isdigit() else "cpu"
        result = {
            "python": py_ver,
            "torch": torch_ver,
            "cuda": cuda_ver,
            "tag": f"{py_tag}-{t_tag}-{c_tag}",
            "has_zstd": has_zstd,
            "ext": ".tar.zst" if has_zstd else ".tar.gz",
        }
        self._env_fp_cache = dict(result)
        return result

    def get_snapshot_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._snapshot_status)

    def _safe_filename(self, name: str) -> str:
        clean = os.path.basename((name or "").strip())
        if not clean or clean in (".", "..") or "/" in clean or "\\" in clean:
            raise ValueError(f"非法文件名: {name}")
        return clean

    def _safe_category(self, category: str) -> str:
        clean = (category or "").strip()
        if clean not in MODEL_SUBDIRS and clean != "gguf":
            raise ValueError(f"不支持的模型目录: {category}")
        return clean

    def _drive_resumable_upload(self, local_path: Path, folder_id: str, filename: str, access_token: str, mime: str = "application/octet-stream", app_props: dict[str, str] | None = None, progress_cb: Any = None) -> str:
        if not access_token:
            raise ValueError("缺少短期 Google Drive access_token")
        size = local_path.stat().st_size
        meta: dict[str, Any] = {"name": filename, "mimeType": mime}
        if folder_id:
            meta["parents"] = [folder_id]
        if app_props:
            meta["appProperties"] = app_props
        init_req = Request(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,size",
            data=json.dumps(meta).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": mime,
                "X-Upload-Content-Length": str(size),
            },
        )
        with urlopen(init_req, timeout=60) as resp:
            upload_url = resp.headers.get("Location")
        if not upload_url:
            raise RuntimeError("Drive resumable upload 未返回 Location")

        chunk_size = 64 * 1024 * 1024
        parsed_up = urlparse(upload_url)
        up_host = parsed_up.netloc
        up_path = parsed_up.path + (f"?{parsed_up.query}" if parsed_up.query else "")
        ssl_ctx = ssl.create_default_context()
        conn: http.client.HTTPSConnection | None = None

        def _get_conn() -> http.client.HTTPSConnection:
            nonlocal conn
            if conn is None:
                conn = http.client.HTTPSConnection(up_host, timeout=300, context=ssl_ctx)
            return conn

        offset = 0
        try:
            with local_path.open("rb") as fh:
                while offset < size:
                    fh.seek(offset)
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    end = offset + len(chunk) - 1
                    hdrs = {
                        "Authorization": f"Bearer {access_token}",
                        "Content-Type": mime,
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {offset}-{end}/{size}",
                        "Connection": "keep-alive",
                    }
                    last_err: Exception | None = None
                    for attempt in range(4):
                        try:
                            hc = _get_conn()
                            hc.request("PUT", up_path, body=chunk, headers=hdrs)
                            resp = hc.getresponse()
                            resp_body = resp.read()
                            code = resp.status
                            if code in (200, 201):
                                data = json.loads(resp_body.decode("utf-8", errors="replace") or "{}")
                                if progress_cb:
                                    progress_cb(100.0)
                                return str(data.get("id") or "")
                            if code == 308:
                                rng = resp.getheader("Range") or ""
                                mr = re.search(r"bytes=0-(\d+)", rng)
                                offset = (int(mr.group(1)) + 1) if mr else (end + 1)
                                if progress_cb and size > 0:
                                    progress_cb(round(min(99.0, offset * 100.0 / size), 1))
                                last_err = None
                                break
                            if code in (429, 500, 502, 503, 504) and attempt < 3:
                                time.sleep(1.5 * (2**attempt))
                                continue
                            detail = resp_body.decode("utf-8", errors="replace")[:240]
                            raise RuntimeError(f"Drive 上传失败 HTTP {code}: {detail}")
                        except (OSError, http.client.HTTPException) as exc:
                            last_err = exc
                            if conn is not None:
                                try:
                                    conn.close()
                                except Exception:
                                    pass
                                conn = None
                            if attempt < 3:
                                time.sleep(1.0 * (2**attempt))
                                continue
                            raise RuntimeError(f"Drive 上传连接中断: {exc}") from exc
                    if last_err is not None:
                        raise RuntimeError(f"Drive 上传失败: {last_err}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        raise RuntimeError("Drive 上传未收到完成确认")

    def _drive_download_file(self, file_id: str, dest: Path, access_token: str, progress_cb: Any = None) -> int:
        if not access_token:
            raise ValueError("缺少短期 Google Drive access_token")
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,128}", file_id or ""):
            raise ValueError("非法 Drive file_id")
        dest.parent.mkdir(parents=True, exist_ok=True)
        media_url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
        part = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.part")

        # Fast-path 1: aria2c 16-connection parallel download (~300-800 MB/s inside Colab <-> Google Drive!)
        aria2_bin = shutil.which("aria2c")
        if aria2_bin:
            tmp_fd, tmp_in = tempfile.mkstemp(prefix="cs_gd_", suffix=".txt")
            try:
                try:
                    os.chmod(tmp_in, 0o600)
                except OSError:
                    pass
                with os.fdopen(tmp_fd, "w", encoding="utf-8") as fp:
                    fp.write(
                        f"{media_url}\n"
                        f"  dir={part.parent}\n"
                        f"  out={part.name}\n"
                        f"  header=Authorization: Bearer {access_token}\n"
                    )
                cmd = [
                    aria2_bin,
                    "-x", "16",
                    "-s", "16",
                    "-k", "4M",
                    "--min-split-size=8M",
                    "--file-allocation=none",
                    "--allow-overwrite=true",
                    "--summary-interval=1",
                    "--console-log-level=warn",
                    "-i", tmp_in,
                ]
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
                pct_re = re.compile(r"\((\d+)%\)")
                assert proc.stdout is not None
                for line in proc.stdout:
                    if progress_cb:
                        m = pct_re.search(line)
                        if m:
                            progress_cb(round(min(99.0, float(m.group(1))), 1))
                rc = proc.wait()
                if rc == 0 and part.exists() and part.stat().st_size > 0:
                    written = part.stat().st_size
                    os.replace(part, dest)
                    if progress_cb:
                        progress_cb(100.0)
                    return written
            except Exception:
                pass
            finally:
                try:
                    Path(tmp_in).unlink(missing_ok=True)
                except OSError:
                    pass
                part.unlink(missing_ok=True)
                Path(str(part) + ".aria2").unlink(missing_ok=True)

        # Fallback: single-stream urlopen (8 MB buffer) or 8-thread Range download for >= 32 MB files
        written = 0
        try:
            meta_req = Request(
                f"https://www.googleapis.com/drive/v3/files/{file_id}?fields=size",
                method="GET",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            total_size = 0
            try:
                with urlopen(meta_req, timeout=20) as mr:
                    total_size = int((json.loads(mr.read().decode("utf-8", errors="replace") or "{}")).get("size") or 0)
            except Exception:
                total_size = 0

            if total_size >= 32 * 1024 * 1024:
                n_workers = 8
                slice_sz = (total_size + n_workers - 1) // n_workers
                ranges = [
                    (i * slice_sz, min(total_size - 1, (i + 1) * slice_sz - 1))
                    for i in range(n_workers)
                    if i * slice_sz < total_size
                ]
                with part.open("wb") as fp:
                    fp.truncate(total_size)
                prog_lock = threading.Lock()
                done_bytes = [0]

                def _fetch_range(r_pair: tuple[int, int]) -> None:
                    start, end = r_pair
                    rreq = Request(
                        media_url,
                        method="GET",
                        headers={
                            "Authorization": f"Bearer {access_token}",
                            "Range": f"bytes={start}-{end}",
                        },
                    )
                    with urlopen(rreq, timeout=300) as resp, part.open("r+b") as out:
                        out.seek(start)
                        while True:
                            buf = resp.read(4 * 1024 * 1024)
                            if not buf:
                                break
                            out.write(buf)
                            if progress_cb:
                                with prog_lock:
                                    done_bytes[0] += len(buf)
                                    progress_cb(round(min(99.0, done_bytes[0] * 100.0 / total_size), 1))

                with ThreadPoolExecutor(max_workers=len(ranges)) as pool:
                    list(pool.map(_fetch_range, ranges))
                os.replace(part, dest)
                if progress_cb:
                    progress_cb(100.0)
                return total_size

            req = Request(
                media_url,
                method="GET",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            with urlopen(req, timeout=300) as resp, part.open("wb") as out:
                total = int(resp.headers.get("Content-Length") or total_size or 0)
                while True:
                    buf = resp.read(8 * 1024 * 1024)
                    if not buf:
                        break
                    out.write(buf)
                    written += len(buf)
                    if progress_cb and total > 0:
                        progress_cb(round(min(99.0, written * 100.0 / total), 1))
            os.replace(part, dest)
            if progress_cb:
                progress_cb(100.0)
            return written
        finally:
            part.unlink(missing_ok=True)

    def pull_drive_model(self, file_id: str, category: str, filename: str, access_token: str) -> dict[str, Any]:
        cat = self._safe_category(category)
        fname = self._safe_filename(filename)
        base_dir = (self.workspace / "models" / "gguf") if cat == "gguf" else (self.comfy_dir / "models" / cat)
        dest = base_dir / fname
        if dest.exists() and dest.stat().st_size >= CACHE_MIN_BYTES:
            return {"cached": True, "path": str(dest), "size_bytes": dest.stat().st_size}
        self.log("download", f"从 Google Drive API 并发拉取模型 {cat}/{fname} ...")
        written = self._drive_download_file(file_id, dest, access_token)
        self.log("download", f"Drive 模型拉取完成: {cat}/{fname} ({round(written / (1024**2), 1)} MB)")
        return {"cached": False, "path": str(dest), "size_bytes": written}

    def push_drive_model(self, src_path: str, folder_id: str, filename: str, access_token: str, category: str = "") -> dict[str, Any]:
        src = Path(os.path.abspath(src_path))
        if not self._is_under_allowed_model_root(src) or not src.is_file():
            raise ValueError(f"拒绝上传非法模型路径: {src_path}")
        fname = self._safe_filename(filename or src.name)
        self.log("download", f"备份模型到 Google Drive: {fname} ...")
        props = {"csRole": "model-cache-v1", "category": category or src.parent.name, "filename": fname}
        fid = self._drive_resumable_upload(src, folder_id, fname, access_token, app_props=props)
        self.log("download", f"模型已备份到 Drive: {fname}")
        return {"drive_file_id": fid, "filename": fname, "size_bytes": src.stat().st_size}

    def save_snapshot_async(self, folder_id: str, filename: str, access_token: str, tag: str = "") -> dict[str, Any]:
        if not (self.comfy_dir / "main.py").exists():
            raise FileNotFoundError("ComfyUI 尚未安装，无法制作环境快照")
        if not access_token:
            raise ValueError("缺少短期 Google Drive access_token")
        fname = self._safe_filename(filename)
        with self._lock:
            if self._snapshot_status.get("running"):
                return {"started": False, "status": dict(self._snapshot_status)}
            self._snapshot_status = {
                "running": True,
                "mode": "saving",
                "progress": 5.0,
                "message": "正在打包 ComfyUI 与自定义节点环境快照...",
                "drive_file_id": None,
                "filename": fname,
                "size_bytes": 0,
                "error": None,
                "updated_at": _now_iso(),
            }

        def _worker() -> None:
            archive = Path(tempfile.gettempdir()) / f"cs_snap_{uuid.uuid4().hex}_{fname}"
            try:
                use_zst = fname.endswith(".tar.zst") and bool(shutil.which("zstd"))
                excludes = [
                    "--exclude=models/*",
                    "--exclude=output/*",
                    "--exclude=temp/*",
                    "--exclude=input/*",
                    "--exclude=.git",
                    "--exclude=__pycache__",
                ]
                try:
                    freeze = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True, timeout=30)
                    if freeze.returncode == 0:
                        (self.comfy_dir / ".cs_pip_freeze.txt").write_text(freeze.stdout, encoding="utf-8")
                except Exception:
                    pass
                cmd = ["tar", *excludes, "-C", str(self.comfy_dir.parent)]
                if use_zst:
                    cmd.extend(["-I", "zstd -T0 -3", "-cf", str(archive), self.comfy_dir.name])
                else:
                    cmd.extend(["-czf", str(archive), self.comfy_dir.name])
                self.log("comfy", f"正在制作环境快照 {fname} ...")
                p = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if p.returncode != 0:
                    raise RuntimeError(p.stderr[-300:] or "tar 打包快照失败")
                sz = archive.stat().st_size
                with self._lock:
                    self._snapshot_status.update(progress=30.0, size_bytes=sz, message=f"快照已打包 ({round(sz/(1024**2),1)} MB)，正在上传 Drive...", updated_at=_now_iso())

                def _on_prog(pct: float) -> None:
                    with self._lock:
                        self._snapshot_status.update(progress=round(30.0 + pct * 0.68, 1), updated_at=_now_iso())

                fid = self._drive_resumable_upload(
                    archive,
                    folder_id,
                    fname,
                    access_token,
                    mime="application/octet-stream",
                    app_props={"csRole": "env-snapshot-v1", "envTag": tag or self.get_env_fingerprint()["tag"]},
                    progress_cb=_on_prog,
                )
                self.log("comfy", f"环境快照上传完成: {fname} ({round(sz/(1024**2),1)} MB)")
                with self._lock:
                    self._snapshot_status.update(
                        running=False,
                        mode="saved",
                        progress=100.0,
                        drive_file_id=fid,
                        size_bytes=sz,
                        message="环境快照已保存到 Google Drive",
                        updated_at=_now_iso(),
                    )
            except Exception as exc:
                self.log("comfy", f"环境快照保存失败: {exc}")
                with self._lock:
                    self._snapshot_status.update(
                        running=False,
                        mode="error",
                        error=str(exc),
                        message=f"快照保存失败: {exc}",
                        updated_at=_now_iso(),
                    )
            finally:
                archive.unlink(missing_ok=True)

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True, "filename": fname}

    def restore_snapshot_async(self, file_id: str, filename: str, access_token: str, auto_start: bool = False, extra_args: list[str] | None = None) -> dict[str, Any]:
        if not access_token:
            raise ValueError("缺少短期 Google Drive access_token")
        fname = self._safe_filename(filename or "snapshot.tar.gz")
        with self._lock:
            if self._snapshot_status.get("running") or self._comfy_installing:
                return {"started": False, "status": dict(self._snapshot_status)}
            self._comfy_installing = True
            self._snapshot_status = {
                "running": True,
                "mode": "restoring",
                "progress": 5.0,
                "message": f"正在从 Google Drive 拉取环境快照 {fname}...",
                "drive_file_id": file_id,
                "filename": fname,
                "size_bytes": 0,
                "error": None,
                "updated_at": _now_iso(),
            }

        def _worker() -> None:
            archive = Path(tempfile.gettempdir()) / f"cs_restore_{uuid.uuid4().hex}_{fname}"
            try:
                def _on_prog(pct: float) -> None:
                    with self._lock:
                        self._snapshot_status.update(progress=round(5.0 + pct * 0.55, 1), updated_at=_now_iso())

                self.log("comfy", f"开始恢复 Drive 环境快照 {fname} ...")
                sz = self._drive_download_file(file_id, archive, access_token, progress_cb=_on_prog)
                with self._lock:
                    self._snapshot_status.update(progress=65.0, size_bytes=sz, message="正在解压环境快照...", updated_at=_now_iso())
                self.comfy_dir.parent.mkdir(parents=True, exist_ok=True)
                if fname.endswith(".tar.zst"):
                    zstd_bin = _wait_for_binary("zstd", max_wait_sec=25.0)
                    if not zstd_bin:
                        subprocess.run(
                            "DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends zstd",
                            shell=True,
                            capture_output=True,
                            check=False,
                        )
                        zstd_bin = shutil.which("zstd")
                    if not zstd_bin:
                        raise RuntimeError("未安装 zstd，无法解压 .tar.zst 快照")
                    p = subprocess.run(["tar", "-I", "zstd -d -T0", "-xf", str(archive), "-C", str(self.comfy_dir.parent)], capture_output=True, text=True, check=False)
                    if p.returncode != 0:
                        raise RuntimeError(p.stderr[-300:] or "zstd 解压失败")
                else:
                    with tarfile.open(archive, "r:*") as tf:
                        tf.extractall(path=str(self.comfy_dir.parent), filter="data")
                req = self.comfy_dir / "requirements.txt"
                if req.exists() and _missing_simple_requirements(req):
                    with self._lock:
                        self._snapshot_status.update(progress=82.0, message="正在补齐缺失 Python 依赖 (uv 优先)...", updated_at=_now_iso())
                    _pip_install_requirements([req])
                self.log("comfy", f"Drive 环境快照恢复完成: {fname}")
                with self._lock:
                    self._comfy_installing = False
                    self._snapshot_status.update(
                        running=False,
                        mode="restored",
                        progress=100.0,
                        message="环境快照恢复完成",
                        updated_at=_now_iso(),
                    )
                if auto_start and (self.comfy_dir / "main.py").exists():
                    self.start_comfy(extra_args=extra_args or [], launch_tunnel=True)
            except Exception as exc:
                self.log("comfy", f"环境快照恢复失败: {exc}")
                with self._lock:
                    self._comfy_installing = False
                    self._snapshot_status.update(
                        running=False,
                        mode="error",
                        error=str(exc),
                        message=f"快照恢复失败: {exc}",
                        updated_at=_now_iso(),
                    )
            finally:
                with self._lock:
                    self._comfy_installing = False
                archive.unlink(missing_ok=True)

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True, "filename": fname}

    def exec_command(self, command: str, timeout: int = 30) -> dict[str, Any]:
        self.log("agent", f"$ {command}")
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(self.workspace),
                capture_output=True,
                text=True,
                timeout=max(1, min(timeout, 300)),
            )
            return {
                "returncode": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
            }
        except subprocess.TimeoutExpired as exc:
            return {
                "returncode": -1,
                "stdout": exc.stdout or "" if isinstance(exc.stdout, str) else "",
                "stderr": f"命令执行超时（>{timeout}s）",
            }


class AgentHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], state: AgentState, token: str):
        self.state = state
        self.token = token
        super().__init__(server_address, handler_cls)


class AgentRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: AgentHTTPServer
    MAX_BODY_BYTES = 10 * 1024 * 1024

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _cors_origin(self) -> str | None:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return None
        host = (urlparse(origin).hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            return origin
        return None

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        use_gzip = len(body) >= 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
        if use_gzip:
            body = gzip.compress(body, compresslevel=3)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        cors = self._cors_origin()
        if cors:
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Vary", "Origin, Accept-Encoding" if use_gzip else "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Agent-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        elif use_gzip:
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len or 0)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0:
            raise ValueError("Negative Content-Length")
        if length > self.MAX_BODY_BYTES:
            raise OverflowError(f"Request body exceeds limit ({self.MAX_BODY_BYTES} bytes)")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _check_auth(self) -> bool:
        hdr_token = self.headers.get("X-Agent-Token", "")
        return bool(hdr_token) and secrets.compare_digest(hdr_token, self.server.token)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Content-Length", "0")
        cors = self._cors_origin()
        if cors:
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Agent-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "version": AGENT_VERSION,
                    "uptime_sec": round(time.time() - self.server.state.start_time, 1),
                    "hostname": socket.gethostname(),
                },
            )
            return

        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized: invalid X-Agent-Token"})
            return

        state = self.server.state
        if path == "/metrics":
            self._send_json(200, state.get_metrics())
        elif path == "/drive/status":
            self._send_json(200, state.get_drive_status())
        elif path == "/downloads":
            self._send_json(200, {"items": state.list_downloads()})
        elif path == "/models":
            self._send_json(200, state.list_models())
        elif path == "/nodes/status":
            self._send_json(200, state.get_nodes_status())
        elif path == "/env/fingerprint":
            self._send_json(200, state.get_env_fingerprint())
        elif path == "/snapshot/status":
            self._send_json(200, state.get_snapshot_status())
        elif path == "/logs":
            tail = int((query.get("tail") or ["200"])[0])
            source = (query.get("source") or ["all"])[0]
            self._send_json(200, {"items": state.get_logs(tail=tail, source=source)})
        elif path == "/logs/stream":
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            cors = self._cors_origin()
            if cors:
                self.send_header("Access-Control-Allow-Origin", cors)
                self.send_header("Vary", "Origin")
            self.end_headers()
            last_seq = 0
            try:
                initial = state.get_logs(tail=100)
                for entry in initial:
                    last_seq = max(last_seq, entry["seq"])
                    self.wfile.write(f"data: {json.dumps(entry, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    time.sleep(0.6)
                    new_entries = state.get_logs(tail=0, after_seq=last_seq)
                    if new_entries:
                        for entry in new_entries:
                            last_seq = max(last_seq, entry["seq"])
                            self.wfile.write(f"data: {json.dumps(entry, ensure_ascii=False)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    else:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
        else:
            self._send_json(404, {"error": f"Not found: {path}"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized: invalid X-Agent-Token"})
            return

        try:
            body = self._read_json()
        except OverflowError as exc:
            self._send_json(413, {"error": str(exc)})
            return
        except Exception as exc:
            self._send_json(400, {"error": f"Invalid JSON body: {exc}"})
            return

        state = self.server.state
        try:
            if path == "/drive/setup":
                res = state.setup_drive(
                    drive_root=body.get("drive_root"),
                    write_extra_yaml=body.get("write_extra_yaml", True),
                )
                self._send_json(200, res)
            elif path == "/downloads/batch":
                items = body.get("items") or []
                tokens = body.get("tokens") or {}
                created = state.enqueue_downloads(items, tokens=tokens)
                self._send_json(200, {"queued": len(created), "items": created})
            elif path == "/models/move":
                res = state.move_model(
                    src_path=str(body.get("src_path") or ""),
                    target_app=str(body.get("target_app") or "comfyui"),
                    target_category=str(body.get("target_category") or "checkpoints"),
                )
                self._send_json(200, res)
            elif path == "/nodes/sync":
                res = state.sync_nodes_async(
                    nodes=body.get("nodes") or [],
                    comfy_dir=body.get("comfy_dir"),
                )
                self._send_json(200, res)
            elif path == "/nodes/install":
                urls = [str(u).strip() for u in (body.get("urls") or []) if str(u).strip()]
                if not urls:
                    self._send_json(400, {"error": "urls is required"})
                    return
                res = state.sync_nodes_async(nodes=[{"repo_url": u, "enabled": True} for u in urls])
                self._send_json(200, res)
            elif path == "/nodes/update":
                res = state.update_nodes_async(dir_names=body.get("dir_names") or [])
                self._send_json(200, res)
            elif path == "/nodes/toggle":
                res = state.toggle_node(
                    dir_name=str(body.get("dir_name") or ""),
                    enable=bool(body.get("enable", True)),
                )
                self._send_json(200, res)
            elif path == "/comfy/install":
                self._send_json(
                    200,
                    state.install_comfy_async(
                        auto_start=bool(body.get("auto_start", False)),
                        extra_args=body.get("extra_args") or [],
                        launch_tunnel=bool(body.get("launch_tunnel", True)),
                    ),
                )
            elif path == "/drive_api/pull":
                res = state.pull_drive_model(
                    file_id=str(body.get("file_id") or ""),
                    category=str(body.get("category") or "checkpoints"),
                    filename=str(body.get("filename") or ""),
                    access_token=str(body.get("access_token") or ""),
                )
                self._send_json(200, res)
            elif path == "/drive_api/push":
                res = state.push_drive_model(
                    src_path=str(body.get("src_path") or ""),
                    folder_id=str(body.get("folder_id") or ""),
                    filename=str(body.get("filename") or ""),
                    access_token=str(body.get("access_token") or ""),
                    category=str(body.get("category") or ""),
                )
                self._send_json(200, res)
            elif path == "/snapshot/save":
                res = state.save_snapshot_async(
                    folder_id=str(body.get("folder_id") or ""),
                    filename=str(body.get("filename") or ""),
                    access_token=str(body.get("access_token") or ""),
                    tag=str(body.get("tag") or ""),
                )
                self._send_json(200, res)
            elif path == "/snapshot/restore":
                res = state.restore_snapshot_async(
                    file_id=str(body.get("file_id") or ""),
                    filename=str(body.get("filename") or ""),
                    access_token=str(body.get("access_token") or ""),
                    auto_start=bool(body.get("auto_start", False)),
                    extra_args=body.get("extra_args") or [],
                )
                self._send_json(200, res)
            elif path == "/comfy/start":
                res = state.start_comfy(
                    extra_args=body.get("extra_args") or [],
                    launch_tunnel=bool(body.get("launch_tunnel", True)),
                )
                self._send_json(200, res)
            elif path == "/comfy/stop":
                self._send_json(200, state.stop_comfy())
            elif path == "/comfy/interrupt":
                try:
                    req = Request(f"http://127.0.0.1:{state.comfy_port}/interrupt", data=b"{}", method="POST")
                    with urlopen(req, timeout=3) as _:
                        pass
                except Exception:
                    pass
                self._send_json(200, {"interrupted": True})
            elif path == "/comfy/restart":
                res = state.restart_comfy(
                    extra_args=body.get("extra_args"),
                    launch_tunnel=bool(body.get("launch_tunnel", True)),
                )
                self._send_json(200, res)
            elif path == "/llama/install":
                self._send_json(200, state.install_llama_async())
            elif path == "/llama/start":
                self._send_json(200, state.start_llama(body))
            elif path == "/llama/stop":
                self._send_json(200, state.stop_llama())
            elif path == "/maintenance/clean":
                self._send_json(200, state.clean_cache())
            elif path == "/exec":
                cmd = (body.get("command") or "").strip()
                if not cmd:
                    self._send_json(400, {"error": "command is required"})
                    return
                timeout = int(body.get("timeout") or 30)
                self._send_json(200, state.exec_command(cmd, timeout=timeout))
            else:
                self._send_json(404, {"error": f"Not found: {path}"})
        except BlockingIOError as exc:
            self._send_json(409, {"error": str(exc)})
        except (FileNotFoundError, ValueError, FileExistsError) as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if not self._check_auth():
            self._send_json(401, {"error": "Unauthorized: invalid X-Agent-Token"})
            return

        state = self.server.state
        try:
            if path.startswith("/downloads/"):
                job_id = path.split("/downloads/", 1)[1].strip("/")
                res = state.cancel_download(job_id)
                if res is None:
                    self._send_json(404, {"error": f"Job not found: {job_id}"})
                else:
                    self._send_json(200, res)
            elif path == "/models":
                target_path = (query.get("path") or [""])[0]
                if not target_path:
                    self._send_json(400, {"error": "path query param is required"})
                    return
                self._send_json(200, state.delete_model(target_path))
            elif path.startswith("/nodes/"):
                dir_name = unquote(path.split("/nodes/", 1)[1].strip("/"))
                self._send_json(200, state.delete_node(dir_name))
            else:
                self._send_json(404, {"error": f"Not found: {path}"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})


def main() -> None:
    parser = argparse.ArgumentParser(description="ColabStudio Remote Agent")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--token", default="")
    parser.add_argument("--workspace", default="/content")
    parser.add_argument("--drive-root", default="/content/drive/MyDrive/ColabStudio")
    parser.add_argument("--comfy-dir", default="/content/ComfyUI")
    parser.add_argument("--comfy-port", type=int, default=8188)
    args = parser.parse_args()

    token = args.token.strip() or os.environ.get("COLABSTUDIO_AGENT_TOKEN", "").strip() or secrets.token_hex(16)
    state = AgentState(
        workspace=Path(args.workspace),
        drive_root=Path(args.drive_root),
        comfy_dir=Path(args.comfy_dir),
        comfy_port=args.comfy_port,
    )
    server = AgentHTTPServer((args.host, args.port), AgentRequestHandler, state=state, token=token)
    print(f"[ColabStudio Agent] Listening on http://{args.host}:{args.port} (token=***)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.stop_comfy()
        state.stop_llama()
        server.server_close()


if __name__ == "__main__":
    main()
