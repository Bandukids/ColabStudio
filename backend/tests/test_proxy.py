"""Subprocess integration tests for colab_mcp/colab_mcp_proxy.py using a local mock HTTP server."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
PROXY_PATH = ROOT_DIR / "colab_mcp" / "colab_mcp_proxy.py"


class MockState:
    def __init__(self) -> None:
        self.requests: list[tuple[dict[str, str], dict[str, Any]]] = []
        self.lock = threading.Lock()


def _make_handler(state: MockState):
    class MockMcpHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            headers_lower = {k.lower(): v for k, v in self.headers.items()}
            with state.lock:
                state.requests.append((headers_lower, body))

            method = body.get("method")
            req_id = body.get("id")

            if method == "initialize":
                resp_obj = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-colab-mcp", "version": "1.0"},
                    },
                }
                raw = json.dumps(resp_obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "mock-session-123")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if method == "tools/list":
                sse_json = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"tools": [{"name": "get_subscription"}, {"name": "execute_code"}]},
                    },
                    indent=2,
                )
                sse_lines = [": keepalive", "event: message"]
                for line in sse_json.splitlines():
                    sse_lines.append(f"data: {line}")
                sse_payload = ("\n".join(sse_lines) + "\n\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(sse_payload)))
                self.end_headers()
                self.wfile.write(sse_payload)
                return

            if method == "slow/op":
                time.sleep(0.5)
                raw = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"done": True}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if method == "ping":
                raw = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return MockMcpHandler


@pytest.fixture()
def mock_mcp_server():
    state = MockState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/mcp"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield url, state
    finally:
        server.shutdown()
        server.server_close()


def _run_proxy(env_overrides: dict[str, str], lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    env = os.environ.copy()
    env.update(env_overrides)
    env["PYTHONUTF8"] = "1"
    input_text = "".join(json.dumps(item) + "\n" for item in lines)
    proc = subprocess.run(
        [sys.executable, str(PROXY_PATH)],
        input=input_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        timeout=15,
        check=True,
    )
    outputs = []
    for out_line in proc.stdout.splitlines():
        if out_line.strip():
            outputs.append(json.loads(out_line))
    return outputs


def test_missing_token_returns_error(mock_mcp_server, tmp_path: Path) -> None:
    url, _ = mock_mcp_server
    outputs = _run_proxy(
        {"COLAB_MCP_URL": url, "COLAB_TOKEN_PATH": str(tmp_path / "nonexistent.json")},
        [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}],
    )
    assert len(outputs) == 1
    assert outputs[0]["id"] == 1
    assert outputs[0]["error"]["code"] == -32001


def test_session_sse_and_concurrency(mock_mcp_server, tmp_path: Path) -> None:
    url, state = mock_mcp_server
    token_file = tmp_path / "token.json"
    token_file.write_text(
        json.dumps(
            {
                "credentials": {
                    "token": "mock-access-token",
                    "refresh_token": "mock-refresh-token",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "client_id": "mock-client-id",
                    "client_secret": "mock-client-secret",
                    "scopes": ["https://www.googleapis.com/auth/colaboratory"],
                    "expiry": "2099-01-01T00:00:00Z",
                },
                "project_id": "mock-project-123",
                "use_quota_project": True,
            }
        ),
        encoding="utf-8",
    )

    handshake_outputs = _run_proxy(
        {"COLAB_MCP_URL": url, "COLAB_TOKEN_PATH": str(token_file)},
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ],
    )
    assert len(handshake_outputs) == 2
    by_id = {item["id"]: item for item in handshake_outputs}
    assert by_id[1]["result"]["protocolVersion"] == "2025-03-26"
    assert [t["name"] for t in by_id[2]["result"]["tools"]] == ["get_subscription", "execute_code"]

    tools_req_headers = next(hdrs for hdrs, body in state.requests if body.get("method") == "tools/list")
    assert tools_req_headers.get("authorization") == "Bearer mock-access-token"
    assert tools_req_headers.get("x-goog-user-project") == "mock-project-123"
    assert tools_req_headers.get("mcp-session-id") == "mock-session-123"
    assert tools_req_headers.get("mcp-protocol-version") == "2025-03-26"

    conc_outputs = _run_proxy(
        {"COLAB_MCP_URL": url, "COLAB_TOKEN_PATH": str(token_file)},
        [
            {"jsonrpc": "2.0", "id": 10, "method": "slow/op", "params": {}},
            {"jsonrpc": "2.0", "id": 11, "method": "ping", "params": {}},
        ],
    )
    assert [item["id"] for item in conc_outputs] == [11, 10]
def test_mcp_status_read_recovers_after_tls_disconnect(monkeypatch):
    import json

    import httpx
    from colab_mcp import colab_client

    specs = [{"key": {"accelerator": "T4"}, "eligible": True}]
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        method = payload["method"]
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            return httpx.Response(200, json={"result": {"protocolVersion": "2025-03-26"}})
        calls.append(payload["params"]["name"])
        if len(calls) == 1:
            raise httpx.ConnectError("TLS unexpected EOF", request=request)
        if len(calls) == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"result": {"structuredContent": {"runtimeSpecs": specs}}})

    client = colab_client.ColabMcpClient()
    client.close()
    monkeypatch.setattr(client.token_manager, "get_auth_context", lambda **kwargs: ("test", None))
    monkeypatch.setattr(colab_client.time, "sleep", lambda _: None)
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        client._client = http
        assert client.list_runtime_specs() == specs
    assert calls == ["list_runtime_specs"] * 3
