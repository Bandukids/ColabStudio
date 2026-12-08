"""Console/Stdio CLI entry point for ColabStudioCLI.exe."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys


def _bootstrap_paths() -> Path:
    is_frozen = bool(getattr(sys, "frozen", False))
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])).resolve()
    backend_dir = bundle_dir / "backend"
    for p in (str(bundle_dir), str(backend_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    if is_frozen:
        os.environ.setdefault("PYTHONUTF8", "1")
    return bundle_dir


def _run_server(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ColabStudioCLI server", description="Start ColabStudio HTTP server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="Do not open web browser automatically")
    args = parser.parse_args(argv)

    import threading
    import time
    import webbrowser
    import uvicorn
    from app.main import app

    if not args.no_browser:
        url = f"http://{args.host}:{args.port}"
        def _open_later() -> None:
            time.sleep(1.2)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open_later, daemon=True).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def _print_help() -> None:
    print(
        "ColabStudio CLI\n"
        "\n"
        "用法:\n"
        "  ColabStudioCLI.exe mcp-proxy          启动 Google Colab Stdio MCP 代理\n"
        "  ColabStudioCLI.exe watchdog [args]    启动空闲自动关机看门狗\n"
        "  ColabStudioCLI.exe auth [--probe-only] 执行 Google OAuth2 授权登录\n"
        "  ColabStudioCLI.exe server [--host 127.0.0.1 --port 8765]  仅启动 Web 服务\n"
    )


def main(argv: list[str] | None = None) -> int:
    _bootstrap_paths()
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] in ("-h", "--help", "help"):
        _print_help()
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "mcp-proxy":
        from colab_mcp.colab_mcp_proxy import main as proxy_main

        return int(proxy_main())
    if cmd == "watchdog":
        from watchdog.watchdog import main as watchdog_main

        return int(watchdog_main(rest))
    if cmd == "auth":
        from colab_mcp.auth import main as auth_main

        return int(auth_main(rest))
    if cmd == "server":
        return _run_server(rest)

    print(f"未知子命令: {cmd}\n", file=sys.stderr)
    _print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
