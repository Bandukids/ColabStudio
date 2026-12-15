"""Comprehensive tests for ColabStudio v2: Workflows library, 3-layer External API Gateway (/v1/*),
API Key SHA-256 auth & RPM rate limit, HMAC signed file URLs, SSRF protection, L1 auto-wake proxy,
lifecycle fallback, Drive short-lived token cache, and Stage 0 bug-fix regressions."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
import zlib

from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _png_chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def make_synthetic_png(
    width: int = 16,
    height: int = 12,
    *,
    workflow: dict[str, Any] | None = None,
    prompt: dict[str, Any] | None = None,
    rgb: tuple[int, int, int] = (31, 107, 74),
) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    row = b"\x00" + bytes(rgb) * width
    idat = _png_chunk(b"IDAT", zlib.compress(row * height))
    extras = b""
    if workflow is not None:
        extras += _png_chunk(b"tEXt", b"workflow\x00" + json.dumps(workflow).encode("utf-8"))
    if prompt is not None:
        extras += _png_chunk(b"tEXt", b"prompt\x00" + json.dumps(prompt).encode("utf-8"))
    iend = _png_chunk(b"IEND", b"")
    return sig + ihdr + extras + idat + iend


@pytest.fixture()
def v2_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "v2_test.db"
    token_file = tmp_path / "token.json"
    monkeypatch.setenv("COLABSTUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLABSTUDIO_DB_PATH", str(db_file))
    monkeypatch.setenv("COLAB_TOKEN_PATH", str(token_file))
    monkeypatch.setenv("COLABSTUDIO_DISABLE_PROXY_SERVER", "1")

    import app.config as cfg
    import app.db as db_mod
    import app.services.api_gateway as gw_svc
    import app.services.comfy_proxy as proxy_mod
    import app.services.lifecycle as lc_mod
    import app.main as main_mod

    importlib.reload(cfg)
    importlib.reload(db_mod)
    gw_svc.reset_rate_limits()
    proxy_mod.proxy_manager.clear_upstream()
    lc_mod.lifecycle._cancel_flag.clear()
    lc_mod.lifecycle._set(state="COLD", progress=0, instance_id="", gpu_tier="", message="待命", error="")

    with TestClient(main_mod.app) as client:
        yield client, tmp_path, proxy_mod, lc_mod

    gw_svc.reset_rate_limits()
    proxy_mod.proxy_manager.clear_upstream()
    lc_mod.lifecycle._cancel_flag.clear()
    lc_mod.lifecycle._set(state="COLD", progress=0, instance_id="", gpu_tier="", message="待命", error="")


def _start_mock_comfy_server(png_bytes: bytes):
    submitted: list[dict[str, Any]] = []
    uploaded: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                body = b"<!doctype html><html><head><title>MockComfy</title></head><body><div>OK</div></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/system_stats":
                self._json({"system": {"os": "posix"}})
                return
            if self.path == "/object_info":
                self._json(
                    {
                        "CheckpointLoaderSimple": {
                            "input": {"required": {"ckpt_name": [["sd_xl_base_1.0.safetensors", "alt.safetensors"]]}}
                        },
                        "CLIPTextEncode": {},
                        "KSampler": {},
                        "EmptyLatentImage": {},
                        "VAEDecode": {},
                        "SaveImage": {},
                    }
                )
                return
            if self.path.startswith("/object_info/CheckpointLoaderSimple"):
                self._json(
                    {
                        "CheckpointLoaderSimple": {
                            "input": {"required": {"ckpt_name": [["put_checkpoints_here", "alt.safetensors"]]}}
                        }
                    }
                )
                return
            if self.path.startswith("/history/"):
                pid = self.path.split("/history/", 1)[1].split("?", 1)[0]
                self._json(
                    {
                        pid: {
                            "status": {"status_str": "success", "completed": True},
                            "outputs": {
                                "9": {
                                    "images": [
                                        {"filename": "mock_out.png", "subfolder": "", "type": "output"}
                                    ]
                                }
                            },
                        }
                    }
                )
                return
            if self.path.startswith("/view"):
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.end_headers()
                self.wfile.write(png_bytes)
                return
            if self.path == "/queue":
                self._json({"queue_running": [], "queue_pending": []})
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            if self.path in ("/prompt", "/api/prompt"):
                data = json.loads(raw.decode("utf-8"))
                submitted.append(data)
                pid = f"pid-{len(submitted)}"
                self._json({"prompt_id": pid, "number": len(submitted)})
                return
            if self.path == "/upload/image":
                name = f"uploaded_{len(uploaded) + 1}.png"
                uploaded.append(name)
                self._json({"name": name, "subfolder": "", "type": "input"})
                return
            if self.path in ("/queue", "/interrupt"):
                self._json({"ok": True})
                return
            self.send_response(404)
            self.end_headers()

        def _json(self, obj: dict[str, Any]) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{port}", submitted, uploaded


# ---------------------------------------------------------------------------
# 1. Gallery store: PNG metadata extraction, dedup, favorite, delete & GC
# ---------------------------------------------------------------------------


def test_gallery_png_metadata_dedup_favorite_and_gc(v2_client):
    client, tmp_path, _, _ = v2_client
    wf = {"nodes": [{"id": 1, "type": "SaveImage"}], "links": []}
    pr = {
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "golden hour studio shot"}},
        "3": {"class_type": "KSampler", "inputs": {"seed": 778899, "steps": 20}},
    }
    png = make_synthetic_png(64, 48, workflow=wf, prompt=pr)

    from app.services.gallery_store import save_gallery_item

    it1 = save_gallery_item(png, filename="shot_01.png", source="api", prompt_id="p-abc")
    it2 = save_gallery_item(png, filename="shot_01.png", source="api", prompt_id="p-abc")
    assert it1["id"] == it2["id"]
    assert it1["width"] == 64 and it1["height"] == 48
    assert it1["seed"] == "778899"
    assert len(client.get("/api/gallery?source=api").json()) == 1

    detail = client.get(f"/api/gallery/{it1['id']}").json()
    assert detail["workflow"] == wf and detail["prompt"] == pr
    assert client.get(f"/api/gallery/{it1['id']}/file").content == png

    fav = client.post(f"/api/gallery/{it1['id']}/favorite", json={"favorite": True}).json()
    assert fav["favorite"] is True

    orphan = tmp_path / "gallery" / ("deadbeef" * 8 + ".png")
    orphan.write_bytes(b"junk")
    assert client.post("/api/gallery/gc").json()["removed_count"] == 1
    assert not orphan.exists()

    assert client.delete(f"/api/gallery/{it1['id']}").status_code == 200
    assert client.get("/api/gallery").json() == []


# ---------------------------------------------------------------------------
# 2. Workflow library CRUD, native export, PNG/JSON import & dependency inspect
# ---------------------------------------------------------------------------


def test_workflows_crud_import_export_and_inspector(v2_client):
    client, _, _, _ = v2_client
    wfs = client.get("/api/workflows").json()
    assert len(wfs) >= 4
    slugs = {w["slug"] for w in wfs}
    assert {"sdxl-txt2img", "flux-schnell", "sdxl-img2img", "svd-img2vid"}.issubset(slugs)

    # Built-in cannot be deleted
    assert client.delete("/api/workflows/sdxl-txt2img").status_code == 400

    # Export native ComfyUI API prompt JSON & import back
    exp_prompt = client.get("/api/workflows/sdxl-txt2img/export?fmt=prompt")
    assert exp_prompt.status_code == 200
    prompt_json = exp_prompt.json()
    assert prompt_json["4"]["class_type"] == "CheckpointLoaderSimple"

    imp = client.post(
        "/api/workflows/import",
        files={"file": ("my-cinema.api.json", json.dumps(prompt_json).encode("utf-8"), "application/json")},
        data={"save": "true"},
    )
    assert imp.status_code == 200
    created = imp.json()["workflow"]
    assert created["is_builtin"] is False and created["runnable"] is True
    assert any(f["path"] == "6.text" for f in created["override_fields"])

    # Import PNG with embedded metadata
    png = make_synthetic_png(32, 32, workflow={"nodes": [{"id": 9, "type": "SaveImage"}], "links": []}, prompt=prompt_json)
    imp_png = client.post(
        "/api/workflows/import",
        files={"file": ("render.png", png, "image/png")},
        data={"save": "false"},
    )
    assert imp_png.status_code == 200
    assert imp_png.json()["source_kind"] == "png"
    assert len(imp_png.json()["draft"]["override_fields"]) >= 5

    # Live dependency inspection against mock ComfyUI
    srv, base_url, _, _ = _start_mock_comfy_server(png)
    try:
        from app.services.workflow_inspector import inspect_dependencies

        pr_custom = {**prompt_json, "99": {"class_type": "UnknownFancyNode", "inputs": {}}}
        rep = asyncio.run(
            inspect_dependencies(
                prompt=pr_custom,
                upstream_url=base_url,
                agent_models=[{"filename": "sd_xl_base_1.0.safetensors", "category": "checkpoints"}],
                lookup_registry=False,
            )
        )
        assert rep["live_checked"] is True
        assert rep["missing_node_types"] == ["UnknownFancyNode"]
        assert rep["missing_models"] == []
    finally:
        srv.shutdown()

    assert client.delete(f"/api/workflows/{created['id']}").status_code == 200


# ---------------------------------------------------------------------------
# 3. Isolated Public Gateway Security: SHA-256 API Key, RPM 429, Route Isolation, SSRF
# ---------------------------------------------------------------------------


def test_bridge_wake_prepares_builtin_models_only(v2_client, monkeypatch):
    client, _, _, _ = v2_client
    from app.routers import gateway_v1
    from app.services.public_tunnel import create_public_gateway_app

    arguments = {}
    def wake(**kwargs):
        arguments.update(kwargs)
        return dict(state="ALLOCATING", busy=True, progress=5, message="")

    monkeypatch.setattr(gateway_v1.lifecycle, "ensure_ready", wake)
    key = client.post("/api/gateway/keys", json={"name": "bridge"}).json()["api_key"]
    gateway = TestClient(create_public_gateway_app())
    request = {"warm_z_image": True}
    assert gateway.post("/v1/runner/wake", json=request).status_code == 401
    response = gateway.post("/v1/runner/wake", json=request, headers={"Authorization": "Bearer " + key})
    assert response.status_code == 200
    assert {m["filename"] for m in arguments["required_models"]} == {
        "ae.safetensors", "qwen_3_4b_fp8_mixed.safetensors", "z_image_turbo_int8_convrot.safetensors",
    }


def test_public_gateway_isolation_auth_rate_limit_and_ssrf(v2_client):
    client, _, _, _ = v2_client
    from app.db import get_conn
    from app.services.api_gateway import validate_public_http_url
    from app.services.public_tunnel import create_public_gateway_app

    # Starting public tunnel without an enabled API key must be rejected!
    assert client.post("/api/gateway/tunnel/start", json={}).status_code == 400

    # Create API key with low RPM (3 req/min) to test rate limiter
    created = client.post("/api/gateway/keys", json={"name": "CI Bot", "rate_limit_rpm": 3}).json()
    raw_key = created["api_key"]
    assert raw_key.startswith("cs_live_")

    # Plaintext key is NEVER returned again or stored in SQLite
    listed = client.get("/api/gateway/keys").json()
    assert len(listed) == 1 and "api_key" not in listed[0]
    with get_conn() as conn:
        db_row = conn.execute("SELECT key_hash FROM api_keys WHERE id=?", (created["id"],)).fetchone()
    assert db_row["key_hash"] != raw_key and len(db_row["key_hash"]) == 64

    gw_client = TestClient(create_public_gateway_app())

    # Route isolation: admin routes & SPA root MUST NOT exist on the public gateway!
    assert gw_client.get("/api/gateway/keys").status_code == 404
    assert gw_client.get("/api/secrets").status_code == 404
    assert gw_client.get("/").status_code == 404
    assert gw_client.get("/healthz").status_code == 200

    # Arbitrary public Host header allowed on isolated gateway (Cloudflare/ngrok tunnels!)
    pub_headers = {"host": "my-api.trycloudflare.com"}
    assert gw_client.get("/v1/models", headers=pub_headers).status_code == 401
    assert gw_client.get("/v1/models", headers={**pub_headers, "Authorization": "Bearer cs_live_wrong"}).status_code == 401

    # Main admin server :8765 STILL rejects non-local Host headers!
    assert client.get("/api/health", headers=pub_headers).status_code == 403

    # Valid Bearer key succeeds up to RPM=3, 4th call returns 429 with Retry-After!
    ok_headers = {**pub_headers, "Authorization": f"Bearer {raw_key}"}
    for _ in range(3):
        r = gw_client.get("/v1/models", headers=ok_headers)
        assert r.status_code == 200
        assert any(m["id"] == "sdxl-txt2img" for m in r.json()["data"])
    r4 = gw_client.get("/v1/models", headers=ok_headers)
    assert r4.status_code == 429 and int(r4.headers.get("retry-after", "0")) >= 1

    # Disabled key returns 403
    client.post(f"/api/gateway/keys/{created['id']}/toggle", json={"enabled": False})
    assert gw_client.get("/v1/models", headers=ok_headers).status_code == 403

    # SSRF guard blocks private/loopback/metadata/non-http URLs
    for bad_url in (
        "http://127.0.0.1:8765/api/gateway/keys",
        "http://localhost:8188/system_stats",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/secret.png",
        "http://192.168.1.1/admin",
        "file:///C:/Windows/win.ini",
    ):
        with pytest.raises(HTTPException) as ei:
            validate_public_http_url(bad_url)
        assert ei.value.status_code == 422


# ---------------------------------------------------------------------------
# 4. L2 Workflow-as-API, Raw /v1/comfy/run & L3 OpenAI /v1/images/generations E2E
# ---------------------------------------------------------------------------


def test_v1_workflow_raw_comfy_and_openai_images_e2e(v2_client):
    client, _, proxy_mod, _ = v2_client
    from app.services.public_tunnel import create_public_gateway_app

    key_rec = client.post("/api/gateway/keys", json={"name": "E2E", "rate_limit_rpm": 120}).json()
    auth = {"Authorization": f"Bearer {key_rec['api_key']}", "host": "pub.trycloudflare.com", "x-forwarded-proto": "https"}
    gw = TestClient(create_public_gateway_app())

    png = make_synthetic_png(48, 32)
    b64_in = "data:image/png;base64," + base64.b64encode(png).decode("ascii")

    # Offline with auto_wake=False returns 409
    r_cold = gw.post("/v1/workflows/sdxl-txt2img/run", headers=auth, json={"auto_wake": False})
    assert r_cold.status_code == 409

    # Missing LoadImage fails fast with 422
    r_no_img = gw.post("/v1/workflows/sdxl-img2img/run", headers=auth, json={"overrides": {"prompt": "test"}})
    assert r_no_img.status_code == 422

    srv, base_url, submitted, uploaded = _start_mock_comfy_server(png)
    try:
        proxy_mod.proxy_manager.set_upstream(base_url, "inst-mock")

        # L2: Workflow-as-API synchronous run with node_id.field + shorthand overrides + b64_json
        r_wf = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers=auth,
            json={
                "overrides": {"6.text": "misty cedar forest", "steps": 14, "seed": -1},
                "wait": True,
                "timeout_sec": 30,
                "return_base64": True,
            },
        )
        assert r_wf.status_code == 200
        job = r_wf.json()
        assert job["state"] == "done" and len(job["outputs"]) == 1
        assert submitted[0]["prompt"]["6"]["inputs"]["text"] == "misty cedar forest"
        assert submitted[0]["prompt"]["3"]["inputs"]["steps"] == 14
        assert submitted[0]["prompt"]["3"]["inputs"]["seed"] >= 1
        # Auto-fallback skips placeholder `put_checkpoints_here` and selects `alt.safetensors`!
        assert submitted[0]["prompt"]["4"]["inputs"]["ckpt_name"] == "alt.safetensors"
        assert base64.b64decode(job["outputs"][0]["b64_json"]) == png

        # Signed 1h file URL works WITHOUT Bearer header; unsigned/tampered returns 401!
        signed_url = job["outputs"][0]["url"]
        assert signed_url.startswith("https://pub.trycloudflare.com/v1/files/")
        parsed = urlsplit(signed_url)
        assert gw.get(f"{parsed.path}?{parsed.query}").content == png
        assert gw.get(parsed.path).status_code == 401
        assert gw.get(f"{parsed.path}?exp=9999999999&sig=tampered").status_code == 401

        # L2: Raw /v1/comfy/run with base64 image upload
        raw_prompt = {
            "10": {"class_type": "LoadImage", "inputs": {"image": ""}},
            "9": {"class_type": "SaveImage", "inputs": {"images": ["10", 0]}},
        }
        r_raw = gw.post(
            "/v1/comfy/run",
            headers=auth,
            json={"prompt": raw_prompt, "images": {"10.image": b64_in}, "wait": True, "timeout_sec": 30},
        )
        assert r_raw.status_code == 200
        assert len(uploaded) == 1
        assert submitted[1]["prompt"]["10"]["inputs"]["image"] == "uploaded_1.png"

        # L3: OpenAI /v1/images/generations (model alias fallback + size parsing)
        r_oai = gw.post(
            "/v1/images/generations",
            headers=auth,
            json={"model": "dall-e-3", "prompt": "minimalist glass pavilion", "size": "768x512", "response_format": "url"},
        )
        assert r_oai.status_code == 200
        oai = r_oai.json()
        assert oai["model"] == "sdxl-txt2img"
        assert oai["data"][0]["url"].startswith("https://pub.trycloudflare.com/v1/files/")
        assert submitted[2]["prompt"]["5"]["inputs"]["width"] == 768
        assert submitted[2]["prompt"]["5"]["inputs"]["height"] == 512

        r_oai_b64 = gw.post(
            "/v1/images/generations",
            headers=auth,
            json={"model": "flux-schnell", "prompt": "warm neon cafe", "response_format": "b64_json"},
        )
        assert r_oai_b64.status_code == 200
        assert base64.b64decode(r_oai_b64.json()["data"][0]["b64_json"]) == png
    finally:
        srv.shutdown()


# ---------------------------------------------------------------------------
# 5. L1 ComfyUI :8188 Proxy: Host whitelist, bridge injection & Auto-Wake on POST /prompt
# ---------------------------------------------------------------------------


def test_comfy_proxy_security_bridge_and_auto_wake(v2_client, monkeypatch):
    _, _, proxy_mod, lc_mod = v2_client
    mgr = proxy_mod.ComfyProxyManager()
    pc = TestClient(proxy_mod.create_proxy_app(mgr))

    assert pc.get("/", headers={"host": "evil.example:8188"}).status_code == 403
    assert "尚未连接" in pc.get("/").text
    assert pc.get("/system_stats").status_code == 503
    js = pc.get("/__colabstudio_bridge.js").text
    assert "CS_EXPORT_GRAPH" in js and "CS_APP_READY" in js

    srv, base_url, submitted, _ = _start_mock_comfy_server(make_synthetic_png())
    try:
        # Auto-wake triggers lifecycle.ensure_ready() on POST /prompt when unbound!
        woke = {"called": False}

        def _fake_ensure_ready(**_kw):
            woke["called"] = True
            mgr.set_upstream(base_url, "inst-auto")
            return {"state": "READY"}

        monkeypatch.setattr(lc_mod.lifecycle, "ensure_ready", _fake_ensure_ready)
        pr_res = pc.post(
            "/prompt",
            json={
                "prompt": {"6": {"class_type": "CLIPTextEncode", "inputs": {"text": "auto wake test"}}},
                "extra_data": {"extra_pnginfo": {"workflow": {"nodes": [], "links": []}}},
            },
        )
        assert pr_res.status_code == 200
        assert woke["called"] is True and len(submitted) == 1
        assert mgr.get_prompt_meta(pr_res.json()["prompt_id"])["source"] == "comfy"

        # HTML injection + X-Frame-Options stripped + frame-ancestors CSP set
        page = pc.get("/")
        assert page.status_code == 200 and "/__colabstudio_bridge.js" in page.text
        assert "x-frame-options" not in {k.lower() for k in page.headers}
        assert "frame-ancestors" in (page.headers.get("content-security-policy") or "")
    finally:
        srv.shutdown()


# ---------------------------------------------------------------------------
# 6. Lifecycle attach, release & create_runtime HIGHMEM fallback contract
# ---------------------------------------------------------------------------


def test_lifecycle_attach_release_and_fallback(v2_client, monkeypatch):
    client, _, proxy_mod, lc_mod = v2_client
    from app.services.store import create_instance_record, update_instance_metrics

    inst = create_instance_record(name="Notebook T4", mode="agent_tunnel", status="online")
    update_instance_metrics(
        inst["id"],
        {
            "gpu": {"name": "Tesla T4", "vram_used_mb": 1024, "vram_total_mb": 15360},
            "comfyui": {"installed": True, "running": True, "ready": True, "public_url": "http://127.0.0.1:9999"},
        },
        status="online",
    )
    assert client.post("/api/runner/attach", json={"instance_id": inst["id"]}).json()["state"] == "READY"
    assert client.post("/api/runner/release", json={"instance_id": inst["id"]}).json()["status"]["state"] == "COLD"
    assert proxy_mod.proxy_manager.get_upstream()[0] == ""

    attempts: list[dict[str, str]] = []
    captured: dict[str, Any] = {}

    class FakeMcp:
        def list_runtimes(self):
            return []

        def create_runtime(self, *, variant: str, accelerator: str, shape: str, version: str | None = None):
            attempts.append({"variant": variant, "accelerator": accelerator, "shape": shape})
            if shape == "SHAPE_STANDARD":
                raise RuntimeError("Precondition check failed.")
            return {"runtime": {"name": "runtimes/r-test-123"}}

    monkeypatch.setattr(lc_mod, "get_mcp_client", lambda: FakeMcp())

    def _stop(_mcp, rt_name: str, **_kw):
        captured["waited_rt"] = rt_name
        raise RuntimeError("stop-early-sentinel")

    monkeypatch.setattr(lc_mod, "wait_for_runtime_ready", _stop)
    lc_mod.lifecycle._cancel_flag.clear()
    with pytest.raises(RuntimeError, match="stop-early-sentinel"):
        asyncio.run(
            lc_mod.lifecycle._pipeline(
                gpu_type="T4",
                machine_shape="SHAPE_STANDARD",
                instance_id=None,
                use_drive_snapshot=False,
                required_nodes=[],
                required_models=[],
            )
        )
    assert attempts == [
        {"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_STANDARD"},
        {"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_HIGHMEM"},
    ]
    assert captured["waited_rt"] == "runtimes/r-test-123"


# ---------------------------------------------------------------------------
# 7. Drive cache security (ONLY short-lived access_token) & quota guard
# ---------------------------------------------------------------------------


def test_drive_cache_short_lived_token_and_quota(v2_client, monkeypatch):
    client, tmp_path, _, _ = v2_client
    from app.services import drive_cache, drive_oauth

    future_exp = (datetime.now(timezone.utc) + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tok_path = tmp_path / "drive-token.json"
    tok_path.write_text(
        json.dumps(
            {
                "token": "mock-short-lived-access",
                "refresh_token": "mock-refresh-secret-value",
                "client_id": "mock-cid.apps.googleusercontent.com",
                "client_secret": "mock-client-secret-value",
                "token_uri": "https://oauth2.googleapis.com/token",
                "expiry": future_exp,
                "scopes": [drive_oauth.SCOPE],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(drive_oauth, "token_path", lambda: tok_path)
    assert client.get("/api/drive/oauth").json()["connected"] is True

    issued = drive_cache.get_short_lived_access_token()
    assert set(issued.keys()) == {"access_token", "expires_in"}
    assert "mock-refresh" not in json.dumps(issued)
    assert "mock-client-secret" not in json.dumps(issued)

    class FakeResp:
        status_code = 200
        ok = True

        def json(self):
            return {"storageQuota": {"limit": str(15 * 1024**3), "usage": str(13 * 1024**3)}}

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *_a, **_kw): return FakeResp()

    monkeypatch.setattr(drive_oauth, "connected", lambda: {"connected": True})
    monkeypatch.setattr(drive_oauth, "session", lambda: FakeSession())
    q = drive_cache.get_quota()
    assert q["enough_for_snapshot"] is False
    assert q["free_gb"] == pytest.approx(2.0, abs=0.05)


# ---------------------------------------------------------------------------
# 8. Core resilience regressions (Drive TLS retry, agent install lock, GET retry)
# ---------------------------------------------------------------------------


def test_stage0_regressions(v2_client, monkeypatch):
    _, tmp_path, _, _ = v2_client
    from app.services import agent_client, drive_oauth

    attempts = {"n": 0}

    class FlakyHttp:
        def get(self, *_a, **_kw):
            attempts["n"] += 1
            raise ConnectionResetError(10054, "reset by peer")

    monkeypatch.setattr(time, "sleep", lambda _s: None)
    with pytest.raises(HTTPException) as ei:
        drive_oauth._drive_get_with_retry(FlakyHttp(), "https://example.invalid")
    assert ei.value.status_code == 502 and attempts["n"] == 3

    spec = importlib.util.spec_from_file_location("colab_agent_mod", BACKEND_DIR / "agent" / "colab_agent.py")
    assert spec and spec.loader
    agent_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent_mod)
    state = agent_mod.AgentState(
        workspace=tmp_path / "ws",
        drive_root=tmp_path / "drive",
        comfy_dir=tmp_path / "ComfyUI",
        comfy_port=8188,
    )
    state._comfy_installing = True
    with pytest.raises(BlockingIOError):
        state.start_comfy([], launch_tunnel=False)
    fp = state.get_env_fingerprint()
    assert fp["tag"].startswith("py") and "-torch" in fp["tag"]

    calls = {"n": 0}

    class FakeAsyncClient:
        def __init__(self, **_kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def request(self, method, url, **_kw):
            calls["n"] += 1
            if calls["n"] < 3:
                raise httpx.ConnectError("transient")
            return httpx.Response(200, json={"ok": True}, request=httpx.Request(method, url))

    monkeypatch.setattr(agent_client.httpx, "AsyncClient", FakeAsyncClient)
    assert asyncio.run(agent_client.AgentClient("http://127.0.0.1:9000", "tok").health()) == {"ok": True}
    assert calls["n"] == 3


# ---------------------------------------------------------------------------
# 9. Fixed Custom Public Domain, Tunnel Auto-Start & CF External Base URL
# ---------------------------------------------------------------------------


def test_fixed_custom_domain_autostart_and_external_base_url(v2_client, monkeypatch):
    client, _, proxy_mod, _ = v2_client
    from app.services.public_tunnel import (
        PublicGatewayManager,
        create_public_gateway_app,
        normalize_custom_public_url,
    )

    assert normalize_custom_public_url("") == ""
    assert normalize_custom_public_url("comfy.example.com") == "https://comfy.example.com"
    assert normalize_custom_public_url("https://COMFY.Example.com/v1/") == "https://comfy.example.com"
    assert normalize_custom_public_url("https://api.example.com:8443/gpu/v1") == "https://api.example.com:8443/gpu"
    for bad in ("ftp://comfy.example.com", "https://bad host.com", "https://example.com?a=1", "notadomain"):
        with pytest.raises(ValueError):
            normalize_custom_public_url(bad)

    # Invalid custom domain via API returns 422
    assert client.post("/api/gateway/config", json={"api_custom_public_url": "ftp://bad.example.com"}).status_code == 422

    # Save provider + fixed domain + autostart flag
    cfg_res = client.post(
        "/api/gateway/config",
        json={
            "api_tunnel_provider": "cloudflared_token",
            "api_custom_public_url": "https://studio.example.com/v1/",
            "api_tunnel_autostart": True,
        },
    )
    assert cfg_res.status_code == 200
    st = cfg_res.json()
    assert st["custom_public_url"] == "https://studio.example.com"
    assert st["v1_custom_public_url"] == "https://studio.example.com/v1"
    assert st["tunnel_autostart"] is True
    # Stopped tunnel status reflects saved configured provider
    assert st["tunnel"]["provider"] == "cloudflared_token"

    # Running Zero Trust tunnel exposes custom domain cleanly
    mgr = PublicGatewayManager()
    mgr._set_tunnel(state="running", provider="cloudflared_token", url="")
    mst = mgr.status()
    assert mst["tunnel"]["public_url"] == "https://studio.example.com"
    assert mst["tunnel"]["v1_public_url"] == "https://studio.example.com/v1"
    assert mst["tunnel"]["using_custom_domain"] is True

    # maybe_autostart_tunnel handles missing key gracefully & calls start_tunnel once key exists
    monkeypatch.delenv("COLABSTUDIO_DISABLE_PROXY_SERVER", raising=False)
    mgr2 = PublicGatewayManager()
    assert mgr2.maybe_autostart_tunnel() is False
    assert "API Key" in mgr2.status()["tunnel"]["message"]

    key_rec = client.post("/api/gateway/keys", json={"name": "ZT", "rate_limit_rpm": 60}).json()
    started = {"called": False}
    monkeypatch.setattr(mgr2, "start_tunnel", lambda: started.__setitem__("called", True) or {})
    assert mgr2.maybe_autostart_tunnel() is True and started["called"] is True

    # Proxied request with rewritten loopback Host falls back to api_custom_public_url for signed URLs
    png = make_synthetic_png(20, 20)
    srv, base_url, _, _ = _start_mock_comfy_server(png)
    try:
        proxy_mod.proxy_manager.set_upstream(base_url, "inst-zt")
        gw = TestClient(create_public_gateway_app())
        r = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers={
                "Authorization": f"Bearer {key_rec['api_key']}",
                "host": "127.0.0.1:8788",
                "cf-ray": "999999999-NRT",
            },
            json={"overrides": {"prompt": "fixed domain"}, "wait": True, "timeout_sec": 30},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["outputs"][0]["url"].startswith("https://studio.example.com/v1/files/")
        assert body["poll_url"].startswith("https://studio.example.com/v1/jobs/")

        # cf-visitor {"scheme":"https"} sets https even without x-forwarded-proto
        r2 = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers={
                "Authorization": f"Bearer {key_rec['api_key']}",
                "host": "edge.example.com",
                "cf-visitor": '{"scheme":"https"}',
            },
            json={"overrides": {"prompt": "cf visitor"}, "wait": True, "timeout_sec": 30},
        )
        assert r2.status_code == 200
        assert r2.json()["outputs"][0]["url"].startswith("https://edge.example.com/v1/files/")
    finally:
        srv.shutdown()


# ---------------------------------------------------------------------------
# 10. Webhook HMAC-SHA256 Signing, Exponential Backoff Retry & Job Retry/Cleanup
# ---------------------------------------------------------------------------


def test_webhook_hmac_signing_retry_and_job_retry_admin(v2_client, monkeypatch):
    client, _, proxy_mod, _ = v2_client
    import app.services.api_gateway as gw_svc
    from app.services.public_tunnel import create_public_gateway_app

    # Rotate webhook secret via admin route (plaintext returned once!)
    rot = client.post("/api/gateway/webhook-secret/rotate").json()
    wh_secret = rot["webhook_secret"]
    assert wh_secret.startswith("whsec_")
    st = client.get("/api/gateway/status").json()
    assert st["has_webhook_secret"] is True
    assert wh_secret not in json.dumps(st)

    # Mock webhook receiver: 503 -> 429 -> 200 (verifies backoff retry + HMAC signature!)
    received: list[dict[str, Any]] = []
    mode = {"codes": [503, 429, 200]}

    class WhHandler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_a: Any) -> None:
            return

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            idx = len(received)
            code = mode["codes"][idx] if idx < len(mode["codes"]) else 200
            received.append(
                {
                    "body": raw,
                    "sig": self.headers.get("X-ColabStudio-Signature", ""),
                    "event": self.headers.get("X-ColabStudio-Event", ""),
                    "job_id": self.headers.get("X-ColabStudio-Job-Id", ""),
                    "attempt": self.headers.get("X-ColabStudio-Attempt", ""),
                }
            )
            self.send_response(code)
            self.end_headers()

    wh_srv = ThreadingHTTPServer(("127.0.0.1", 0), WhHandler)
    wh_url = f"http://127.0.0.1:{wh_srv.server_address[1]}/hook"
    threading.Thread(target=wh_srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(gw_svc, "WEBHOOK_RETRY_DELAYS", (0.0, 0.02, 0.02))
    # Bypass SSRF solely for local ThreadingHTTPServer mock receiver in this unit test
    monkeypatch.setattr(gw_svc, "validate_public_http_url", lambda u, field_name="url": u)

    png = make_synthetic_png(24, 24)
    comfy_srv, base_url, submitted, _ = _start_mock_comfy_server(png)
    try:
        proxy_mod.proxy_manager.set_upstream(base_url, "inst-wh")
        key_rec = client.post("/api/gateway/keys", json={"name": "WH Bot", "rate_limit_rpm": 120}).json()
        auth = {"Authorization": f"Bearer {key_rec['api_key']}"}
        gw = TestClient(create_public_gateway_app())

        r = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers=auth,
            json={"overrides": {"prompt": "webhook test", "seed": 77}, "webhook_url": wh_url, "wait": True, "timeout_sec": 30},
        )
        assert r.status_code == 200
        job_id = r.json()["id"]

        # Wait briefly for async webhook thread (3 fast attempts)
        for _ in range(80):
            cur = gw_svc.get_job(job_id)
            if cur["webhook_status"] == "delivered":
                break
            time.sleep(0.05)
        assert cur["webhook_status"] == "delivered" and cur["webhook_attempts"] == 3
        assert len(received) == 3
        last = received[-1]
        assert last["event"] == "job.done" and last["job_id"] == job_id and last["attempt"] == "3"
        assert gw_svc.verify_webhook_signature(wh_secret, last["sig"], last["body"]) is True
        assert gw_svc.verify_webhook_signature(wh_secret, last["sig"], last["body"] + b" ") is False
        assert gw_svc.verify_webhook_signature(wh_secret, last["sig"], last["body"], tolerance_sec=1, now_ts=int(time.time()) + 999) is False

        # Permanent HTTP 400 fails immediately without retrying 3x
        received.clear()
        mode["codes"] = [400, 200]
        r_bad = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers=auth,
            json={"overrides": {"prompt": "perm 400"}, "webhook_url": wh_url, "wait": True, "timeout_sec": 30},
        )
        bad_id = r_bad.json()["id"]
        for _ in range(80):
            cur_bad = gw_svc.get_job(bad_id)
            if cur_bad["webhook_status"] == "failed":
                break
            time.sleep(0.05)
        assert cur_bad["webhook_status"] == "failed" and cur_bad["webhook_attempts"] == 1 and "400" in cur_bad["webhook_error"]

        # Admin job list works even when api_require_key_local is enabled!
        client.post("/api/gateway/config", json={"api_require_key_local": True})
        assert client.get("/v1/jobs").status_code == 401
        adm_jobs = client.get("/api/gateway/jobs?limit=20").json()["items"]
        assert len(adm_jobs) >= 2 and adm_jobs[0]["can_retry"] is True and adm_jobs[0]["duration_ms"] >= 0

        # Retry saved workflow via admin route & raw prompt via /v1/jobs/{id}/retry
        retried = client.post(f"/api/gateway/jobs/{job_id}/retry").json()
        assert retried["id"] != job_id and retried["retry_of"] == job_id
        assert gw_svc.wait_for_job(retried["id"], 15.0) is True
        assert gw_svc.get_job(retried["id"])["state"] == "done"

        raw_pr = {"9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "raw_retry"}}}
        r_raw = gw.post("/v1/comfy/run", headers=auth, json={"prompt": raw_pr, "wait": True, "timeout_sec": 30})
        assert r_raw.status_code == 200
        raw_id = r_raw.json()["id"]
        r_raw_retry = gw.post(f"/v1/jobs/{raw_id}/retry", headers=auth)
        assert r_raw_retry.status_code == 202 and r_raw_retry.json()["retry_of"] == raw_id
        assert gw_svc.wait_for_job(r_raw_retry.json()["id"], 15.0) is True

        # Wait briefly for any retried webhooks to finish then test clearing finished jobs (gallery untouched!)
        gal_before = len(client.get("/api/gallery").json())
        assert gal_before >= 1
        cleared = client.delete("/api/gateway/jobs/finished").json()
        assert cleared["deleted"] >= 4
        assert len(client.get("/api/gallery").json()) == gal_before
    finally:
        wh_srv.shutdown()
        comfy_srv.shutdown()


# ---------------------------------------------------------------------------
# 11. Idempotency-Key Deduplication & Anti-Cloudflare 524 Timeout Degradation
# ---------------------------------------------------------------------------


def test_idempotency_key_and_cloudflare_anti_524_degradation(v2_client, monkeypatch):
    client, _, proxy_mod, _ = v2_client
    import app.routers.gateway_v1 as v1_mod
    from app.db import get_conn
    from app.services.public_tunnel import create_public_gateway_app

    key_rec = client.post("/api/gateway/keys", json={"name": "Idemp", "rate_limit_rpm": 120}).json()
    auth = {"Authorization": f"Bearer {key_rec['api_key']}"}
    gw = TestClient(create_public_gateway_app())

    png = make_synthetic_png(18, 18)
    srv, base_url, submitted, _ = _start_mock_comfy_server(png)
    try:
        proxy_mod.proxy_manager.set_upstream(base_url, "inst-idemp")

        # Same Idempotency-Key + same payload -> replays exact job without second GPU submission!
        h_key = {**auth, "Idempotency-Key": "order-2026-001"}
        payload = {"overrides": {"prompt": "dedup shot", "seed": 42}, "wait": True, "timeout_sec": 30}
        r1 = gw.post("/v1/workflows/sdxl-txt2img/run", headers=h_key, json=payload)
        assert r1.status_code == 200
        assert r1.headers.get("idempotency-replayed") is None
        r2 = gw.post("/v1/workflows/sdxl-txt2img/run", headers=h_key, json=payload)
        assert r2.status_code == 200
        assert r2.headers.get("idempotency-replayed") == "true"
        assert r2.json()["id"] == r1.json()["id"]
        assert len(submitted) == 1

        # Same Idempotency-Key + DIFFERENT payload -> 409 Conflict!
        r_conflict = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers=h_key,
            json={"overrides": {"prompt": "different prompt", "seed": 42}, "wait": False},
        )
        assert r_conflict.status_code == 409
        assert len(submitted) == 1

        # Expired Idempotency-Key (>24h) can be safely reused
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
        with get_conn() as conn:
            conn.execute("UPDATE hub_runs SET created_at=? WHERE id=?", (old_ts, r1.json()["id"]))
        r3 = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers=h_key,
            json={"overrides": {"prompt": "fresh after ttl", "seed": 43}, "wait": True, "timeout_sec": 30},
        )
        assert r3.status_code == 200 and r3.json()["id"] != r1.json()["id"]
        assert len(submitted) == 2

        # OpenAI endpoint also honors Idempotency-Key
        oai_h = {**auth, "Idempotency-Key": "oai-req-9"}
        oai_body = {"model": "sdxl-txt2img", "prompt": "zen room", "seed": 11}
        ro1 = gw.post("/v1/images/generations", headers=oai_h, json=oai_body)
        ro2 = gw.post("/v1/images/generations", headers=oai_h, json=oai_body)
        assert ro1.status_code == 200 and ro2.status_code == 200
        assert ro1.json()["job_id"] == ro2.json()["job_id"]
        assert ro2.headers.get("idempotency-replayed") == "true"
        assert len(submitted) == 3

        # Anti-Cloudflare 524 graceful degradation: clamp wait_for_job to CF_SAFE_SYNC_WAIT_SEC & return 202
        waited: list[float] = []

        def _fake_timeout_wait(_job_id: str, sec: float) -> bool:
            waited.append(sec)
            return False

        monkeypatch.setattr(v1_mod, "wait_for_job", _fake_timeout_wait)
        cf_headers = {**auth, "cf-ray": "abc123-LAX", "host": "comfy.trycloudflare.com", "x-forwarded-proto": "https"}

        r_wf_202 = gw.post(
            "/v1/workflows/sdxl-txt2img/run",
            headers=cf_headers,
            json={"overrides": {"prompt": "slow cold wake"}, "wait": True, "timeout_sec": 300},
        )
        assert r_wf_202.status_code == 202
        assert waited[-1] == float(v1_mod.CF_SAFE_SYNC_WAIT_SEC)
        assert r_wf_202.headers.get("x-colabstudio-timeout-clamped") == "true"
        assert r_wf_202.headers.get("retry-after") == "3"
        j_202 = r_wf_202.json()
        assert j_202["still_running"] is True and j_202["timed_out"] is True and j_202["timeout_clamped"] is True
        assert j_202["poll_url"].startswith("https://comfy.trycloudflare.com/v1/jobs/")

        # OpenAI endpoint gracefully returns 202 with poll_url by default, or 504 when async_fallback=False
        r_oai_202 = gw.post(
            "/v1/images/generations",
            headers=cf_headers,
            json={"model": "sdxl-txt2img", "prompt": "slow openai", "timeout_sec": 240},
        )
        assert r_oai_202.status_code == 202
        assert r_oai_202.headers.get("x-colabstudio-timeout-clamped") == "true"
        assert r_oai_202.json()["status"] == "pending" and r_oai_202.json()["poll_url"].startswith("https://")

        r_oai_504 = gw.post(
            "/v1/images/generations",
            headers=cf_headers,
            json={"model": "sdxl-txt2img", "prompt": "strict openai", "timeout_sec": 240, "async_fallback": False},
        )
        assert r_oai_504.status_code == 504
    finally:
        srv.shutdown()
