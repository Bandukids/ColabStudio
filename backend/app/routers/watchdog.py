from __future__ import annotations

import sys
import threading
from typing import Any

from fastapi import APIRouter, HTTPException

from .. import config
from ..db import get_conn
from ..schemas import WatchdogStartRequest
from ..services.store import fetch_instance

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_client import normalize_runtime_name
from watchdog.watchdog_manager import WatchdogManager

router = APIRouter(prefix="/api/watchdog", tags=["watchdog"])

_mgr_lock = threading.Lock()
_mgr: WatchdogManager | None = None


def get_watchdog_manager() -> WatchdogManager:
    global _mgr
    with _mgr_lock:
        if (
            _mgr is None
            or _mgr.log_path != config.WATCHDOG_LOG_PATH
            or _mgr.pid_path != config.WATCHDOG_PID_PATH
            or _mgr.token_path != config.TOKEN_PATH
        ):
            _mgr = WatchdogManager(
                log_path=config.WATCHDOG_LOG_PATH,
                pid_path=config.WATCHDOG_PID_PATH,
                token_path=config.TOKEN_PATH,
            )
        return _mgr


@router.get("")
def watchdog_status() -> dict[str, Any]:
    return get_watchdog_manager().status()


@router.post("/start")
def watchdog_start(body: WatchdogStartRequest) -> dict[str, Any]:
    try:
        runtime = normalize_runtime_name(body.runtime)
        agent_token = ""
        if body.mode == "agent":
            inst = fetch_instance(body.instance_id) if body.instance_id else None
            if not inst:
                with get_conn() as conn:
                    row = conn.execute(
                        "SELECT id FROM instances WHERE runtime_name=? OR agent_url=? ORDER BY created_at DESC LIMIT 1",
                        (runtime, body.target_url.rstrip("/")),
                    ).fetchone()
                if row:
                    inst = fetch_instance(row["id"])
            if inst:
                agent_token = str(inst.get("agent_token") or "")
        kwargs: dict[str, Any] = {
            "mode": body.mode,
            "runtime": runtime,
            "target_url": body.target_url,
            "idle_minutes": body.idle_minutes,
            "poll_seconds": body.poll_seconds,
        }
        if agent_token:
            kwargs["agent_token"] = agent_token
        return get_watchdog_manager().start(**kwargs)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
def watchdog_stop() -> dict[str, Any]:
    return get_watchdog_manager().stop()


@router.get("/logs")
def watchdog_logs(lines: int = 120) -> dict[str, Any]:
    return {"text": get_watchdog_manager().tail_logs(lines=lines)}
