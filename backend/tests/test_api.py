from __future__ import annotations

import base64
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
for p in (str(ROOT_DIR), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test.db"
    token_file = tmp_path / "token.json"
    monkeypatch.setenv("COLABSTUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLABSTUDIO_DB_PATH", str(db_file))
    monkeypatch.setenv("COLAB_TOKEN_PATH", str(token_file))

    import app.config as cfg
    import app.db as db_mod
    import app.main as main_mod
    import app.services.mcp_bootstrap as mcp_boot

    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
    monkeypatch.setattr(cfg, "DB_PATH", db_file)
    monkeypatch.setattr(cfg, "TOKEN_PATH", token_file)
    monkeypatch.setattr(cfg, "WATCHDOG_LOG_PATH", tmp_path / "watchdog.log")
    monkeypatch.setattr(cfg, "WATCHDOG_PID_PATH", tmp_path / "watchdog.pid")
    monkeypatch.setattr(db_mod, "DB_PATH", db_file)
    mcp_boot.reset_mcp_client()

    with TestClient(main_mod.app) as c:
        yield c


def test_seed_presets_and_crud(client: TestClient) -> None:
    resp = client.get("/api/presets")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 18
    ids = {p["id"] for p in items}
    assert {
        "preset-z-image-turbo",
        "preset-qwen-image-21",
        "preset-krea-2",
        "preset-minimax-h3-image",
        "preset-minimax-h3-video",
        "preset-ltx25-video",
        "preset-ming3-tts",
        "preset-yue2-music",
        "preset-minimax-music-3",
        "preset-pixal3d",
        "preset-sam31-seg",
        "preset-studio-starter",
        "preset-flux1-dev-fp8",
        "preset-flux1-schnell-fp8",
        "preset-sdxl-fast",
        "preset-wan21-video",
        "preset-llamacpp-qwen3",
        "preset-minimal-clean",
    } <= ids
    # Optional alternative quantizations are persisted with enabled=False
    z_img = next(p for p in items if p["id"] == "preset-z-image-turbo")
    assert any(m["enabled"] is True for m in z_img["models"])
    assert any(m["enabled"] is False for m in z_img["models"])

    # Create
    create_resp = client.post(
        "/api/presets",
        json={
            "name": "测试自定义预设",
            "description": "单元测试用",
            "gpu_tier": "T4",
            "comfy_args": "--fp8_e4m3fn-unet",
            "drive_strategy_default": "drive_symlink",
            "models": [
                {
                    "name": "Test LoRA",
                    "url": "https://huggingface.co/foo/bar/resolve/main/test_lora.safetensors",
                    "source": "huggingface",
                    "model_type": "loras",
                    "filename": "test_lora.safetensors",
                    "storage_strategy": "drive_symlink",
                    "engine": "hf_transfer",
                }
            ],
            "nodes": [{"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"}],
        },
    )
    assert create_resp.status_code == 200
    created = create_resp.json()
    assert created["name"] == "测试自定义预设"
    assert len(created["models"]) == 1

    # Clone & Delete
    clone_resp = client.post(f"/api/presets/{created['id']}/clone")
    assert clone_resp.status_code == 200
    cloned = clone_resp.json()
    assert "(副本)" in cloned["name"]

    del_resp = client.delete(f"/api/presets/{cloned['id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/presets/{cloned['id']}").status_code == 404


def test_url_resolver(client: TestClient) -> None:
    # HuggingFace blob -> resolve & model type inference
    r1 = client.post(
        "/api/presets/resolve-url",
        json={"url": "https://huggingface.co/Comfy-Org/flux1-dev/blob/main/flux1-dev-fp8.safetensors"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["source"] == "huggingface"
    assert d1["normalized_url"] == "https://huggingface.co/Comfy-Org/flux1-dev/resolve/main/flux1-dev-fp8.safetensors"
    assert d1["filename"] == "flux1-dev-fp8.safetensors"
    assert d1["model_type"] == "diffusion_models"
    assert d1["engine"] == "hf_transfer"

    # GGUF URL inference
    r_gguf = client.post(
        "/api/presets/resolve-url",
        json={"url": "https://huggingface.co/unsloth/Qwen3-14B-GGUF/blob/main/Qwen3-14B-Q4_K_M.gguf"},
    )
    assert r_gguf.status_code == 200
    dg = r_gguf.json()
    assert dg["model_type"] == "gguf"
    assert dg["engine"] == "hf_transfer"

    # Civitai URL fallback parsing (offline safe)
    r2 = client.post(
        "/api/presets/resolve-url",
        json={"url": "https://civitai.com/api/download/models/987654?type=Model&format=SafeTensor"},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["source"] == "civitai"
    assert d2["engine"] == "aria2c"

    # Official ComfyUI subfolder paths across new HF repos
    for url, expected_cat in (
        ("https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors", "diffusion_models"),
        ("https://huggingface.co/Comfy-Org/YuE2/resolve/main/audio_encoders/sheetsage2_bf16.safetensors", "audio_encoders"),
        ("https://huggingface.co/Lightricks/LTX-2.5/resolve/main/latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors", "latent_upscale_models"),
        ("https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors", "model_patches"),
    ):
        rr = client.post("/api/presets/resolve-url", json={"url": url})
        assert rr.status_code == 200 and rr.json()["model_type"] == expected_cat


def test_notebook_generation_and_inline_agent_integrity(client: TestClient) -> None:
    resp = client.post(
        "/api/notebook/generate",
        json={
            "preset_id": "preset-flux1-dev-fp8",
            "mount_drive": True,
            "drive_root": "/content/drive/MyDrive/ColabStudio",
            "tunnel_provider": "cloudflared",
            "embed_tokens": False,
            "auto_deploy_preset": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    nb = data["notebook"]
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) == 4

    cell3_src = "".join(nb["cells"][2]["source"])
    m = re.search(r"AGENT_B64 = '([^']+)'", cell3_src)
    assert m is not None
    extracted_agent = gzip.decompress(base64.b64decode(m.group(1))).decode("utf-8")
    compile(extracted_agent, "colab_agent.py", "exec")
    assert "ThreadingHTTPServer" in extracted_agent

    dl_resp = client.post(
        "/api/notebook/download",
        json={"preset_id": "preset-minimal-clean", "mount_drive": True},
    )
    assert dl_resp.status_code == 200
    assert "attachment;" in dl_resp.headers["content-disposition"]


def test_settings_secrets_masking(client: TestClient) -> None:
    r1 = client.put("/api/settings", json={"values": {"hf_token": "hf_secret_12345678"}})
    assert r1.status_code == 200
    items = r1.json()["items"]
    assert items["hf_token"]["is_set"] is True
    assert "12345678" not in items["hf_token"]["value"]
    assert items["hf_token"]["value"].startswith("hf_s")

    # Empty string preserves existing secret
    r2 = client.put("/api/settings", json={"values": {"hf_token": ""}})
    assert r2.json()["items"]["hf_token"]["is_set"] is True

    # Explicit clear
    r3 = client.put("/api/settings", json={"values": {}, "clear_keys": ["hf_token"]})
    assert r3.json()["items"]["hf_token"]["is_set"] is False


def test_real_agent_lifecycle_models_nodes_llama_and_cache(client: TestClient, tmp_path: Path) -> None:
    agent_port = _free_port()
    token = "test_agent_secret_token"
    ws_dir = tmp_path / "workspace"
    drive_dir = tmp_path / "drive_root"
    comfy_dir = tmp_path / "ComfyUI"
    comfy_dir.mkdir(parents=True, exist_ok=True)
    (comfy_dir / "main.py").write_text("print('dummy')\n", encoding="utf-8")
    # 预先创建测试自定义节点目录
    (comfy_dir / "custom_nodes" / "DemoNode").mkdir(parents=True, exist_ok=True)

    payload_bytes = b"SAFETENSORS_TEST_DATA_" * 1000  # ~22 KB (>10KB cache threshold)

    class FileHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload_bytes)))
            self.end_headers()
            self.wfile.write(payload_bytes)

    file_server = ThreadingHTTPServer(("127.0.0.1", 0), FileHandler)
    file_port = file_server.server_address[1]
    threading.Thread(target=file_server.serve_forever, daemon=True).start()

    agent_script = ROOT_DIR / "backend" / "agent" / "colab_agent.py"
    agent_proc = subprocess.Popen(
        [
            sys.executable,
            str(agent_script),
            "--host",
            "127.0.0.1",
            "--port",
            str(agent_port),
            "--token",
            token,
            "--workspace",
            str(ws_dir),
            "--drive-root",
            str(drive_dir),
            "--comfy-dir",
            str(comfy_dir),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    try:
        deadline = time.time() + 10
        ready = False
        import httpx

        while time.time() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{agent_port}/health", timeout=1.0)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.2)
        assert ready, "Agent 未能在 10 秒内就绪"

        # 1. 通过 COLABSTUDIO:// 连接码接入
        code_payload = {
            "v": 1,
            "agent_url": f"http://127.0.0.1:{agent_port}",
            "agent_token": token,
            "drive_root": str(drive_dir),
        }
        code = "COLABSTUDIO://" + base64.urlsafe_b64encode(json.dumps(code_payload).encode()).decode()
        conn_resp = client.post("/api/instances/connect-code", json={"code": code, "name": "本地测试 Agent"})
        assert conn_resp.status_code == 200
        inst = conn_resp.json()
        inst_id = inst["id"]
        assert inst["status"] == "online"

        # 2. Metrics (含 comfyui 与 llamacpp) & Drive Setup & Exec & Logs
        m_resp = client.get(f"/api/instances/{inst_id}/metrics")
        assert m_resp.status_code == 200
        metrics_data = m_resp.json()["metrics"]
        assert metrics_data["comfyui"]["installed"] is True
        assert "llamacpp" in metrics_data
        assert metrics_data["llamacpp"]["running"] is False

        d_resp = client.post(f"/api/instances/{inst_id}/drive/setup", json={"drive_root": str(drive_dir)})
        assert d_resp.status_code == 200
        assert d_resp.json()["mounted"] is True
        assert (drive_dir / "models" / "loras").exists()
        assert (drive_dir / "models" / "gguf").exists()

        e_resp = client.post(f"/api/instances/{inst_id}/exec", json={"command": "echo hello_colabstudio"})
        assert e_resp.status_code == 200
        assert "hello_colabstudio" in e_resp.json()["stdout"]

        l_resp = client.get(f"/api/instances/{inst_id}/logs")
        assert l_resp.status_code == 200
        assert len(l_resp.json()["items"]) > 0

        # 3. 真实下载 + Drive 缓存命中测试
        q1 = client.post(
            f"/api/instances/{inst_id}/downloads/quick",
            json={
                "url": f"http://127.0.0.1:{file_port}/demo_lora.safetensors",
                "filename": "demo_lora.safetensors",
                "model_type": "loras",
                "storage_strategy": "drive_symlink",
                "engine": "urllib",
            },
        )
        assert q1.status_code == 200
        job1_id = q1.json()["items"][0]["id"]

        job1 = None
        dl_deadline = time.time() + 10
        while time.time() < dl_deadline:
            lst = client.get(f"/api/instances/{inst_id}/downloads").json()["items"]
            job1 = next(x for x in lst if x["id"] == job1_id)
            if job1["status"] in ("completed", "failed"):
                break
            time.sleep(0.2)
        assert job1 is not None and job1["status"] == "completed"
        assert (drive_dir / "models" / "loras" / "demo_lora.safetensors").exists()
        assert (comfy_dir / "models" / "loras" / "demo_lora.safetensors").exists()

        # 第二次投喂相同文件应直接命中缓存 (cached)
        q2 = client.post(
            f"/api/instances/{inst_id}/downloads/quick",
            json={
                "url": f"http://127.0.0.1:{file_port}/demo_lora.safetensors",
                "filename": "demo_lora.safetensors",
                "model_type": "loras",
                "storage_strategy": "drive_symlink",
                "engine": "auto",
            },
        )
        assert q2.status_code == 200
        job2_id = q2.json()["items"][0]["id"]
        time.sleep(0.5)
        lst2 = client.get(f"/api/instances/{inst_id}/downloads").json()["items"]
        job2 = next(x for x in lst2 if x["id"] == job2_id)
        assert job2["status"] == "cached"
        assert job2["progress"] == 100.0

        # 4. 远端模型列举、移动与删除
        models_resp = client.get(f"/api/instances/{inst_id}/models")
        assert models_resp.status_code == 200
        comfy_models = [m for m in models_resp.json()["models"] if m["app"] == "comfyui"]
        assert any(m["filename"] == "demo_lora.safetensors" for m in comfy_models)
        src_comfy_model = next(m["path"] for m in comfy_models if m["filename"] == "demo_lora.safetensors")

        mv_resp = client.post(
            f"/api/instances/{inst_id}/models/move",
            json={"src_path": src_comfy_model, "target_app": "comfyui", "target_category": "checkpoints"},
        )
        assert mv_resp.status_code == 200
        assert mv_resp.json()["moved"] is True
        moved_path = mv_resp.json()["dest"]
        assert Path(moved_path).exists()

        del_m_resp = client.delete(f"/api/instances/{inst_id}/models", params={"path": moved_path})
        assert del_m_resp.status_code == 200
        assert del_m_resp.json()["deleted"] is True

        # 5. 远端节点详情、启停与删除
        nodes_resp = client.get(f"/api/instances/{inst_id}/nodes")
        assert nodes_resp.status_code == 200
        details = nodes_resp.json()["nodes_detail"]
        assert any(n["dir_name"] == "DemoNode" and n["enabled"] is True for n in details)

        tog_resp = client.post(
            f"/api/instances/{inst_id}/nodes/toggle",
            json={"dir_name": "DemoNode", "enable": False},
        )
        assert tog_resp.status_code == 200
        assert tog_resp.json()["new_name"] == "DemoNode.disabled"
        assert (comfy_dir / "custom_nodes" / "DemoNode.disabled").exists()

        del_n_resp = client.delete(f"/api/instances/{inst_id}/nodes/DemoNode.disabled")
        assert del_n_resp.status_code == 200
        assert del_n_resp.json()["deleted"] is True

        # 6. llama.cpp 缺模型启动返回 400
        llama_err = client.post(
            f"/api/instances/{inst_id}/llama/start",
            json={"model_path": "/nonexistent/model.gguf"},
        )
        assert llama_err.status_code == 400
    finally:
        agent_proc.terminate()
        try:
            agent_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            agent_proc.kill()
        file_server.shutdown()


def test_mcp_routes_with_mock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.routers.mcp_runtimes as mcp_router

    class FakeMcpClient:
        def __init__(self) -> None:
            self.deleted: list[str] = []

        def check_token_status(self):
            return {"ok": True, "quota_project": "proj-demo", "error": None}

        def list_runtimes(self):
            return [{"name": "runtimes/r-mock-1", "state": "STATE_RUNNING", "runtimeSpec": {"accelerator": "T4"}}]

        def list_runtime_specs(self):
            return [{"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_STANDARD"}]

        def get_subscription(self):
            return {"subscriptionTier": "COLAB_PRO", "paidComputeUnitsBalance": 95}

        def create_runtime(self, variant, accelerator, shape, version=None):
            return {"name": "runtimes/r-new-1", "runtimeSpec": {"variant": variant, "accelerator": accelerator}}

        def get_runtime(self, rt):
            return {"name": rt, "state": "STATE_RUNNING"}

        def delete_runtime(self, rt, allow_missing=True):
            self.deleted.append(rt)
            return {"deleted": True}

    fake = FakeMcpClient()
    monkeypatch.setattr(mcp_router, "get_mcp_client", lambda: fake)
    monkeypatch.setattr(mcp_router, "wait_for_runtime_ready", lambda c, rt: {"name": rt, "state": "STATE_RUNNING"})
    monkeypatch.setattr(
        mcp_router,
        "bootstrap_agent_via_mcp",
        lambda **kwargs: {
            "runtime_name": kwargs["runtime_name"],
            "agent_url": "https://mock-agent.trycloudflare.com",
            "agent_token": "tok123",
            "connect_code": "COLABSTUDIO://mock",
        },
    )

    ov = client.get("/api/mcp/overview")
    assert ov.status_code == 200
    assert ov.json()["token"]["ok"] is True
    assert len(ov.json()["runtimes"]) == 1

    launched = client.post(
        "/api/mcp/runtimes/launch",
        json={"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_STANDARD"},
    )
    assert launched.status_code == 200
    body = launched.json()
    assert body["instance"]["mode"] == "mcp_managed"
    assert body["instance"]["runtime_name"] == "runtimes/r-new-1"
    assert "connect_code" not in body
    assert "agent_token" not in str(body)

    del_rt = client.delete("/api/mcp/runtimes/r-new-1")
    assert del_rt.status_code == 200
    assert "runtimes/r-new-1" in fake.deleted


def test_colab_overview_keeps_successful_reads_after_connection_failure(client, monkeypatch):
    import app.routers.mcp_runtimes as router
    from colab_mcp.colab_client import ColabMcpConnectionError

    class Colab:
        def check_token_status(self):
            return {"ok": True}

        def list_runtimes(self):
            raise ColabMcpConnectionError()

        def list_runtime_specs(self):
            return [{"key": {"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_HIGHMEM"}, "eligible": True}]

        def get_subscription(self):
            return {"tier": "SUBSCRIPTION_TIER_PRO"}

    monkeypatch.setattr(router, "get_mcp_client", Colab)
    result = client.get("/api/mcp/overview").json()
    assert result["token"]["ok"]
    assert result["specs"][0]["key"]["shape"] == "SHAPE_HIGHMEM"
    assert result["subscription"]["tier"] == "SUBSCRIPTION_TIER_PRO"
    assert set(result["errors"]) == {"runtimes"}
    assert "刷新" in result["errors"]["runtimes"]


def test_registry_and_watchdog_routes_with_mock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.routers.registry as reg_router
    import app.routers.watchdog as wd_router

    monkeypatch.setattr(
        reg_router,
        "search_hf_models",
        lambda q, app, limit: {"models": [{"repo_id": "unsloth/Qwen3-14B-GGUF", "downloads": 1000, "likes": 50, "tags": ["gguf"], "private": False}]},
    )
    monkeypatch.setattr(
        reg_router,
        "list_hf_repo_files",
        lambda repo_id: {"repo_id": repo_id, "files": [{"path": "Qwen3-14B-Q4_K_M.gguf", "filename": "Qwen3-14B-Q4_K_M.gguf", "size_bytes": 123, "app": "llamacpp", "suggested_category": "gguf", "quant": "Q4_K_M", "is_mmproj": False}]},
    )
    monkeypatch.setattr(
        reg_router,
        "search_node_registry",
        lambda q, limit: {"total": 1, "nodes": [{"id": "1", "title": "ComfyUI-Manager", "author": "ltdrdata", "description": "Manager", "reference": "", "git_url": "https://github.com/ltdrdata/ComfyUI-Manager.git", "install_type": "git-clone"}]},
    )

    r1 = client.get("/api/hf/search?q=Qwen3&app=llamacpp")
    assert r1.status_code == 200
    assert r1.json()["models"][0]["repo_id"] == "unsloth/Qwen3-14B-GGUF"

    r2 = client.get("/api/hf/repo-files?repo_id=unsloth/Qwen3-14B-GGUF")
    assert r2.status_code == 200
    assert r2.json()["files"][0]["suggested_category"] == "gguf"

    r3 = client.get("/api/nodes/registry?q=Manager")
    assert r3.status_code == 200
    assert r3.json()["nodes"][0]["title"] == "ComfyUI-Manager"

    class FakeWdMgr:
        def __init__(self) -> None:
            self.running = False

        def status(self):
            return {"running": self.running, "pid": 999 if self.running else None, "mode": "comfyui", "runtime": "runtimes/r-1", "target_url": "https://x.trycloudflare.com", "idle_minutes": 15, "poll_seconds": 30, "started_at": 1.0, "latest_log": "ok"}

        def start(self, **kwargs):
            self.running = True
            return self.status()

        def stop(self):
            self.running = False
            return {"stopped": True, "status": self.status()}

        def tail_logs(self, lines=120):
            return "[2026] IDLE"

    fake_wd = FakeWdMgr()
    monkeypatch.setattr(wd_router, "get_watchdog_manager", lambda: fake_wd)

    w1 = client.post(
        "/api/watchdog/start",
        json={"mode": "comfyui", "runtime": "r-1", "target_url": "https://x.trycloudflare.com", "idle_minutes": 15, "poll_seconds": 30},
    )
    assert w1.status_code == 200
    assert w1.json()["running"] is True

    w2 = client.get("/api/watchdog/logs")
    assert w2.status_code == 200
    assert "IDLE" in w2.json()["text"]

    w3 = client.post("/api/watchdog/stop")
    assert w3.status_code == 200
    assert w3.json()["stopped"] is True


def test_desktop_routes_and_watchdog_frozen_dispatch(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.config as cfg
    from app.routers import desktop as desktop_router
    from watchdog.watchdog_manager import WatchdogManager

    secret_file = tmp_path / "client_secret.json"
    monkeypatch.setattr(cfg, "CLIENT_SECRET_PATH", secret_file)

    info = client.get("/api/desktop/info")
    assert info.status_code == 200
    info_data = info.json()
    assert info_data["frozen"] is False
    assert "mcp_config_snippet" in info_data
    assert info_data["has_client_secret"] is False

    bad = client.post("/api/desktop/client-secret", json={"content": "not-json"})
    assert bad.status_code == 400

    bad2 = client.post("/api/desktop/client-secret", json={"content": json.dumps({"foo": "bar"})})
    assert bad2.status_code == 400

    valid_secret = {"installed": {"client_id": "123.apps.googleusercontent.com", "project_id": "demo-proj"}}
    ok = client.post("/api/desktop/client-secret", json={"content": json.dumps(valid_secret)})
    assert ok.status_code == 200
    assert ok.json()["saved"] is True
    assert ok.json()["project_id"] == "demo-proj"
    assert secret_file.exists()

    called = {"count": 0}
    desktop_router.register_focus_callback(lambda: called.__setitem__("count", called["count"] + 1))
    try:
        foc = client.post("/api/desktop/focus")
        assert foc.status_code == 200
        assert foc.json()["focused"] is True
        assert called["count"] == 1
    finally:
        desktop_router.register_focus_callback(None)

    mgr = WatchdogManager(log_path=tmp_path / "wd.log", pid_path=tmp_path / "wd.pid")
    dev_cmd = mgr._build_watchdog_command(
        mode="comfyui",
        runtime="runtimes/r-1",
        target_url="https://x.trycloudflare.com/",
        idle_minutes=15.0,
        poll_seconds=30.0,
    )
    assert dev_cmd[0] == sys.executable
    assert "watchdog.py" in dev_cmd[1]

    fake_dir = tmp_path / "bundle"
    fake_dir.mkdir()
    fake_gui = fake_dir / "ColabStudio.exe"
    fake_cli = fake_dir / "ColabStudioCLI.exe"
    fake_gui.write_text("", encoding="utf-8")
    fake_cli.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_gui))
    frozen_cmd_cli = mgr._build_watchdog_command(
        mode="llamacpp",
        runtime="runtimes/r-2",
        target_url="https://y.trycloudflare.com",
        idle_minutes=10.0,
        poll_seconds=20.0,
    )
    assert frozen_cmd_cli[:2] == [str(fake_cli), "watchdog"]

    fake_cli.unlink()
    frozen_cmd_fallback = mgr._build_watchdog_command(
        mode="comfyui",
        runtime="runtimes/r-3",
        target_url="https://z.trycloudflare.com",
        idle_minutes=5.0,
        poll_seconds=15.0,
    )
    assert frozen_cmd_fallback[:2] == [str(fake_gui), "--watchdog"]
