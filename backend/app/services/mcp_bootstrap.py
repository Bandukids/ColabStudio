from __future__ import annotations

import base64
import gzip
import json
import re
import secrets
import sys
import threading
import time
from typing import Any

from .. import config

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_client import ColabMcpClient, ColabMcpError, normalize_runtime_name

_client_lock = threading.Lock()
_mcp_client: ColabMcpClient | None = None


def get_mcp_client() -> ColabMcpClient:
    """Return a lazily initialized singleton ColabMcpClient bound to config.TOKEN_PATH."""
    global _mcp_client
    with _client_lock:
        if _mcp_client is None or _mcp_client.token_manager.token_path != config.TOKEN_PATH:
            _mcp_client = ColabMcpClient(token_path=config.TOKEN_PATH)
        return _mcp_client


def reset_mcp_client() -> None:
    global _mcp_client
    with _client_lock:
        if _mcp_client is not None:
            _mcp_client.close()
            _mcp_client = None


def wait_for_runtime_ready(
    client: ColabMcpClient,
    runtime_name: str,
    timeout_sec: float = 180.0,
    poll_interval: float = 0.6,
) -> dict[str, Any]:
    rt = normalize_runtime_name(runtime_name)
    deadline = time.time() + timeout_sec
    last_rt: dict[str, Any] = {}
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        sleep_s = min(1.8, poll_interval + (attempt - 1) * 0.25)
        try:
            last_rt = client.get_runtime(rt)
        except ColabMcpError as exc:
            if "404" in str(exc) or "NOT_FOUND" in str(exc).upper():
                time.sleep(sleep_s)
                continue
            raise
        state = str(last_rt.get("state") or "").upper()
        if not state or "RUNNING" in state or state in ("ACTIVE", "READY"):
            return last_rt
        if any(bad in state for bad in ("ERROR", "FAIL", "DELET", "TERMINAT", "STOP")):
            raise ColabMcpError(f"Colab Runtime 状态异常: {state}", status_code=502, detail=last_rt)
        time.sleep(sleep_s)
    raise ColabMcpError(f"等待 Colab Runtime {rt} 就绪超时", status_code=504, detail=last_rt)


def bootstrap_agent_via_mcp(
    client: ColabMcpClient,
    runtime_name: str,
    drive_root: str = "/content/drive/MyDrive/ColabStudio",
    tunnel_provider: str = "cloudflared",
    ngrok_token: str = "",
) -> dict[str, Any]:
    """通过 Colab MCP execute_code 向远端 Runtime 注入并启动 colab_agent.py 与隧道。"""
    rt = normalize_runtime_name(runtime_name)
    agent_raw = config.AGENT_FILE.read_bytes()
    agent_b64 = base64.b64encode(gzip.compress(agent_raw, compresslevel=9)).decode("ascii")
    agent_token = secrets.token_hex(16)

    if tunnel_provider == "ngrok":
        tunnel_code = (
            "if importlib.util.find_spec('pyngrok') is None:\n"
            "    _uv = shutil.which('uv')\n"
            "    subprocess.run(([_uv, 'pip', 'install', '--system', '-q', 'pyngrok'] if _uv else [sys.executable, '-m', 'pip', 'install', '-q', 'pyngrok']), check=False)\n"
            "from pyngrok import ngrok\n"
            f"if {ngrok_token!r}:\n"
            f"    ngrok.set_auth_token({ngrok_token!r})\n"
            "public_url = ngrok.connect(18765, 'http').public_url\n"
        )
    else:
        tunnel_code = """
if not os.path.exists("/usr/local/bin/cloudflared"):
    subprocess.run(
        "curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared.tmp "
        "|| wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -O /usr/local/bin/cloudflared.tmp",
        shell=True,
    )
    if os.path.exists("/usr/local/bin/cloudflared.tmp"):
        os.chmod("/usr/local/bin/cloudflared.tmp", 0o755)
        os.replace("/usr/local/bin/cloudflared.tmp", "/usr/local/bin/cloudflared")
public_url = ""
last_tunnel_err = ""
for _cf_try in range(6):
    cf_log_path = f"/tmp/colabstudio_agent_tunnel_{_cf_try}.log"
    t_log = open(cf_log_path, "w", encoding="utf-8")
    t_proc = subprocess.Popen(
        ["/usr/local/bin/cloudflared", "tunnel", "--url", "http://127.0.0.1:18765", "--no-autoupdate"],
        stdout=t_log, stderr=subprocess.STDOUT, text=True, start_new_session=True, close_fds=True
    )
    deadline = time.time() + 18
    retry_429 = False
    while time.time() < deadline:
        try:
            txt = open(cf_log_path, "r", encoding="utf-8", errors="replace").read()
            m = re.search(r"(https://[a-z0-9-]+\\.trycloudflare\\.com)", txt)
            if m:
                public_url = m.group(1)
                break
            if "429" in txt or "provisioning failed" in txt.lower():
                last_tunnel_err = txt.strip().splitlines()[-1][:240]
                retry_429 = True
                try:
                    t_proc.terminate()
                except Exception:
                    pass
                break
        except OSError:
            pass
        if t_proc.poll() is not None:
            try:
                txt = open(cf_log_path, "r", encoding="utf-8", errors="replace").read()
                last_tunnel_err = (txt.strip().splitlines() or ["cloudflared exited"])[-1][:240]
            except OSError:
                pass
            retry_429 = True
            break
        time.sleep(0.15)
    if public_url:
        break
    if not retry_429:
        try:
            t_proc.terminate()
        except Exception:
            pass
    time.sleep(min(8, 1.5 + _cf_try * 1.5))
"""

    boot_code = f"""
import base64, gzip, importlib.util, json, os, re, shutil, socket, subprocess, sys, time
from pathlib import Path

os.makedirs("/content", exist_ok=True)
if os.path.ismount("/content/drive"):
    os.makedirs({drive_root!r}, exist_ok=True)

# Write & start colab_agent immediately (zero apt/pip blocking on cold boot!)
Path("/content/colab_agent.py").write_bytes(gzip.decompress(base64.b64decode({agent_b64!r})))

subprocess.run("pkill -f '/content/colab_agent.py' 2>/dev/null || true; pkill -f 'cloudflared tunnel --url http://127.0.0.1:18765' 2>/dev/null || true", shell=True)

log_f = open("/tmp/colabstudio_agent.log", "w", encoding="utf-8")
agent_env = dict(os.environ)
agent_env["COLABSTUDIO_AGENT_TOKEN"] = {agent_token!r}
subprocess.Popen(
    [
        sys.executable, "/content/colab_agent.py",
        "--host", "127.0.0.1",
        "--port", "18765",
        "--workspace", "/content",
        "--drive-root", {drive_root!r},
        "--comfy-dir", "/content/ComfyUI",
        "--comfy-port", "8188",
    ],
    env=agent_env,
    stdout=log_f, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True
)

# Install optional accelerators (aria2, zstd, hf_transfer) asynchronously in background so Agent + tunnel come up in seconds!
_bg_cmds = []
_need_apt = [p for p, b in (("aria2", "aria2c"), ("zstd", "zstd")) if not shutil.which(b)]
if _need_apt:
    _bg_cmds.append(f"DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends {{' '.join(_need_apt)}}")
_need_py = [p for p in ("huggingface_hub", "hf_transfer") if importlib.util.find_spec(p) is None]
if _need_py:
    _uv = shutil.which("uv")
    if _uv:
        _bg_cmds.append(f"{{_uv}} pip install --system -q {{' '.join(_need_py)}}")
    else:
        _bg_cmds.append(f"{{sys.executable}} -m pip install -q {{' '.join(_need_py)}}")
if _bg_cmds:
    _bg_log = open("/tmp/colabstudio_tools_install.log", "w", encoding="utf-8")
    subprocess.Popen(
        ["bash", "-c", " ; ".join(_bg_cmds)],
        stdout=_bg_log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True
    )

# Wait for local agent port readiness (typically <150ms instead of blind 1.5s sleep)
_wait_end = time.time() + 5.0
while time.time() < _wait_end:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as _s:
        if _s.connect_ex(("127.0.0.1", 18765)) == 0:
            break
    time.sleep(0.05)

{tunnel_code}
if not public_url:
    raise RuntimeError("建立 Agent 隧道超时（可在设置中填写 ngrok token）：" + (last_tunnel_err or "no tunnel url"))
payload = {{"v": 1, "agent_url": public_url, "agent_token": {agent_token!r}, "drive_root": {drive_root!r}}}
code = "COLABSTUDIO://" + base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
print("COLAB_STUDIO_JSON:" + json.dumps({{"connect_code": code, **payload}}, ensure_ascii=False))
"""
    res = client.run_studio_script(rt, boot_code, session_suffix="studio-ctrl")
    return {
        "runtime_name": rt,
        "agent_url": res["agent_url"],
        "agent_token": res["agent_token"],
        "connect_code": res["connect_code"],
    }
