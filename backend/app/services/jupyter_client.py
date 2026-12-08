from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
import sys
from typing import Any
from urllib.parse import urlparse
import uuid

import httpx
import websockets

from .. import config
from ..config import AGENT_FILE

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy


class JupyterClientError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _build_headers(token: str) -> dict[str, str]:
    tok = token.strip()
    headers = {"Accept": "application/json"}
    if tok:
        # Colab Runtime Proxy 使用 X-Colab-Runtime-Proxy-Token，标准 Jupyter 兼容 Authorization: token ...
        headers["X-Colab-Runtime-Proxy-Token"] = tok
        headers["Authorization"] = f"token {tok}"
    return headers


async def test_jupyter_connection(jupyter_url: str, jupyter_token: str) -> dict[str, Any]:
    base = jupyter_url.strip().rstrip("/")
    if not base:
        raise JupyterClientError("Jupyter Runtime URL 不能为空", status_code=400)
    headers = _build_headers(jupyter_token)
    try:
        async with httpx.AsyncClient(proxy=resolve_httpx_proxy(base), timeout=10.0, follow_redirects=True) as client:
            status_resp = await client.get(f"{base}/api/status", headers=headers)
            if status_resp.status_code in (401, 403):
                raise JupyterClientError("Jupyter Proxy Token 无效或已过期", status_code=status_resp.status_code)
            if status_resp.status_code >= 400:
                raise JupyterClientError(f"Jupyter 状态接口返回 {status_resp.status_code}: {status_resp.text[:200]}", status_code=status_resp.status_code)
            sessions_resp = await client.get(f"{base}/api/sessions", headers=headers)
            kernels_resp = await client.get(f"{base}/api/kernels", headers=headers)
            return {
                "ok": True,
                "status": status_resp.json() if status_resp.text else {},
                "sessions_count": len(sessions_resp.json()) if sessions_resp.status_code == 200 else 0,
                "kernels_count": len(kernels_resp.json()) if kernels_resp.status_code == 200 else 0,
            }
    except httpx.RequestError as exc:
        raise JupyterClientError(f"无法连接到 Jupyter Runtime ({base}): {exc}", status_code=502) from exc


async def upload_file_to_jupyter(jupyter_url: str, jupyter_token: str, remote_path: str, content: str) -> None:
    base = jupyter_url.strip().rstrip("/")
    headers = _build_headers(jupyter_token)
    payload = {
        "type": "file",
        "format": "text",
        "content": content,
    }
    async with httpx.AsyncClient(proxy=resolve_httpx_proxy(base), timeout=20.0, follow_redirects=True) as client:
        resp = await client.put(f"{base}/api/contents/{remote_path.lstrip('/')}", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise JupyterClientError(f"上传 {remote_path} 到 Jupyter 失败 ({resp.status_code}): {resp.text[:200]}")


async def execute_python_in_jupyter(
    jupyter_url: str,
    jupyter_token: str,
    code: str,
    timeout: float = 90.0,
) -> dict[str, Any]:
    base = jupyter_url.strip().rstrip("/")
    headers = _build_headers(jupyter_token)
    async with httpx.AsyncClient(proxy=resolve_httpx_proxy(base), timeout=15.0, follow_redirects=True) as client:
        k_resp = await client.get(f"{base}/api/kernels", headers=headers)
        kernels = k_resp.json() if k_resp.status_code == 200 else []
        if kernels:
            kernel_id = kernels[0]["id"]
        else:
            c_resp = await client.post(f"{base}/api/kernels", headers=headers, json={"name": "python3"})
            if c_resp.status_code >= 400:
                raise JupyterClientError(f"创建 Jupyter Kernel 失败: {c_resp.text[:200]}")
            kernel_id = c_resp.json()["id"]

    parsed = urlparse(base)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    ws_url = f"{ws_scheme}://{parsed.netloc}{parsed.path}/api/kernels/{kernel_id}/channels"

    msg_id = uuid.uuid4().hex
    session_id = uuid.uuid4().hex
    execute_msg = {
        "header": {
            "msg_id": msg_id,
            "username": "colabstudio",
            "session": session_id,
            "msg_type": "execute_request",
            "version": "5.3",
        },
        "parent_header": {},
        "metadata": {},
        "content": {
            "code": code,
            "silent": False,
            "store_history": False,
            "user_expressions": {},
            "allow_stdin": False,
            "stop_on_error": True,
        },
        "buffers": [],
        "channel": "shell",
    }

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    errors: list[str] = []

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(1.0, float(timeout))
    async with websockets.connect(ws_url, additional_headers=headers, open_timeout=15, close_timeout=5) as ws:
        await ws.send(json.dumps(execute_msg))
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise JupyterClientError(f"远端 Jupyter 执行超时 (>{timeout:.0f}s)", status_code=504)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            except asyncio.TimeoutError as exc:
                raise JupyterClientError(f"远端 Jupyter 等待输出超时 (>{timeout:.0f}s)", status_code=504) from exc
            msg = json.loads(raw)
            if (msg.get("parent_header") or {}).get("msg_id") != msg_id:
                continue
            mtype = msg.get("msg_type")
            content = msg.get("content") or {}
            if mtype == "stream":
                if content.get("name") == "stderr":
                    stderr_chunks.append(content.get("text", ""))
                else:
                    stdout_chunks.append(content.get("text", ""))
            elif mtype == "error":
                errors.append(f"{content.get('ename')}: {content.get('evalue')}")
            elif mtype == "status" and content.get("execution_state") == "idle":
                break

    return {
        "kernel_id": kernel_id,
        "stdout": "".join(stdout_chunks),
        "stderr": "".join(stderr_chunks),
        "errors": errors,
    }


async def bootstrap_agent_via_jupyter(
    jupyter_url: str,
    jupyter_token: str,
    drive_root: str = "/content/drive/MyDrive/ColabStudio",
    mount_drive: bool = True,
    tunnel_provider: str = "cloudflared",
    ngrok_token: str = "",
) -> dict[str, Any]:
    agent_src = AGENT_FILE.read_text(encoding="utf-8")
    await upload_file_to_jupyter(jupyter_url, jupyter_token, "colab_agent.py", agent_src)

    agent_token = secrets.token_hex(16)
    tunnel_code = (
        f"from pyngrok import ngrok\n"
        f"if {ngrok_token!r}: ngrok.set_auth_token({ngrok_token!r})\n"
        f"public_url = ngrok.connect(18765, 'http').public_url\n"
        if tunnel_provider == "ngrok"
        else """
t_log = open("/tmp/colabstudio_agent_tunnel.log", "w", encoding="utf-8")
t_proc = subprocess.Popen(
    ["/usr/local/bin/cloudflared", "tunnel", "--url", "http://127.0.0.1:18765", "--no-autoupdate"],
    stdout=t_log, stderr=subprocess.STDOUT, text=True, start_new_session=True, close_fds=True
)
public_url = ""
deadline = time.time() + 45
while time.time() < deadline:
    try:
        txt = open("/tmp/colabstudio_agent_tunnel.log", "r", encoding="utf-8", errors="replace").read()
        m = re.search(r"(https://[a-z0-9-]+\\.trycloudflare\\.com)", txt)
        if m:
            public_url = m.group(1); break
    except OSError:
        pass
    time.sleep(0.5)
"""
    )

    mount_snippet = (
        f"try:\n    from google.colab import drive\n    drive.mount('/content/drive')\n    os.makedirs({drive_root!r}, exist_ok=True)\nexcept Exception as e:\n    print('Drive mount skipped:', e)\n"
        if mount_drive
        else ""
    )

    boot_code = f"""
import base64, importlib.util, json, os, re, shutil, socket, subprocess, sys, time
{mount_snippet}
agent_path = os.path.abspath("colab_agent.py")
if not os.path.exists(agent_path) and os.path.exists("/content/colab_agent.py"):
    agent_path = "/content/colab_agent.py"

subprocess.run("pkill -f 'colab_agent.py' 2>/dev/null || true; pkill -f 'cloudflared tunnel --url http://127.0.0.1:18765' 2>/dev/null || true", shell=True)
log_f = open("/tmp/colabstudio_agent.log", "w", encoding="utf-8")
agent_env = dict(os.environ)
agent_env["COLABSTUDIO_AGENT_TOKEN"] = {agent_token!r}
subprocess.Popen(
    [sys.executable, agent_path, "--host", "127.0.0.1", "--port", "18765", "--drive-root", {drive_root!r}],
    env=agent_env,
    stdout=log_f, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True
)
_bg_cmds = []
_need_apt = [p for p, b in (("aria2", "aria2c"), ("zstd", "zstd")) if not shutil.which(b)]
if _need_apt:
    _bg_cmds.append(f"DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends {{' '.join(_need_apt)}}")
_need_py = [p for p in ("huggingface_hub", "hf_transfer") if importlib.util.find_spec(p) is None]
if _need_py:
    _uv = shutil.which("uv")
    _bg_cmds.append(f"{{_uv}} pip install --system -q {{' '.join(_need_py)}}" if _uv else f"{{sys.executable}} -m pip install -q {{' '.join(_need_py)}}")
if _bg_cmds:
    _bg_log = open("/tmp/colabstudio_tools_install.log", "w", encoding="utf-8")
    subprocess.Popen(["bash", "-c", " ; ".join(_bg_cmds)], stdout=_bg_log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)

if {tunnel_provider!r} == "ngrok":
    if importlib.util.find_spec("pyngrok") is None:
        _uv = shutil.which("uv")
        subprocess.run(([_uv, "pip", "install", "--system", "-q", "pyngrok"] if _uv else [sys.executable, "-m", "pip", "install", "-q", "pyngrok"]), check=False)
elif not os.path.exists("/usr/local/bin/cloudflared"):
    subprocess.run("curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared", shell=True)

_wait_end = time.time() + 5.0
while time.time() < _wait_end:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as _s:
        if _s.connect_ex(("127.0.0.1", 18765)) == 0:
            break
    time.sleep(0.05)
{tunnel_code}
payload = {{"v": 1, "agent_url": public_url, "agent_token": {agent_token!r}, "drive_root": {drive_root!r}}}
code = "COLABSTUDIO://" + base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
print(code)
"""
    exec_res = await execute_python_in_jupyter(jupyter_url, jupyter_token, boot_code)
    if exec_res["errors"]:
        raise JupyterClientError("远端 Jupyter 执行失败: " + "; ".join(exec_res["errors"]))

    m = re.search(r"COLABSTUDIO://([A-Za-z0-9_\-=]+)", exec_res["stdout"])
    if not m:
        raise JupyterClientError(f"未获取到隧道连接码，远端输出: {exec_res['stdout'][-300:]}")
    raw_json = base64.urlsafe_b64decode(m.group(1) + "===").decode("utf-8")
    info = json.loads(raw_json)
    return {
        "agent_url": info["agent_url"],
        "agent_token": info["agent_token"],
        "connect_code": f"COLABSTUDIO://{m.group(1)}",
        "stdout": exec_res["stdout"],
    }
