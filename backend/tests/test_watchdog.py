"""Subprocess integration tests for watchdog/watchdog.py using local mock ComfyUI + llama.cpp + MCP servers."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
WATCHDOG_PATH = ROOT_DIR / "watchdog" / "watchdog.py"


class MockState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.queue_running: list[Any] = []
        self.queue_pending: list[Any] = []
        self.history: dict[str, Any] = {"initial-job": {"status": "ok"}}
        self.llama_busy: bool = False
        self.llama_prompt_tokens: int = 10
        self.llama_pred_tokens: int = 20
        self.deleted_runtimes: list[dict[str, Any]] = []
        self.delete_timestamps: list[float] = []


def _make_handler(state: MockState):
    class MockHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_text(self, code: int, text: str) -> None:
            raw = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            with state.lock:
                if self.path.startswith("/queue"):
                    self._send_json(200, {"queue_running": state.queue_running, "queue_pending": state.queue_pending})
                    return
                if self.path.startswith("/history"):
                    self._send_json(200, state.history)
                    return
                if self.path.startswith("/slots"):
                    self._send_json(200, [{"id": 0, "is_processing": state.llama_busy}])
                    return
                if self.path.startswith("/metrics"):
                    metrics = (
                        "# TYPE llamacpp:prompt_tokens_total counter\n"
                        f"llamacpp:prompt_tokens_total {state.llama_prompt_tokens}\n"
                        "# TYPE llamacpp:tokens_predicted_total counter\n"
                        f"llamacpp:tokens_predicted_total {state.llama_pred_tokens}\n"
                    )
                    self._send_text(200, metrics)
                    return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            method = body.get("method")
            req_id = body.get("id")

            if method == "initialize":
                self._send_json(
                    200,
                    {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2025-03-26"}},
                    extra_headers={"Mcp-Session-Id": "mock-wd-session"},
                )
                return

            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if method == "tools/call":
                params = body.get("params") or {}
                if params.get("name") == "delete_runtime":
                    with state.lock:
                        state.deleted_runtimes.append(params.get("arguments") or {})
                        state.delete_timestamps.append(time.monotonic())
                    self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": {"content": []}})
                    return

            self._send_json(404, {"error": "unknown method"})

    return MockHandler


@pytest.fixture()
def mock_wd_env():
    state = MockState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield base_url, state
    finally:
        server.shutdown()
        server.server_close()


def _write_mock_token(token_path: Path) -> None:
    token_path.write_text(
        json.dumps(
            {
                "credentials": {
                    "token": "mock-token",
                    "refresh_token": "mock-refresh",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "client_id": "mock-cid",
                    "client_secret": "mock-csec",
                    "scopes": ["https://www.googleapis.com/auth/colaboratory"],
                    "expiry": "2099-01-01T00:00:00Z",
                },
                "project_id": "mock-proj",
                "use_quota_project": True,
            }
        ),
        encoding="utf-8",
    )


def test_queue_delays_shutdown(mock_wd_env, tmp_path: Path) -> None:
    base_url, state = mock_wd_env
    token_path = tmp_path / "token.json"
    _write_mock_token(token_path)
    with state.lock:
        state.queue_running = [["job-1"]]
        state.queue_pending = []

    start = time.monotonic()
    proc = subprocess.Popen(
        [
            sys.executable,
            str(WATCHDOG_PATH),
            "--runtime",
            "runtimes/r-test-1",
            "--comfy-url",
            base_url,
            "--mcp-url",
            f"{base_url}/mcp",
            "--token-path",
            str(token_path),
            "--log-file",
            str(tmp_path / "wd1.log"),
            "--pid-file",
            str(tmp_path / "wd1.pid"),
            "--idle-minutes",
            "0.008",
            "--poll-seconds",
            "0.1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        time.sleep(0.45)
        with state.lock:
            assert not state.deleted_runtimes
            state.queue_running = []
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0, f"watchdog failed: {out}\n{err}"
        with state.lock:
            assert state.deleted_runtimes == [{"name": "runtimes/r-test-1", "allowMissing": True}]
            assert (state.delete_timestamps[0] - start) >= 0.8
        assert not (tmp_path / "wd1.pid").exists()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_new_history_resets_idle(mock_wd_env, tmp_path: Path) -> None:
    base_url, state = mock_wd_env
    token_path = tmp_path / "token.json"
    _write_mock_token(token_path)
    with state.lock:
        state.queue_running = []
        state.queue_pending = []
        state.history = {"job-a": {"status": "ok"}}

    start = time.monotonic()
    proc = subprocess.Popen(
        [
            sys.executable,
            str(WATCHDOG_PATH),
            "--runtime",
            "runtimes/r-test-2",
            "--comfy-url",
            base_url,
            "--mcp-url",
            f"{base_url}/mcp",
            "--token-path",
            str(token_path),
            "--log-file",
            str(tmp_path / "wd2.log"),
            "--pid-file",
            str(tmp_path / "wd2.pid"),
            "--idle-minutes",
            "0.01",
            "--poll-seconds",
            "0.1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        time.sleep(0.35)
        with state.lock:
            assert not state.deleted_runtimes
            state.history["job-b"] = {"status": "ok"}
        time.sleep(0.35)
        with state.lock:
            assert not state.deleted_runtimes
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0, f"watchdog failed: {out}\n{err}"
        with state.lock:
            assert state.deleted_runtimes == [{"name": "runtimes/r-test-2", "allowMissing": True}]
            assert (state.delete_timestamps[0] - start) >= 0.9
    finally:
        if proc.poll() is None:
            proc.kill()


def test_llamacpp_slots_and_metrics(mock_wd_env, tmp_path: Path) -> None:
    base_url, state = mock_wd_env
    token_path = tmp_path / "token.json"
    _write_mock_token(token_path)
    with state.lock:
        state.llama_busy = True
        state.llama_prompt_tokens = 100
        state.llama_pred_tokens = 50

    start = time.monotonic()
    proc = subprocess.Popen(
        [
            sys.executable,
            str(WATCHDOG_PATH),
            "--mode",
            "llamacpp",
            "--runtime",
            "runtimes/r-test-llama",
            "--target-url",
            base_url,
            "--mcp-url",
            f"{base_url}/mcp",
            "--token-path",
            str(token_path),
            "--log-file",
            str(tmp_path / "wd3.log"),
            "--pid-file",
            str(tmp_path / "wd3.pid"),
            "--idle-minutes",
            "0.008",
            "--poll-seconds",
            "0.1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        time.sleep(0.35)
        with state.lock:
            assert not state.deleted_runtimes
            state.llama_busy = False
        time.sleep(0.35)
        with state.lock:
            assert not state.deleted_runtimes
            state.llama_pred_tokens = 85
        time.sleep(0.35)
        with state.lock:
            assert not state.deleted_runtimes
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0, f"watchdog failed: {out}\n{err}"
        with state.lock:
            assert state.deleted_runtimes == [{"name": "runtimes/r-test-llama", "allowMissing": True}]
            assert (state.delete_timestamps[0] - start) >= 1.0
    finally:
        if proc.poll() is None:
            proc.kill()
