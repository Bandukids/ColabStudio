from __future__ import annotations

import os
import re
import sys
from urllib.parse import parse_qs, urlparse

import httpx

from .. import config
from ..schemas import UrlResolveResponse

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy


def _host_matches(hostname: str, *domains: str) -> bool:
    h = (hostname or "").lower().rstrip(".")
    return any(h == d or h.endswith("." + d) for d in domains)


def _human_size(num_bytes: int | float | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return ""
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"~{val:.2f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return ""


def infer_model_type(filename: str, path_hint: str = "", civitai_type: str = "") -> str:
    norm_path = f"/{path_hint.replace(chr(92), '/').strip('/')}/".lower()
    text = f"{path_hint} {filename}".lower()
    ct = civitai_type.lower()

    if filename.lower().endswith(".gguf") or path_hint.lower().endswith(".gguf"):
        return "gguf"
    # Trust explicit official ComfyUI folder names inside repo paths (e.g. Comfy-Org repos)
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
        "clip",
    ):
        if f"/{folder}/" in norm_path:
            return folder
    if ct == "lora" or ct == "locon" or "lora" in text or "lycoris" in text:
        return "loras"
    if ct == "vae" or "/vae/" in text or re.search(r"(^|[_\-./])(vae|ae|dav)\b", text):
        return "vae"
    if "model_patch" in text or "duration-head" in text:
        return "model_patches"
    if "latent-spatial-upscaler" in text or "latent-temporal-upscaler" in text:
        return "latent_upscale_models"
    if "audio_encoder" in text or "sheetsage" in text:
        return "audio_encoders"
    if ct == "controlnet" or "controlnet" in text or "control_" in text:
        return "controlnet"
    if "upscale" in text or "ultrasharp" in text or "esrgan" in text or "4x-" in text or "4x_" in text:
        return "upscale_models"
    if "clip_vision" in text or "sigclip" in text or "dino_v3" in text:
        return "clip_vision"
    if ct == "textualinversion" or "embedding" in text:
        return "embeddings"
    if "text_encoder" in text or "t5xxl" in text or "umt5" in text or "clip_l" in text or "clip_g" in text:
        return "text_encoders"
    if any(k in text for k in ("diffusion_model", "flux", "wan2", "hunyuan", "qwen_image", "minimax_h3", "minimax_music3", "krea2", "z_image", "pixal3d", "ltx-2")):
        return "diffusion_models"
    if "/unet/" in text or "_unet" in text:
        return "unet"
    return "checkpoints"


async def resolve_model_url(raw_url: str, civitai_api_key: str = "") -> UrlResolveResponse:
    url = raw_url.strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    # 1. HuggingFace 解析
    if _host_matches(host, "huggingface.co", "hf.co", "hf-mirror.com"):
        parts = [p for p in parsed.path.split("/") if p]
        normalized_url = url
        repo_id = ""
        repo_path = ""
        for marker in ("blob", "resolve"):
            if marker in parts:
                idx = parts.index(marker)
                if idx >= 2 and idx + 1 < len(parts):
                    repo_id = "/".join(parts[:idx])
                    revision = parts[idx + 1]
                    repo_path = "/".join(parts[idx + 2 :])
                    if marker == "blob":
                        normalized_url = f"https://huggingface.co/{repo_id}/resolve/{revision}/{repo_path}"
                break
        filename = os.path.basename(repo_path or parsed.path) or "model.safetensors"
        model_type = infer_model_type(filename, repo_path or parsed.path)
        return UrlResolveResponse(
            source="huggingface",
            normalized_url=normalized_url,
            repo_id=repo_id,
            repo_path=repo_path,
            filename=filename,
            model_type=model_type,
            size_hint="",
            engine="hf_transfer",
        )

    # 2. Civitai 解析
    if _host_matches(host, "civitai.com"):
        qs = parse_qs(parsed.query)
        version_id = ""
        model_id = ""

        dl_match = re.search(r"/api/download/models/(\d+)", parsed.path)
        if dl_match:
            version_id = dl_match.group(1)
        elif "modelVersionId" in qs and qs["modelVersionId"]:
            version_id = qs["modelVersionId"][0]

        m_match = re.search(r"/models/(\d+)", parsed.path)
        if m_match:
            model_id = m_match.group(1)

        filename = f"civitai_{version_id or model_id or 'model'}.safetensors"
        size_hint = ""
        civitai_type = ""
        normalized_url = (
            f"https://civitai.com/api/download/models/{version_id}"
            if version_id
            else url
        )

        headers = {"User-Agent": "ColabStudio/1.0"}
        if civitai_api_key:
            headers["Authorization"] = f"Bearer {civitai_api_key}"

        try:
            async with httpx.AsyncClient(
                proxy=resolve_httpx_proxy("https://civitai.com"),
                timeout=4.0,
                follow_redirects=True,
            ) as client:
                if not version_id and model_id:
                    resp = await client.get(f"https://civitai.com/api/v1/models/{model_id}", headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        civitai_type = data.get("type", "")
                        versions = data.get("modelVersions") or []
                        if versions:
                            ver = versions[0]
                            version_id = str(ver.get("id") or "")
                            if version_id:
                                normalized_url = f"https://civitai.com/api/download/models/{version_id}"
                            files = ver.get("files") or []
                            if files:
                                primary = next((f for f in files if f.get("primary")), files[0])
                                filename = primary.get("name") or filename
                                size_kb = primary.get("sizeKB") or 0
                                size_hint = _human_size(float(size_kb) * 1024)
                elif version_id:
                    resp = await client.get(f"https://civitai.com/api/v1/model-versions/{version_id}", headers=headers)
                    if resp.status_code == 200:
                        ver = resp.json()
                        civitai_type = (ver.get("model") or {}).get("type", "")
                        files = ver.get("files") or []
                        if files:
                            primary = next((f for f in files if f.get("primary")), files[0])
                            filename = primary.get("name") or filename
                            size_kb = primary.get("sizeKB") or 0
                            size_hint = _human_size(float(size_kb) * 1024)
        except Exception:
            pass

        model_type = infer_model_type(filename, parsed.path, civitai_type=civitai_type)
        return UrlResolveResponse(
            source="civitai",
            normalized_url=normalized_url,
            repo_id=model_id or version_id,
            repo_path=version_id,
            filename=filename,
            model_type=model_type,
            size_hint=size_hint,
            engine="aria2c",
        )

    # 3. 直链回退
    filename = os.path.basename(parsed.path.rstrip("/")) or "downloaded_model.safetensors"
    model_type = infer_model_type(filename, parsed.path)
    return UrlResolveResponse(
        source="direct",
        normalized_url=url,
        repo_id="",
        repo_path="",
        filename=filename,
        model_type=model_type,
        size_hint="",
        engine="aria2c",
    )
