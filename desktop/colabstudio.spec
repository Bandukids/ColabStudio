# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT_DIR = Path(SPECPATH).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
DESKTOP_DIR = ROOT_DIR / "desktop"

datas = [
    (str(BACKEND_DIR / "app" / "builtin_workflows" / "z-image-turbo.json"), "backend/app/builtin_workflows"),
    (str(ROOT_DIR / "frontend" / "dist"), "frontend/dist"),
    (str(BACKEND_DIR / "agent" / "colab_agent.py"), "backend/agent"),
    (str(DESKTOP_DIR / "icon.png"), "desktop"),
    (str(DESKTOP_DIR / "icon.ico"), "desktop"),
]

binaries = []
hiddenimports = [
    "app.main",
    "app.config",
    "app.db",
    "app.schemas",
    "app.seed",
    "app.routers.comfy",
    "app.routers.desktop",
    "app.routers.downloads",
    "app.routers.drive",
    "app.routers.gallery",
    "app.routers.gateway_v1",
    "app.routers.instances",
    "app.routers.llamacpp",
    "app.routers.mcp_runtimes",
    "app.routers.notebook",
    "app.routers.presets",
    "app.routers.registry",
    "app.routers.remote_assets",
    "app.routers.runner",
    "app.routers.secrets",
    "app.routers.watchdog",
    "app.routers.workflows",
    "app.services.api_gateway",
    "app.services.comfy_proxy",
    "app.services.drive_cache",
    "app.services.drive_oauth",
    "app.services.gallery_store",
    "app.services.hub_seed",
    "app.services.lifecycle",
    "app.services.public_tunnel",
    "app.services.workflow_inspector",
    "websockets",
    "colab_mcp.colab_mcp_proxy",
    "colab_mcp.colab_client",
    "colab_mcp.auth",
    "watchdog.watchdog",
    "watchdog.watchdog_manager",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "pystray._win32",
    "PIL._tkinter_finder",
    "sqlite3",
    "google_auth_oauthlib.flow",
]

for pkg in ("webview", "pythonnet", "clr_loader"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

pathex = [str(ROOT_DIR), str(BACKEND_DIR)]

gui_a = Analysis(
    [str(DESKTOP_DIR / "launcher.py")],
    pathex=pathex,
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "scipy", "pandas"],
    noarchive=False,
)

cli_a = Analysis(
    [str(DESKTOP_DIR / "cli_entry.py")],
    pathex=pathex,
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "scipy", "pandas"],
    noarchive=False,
)

MERGE(
    (gui_a, "ColabStudio", "ColabStudio"),
    (cli_a, "ColabStudioCLI", "ColabStudioCLI"),
)

gui_pyz = PYZ(gui_a.pure)
cli_pyz = PYZ(cli_a.pure)

gui_exe = EXE(
    gui_pyz,
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name="ColabStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(DESKTOP_DIR / "icon.ico"),
)

cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name="ColabStudioCLI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=str(DESKTOP_DIR / "icon.ico"),
)

coll = COLLECT(
    gui_exe,
    gui_a.binaries,
    gui_a.datas,
    cli_exe,
    cli_a.binaries,
    cli_a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ColabStudio",
)
