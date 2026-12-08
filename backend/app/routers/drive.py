from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services import drive_oauth
from ..services.agent_client import AgentClient, AgentClientError
from ..services.store import fetch_instance, get_setting_value

router = APIRouter(prefix="/api/instances", tags=["drive"])
oauth_router = APIRouter(prefix="/api/drive/oauth", tags=["drive"])


@oauth_router.get("")
def get_drive_oauth_status() -> dict[str, object]:
    return drive_oauth.connected()


@oauth_router.post("/authorize")
def start_drive_oauth() -> dict[str, object]:
    return drive_oauth.authorize()


class DriveSetupRequest(BaseModel):
    drive_root: str | None = None


@router.get("/{instance_id}/drive/status")
async def get_drive_status(instance_id: str) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).request("GET", "/drive/status")
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{instance_id}/drive/setup")
async def setup_drive(instance_id: str, body: DriveSetupRequest | None = None) -> dict[str, object]:
    inst = fetch_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="实例不存在")
    drive_root = (
        (body.drive_root if body and body.drive_root else None)
        or inst.get("drive_root")
        or get_setting_value("drive_root", "/content/drive/MyDrive/ColabStudio")
    )
    try:
        return await AgentClient(inst["agent_url"], inst["agent_token"]).setup_drive(drive_root)
    except AgentClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
