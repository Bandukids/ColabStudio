"""Static ComfyUI workflow/prompt dependency analyzer & smart AI App input field suggester."""

from __future__ import annotations

import os
import sys
import time
from typing import Any

import httpx

from .. import config
from ..db import get_conn
from .store import list_all_presets

if str(config.PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(config.PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import resolve_httpx_proxy

MODEL_FIELD_CATEGORY: dict[str, str] = {
    "ckpt_name": "checkpoints",
    "checkpoint": "checkpoints",
    "unet_name": "diffusion_models",
    "diffusion_model": "diffusion_models",
    "model_name": "upscale_models",
    "lora_name": "loras",
    "vae_name": "vae",
    "clip_name": "text_encoders",
    "clip_name1": "text_encoders",
    "clip_name2": "text_encoders",
    "clip_name3": "text_encoders",
    "control_net_name": "controlnet",
    "audio_encoder_name": "audio_encoders",
    "clip_vision_name": "clip_vision",
    "style_model_name": "style_models",
    "gligen_name": "gligen",
    "ipadapter_file": "ipadapter",
}

MODEL_EXTENSIONS = (".safetensors", ".ckpt", ".pth", ".pt", ".bin", ".gguf", ".onnx", ".sft")

BUILTIN_COMFY_CORE_TYPES = {
    "CheckpointLoaderSimple",
    "ImageOnlyCheckpointLoader",
    "UNETLoader",
    "DualCLIPLoader",
    "CLIPLoader",
    "VAELoader",
    "LoraLoader",
    "LoraLoaderModelOnly",
    "ControlNetLoader",
    "CLIPVisionLoader",
    "UpscaleModelLoader",
    "CLIPTextEncode",
    "ConditioningZeroOut",
    "ConditioningCombine",
    "EmptyLatentImage",
    "EmptySD3LatentImage",
    "KSampler",
    "KSamplerAdvanced",
    "SamplerCustom",
    "BasicGuider",
    "BasicScheduler",
    "RandomNoise",
    "VAEDecode",
    "VAEEncode",
    "LoadImage",
    "SaveImage",
    "PreviewImage",
    "SaveVideo",
    "CreateVideo",
    "SVD_img2vid_Conditioning",
    "VideoLinearCFGGuidance",
    "ImageScale",
    "ImageScaleBy",
    "ImageUpscaleWithModel",
    "FluxGuidance",
    "ModelSamplingSD3",
    "ModelSamplingFlux",
    "WanImageToVideo",
    "Note",
    "Reroute",
    "PrimitiveNode",
    "MarkdownNote",
}

_EXT_MAP_URL = "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/extension-node-map.json"
_ext_map_cache: dict[str, Any] = {"ts": 0.0, "node_to_repo": {}}


def _load_extension_node_map() -> dict[str, dict[str, str]]:
    now = time.time()
    if _ext_map_cache["node_to_repo"] and now - _ext_map_cache["ts"] < 1800:
        return _ext_map_cache["node_to_repo"]
    try:
        with httpx.Client(proxy=resolve_httpx_proxy(_EXT_MAP_URL), timeout=12.0, follow_redirects=True) as client:
            r = client.get(_EXT_MAP_URL)
            if r.status_code == 200:
                raw = r.json()
                mapping: dict[str, dict[str, str]] = {}
                if isinstance(raw, dict):
                    for repo_url, entry in raw.items():
                        if not isinstance(entry, list) or not entry:
                            continue
                        node_list = entry[0] if isinstance(entry[0], list) else []
                        meta = entry[1] if len(entry) > 1 and isinstance(entry[1], dict) else {}
                        title = str(meta.get("title_aux") or meta.get("title") or repo_url.rstrip("/").split("/")[-1])
                        for ntype in node_list:
                            if isinstance(ntype, str) and ntype not in mapping:
                                mapping[ntype] = {"repo_url": str(repo_url), "title": title}
                if mapping:
                    _ext_map_cache["ts"] = now
                    _ext_map_cache["node_to_repo"] = mapping
    except Exception:
        pass
    return _ext_map_cache["node_to_repo"]


def is_api_prompt(obj: Any) -> bool:
    if not isinstance(obj, dict) or not obj:
        return False
    if "nodes" in obj and isinstance(obj["nodes"], list):
        return False
    sample = [v for v in obj.values() if isinstance(v, dict)]
    return bool(sample) and any("class_type" in v for v in sample)


def is_ui_workflow(obj: Any) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("nodes"), list)


def extract_dependencies(
    *,
    prompt: dict[str, Any] | None = None,
    workflow: dict[str, Any] | None = None,
    declared_deps: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Statically scan ComfyUI API prompt & UI workflow for required node class_types & model files."""
    node_types: list[str] = []
    seen_types: set[str] = set()
    models: dict[str, dict[str, Any]] = {}

    def _add_type(t: str) -> None:
        clean = (t or "").strip()
        if clean and clean not in seen_types:
            seen_types.add(clean)
            node_types.append(clean)

    def _add_model(filename: str, category: str, node_type: str = "", url: str = "", size_hint: str = "") -> None:
        raw = str(filename or "").strip()
        if not raw:
            return
        base = os.path.basename(raw.replace("\\", "/"))
        if not base or not base.lower().endswith(MODEL_EXTENSIONS):
            return
        key = base.lower()
        existing = models.get(key)
        if existing:
            if url and not existing.get("url"):
                existing["url"] = url
            if size_hint and not existing.get("size_hint"):
                existing["size_hint"] = size_hint
            return
        models[key] = {
            "filename": base,
            "raw_value": raw,
            "category": category or "checkpoints",
            "node_type": node_type,
            "url": url,
            "size_hint": size_hint,
        }

    if isinstance(prompt, dict) and is_api_prompt(prompt):
        for node in prompt.values():
            if not isinstance(node, dict):
                continue
            ctype = str(node.get("class_type") or "")
            _add_type(ctype)
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for field, val in inputs.items():
                if not isinstance(val, str) or not val.strip():
                    continue
                if field in MODEL_FIELD_CATEGORY:
                    cat = MODEL_FIELD_CATEGORY[field]
                    if field == "model_name" and "clip" in ctype.lower():
                        cat = "clip_vision"
                    elif field == "model_name" and "unet" in ctype.lower():
                        cat = "diffusion_models"
                    _add_model(val, cat, ctype)
                elif val.lower().endswith(MODEL_EXTENSIONS):
                    _add_model(val, "checkpoints", ctype)

    if isinstance(workflow, dict) and is_ui_workflow(workflow):
        for node in workflow.get("nodes", []):
            if not isinstance(node, dict):
                continue
            ctype = str(node.get("type") or "")
            _add_type(ctype)
            wvals = node.get("widgets_values")
            if isinstance(wvals, list):
                for val in wvals:
                    if isinstance(val, str) and val.lower().endswith(MODEL_EXTENSIONS):
                        cat = "checkpoints"
                        low_t = ctype.lower()
                        if "unet" in low_t or "diffusion" in low_t:
                            cat = "diffusion_models"
                        elif "lora" in low_t:
                            cat = "loras"
                        elif "vae" in low_t:
                            cat = "vae"
                        elif "clipvision" in low_t:
                            cat = "clip_vision"
                        elif "clip" in low_t:
                            cat = "text_encoders"
                        elif "controlnet" in low_t:
                            cat = "controlnet"
                        elif "upscale" in low_t:
                            cat = "upscale_models"
                        _add_model(val, cat, ctype)
            # Some newer workflows attach ComfyUI properties.models metadata with exact URLs!
            props = node.get("properties")
            if isinstance(props, dict) and isinstance(props.get("models"), list):
                for pm in props["models"]:
                    if isinstance(pm, dict) and pm.get("name"):
                        _add_model(
                            pm["name"],
                            str(pm.get("directory") or "checkpoints"),
                            ctype,
                            url=str(pm.get("url") or ""),
                        )

    declared_nodes: list[dict[str, Any]] = []
    if isinstance(declared_deps, dict):
        for dn in declared_deps.get("nodes") or []:
            if isinstance(dn, dict) and dn.get("repo_url"):
                declared_nodes.append(dn)
        for dm in declared_deps.get("models") or []:
            if isinstance(dm, dict) and dm.get("filename"):
                _add_model(
                    dm["filename"],
                    str(dm.get("category") or dm.get("model_type") or "checkpoints"),
                    url=str(dm.get("url") or ""),
                    size_hint=str(dm.get("size_hint") or ""),
                )

    # Enrich missing model URLs from built-in / user presets!
    preset_lookup: dict[str, dict[str, Any]] = {}
    try:
        for preset in list_all_presets():
            for pm in preset.get("models") or []:
                fn = str(pm.get("filename") or "").strip().lower()
                if fn and fn not in preset_lookup and pm.get("url"):
                    preset_lookup[fn] = pm
    except Exception:
        pass
    for key, m in models.items():
        hit = preset_lookup.get(key)
        if hit:
            if not m.get("url"):
                m["url"] = str(hit.get("url") or "")
            if not m.get("size_hint"):
                m["size_hint"] = str(hit.get("size_hint") or "")
            if m["category"] == "checkpoints" and hit.get("model_type"):
                m["category"] = str(hit["model_type"])

    return {
        "node_types": node_types,
        "models": list(models.values()),
        "declared_nodes": declared_nodes,
    }


async def inspect_dependencies(
    *,
    prompt: dict[str, Any] | None = None,
    workflow: dict[str, Any] | None = None,
    declared_deps: dict[str, Any] | None = None,
    upstream_url: str = "",
    agent_models: list[dict[str, Any]] | None = None,
    lookup_registry: bool = True,
) -> dict[str, Any]:
    """Compare extracted workflow dependencies against live ComfyUI /object_info, remote models & Drive cache."""
    extracted = extract_dependencies(prompt=prompt, workflow=workflow, declared_deps=declared_deps)
    node_types: list[str] = extracted["node_types"]
    models: list[dict[str, Any]] = extracted["models"]

    installed_types: set[str] | None = None
    if upstream_url:
        try:
            target = f"{upstream_url.rstrip('/')}/object_info"
            async with httpx.AsyncClient(proxy=resolve_httpx_proxy(target), timeout=15.0) as client:
                r = await client.get(target)
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict):
                        installed_types = set(data.keys())
        except Exception:
            installed_types = None

    missing_node_types: list[str] = []
    if installed_types is not None:
        for nt in node_types:
            if nt not in installed_types and nt not in ("Note", "Reroute", "PrimitiveNode", "MarkdownNote"):
                missing_node_types.append(nt)
    else:
        for nt in node_types:
            if nt not in BUILTIN_COMFY_CORE_TYPES:
                missing_node_types.append(nt)

    ext_map = _load_extension_node_map() if (missing_node_types and lookup_registry) else {}
    repos_needed: dict[str, dict[str, Any]] = {}
    unknown_node_types: list[str] = []
    for nt in missing_node_types:
        hit = ext_map.get(nt)
        if hit:
            rurl = hit["repo_url"]
            entry = repos_needed.setdefault(
                rurl,
                {
                    "name": hit["title"],
                    "repo_url": rurl,
                    "node_types": [],
                    "enabled": True,
                },
            )
            entry["node_types"].append(nt)
        else:
            unknown_node_types.append(nt)

    for dn in extracted["declared_nodes"]:
        rurl = str(dn.get("repo_url") or "")
        if rurl and rurl not in repos_needed and missing_node_types:
            repos_needed[rurl] = {
                "name": str(dn.get("name") or rurl.rstrip("/").split("/")[-1].removesuffix(".git")),
                "repo_url": rurl,
                "node_types": [],
                "enabled": True,
            }

    # Check installed model files & Drive cache index
    installed_model_names: set[str] = set()
    for am in agent_models or []:
        fn = str(am.get("filename") or am.get("name") or "").strip().lower()
        if fn:
            installed_model_names.add(fn)

    drive_cached_map: dict[str, dict[str, Any]] = {}
    try:
        with get_conn() as conn:
            for r in conn.execute("SELECT * FROM hub_drive_cache WHERE role='model'").fetchall():
                drive_cached_map[str(r["filename"]).lower()] = dict(r)
    except Exception:
        pass

    model_report: list[dict[str, Any]] = []
    missing_models: list[dict[str, Any]] = []
    for m in models:
        low = m["filename"].lower()
        is_present = low in installed_model_names if agent_models is not None else False
        d_hit = drive_cached_map.get(low)
        rec = {
            **m,
            "installed": is_present,
            "in_drive_cache": bool(d_hit),
            "drive_file_id": d_hit["drive_file_id"] if d_hit else "",
        }
        model_report.append(rec)
        if not is_present:
            missing_models.append(rec)

    return {
        "live_checked": installed_types is not None,
        "total_node_types": len(node_types),
        "missing_node_types": missing_node_types,
        "missing_node_repos": list(repos_needed.values()),
        "unknown_node_types": unknown_node_types,
        "models": model_report,
        "missing_models": missing_models,
        "all_ready": (installed_types is not None) and (not missing_node_types) and (not missing_models),
    }


def suggest_app_inputs(prompt: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan a ComfyUI API prompt dict and generate smart editable AI App inputs & outputs."""
    if not is_api_prompt(prompt):
        return [], []
    candidates: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []
    used_keys: set[str] = set()

    def _uniq_key(base: str) -> str:
        k = base
        idx = 2
        while k in used_keys:
            k = f"{base}_{idx}"
            idx += 1
        used_keys.add(k)
        return k

    sorted_items = sorted(
        prompt.items(),
        key=lambda kv: (0, int(kv[0])) if str(kv[0]).isdigit() else (1, str(kv[0])),
    )
    clip_idx = 0
    for nid, node in sorted_items:
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        title = str((node.get("_meta") or {}).get("title") or ctype)
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue

        if ctype in ("SaveImage", "PreviewImage"):
            outputs.append({"node_id": str(nid), "kind": "image", "label": title})
            continue
        if ctype in ("SaveVideo", "VHS_VideoCombine", "SaveAnimatedWEBP", "SaveWEBM"):
            outputs.append({"node_id": str(nid), "kind": "video", "label": title})
            continue

        for field, val in inputs.items():
            # Skip linked node sockets ([source_id, slot_idx])
            if isinstance(val, list):
                continue
            recommended = False
            wtype = "text"
            label = f"{title} · {field}"
            extra: dict[str, Any] = {}

            if field in ("text", "prompt", "positive", "negative", "string") and isinstance(val, str):
                wtype = "textarea"
                is_neg = "neg" in title.lower() or "负" in title or field == "negative" or (
                    clip_idx > 0 and any(w in val.lower() for w in ("blurry", "watermark", "worst", "lowres", "ugly"))
                )
                if "CLIPTextEncode" in ctype or "Prompt" in ctype:
                    clip_idx += 1
                    recommended = True
                    label = "负向提示词" if is_neg else ("画面提示词" if clip_idx == 1 else f"{title} · 提示词")
            elif field == "image" and "LoadImage" in ctype and isinstance(val, str):
                wtype = "image"
                recommended = True
                label = "参考输入图"
            elif field in ("seed", "noise_seed") and isinstance(val, (int, float)):
                wtype = "seed"
                recommended = True
                label = "随机种子"
            elif field == "steps" and isinstance(val, (int, float)):
                wtype = "slider"
                recommended = True
                label = "采样步数 (Steps)"
                extra = {"min": 1, "max": 80, "step": 1}
            elif field == "cfg" and isinstance(val, (int, float)):
                wtype = "slider"
                recommended = True
                label = "引导强度 (CFG)"
                extra = {"min": 1.0, "max": 20.0, "step": 0.5}
            elif field == "denoise" and isinstance(val, (int, float)):
                wtype = "slider"
                recommended = float(val) < 0.999
                label = "重绘幅度 (Denoise)"
                extra = {"min": 0.05, "max": 1.0, "step": 0.05}
            elif field in ("width", "height") and isinstance(val, (int, float)):
                wtype = "number"
                recommended = True
                label = "画面宽度" if field == "width" else "画面高度"
                extra = {"min": 256, "max": 2048, "step": 64}
            elif field in ("video_frames", "length", "fps", "motion_bucket_id") and isinstance(val, (int, float)):
                wtype = "number"
                recommended = True
                label_map = {
                    "video_frames": "视频帧数",
                    "length": "视频帧数",
                    "fps": "帧率 (FPS)",
                    "motion_bucket_id": "运动幅度",
                }
                label = label_map.get(field, label)
                extra = {"min": 1, "max": 255, "step": 1}
            elif field in ("ckpt_name", "unet_name", "lora_name") and isinstance(val, str):
                wtype = "model"
                recommended = False
                label = f"模型权重 ({field})"
                extra = {"category": MODEL_FIELD_CATEGORY.get(field, "checkpoints")}
            elif field == "sampler_name" and isinstance(val, str):
                wtype = "select"
                recommended = False
                label = "采样器"
                extra = {
                    "options": ["euler", "euler_ancestral", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "uni_pc", "lcm"]
                }
            elif isinstance(val, bool):
                wtype = "boolean"
            elif isinstance(val, (int, float)):
                wtype = "number"
            elif isinstance(val, str):
                wtype = "text"
            else:
                continue

            candidates.append(
                {
                    "key": _uniq_key(f"n{nid}_{field}"),
                    "label": label,
                    "type": wtype,
                    "node_id": str(nid),
                    "node_type": ctype,
                    "node_title": title,
                    "field": field,
                    "default": -1 if wtype == "seed" else val,
                    "selected": recommended,
                    "optional": field in ("negative",) or "负" in label,
                    **extra,
                }
            )

    return candidates, outputs
