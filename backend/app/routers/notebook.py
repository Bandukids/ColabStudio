from __future__ import annotations

import json
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..schemas import NotebookGenerateRequest
from ..services.notebook_gen import generate_notebook_bundle
from ..services.store import fetch_preset, get_tokens_dict

router = APIRouter(prefix="/api/notebook", tags=["notebook"])


@router.post("/generate")
def generate_notebook(body: NotebookGenerateRequest) -> dict[str, object]:
    preset = None
    if body.preset_id:
        preset = fetch_preset(body.preset_id)
        if not preset:
            raise HTTPException(status_code=404, detail="指定预设不存在")
    tokens = get_tokens_dict() if body.embed_tokens else {}
    return generate_notebook_bundle(
        preset=preset,
        mount_drive=body.mount_drive,
        drive_root=body.drive_root,
        tunnel_provider=body.tunnel_provider,
        embed_tokens=body.embed_tokens,
        auto_deploy_preset=body.auto_deploy_preset,
        tokens=tokens,
    )


@router.post("/download")
def download_notebook(body: NotebookGenerateRequest) -> Response:
    bundle = generate_notebook(body)
    content = json.dumps(bundle["notebook"], ensure_ascii=False, indent=2)
    return Response(
        content=content.encode("utf-8"),
        media_type="application/x-ipynb+json",
        headers={"Content-Disposition": f'attachment; filename="{bundle["filename"]}"'},
    )
