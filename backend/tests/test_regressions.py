"""Core security, watchdog, atomic token persistence, and SQLite concurrency regressions."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib
import json
from pathlib import Path
import sys
import threading
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from colab_mcp.auth import _save_token_bundle
from watchdog import watchdog as wd


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("COLABSTUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLABSTUDIO_DB_PATH", str(tmp_path / "reg_test.db"))
    monkeypatch.setenv("COLAB_TOKEN_PATH", str(tmp_path / "token.json"))
    monkeypatch.setenv("COLABSTUDIO_DISABLE_PROXY_SERVER", "1")

    import app.config as cfg
    import app.db as db_mod
    import app.main as main_mod

    importlib.reload(cfg)
    importlib.reload(db_mod)

    with TestClient(main_mod.app) as tc:
        yield tc


def test_watchdog_unreachable_grace_agent_downloads_and_delete_retries(tmp_path, monkeypatch):
    deleted_calls: list[str] = []

    def fake_poll_unreachable(*args, **kwargs):
        return "unreachable", None, "queue_unreachable"

    def fake_delete(mcp_url, token_path, runtime_name, logger):
        deleted_calls.append(runtime_name)
        return {"deleted": True}

    monkeypatch.setattr(wd, "poll_comfyui", fake_poll_unreachable)
    monkeypatch.setattr(wd, "delete_colab_runtime", fake_delete)
    monkeypatch.setattr(wd, "has_canvas_work", lambda *a, **kw: False)
    monkeypatch.setenv("COLABSTUDIO_DB_PATH", str(tmp_path / "nonexistent.db"))

    rc = wd.main(
        [
            "--mode",
            "comfyui",
            "--runtime",
            "runtimes/r-unreach",
            "--target-url",
            "http://127.0.0.1:9",
            "--idle-minutes",
            "15",
            "--unreachable-grace-minutes",
            "0.0005",
            "--poll-seconds",
            "0.02",
            "--log-file",
            str(tmp_path / "wd.log"),
            "--pid-file",
            str(tmp_path / "wd.pid"),
            "--token-path",
            str(tmp_path / "token.json"),
        ]
    )
    assert rc == 0
    assert deleted_calls == ["runtimes/r-unreach"]

    logger = wd.Logger(tmp_path / "wd2.log", mirror_stdout=False)
    monkeypatch.setattr(
        wd,
        "_get_json_with_reconnect",
        lambda *a, **kw: {
            "comfyui": {"health": {"queue_running": 0, "queue_pending": 0}, "installing": False},
            "llamacpp": {"health": {"busy_slots": 0, "prompt_tokens": 0, "pred_tokens": 0}},
            "downloads": {"active_count": 1, "queued_count": 0},
            "nodes_sync": {"running": False},
            "gpu": {"utilization_gpu": 0},
        },
    )
    status, _, summary = wd.poll_agent([None], "http://agent", None, logger, agent_token="tok")  # type: ignore[list-item]
    assert status == "active"
    assert "downloads=1" in summary

    attempts = {"n": 0}

    def flaky_delete(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] <= 3:
            raise RuntimeError("MCP delete_runtime failed (HTTP 429): rate limit")
        return {"ok": True}

    monkeypatch.setattr(wd, "delete_colab_runtime", flaky_delete)
    monkeypatch.setattr(wd.time, "sleep", lambda _s: None)
    rc2 = wd._delete_until_confirmed(
        "https://mcp.example", tmp_path / "token.json", "runtimes/r-retry", 0.01, logger
    )
    assert rc2 == 0
    assert attempts["n"] == 4


def test_agent_security_path_traversal_and_query_token_rejected(client, tmp_path):
    agent_dir = Path(__file__).resolve().parents[1] / "agent"
    if str(agent_dir) not in sys.path:
        sys.path.insert(0, str(agent_dir))
    import colab_agent

    ws = tmp_path / "workspace"
    drive_root = tmp_path / "drive_root"
    comfy_dir = ws / "ComfyUI"
    (comfy_dir / "custom_nodes").mkdir(parents=True)
    drive_root.mkdir(parents=True)

    token = "mock-agent-token-123"
    state = colab_agent.AgentState(
        workspace=ws,
        drive_root=drive_root,
        comfy_dir=comfy_dir,
        comfy_port=8188,
    )
    server = colab_agent.AgentHTTPServer(
        ("127.0.0.1", 0), colab_agent.AgentRequestHandler, state=state, token=token
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        headers = {"X-Agent-Token": token}
        with httpx.Client(timeout=5.0) as http:
            assert http.get(f"{base}/metrics?token={token}").status_code == 401
            assert http.get(f"{base}/metrics", headers=headers).status_code == 200

            r_sync = http.post(
                f"{base}/nodes/sync",
                headers=headers,
                json={
                    "nodes": [
                        {"name": "../evil", "repo_url": "https://github.com/example/evil.git", "enabled": True}
                    ]
                },
            )
            assert r_sync.status_code == 400

            r_upd = http.post(
                f"{base}/nodes/update",
                headers=headers,
                json={"dir_names": ["../evil"]},
            )
            assert r_upd.status_code == 400

            r_drv = http.post(
                f"{base}/drive/setup",
                headers=headers,
                json={"drive_root": "/etc"},
            )
            assert r_drv.status_code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_backend_host_whitelist_and_llama_ssrf(client):
    from app.db import get_conn
    from app.services.store import create_instance_record

    bad_host = client.get("/api/health", headers={"Host": "evil.example:8765"})
    assert bad_host.status_code == 403

    # Legacy v1 studio routes removed cleanly
    assert client.get("/api/studio/projects").status_code == 404

    inst = create_instance_record("llama-inst", "agent_tunnel")
    with get_conn() as conn:
        conn.execute(
            "UPDATE instances SET llama_url=? WHERE id=?",
            ("https://allowed.trycloudflare.com", inst["id"]),
        )
    ssrf = client.post(
        f"/api/instances/{inst['id']}/llama/chat-test",
        json={
            "prompt": "hello",
            "target_url": "http://169.254.169.254/latest/meta-data",
        },
    )
    assert ssrf.status_code == 400


def test_concurrent_token_save_no_corruption_or_permission_error(tmp_path):
    token_path = tmp_path / "token.json"
    errors: list[Exception] = []

    def writer(idx: int) -> None:
        try:
            for j in range(15):
                _save_token_bundle(
                    token_path,
                    {"token": f"tok-{idx}-{j}", "refresh_token": f"ref-{idx}"},
                    project_id=f"proj-{idx}",
                    use_quota_project=True,
                )
        except Exception as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(writer, i) for i in range(6)]
        for f in futs:
            f.result()

    assert not errors, f"Unexpected concurrent save errors: {errors}"
    parsed = json.loads(token_path.read_text(encoding="utf-8"))
    assert "credentials" in parsed and "token" in parsed["credentials"]
    assert list(tmp_path.glob("*.tmp")) == []


def test_sqlite_high_concurrency_read_write_no_lock_errors(client):
    from app.db import get_conn, now_iso

    errors: list[Exception] = []
    stop = threading.Event()

    def reader() -> None:
        try:
            while not stop.is_set():
                with get_conn() as conn:
                    conn.execute("SELECT id, slug, name FROM hub_apps").fetchall()
                    conn.execute("SELECT id, state FROM hub_runs").fetchall()
        except Exception as exc:
            errors.append(exc)

    def writer_runs() -> None:
        try:
            for _ in range(25):
                rid = f"job-{uuid4().hex[:10]}"
                ts = now_iso()
                with get_conn() as conn:
                    conn.execute(
                        "INSERT INTO hub_runs(id, app_id, app_name, state, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                        (rid, "app-sdxl-txt2img", "SDXL", "queued", ts, ts),
                    )
                    conn.execute(
                        "UPDATE hub_runs SET state='done', progress=100, updated_at=? WHERE id=?",
                        (now_iso(), rid),
                    )
        except Exception as exc:
            errors.append(exc)

    def writer_keys() -> None:
        try:
            for i in range(20):
                res = client.post("/api/gateway/keys", json={"name": f"conc-{i}", "rate_limit_rpm": 60})
                assert res.status_code == 200
        except Exception as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=6) as pool:
        readers = [pool.submit(reader) for _ in range(4)]
        w1 = pool.submit(writer_runs)
        w2 = pool.submit(writer_keys)
        w1.result()
        w2.result()
        stop.set()
        for r in readers:
            r.result()

    assert not errors, f"SQLite lock/concurrency errors: {errors}"
