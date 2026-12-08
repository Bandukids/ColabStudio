"""Windows desktop launcher entry point for ColabStudio.exe (WebView2 + Tray)."""

from __future__ import annotations

import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import sys
import threading
import time
import webbrowser
from typing import Any


def _bootstrap_paths() -> tuple[Path, Path]:
    is_frozen = bool(getattr(sys, "frozen", False))
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])).resolve()
    app_dir = Path(sys.executable).resolve().parent if is_frozen else Path(__file__).resolve().parents[1]
    backend_dir = bundle_dir / "backend"
    for p in (str(bundle_dir), str(backend_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    return bundle_dir, app_dir


def _dispatch_early_subcommand() -> int | None:
    args = sys.argv[1:]
    if "--watchdog" in args:
        rest = [a for a in args if a != "--watchdog"]
        from watchdog.watchdog import main as watchdog_main

        return int(watchdog_main(rest))
    if "--mcp-proxy" in args:
        from colab_mcp.colab_mcp_proxy import main as proxy_main

        return int(proxy_main())
    if "--auth" in args:
        rest = [a for a in args if a != "--auth"]
        from colab_mcp.auth import main as auth_main

        return int(auth_main(rest))
    return None


def _setup_safe_logging(data_dir: Path) -> Path:
    """Configure file logging and guard None stdio under --noconsole."""
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "server.log"

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    handler = RotatingFileHandler(
        log_path, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8"
    )
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(handler)
    return log_path


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ColabStudio.Desktop.1")
    except Exception:
        pass


def _acquire_single_instance_mutex(name: str = "Local\\ColabStudio_SingleInstance_v1") -> int | None:
    if os.name != "nt":
        return 1
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    err = kernel32.GetLastError()
    ERROR_ALREADY_EXISTS = 183
    if err == ERROR_ALREADY_EXISTS:
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return int(handle) if handle else 1


def _release_mutex(handle: int | None) -> None:
    if os.name == "nt" and handle and handle != 1:
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def _notify_existing_instance(url_file: Path) -> None:
    if not url_file.exists():
        return
    try:
        base_url = url_file.read_text(encoding="utf-8").strip().rstrip("/")
    except OSError:
        return
    if not base_url:
        return

    import httpx

    try:
        resp = httpx.post(f"{base_url}/api/desktop/focus", timeout=2.0)
        if resp.status_code == 200 and resp.json().get("focused"):
            return
    except Exception:
        pass
    webbrowser.open(base_url)


def _find_available_port(start: int = 8765, end: int = 8795) -> int:
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(base_url: str, timeout: float = 15.0) -> bool:
    import httpx

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/api/health", timeout=1.0)
            if resp.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def _load_tray_image(bundle_dir: Path) -> Any:
    from PIL import Image

    png_path = bundle_dir / "desktop" / "icon.png"
    if png_path.exists():
        return Image.open(png_path)
    from desktop.make_icon import build_icon_image

    return build_icon_image(256)


def main() -> int:
    bundle_dir, app_dir = _bootstrap_paths()

    early = _dispatch_early_subcommand()
    if early is not None:
        return early

    from app import config
    from app.main import app as fastapi_app
    from app.routers import desktop as desktop_router

    log_path = _setup_safe_logging(config.DATA_DIR)
    logger = logging.getLogger("colabstudio.launcher")
    _set_windows_app_id()

    url_file = config.DATA_DIR / "launcher.url"
    mutex_handle = _acquire_single_instance_mutex()
    if mutex_handle is None:
        logger.info("Another ColabStudio instance is active; focusing existing window.")
        _notify_existing_instance(url_file)
        return 0

    port = _find_available_port(8765, 8795)
    base_url = f"http://127.0.0.1:{port}"
    logger.info("Starting ColabStudio backend at %s (app_dir=%s, data_dir=%s)", base_url, app_dir, config.DATA_DIR)

    import uvicorn

    uvi_config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(uvi_config)
    server_thread = threading.Thread(target=server.run, name="colabstudio-uvicorn", daemon=True)
    server_thread.start()

    if not _wait_for_server(base_url, timeout=15.0):
        logger.error("Backend failed to respond within 15s")
        server.should_exit = True
        _release_mutex(mutex_handle)
        return 1

    try:
        url_file.write_text(base_url, encoding="utf-8")
    except OSError:
        pass

    quitting = threading.Event()
    window_holder: dict[str, Any] = {"window": None}

    def show_main_window() -> None:
        win = window_holder.get("window")
        if win is not None:
            try:
                win.restore()
            except Exception:
                pass
            try:
                win.show()
                return
            except Exception as exc:
                logger.warning("Failed to show WebView window (%s), opening browser.", exc)
        webbrowser.open(base_url)

    desktop_router.register_focus_callback(show_main_window)

    def open_data_folder() -> None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(config.DATA_DIR))  # type: ignore[attr-defined]

    def open_log_file() -> None:
        if os.name == "nt" and log_path.exists():
            os.startfile(str(log_path))  # type: ignore[attr-defined]

    def open_comfy_browser() -> None:
        from app.services.comfy_proxy import proxy_manager

        url = proxy_manager.status().get("local_url") or "http://127.0.0.1:8188"
        webbrowser.open(url)

    def release_gpu_now() -> None:
        import asyncio
        from app.services.lifecycle import lifecycle

        try:
            asyncio.run(lifecycle.release())
            logger.info("Released remote GPU from tray/close guard.")
        except Exception as exc:
            logger.warning("Failed to release remote GPU: %s", exc)

    def has_live_gpu() -> bool:
        try:
            from app.services.lifecycle import lifecycle

            return bool(lifecycle.status().get("has_live_gpu"))
        except Exception:
            return False

    tray_icon: Any = None

    def quit_app() -> None:
        if quitting.is_set():
            return
        quitting.set()
        logger.info("Shutting down ColabStudio...")
        try:
            from app.services.public_tunnel import gateway_manager

            gateway_manager.stop(stop_tunnel=True)
        except Exception:
            pass
        win = window_holder.get("window")
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass
        server.should_exit = True

    try:
        import pystray

        tray_image = _load_tray_image(bundle_dir)
        menu = pystray.Menu(
            pystray.MenuItem("打开 ColabStudio 窗口", lambda _icon, _item: show_main_window(), default=True),
            pystray.MenuItem("在浏览器打开 ComfyUI (:8188)", lambda _icon, _item: open_comfy_browser()),
            pystray.MenuItem("在默认浏览器打开主界面", lambda _icon, _item: webbrowser.open(base_url)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("立即释放云端 GPU", lambda _icon, _item: threading.Thread(target=release_gpu_now, daemon=True).start()),
            pystray.MenuItem("打开数据目录 (data/)", lambda _icon, _item: open_data_folder()),
            pystray.MenuItem("查看启动器日志", lambda _icon, _item: open_log_file()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("彻底退出 ColabStudio", lambda _icon, _item: quit_app()),
        )
        tray_icon = pystray.Icon("ColabStudio", tray_image, "ColabStudio — ComfyUI 工坊与 API 网关", menu)
        threading.Thread(target=tray_icon.run, name="colabstudio-tray", daemon=True).start()
    except Exception as exc:
        logger.warning("Tray icon unavailable: %s", exc)

    try:
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

        win = webview.create_window(
            title="ColabStudio — ComfyUI 云端工坊与 API 网关",
            url=base_url,
            width=1400,
            height=880,
            min_size=(1080, 700),
            background_color="#F4F5EF",
        )
        window_holder["window"] = win

        def on_closing() -> bool:
            if quitting.is_set():
                return True
            if has_live_gpu() and os.name == "nt":
                # MB_YESNOCANCEL (0x3) | MB_ICONWARNING (0x30) | MB_DEFBUTTON2 (0x100)
                IDYES, IDNO = 6, 7
                choice = ctypes.windll.user32.MessageBoxW(
                    0,
                    "检测到云端 Colab GPU 仍在计费运行中：\n\n"
                    "• 点击「是 (Y)」：立即释放云端 GPU 并彻底退出\n"
                    "• 点击「否 (N)」：最小化到系统托盘（看门狗继续后台保护）\n"
                    "• 点击「取消」：返回窗口",
                    "ColabStudio · 云端 GPU 仍在运行",
                    0x00000003 | 0x00000030 | 0x00000100,
                )
                if choice == IDYES:
                    release_gpu_now()
                    quitting.set()
                    return True
                if choice == IDNO and tray_icon is not None:
                    try:
                        win.hide()
                        return False
                    except Exception:
                        return False
                return False
            if tray_icon is not None:
                try:
                    win.hide()
                    return False
                except Exception:
                    return True
            quitting.set()
            return True

        win.events.closing += on_closing
        webview.start(gui="edgechromium")
    except Exception as exc:
        logger.warning("WebView2 window failed (%s); falling back to browser + tray mode.", exc)
        webbrowser.open(base_url)
        quitting.wait()

    quit_app()
    server_thread.join(timeout=3.0)
    try:
        if url_file.exists():
            url_file.unlink()
    except OSError:
        pass
    _release_mutex(mutex_handle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
