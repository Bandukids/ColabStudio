from __future__ import annotations

import base64
import gzip
import json
import secrets
from typing import Any

from ..config import AGENT_FILE


def _load_compressed_agent_b64() -> str:
    raw = AGENT_FILE.read_bytes()
    gz = gzip.compress(raw, compresslevel=9)
    return base64.b64encode(gz).decode("ascii")


def _cell_markdown(source: str) -> dict[str, Any]:
    return {
        "cell_type": "markdown",
        "metadata": {},
        "source": [line + "\n" for line in source.splitlines()],
    }


def _cell_code(source: str) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": [line + "\n" for line in source.splitlines()],
    }


def generate_notebook_bundle(
    preset: dict[str, Any] | None = None,
    mount_drive: bool = True,
    drive_root: str = "/content/drive/MyDrive/ColabStudio",
    tunnel_provider: str = "cloudflared",
    embed_tokens: bool = False,
    auto_deploy_preset: bool = False,
    tokens: dict[str, str] | None = None,
) -> dict[str, Any]:
    tokens = tokens or {}
    agent_b64 = _load_compressed_agent_b64()
    agent_token = secrets.token_hex(16)
    preset_name = preset["name"] if preset else "未绑定预设（手动接管）"
    preset_id = preset["id"] if preset else ""

    models_summary = "\n".join(
        f"- `{m['filename']}` → `{m['model_type']}` ({m['storage_strategy']})"
        for m in (preset.get("models", []) if preset else [])
        if m.get("enabled", True)
    ) or "- 暂无预设模型（可在工作台随时投喂）"

    nodes_summary = "\n".join(
        f"- `{n['name']}` ({n['repo_url']})"
        for n in (preset.get("nodes", []) if preset else [])
        if n.get("enabled", True)
    ) or "- 暂无预设节点"

    cell1_md = (
        f"# ColabStudio × ComfyUI 远端工作台节点\n\n"
        f"**预设配置**: `{preset_name}`  \n"
        f"**Drive 根目录**: `{drive_root}`  \n"
        f"**隧道引擎**: `{tunnel_provider}`\n\n"
        f"### 预设模型清单\n{models_summary}\n\n"
        f"### 预设自定义节点\n{nodes_summary}\n\n"
        "> 运行下方 Cell 后，复制输出末尾的 `COLABSTUDIO://...` 一键连接码粘贴到本地工作台即可接管。"
    )

    # Cell 2: Mount Drive + Tools + Secrets
    drive_code = (
        "from google.colab import drive\n"
        "drive.mount('/content/drive')\n"
        f"os.makedirs({drive_root!r}, exist_ok=True)\n"
        "print('✅ Google Drive 已挂载')\n"
        if mount_drive
        else "print('ℹ️ 已跳过 Google Drive 挂载（将使用 /content 本地 SSD）')\n"
    )

    if embed_tokens:
        hf_expr = repr(tokens.get("hf_token", ""))
        civitai_expr = repr(tokens.get("civitai_api_key", ""))
        ngrok_expr = repr(tokens.get("ngrok_token", ""))
    else:
        hf_expr = "_read_colab_secret('HF_TOKEN')"
        civitai_expr = "_read_colab_secret('CIVITAI_API_KEY')"
        ngrok_expr = "_read_colab_secret('NGROK_TOKEN')"

    cell2_code = f"""# @title 1. 挂载存储、安装高速下载器与隧道工具
import importlib.util, os, shutil, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

def _read_colab_secret(name: str) -> str:
    try:
        from google.colab import userdata
        return (userdata.get(name) or "").strip()
    except Exception:
        return os.environ.get(name, "").strip()

{drive_code}
os.environ["HF_TOKEN"] = {hf_expr}
os.environ["CIVITAI_API_KEY"] = {civitai_expr}
os.environ["NGROK_TOKEN"] = {ngrok_expr}

def _install_apt():
    missing = [p for p, b in (("aria2", "aria2c"), ("zstd", "zstd")) if not shutil.which(b)]
    if missing:
        subprocess.run(f"DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends {{' '.join(missing)}} > /dev/null 2>&1", shell=True)

def _install_py():
    pkgs = [p for p in ("huggingface_hub", "hf_transfer") if importlib.util.find_spec(p) is None]
    if {tunnel_provider!r} == "ngrok" and importlib.util.find_spec("pyngrok") is None:
        pkgs.append("pyngrok")
    if pkgs:
        uv = shutil.which("uv")
        cmd = [uv, "pip", "install", "--system", "-q", *pkgs] if uv else [sys.executable, "-m", "pip", "install", "-q", *pkgs]
        subprocess.run(cmd, check=False)

def _install_cf():
    if not os.path.exists("/usr/local/bin/cloudflared"):
        subprocess.run(
            "curl -fsSL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared",
            shell=True,
        )

with ThreadPoolExecutor(max_workers=3) as _ex:
    list(_ex.map(lambda fn: fn(), (_install_apt, _install_py, _install_cf)))
print("✅ 工具链并行就绪: aria2c + zstd + hf_transfer + cloudflared")
"""

    # Cell 3: Extract colab_agent.py, launch agent + tunnel, print COLABSTUDIO://
    if tunnel_provider == "ngrok":
        tunnel_block = """
from pyngrok import ngrok
ngrok_token = os.environ.get("NGROK_TOKEN", "")
if ngrok_token:
    ngrok.set_auth_token(ngrok_token)
public_url = ngrok.connect(18765, "http").public_url
"""
    else:
        tunnel_block = """
t_log = open("/tmp/colabstudio_agent_tunnel.log", "w", encoding="utf-8")
t_proc = subprocess.Popen(
    ["/usr/local/bin/cloudflared", "tunnel", "--url", "http://127.0.0.1:18765", "--no-autoupdate"],
    stdout=t_log,
    stderr=subprocess.STDOUT,
    text=True,
    start_new_session=True,
    close_fds=True,
)
public_url = ""
deadline = time.time() + 45
while time.time() < deadline:
    try:
        txt = open("/tmp/colabstudio_agent_tunnel.log", "r", encoding="utf-8", errors="replace").read()
        m = re.search(r"(https://[a-z0-9-]+\\.trycloudflare\\.com)", txt)
        if m:
            public_url = m.group(1)
            break
    except OSError:
        pass
    time.sleep(0.5)
"""

    cell3_code = f"""# @title 2. 启动 ColabStudio Agent 并打印一键连接码
import base64, gzip, json, os, re, subprocess, sys, time
from pathlib import Path

AGENT_TOKEN = {agent_token!r}
DRIVE_ROOT = {drive_root!r}
PRESET_ID = {preset_id!r}
AGENT_B64 = {agent_b64!r}

Path("/content/colab_agent.py").write_bytes(gzip.decompress(base64.b64decode(AGENT_B64)))

# 清理旧进程并启动 Agent（仅监听 127.0.0.1，令牌经环境变量传递不入进程命令行）
subprocess.run("pkill -f '/content/colab_agent.py' || true", shell=True)
subprocess.run("pkill -f 'cloudflared tunnel --url http://127.0.0.1:18765' || true", shell=True)
agent_log = open("/content/colabstudio_agent.log", "w", encoding="utf-8")
agent_env = dict(os.environ)
agent_env["COLABSTUDIO_AGENT_TOKEN"] = AGENT_TOKEN
subprocess.Popen(
    [
        sys.executable, "/content/colab_agent.py",
        "--host", "127.0.0.1",
        "--port", "18765",
        "--workspace", "/content",
        "--drive-root", DRIVE_ROOT,
        "--comfy-dir", "/content/ComfyUI",
        "--comfy-port", "8188",
    ],
    env=agent_env,
    stdout=agent_log,
    stderr=subprocess.STDOUT,
    start_new_session=True,
    close_fds=True,
)
time.sleep(1.5)
{tunnel_block}
if not public_url:
    raise RuntimeError("隧道建立超时，请检查网络或切换 ngrok/cloudflared")

payload = {{
    "v": 1,
    "agent_url": public_url,
    "agent_token": AGENT_TOKEN,
    "drive_root": DRIVE_ROOT,
    "preset_id": PRESET_ID,
}}
connect_code = "COLABSTUDIO://" + base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")

print("=" * 72)
print("🚀 ColabStudio Agent 已上线！")
print(f"Agent URL  : {{public_url}}")
print("-" * 72)
print("👇 复制下面整行连接码到 ColabStudio 本地工作台：")
print(connect_code)
print("=" * 72)
"""

    # Cell 4: Optional auto-deploy preset directly from Colab
    models_json = json.dumps(
        [m for m in (preset.get("models", []) if preset else []) if m.get("enabled", True)],
        ensure_ascii=False,
    )
    nodes_json = json.dumps(
        [n for n in (preset.get("nodes", []) if preset else []) if n.get("enabled", True)],
        ensure_ascii=False,
    )
    comfy_args_list = json.dumps((preset.get("comfy_args", "") if preset else "").split(), ensure_ascii=False)

    cell4_code = f"""# @title 3. （可选）直接在 Colab 端触发预设同步与 ComfyUI 启动
import json, urllib.request, time

AUTO_DEPLOY = {auto_deploy_preset!r}
if AUTO_DEPLOY:
    def _post(path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:18765{{path}}",
            data=json.dumps(body).encode("utf-8"),
            headers={{"Content-Type": "application/json", "X-Agent-Token": AGENT_TOKEN}},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    print("Drive 初始化:", _post("/drive/setup", {{"drive_root": DRIVE_ROOT}}))
    nodes = json.loads({nodes_json!r})
    models = json.loads({models_json!r})
    if nodes:
        print("同步节点:", _post("/nodes/sync", {{"nodes": nodes}}))
    if models:
        print("投喂模型下载:", _post("/downloads/batch", {{"items": models}}))
    print("请在本地工作台查看下载进度后启动 ComfyUI，或等待节点安装完成后调用 /comfy/start。")
else:
    print("AUTO_DEPLOY=False，请回到本地 ColabStudio 工作台点击【部署预设】与【启动 ComfyUI】。")
"""

    notebook = {
        "nbformat": 4,
        "nbformat_minor": 0,
        "metadata": {
            "colab": {"provenance": [], "gpuType": "T4"},
            "kernelspec": {"name": "python3", "display_name": "Python 3"},
            "language_info": {"name": "python"},
            "accelerator": "GPU",
        },
        "cells": [
            _cell_markdown(cell1_md),
            _cell_code(cell2_code),
            _cell_code(cell3_code),
            _cell_code(cell4_code),
        ],
    }

    single_cell_snippet = cell2_code.strip() + "\n\n" + cell3_code.strip()
    return {
        "filename": f"ColabStudio_{(preset_id or 'custom').replace('preset-', '')}.ipynb",
        "notebook": notebook,
        "single_cell_snippet": single_cell_snippet,
    }
