from __future__ import annotations

from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
import urllib.parse

import httpx

from .. import config
from .store import get_setting_value

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

MODEL_EXTENSIONS = (".gguf", ".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".onnx")
QUANT_PATTERN = re.compile(
    r"(IQ[1-4]_[A-Z0-9_]+|Q[2-8]_[A-Z0-9_]+|INT8_CONVROT|NVFP4(?:_AWQ)?|MXFP8|W[46]A8(?:_GPTQ)?|FP8_SCALED|FP8_MIXED|FP4_MIXED|BF16|FP16|FP8|FP32|F16|F32|mmproj)",
    re.IGNORECASE,
)

NODE_REGISTRY_URL = "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/custom-node-list.json"
_registry_lock = threading.Lock()
_registry_cache: dict[str, Any] = {"ts": 0.0, "items": []}


def guess_hf_file_meta(path: str) -> dict[str, Any]:
    lower = path.lower()
    norm = f"/{lower.strip('/')}/"
    fname = Path(path).name
    quant_match = QUANT_PATTERN.search(fname)
    quant = quant_match.group(1).upper() if quant_match else ""
    if lower.endswith(".gguf"):
        return {
            "app": "llamacpp",
            "suggested_category": "gguf",
            "quant": quant,
            "is_mmproj": "mmproj" in lower,
        }

    cat = ""
    for folder in (
        "latent_upscale_models",
        "model_patches",
        "audio_encoders",
        "diffusion_models",
        "text_encoders",
        "upscale_models",
        "clip_vision",
        "checkpoints",
        "controlnet",
        "embeddings",
        "loras",
        "unet",
        "vae",
        "sams",
    ):
        if f"/{folder}/" in norm:
            cat = folder
            break
    if not cat:
        if "lora" in lower:
            cat = "loras"
        elif "vae" in lower or fname.lower().startswith("ae."):
            cat = "vae"
        elif any(k in lower for k in ("t5xxl", "clip_l", "clip_g", "text_encoder", "umt5")):
            cat = "text_encoders"
        elif "controlnet" in lower or "control-" in lower:
            cat = "controlnet"
        elif any(k in lower for k in ("upscale", "ultrasharp", "esrgan", "remacri")):
            cat = "upscale_models"
        elif "unet" in lower or "diffusion_model" in lower:
            cat = "diffusion_models"
        elif "clip_vision" in lower:
            cat = "clip_vision"
        else:
            cat = "checkpoints"

    return {
        "app": "comfyui",
        "suggested_category": cat,
        "quant": quant,
        "is_mmproj": False,
    }


def _hf_get_json(path_and_query: str, http_client: httpx.Client | None = None) -> Any:
    endpoint = (get_setting_value("hf_endpoint", "https://huggingface.co") or "https://huggingface.co").rstrip("/")
    token = (get_setting_value("hf_token", "") or "").strip()
    url = f"{endpoint}{path_and_query}"
    headers = {"User-Agent": "ColabStudio/1.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    if http_client is not None:
        resp = http_client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.json()

    with httpx.Client(
        proxy=resolve_httpx_proxy(url),
        timeout=httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0),
    ) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.json()


def search_hf_models(
    q: str = "",
    app: str = "",
    limit: int = 15,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    lim = max(1, min(30, limit))
    params: dict[str, Any] = {
        "limit": lim,
        "sort": "downloads",
        "direction": "-1",
    }
    if q.strip():
        params["search"] = q.strip()
    if app == "llamacpp":
        params["filter"] = "gguf"
    elif app == "comfyui" and not q.strip():
        params["search"] = "safetensors"

    qs = urllib.parse.urlencode(params)
    items = _hf_get_json(f"/api/models?{qs}", http_client=http_client)
    results = []
    for item in items if isinstance(items, list) else []:
        results.append(
            {
                "repo_id": item.get("id") or item.get("modelId"),
                "downloads": item.get("downloads", 0),
                "likes": item.get("likes", 0),
                "tags": (item.get("tags") or [])[:8],
                "last_modified": item.get("lastModified"),
                "private": bool(item.get("private")),
            }
        )
    return {"models": results}


def list_hf_repo_files(
    repo_id: str,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    cleaned = repo_id.strip().strip("/")
    if "/" not in cleaned:
        raise ValueError("Repo ID 格式应为 owner/repo")
    encoded_repo = urllib.parse.quote(cleaned, safe="/")
    tree = _hf_get_json(f"/api/models/{encoded_repo}/tree/main?recursive=true", http_client=http_client)
    endpoint = (get_setting_value("hf_endpoint", "https://huggingface.co") or "https://huggingface.co").rstrip("/")

    files = []
    for entry in tree if isinstance(tree, list) else []:
        if entry.get("type") != "file":
            continue
        path = str(entry.get("path") or "")
        if not path.lower().endswith(MODEL_EXTENSIONS):
            continue
        meta = guess_hf_file_meta(path)
        files.append(
            {
                "path": path,
                "filename": Path(path).name,
                "size_bytes": int(entry.get("size") or 0),
                "download_url": f"{endpoint}/{cleaned}/resolve/main/{path}",
                **meta,
            }
        )
    files.sort(key=lambda x: (x["is_mmproj"], x["filename"].lower()))
    return {"repo_id": cleaned, "files": files}


def _load_node_registry(http_client: httpx.Client | None = None) -> list[dict[str, Any]]:
    now = time.time()
    with _registry_lock:
        if http_client is None and _registry_cache["items"] and (now - _registry_cache["ts"]) < 900.0:
            return _registry_cache["items"]

    if http_client is not None:
        resp = http_client.get(NODE_REGISTRY_URL)
        resp.raise_for_status()
        raw = resp.json()
    else:
        with httpx.Client(
            proxy=resolve_httpx_proxy(NODE_REGISTRY_URL),
            timeout=httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0),
        ) as client:
            resp = client.get(NODE_REGISTRY_URL)
            resp.raise_for_status()
            raw = resp.json()

    items: list[dict[str, Any]] = []
    for entry in raw.get("custom_nodes") or []:
        if not isinstance(entry, dict):
            continue
        files = entry.get("files") or []
        ref = str(entry.get("reference") or "").strip()
        git_url = ""
        for f in files:
            fs = str(f or "").strip()
            if fs.startswith("http") and ("github.com" in fs or "gitlab.com" in fs or fs.endswith(".git")):
                git_url = fs
                break
        if not git_url and ref.startswith("http"):
            git_url = ref
        if not git_url:
            continue
        items.append(
            {
                "id": str(entry.get("id") or ""),
                "title": str(entry.get("title") or git_url.rstrip("/").split("/")[-1]),
                "author": str(entry.get("author") or ""),
                "description": str(entry.get("description") or ""),
                "reference": ref or git_url,
                "git_url": git_url,
                "install_type": str(entry.get("install_type") or "git-clone"),
            }
        )

    if http_client is None:
        with _registry_lock:
            _registry_cache["items"] = items
            _registry_cache["ts"] = time.time()
    return items


def search_node_registry(
    q: str = "",
    limit: int = 40,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    items = _load_node_registry(http_client=http_client)
    query = q.strip().lower()
    if query:
        matched = [
            it
            for it in items
            if query in it["title"].lower()
            or query in it["author"].lower()
            or query in it["description"].lower()
            or query in it["git_url"].lower()
            or query in it["id"].lower()
        ]
    else:
        matched = items
    lim = max(1, min(100, limit))
    return {"total": len(matched), "nodes": matched[:lim]}
