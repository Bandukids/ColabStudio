"""Curated built-in RunningHub-style AI Apps (dual workflow UI + executable API prompt JSON)."""

from __future__ import annotations

import json
from typing import Any

from ..config import BACKEND_DIR
from ..db import get_conn, now_iso


def _sdxl_txt2img() -> dict[str, Any]:
    prompt = {
        "4": {"class_type": "CheckpointLoaderSimple", "_meta": {"title": "加载底模"}, "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
        "5": {"class_type": "EmptyLatentImage", "_meta": {"title": "画面尺寸"}, "inputs": {"width": 1024, "height": 576, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "_meta": {"title": "正向提示词"}, "inputs": {"text": "cinematic wide shot of a vintage orange sports car driving along a misty coastal highway at golden sunrise, natural volumetric light, 35mm film grain, ultra detailed", "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "_meta": {"title": "负向提示词"}, "inputs": {"text": "blurry, lowres, watermark, deformed, oversaturated, text, logo", "clip": ["4", 1]}},
        "3": {"class_type": "KSampler", "_meta": {"title": "采样器"}, "inputs": {"seed": 42, "steps": 22, "cfg": 7.0, "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0, "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
        "8": {"class_type": "VAEDecode", "_meta": {"title": "VAE 解码"}, "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "_meta": {"title": "保存图像"}, "inputs": {"filename_prefix": "ColabStudio_SDXL", "images": ["8", 0]}},
    }
    workflow = {
        "last_node_id": 9,
        "last_link_id": 9,
        "nodes": [
            {"id": 4, "type": "CheckpointLoaderSimple", "pos": [40, 220], "size": [315, 98], "widgets_values": ["sd_xl_base_1.0.safetensors"]},
            {"id": 6, "type": "CLIPTextEncode", "pos": [410, 120], "size": [400, 160], "title": "正向提示词", "widgets_values": [prompt["6"]["inputs"]["text"]]},
            {"id": 7, "type": "CLIPTextEncode", "pos": [410, 320], "size": [400, 120], "title": "负向提示词", "widgets_values": [prompt["7"]["inputs"]["text"]]},
            {"id": 5, "type": "EmptyLatentImage", "pos": [460, 480], "size": [315, 106], "widgets_values": [1024, 576, 1]},
            {"id": 3, "type": "KSampler", "pos": [860, 180], "size": [315, 262], "widgets_values": [42, "randomize", 22, 7.0, "euler", "normal", 1.0]},
            {"id": 8, "type": "VAEDecode", "pos": [1220, 220], "size": [210, 46]},
            {"id": 9, "type": "SaveImage", "pos": [1470, 180], "size": [320, 270], "widgets_values": ["ColabStudio_SDXL"]},
        ],
        "links": [
            [1, 4, 0, 3, 0, "MODEL"],
            [2, 4, 1, 6, 0, "CLIP"],
            [3, 4, 1, 7, 0, "CLIP"],
            [4, 6, 0, 3, 1, "CONDITIONING"],
            [5, 7, 0, 3, 2, "CONDITIONING"],
            [6, 5, 0, 3, 3, "LATENT"],
            [7, 3, 0, 8, 0, "LATENT"],
            [8, 4, 2, 8, 1, "VAE"],
            [9, 8, 0, 9, 0, "IMAGE"],
        ],
        "version": 0.4,
    }
    return {
        "id": "app-sdxl-txt2img",
        "slug": "sdxl-txt2img",
        "name": "SDXL 电影感文生图",
        "category": "文生图",
        "description": "经典 SDXL 1.0 映画级文生图工作流，T4 16GB 显存友好，支持自定义分辨率、步数与负向词。",
        "gpu_tier": "T4 / L4",
        "inputs": [
            {"key": "prompt", "label": "画面提示词", "type": "textarea", "node_id": "6", "field": "text", "default": prompt["6"]["inputs"]["text"], "placeholder": "描述景别、主体、环境光线与材质（推荐英文）…"},
            {"key": "negative", "label": "负向提示词", "type": "textarea", "node_id": "7", "field": "text", "default": prompt["7"]["inputs"]["text"], "optional": True},
            {"key": "width", "label": "画面宽度", "type": "number", "node_id": "5", "field": "width", "default": 1024, "min": 512, "max": 1536, "step": 64},
            {"key": "height", "label": "画面高度", "type": "number", "node_id": "5", "field": "height", "default": 576, "min": 512, "max": 1536, "step": 64},
            {"key": "steps", "label": "采样步数 (Steps)", "type": "slider", "node_id": "3", "field": "steps", "default": 22, "min": 8, "max": 50, "step": 1},
            {"key": "cfg", "label": "引导强度 (CFG)", "type": "slider", "node_id": "3", "field": "cfg", "default": 7.0, "min": 1.0, "max": 15.0, "step": 0.5},
            {"key": "seed", "label": "随机种子 (-1 随机)", "type": "seed", "node_id": "3", "field": "seed", "default": -1},
            {"key": "model", "label": "底模 Checkpoint", "type": "model", "category": "checkpoints", "node_id": "4", "field": "ckpt_name", "default": "sd_xl_base_1.0.safetensors"},
        ],
        "outputs": [{"node_id": "9", "kind": "image", "label": "生成图像"}],
        "deps": {
            "nodes": [],
            "models": [
                {
                    "filename": "sd_xl_base_1.0.safetensors",
                    "category": "checkpoints",
                    "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
                    "size_hint": "~6.94 GB",
                }
            ],
        },
        "workflow": workflow,
        "prompt": prompt,
    }


def _flux_schnell() -> dict[str, Any]:
    prompt = {
        "1": {"class_type": "CheckpointLoaderSimple", "_meta": {"title": "加载 Flux Schnell FP8"}, "inputs": {"ckpt_name": "flux1-schnell-fp8.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "_meta": {"title": "画面描述"}, "inputs": {"text": "editorial architectural photography of a minimalist warm paper art studio in Tokyo, afternoon sunlight casting soft botanical shadows across oak tables, Hasselblad medium format", "clip": ["1", 1]}},
        "3": {"class_type": "ConditioningZeroOut", "_meta": {"title": "空负向"}, "inputs": {"conditioning": ["2", 0]}},
        "4": {"class_type": "EmptySD3LatentImage", "_meta": {"title": "画幅尺寸"}, "inputs": {"width": 1024, "height": 768, "batch_size": 1}},
        "5": {"class_type": "KSampler", "_meta": {"title": "4步极速采样"}, "inputs": {"seed": 1024, "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0, "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0]}},
        "6": {"class_type": "VAEDecode", "_meta": {"title": "VAE 解码"}, "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "_meta": {"title": "输出成图"}, "inputs": {"filename_prefix": "ColabStudio_Flux", "images": ["6", 0]}},
    }
    return {
        "id": "app-flux-schnell",
        "slug": "flux-schnell",
        "name": "Flux.1 Schnell 4步极速出图",
        "category": "文生图",
        "description": "FP8 一体化 Flux.1 Schnell，仅需 4 步即可出高质感构图与文字渲染，适合快速概念预览。",
        "gpu_tier": "T4 / L4",
        "inputs": [
            {"key": "prompt", "label": "画面描述", "type": "textarea", "node_id": "2", "field": "text", "default": prompt["2"]["inputs"]["text"]},
            {"key": "width", "label": "宽度", "type": "number", "node_id": "4", "field": "width", "default": 1024, "min": 512, "max": 1536, "step": 64},
            {"key": "height", "label": "高度", "type": "number", "node_id": "4", "field": "height", "default": 768, "min": 512, "max": 1536, "step": 64},
            {"key": "steps", "label": "采样步数", "type": "slider", "node_id": "5", "field": "steps", "default": 4, "min": 1, "max": 12, "step": 1},
            {"key": "seed", "label": "随机种子 (-1 随机)", "type": "seed", "node_id": "5", "field": "seed", "default": -1},
            {"key": "model", "label": "Flux 一体包", "type": "model", "category": "checkpoints", "node_id": "1", "field": "ckpt_name", "default": "flux1-schnell-fp8.safetensors"},
        ],
        "outputs": [{"node_id": "7", "kind": "image", "label": "输出成图"}],
        "deps": {
            "nodes": [],
            "models": [
                {
                    "filename": "flux1-schnell-fp8.safetensors",
                    "category": "checkpoints",
                    "url": "https://huggingface.co/Comfy-Org/flux1-schnell/resolve/main/flux1-schnell-fp8.safetensors",
                    "size_hint": "~17.2 GB",
                }
            ],
        },
        "workflow": {},
        "prompt": prompt,
    }


def _sdxl_img2img() -> dict[str, Any]:
    prompt = {
        "4": {"class_type": "CheckpointLoaderSimple", "_meta": {"title": "加载底模"}, "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
        "10": {"class_type": "LoadImage", "_meta": {"title": "上传参考图"}, "inputs": {"image": ""}},
        "11": {"class_type": "VAEEncode", "_meta": {"title": "编码潜空间"}, "inputs": {"pixels": ["10", 0], "vae": ["4", 2]}},
        "6": {"class_type": "CLIPTextEncode", "_meta": {"title": "目标风格描述"}, "inputs": {"text": "studio ghibli watercolor film still, warm golden hour lighting, delicate painterly brushwork, crisp detail", "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "_meta": {"title": "负向提示词"}, "inputs": {"text": "blurry, watermark, lowres, messy lines, deformed", "clip": ["4", 1]}},
        "3": {"class_type": "KSampler", "_meta": {"title": "重绘采样"}, "inputs": {"seed": 77, "steps": 24, "cfg": 7.0, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 0.65, "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["11", 0]}},
        "8": {"class_type": "VAEDecode", "_meta": {"title": "VAE 解码"}, "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "_meta": {"title": "保存重绘图"}, "inputs": {"filename_prefix": "ColabStudio_Img2Img", "images": ["8", 0]}},
    }
    return {
        "id": "app-sdxl-img2img",
        "slug": "sdxl-img2img",
        "name": "SDXL 图生图风格重绘",
        "category": "图生图",
        "description": "上传原图并调节重绘幅度（Denoise），保留原始构图同时一键切换画风、光影与材质细节。",
        "gpu_tier": "T4 / L4",
        "inputs": [
            {"key": "ref_image", "label": "上传参考原图", "type": "image", "node_id": "10", "field": "image", "default": ""},
            {"key": "prompt", "label": "目标风格 / 修改描述", "type": "textarea", "node_id": "6", "field": "text", "default": prompt["6"]["inputs"]["text"]},
            {"key": "negative", "label": "负向提示词", "type": "textarea", "node_id": "7", "field": "text", "default": prompt["7"]["inputs"]["text"], "optional": True},
            {"key": "denoise", "label": "重绘幅度 (Denoise)", "type": "slider", "node_id": "3", "field": "denoise", "default": 0.65, "min": 0.15, "max": 0.95, "step": 0.05},
            {"key": "steps", "label": "采样步数", "type": "slider", "node_id": "3", "field": "steps", "default": 24, "min": 8, "max": 50, "step": 1},
            {"key": "seed", "label": "随机种子 (-1 随机)", "type": "seed", "node_id": "3", "field": "seed", "default": -1},
            {"key": "model", "label": "底模 Checkpoint", "type": "model", "category": "checkpoints", "node_id": "4", "field": "ckpt_name", "default": "sd_xl_base_1.0.safetensors"},
        ],
        "outputs": [{"node_id": "9", "kind": "image", "label": "重绘成图"}],
        "deps": {
            "nodes": [],
            "models": [
                {
                    "filename": "sd_xl_base_1.0.safetensors",
                    "category": "checkpoints",
                    "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
                    "size_hint": "~6.94 GB",
                }
            ],
        },
        "workflow": {},
        "prompt": prompt,
    }


def _svd_img2vid() -> dict[str, Any]:
    prompt = {
        "1": {"class_type": "ImageOnlyCheckpointLoader", "_meta": {"title": "加载 SVD-XT"}, "inputs": {"ckpt_name": "svd_xt_1_1.safetensors"}},
        "2": {"class_type": "LoadImage", "_meta": {"title": "起始首帧图"}, "inputs": {"image": ""}},
        "3": {"class_type": "SVD_img2vid_Conditioning", "_meta": {"title": "视频条件"}, "inputs": {"clip_vision": ["1", 1], "init_image": ["2", 0], "vae": ["1", 2], "width": 1024, "height": 576, "video_frames": 20, "motion_bucket_id": 127, "fps": 8, "augmentation_level": 0.0}},
        "4": {"class_type": "VideoLinearCFGGuidance", "_meta": {"title": "线性 CFG"}, "inputs": {"model": ["1", 0], "min_cfg": 1.0}},
        "5": {"class_type": "KSampler", "_meta": {"title": "视频采样"}, "inputs": {"model": ["4", 0], "positive": ["3", 0], "negative": ["3", 1], "latent_image": ["3", 2], "seed": 2026, "steps": 20, "cfg": 2.5, "sampler_name": "euler", "scheduler": "karras", "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "_meta": {"title": "VAE 解码"}, "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "8": {"class_type": "CreateVideo", "_meta": {"title": "封装视频流"}, "inputs": {"images": ["6", 0], "fps": 8}},
        "7": {"class_type": "SaveVideo", "_meta": {"title": "保存 MP4"}, "inputs": {"video": ["8", 0], "filename_prefix": "ColabStudio_SVD", "format": "auto", "codec": "h264"}},
    }
    return {
        "id": "app-svd-img2vid",
        "slug": "svd-img2vid",
        "name": "SVD-XT 图生视频短片",
        "category": "图生视频",
        "description": "上传一张静态首帧图，生成流畅自然的 16:9 电影动态镜头（MP4 H.264 导出，T4 16GB 可跑）。",
        "gpu_tier": "T4 / L4",
        "inputs": [
            {"key": "start_frame", "label": "起始首帧图", "type": "image", "node_id": "2", "field": "image", "default": ""},
            {"key": "video_frames", "label": "生成帧数", "type": "slider", "node_id": "3", "field": "video_frames", "default": 20, "min": 8, "max": 25, "step": 1},
            {"key": "motion", "label": "运动幅度 (Motion Bucket)", "type": "slider", "node_id": "3", "field": "motion_bucket_id", "default": 127, "min": 20, "max": 220, "step": 5},
            {"key": "fps", "label": "帧率 (FPS)", "type": "number", "node_id": "8", "field": "fps", "default": 8, "min": 4, "max": 24, "step": 1},
            {"key": "steps", "label": "采样步数", "type": "slider", "node_id": "5", "field": "steps", "default": 20, "min": 10, "max": 35, "step": 1},
            {"key": "seed", "label": "随机种子 (-1 随机)", "type": "seed", "node_id": "5", "field": "seed", "default": -1},
            {"key": "model", "label": "视频模型", "type": "model", "category": "checkpoints", "node_id": "1", "field": "ckpt_name", "default": "svd_xt_1_1.safetensors"},
        ],
        "outputs": [{"node_id": "7", "kind": "video", "label": "MP4 短片"}],
        "deps": {
            "nodes": [],
            "models": [
                {
                    "filename": "svd_xt_1_1.safetensors",
                    "category": "checkpoints",
                    "url": "https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt-1-1/resolve/main/svd_xt_1_1.safetensors",
                    "size_hint": "~4.78 GB",
                }
            ],
        },
        "workflow": {},
        "prompt": prompt,
    }


def _z_image_turbo() -> dict[str, Any]:
    path = BACKEND_DIR / "app" / "builtin_workflows" / "z-image-turbo.json"
    return json.loads(path.read_text(encoding="utf-8"))


BUILTIN_APPS = [_sdxl_txt2img, _flux_schnell, _sdxl_img2img, _svd_img2vid, _z_image_turbo]


def seed_builtin_apps() -> None:
    ts = now_iso()
    with get_conn() as conn:
        for builder in BUILTIN_APPS:
            wf = builder()
            slug = wf.get("slug") or wf["id"].removeprefix("app-")
            conn.execute(
                """
                INSERT OR IGNORE INTO hub_apps (
                    id, slug, name, category, description, gpu_tier, cover_asset, cover_url,
                    is_builtin, inputs_json, outputs_json, deps_json, workflow_json, prompt_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', '', 1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wf["id"],
                    slug,
                    wf["name"],
                    wf["category"],
                    wf["description"],
                    wf["gpu_tier"],
                    json.dumps(wf.get("inputs") or [], ensure_ascii=False),
                    json.dumps(wf.get("outputs") or [], ensure_ascii=False),
                    json.dumps(wf.get("deps") or {}, ensure_ascii=False),
                    json.dumps(wf.get("workflow") or {}, ensure_ascii=False),
                    json.dumps(wf.get("prompt") or {}, ensure_ascii=False),
                    ts,
                    ts,
                ),
            )
            # Backfill slug & aligned category on upgraded existing databases
            conn.execute(
                "UPDATE hub_apps SET slug=? WHERE id=? AND slug=''",
                (slug, wf["id"]),
            )
            if wf["id"] == "app-sdxl-img2img":
                conn.execute(
                    "UPDATE hub_apps SET category='图生图' WHERE id=? AND category='修复放大'",
                    (wf["id"],),
                )


seed_builtin_workflows = seed_builtin_apps
