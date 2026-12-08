from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid

from .db import get_conn, now_iso

DEFAULT_PRESETS = [
    {
        "id": "preset-studio-starter",
        "name": "画布开箱起步包（SDXL + SVD + Qwen2.5-1.5B）",
        "description": "【画布原生支持】专为 Colab T4 16GB 与创作画布打造：一套配齐文生图 (SDXL)、图生视频 (SVD-XT) 与轻量分镜脚本模型 (Qwen2.5-1.5B GGUF)，部署即出图出片。",
        "gpu_tier": "T4 推荐",
        "comfy_args": "--normalvram --preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [
            {
                "name": "SDXL Base 1.0 (画布文生图)",
                "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
                "source": "huggingface",
                "repo_id": "stabilityai/stable-diffusion-xl-base-1.0",
                "repo_path": "sd_xl_base_1.0.safetensors",
                "model_type": "checkpoints",
                "filename": "sd_xl_base_1.0.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~6.94 GB",
            },
            {
                "name": "SVD-XT 1.1 (画布图生视频)",
                "url": "https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt-1-1/resolve/main/svd_xt_1_1.safetensors",
                "source": "huggingface",
                "repo_id": "stabilityai/stable-video-diffusion-img2vid-xt-1-1",
                "repo_path": "svd_xt_1_1.safetensors",
                "model_type": "checkpoints",
                "filename": "svd_xt_1_1.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~4.78 GB",
            },
            {
                "name": "Qwen2.5-1.5B-Instruct Q4_K_M (CPU伴随分镜)",
                "url": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
                "source": "huggingface",
                "repo_id": "Qwen/Qwen2.5-1.5B-Instruct-GGUF",
                "repo_path": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
                "model_type": "gguf",
                "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~1.12 GB",
            },
        ],
        "nodes": [
            {"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"},
        ],
    },
    {
        "id": "preset-flux1-dev-fp8",
        "name": "Flux.1 Dev FP8（T4 / L4 推荐）",
        "description": "【画布原生支持】FP8 量化版 Flux.1 Dev 出图全套，适配 Colab T4 16GB 与 L4 24GB 显存，支持画布 Flux 工作流模板与 Drive 软链持久化。",
        "gpu_tier": "T4 / L4",
        "comfy_args": "--fp8_e4m3fn-unet --preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [
            {
                "name": "Flux.1 Dev FP8 UNet",
                "url": "https://huggingface.co/Comfy-Org/flux1-dev/resolve/main/flux1-dev-fp8.safetensors",
                "source": "huggingface",
                "repo_id": "Comfy-Org/flux1-dev",
                "repo_path": "flux1-dev-fp8.safetensors",
                "model_type": "diffusion_models",
                "filename": "flux1-dev-fp8.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~11.9 GB",
            },
            {
                "name": "T5-XXL FP8 Text Encoder",
                "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp8_e4m3fn.safetensors",
                "source": "huggingface",
                "repo_id": "comfyanonymous/flux_text_encoders",
                "repo_path": "t5xxl_fp8_e4m3fn.safetensors",
                "model_type": "text_encoders",
                "filename": "t5xxl_fp8_e4m3fn.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~4.89 GB",
            },
            {
                "name": "CLIP-L Text Encoder",
                "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors",
                "source": "huggingface",
                "repo_id": "comfyanonymous/flux_text_encoders",
                "repo_path": "clip_l.safetensors",
                "model_type": "text_encoders",
                "filename": "clip_l.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~246 MB",
            },
            {
                "name": "Flux AE VAE",
                "url": "https://huggingface.co/black-forest-labs/FLUX.1-schnell/resolve/main/ae.safetensors",
                "source": "huggingface",
                "repo_id": "black-forest-labs/FLUX.1-schnell",
                "repo_path": "ae.safetensors",
                "model_type": "vae",
                "filename": "ae.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~335 MB",
            },
        ],
        "nodes": [
            {"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"},
            {"name": "rgthree-comfy", "repo_url": "https://github.com/rgthree/rgthree-comfy.git"},
            {"name": "ComfyUI-GGUF", "repo_url": "https://github.com/city96/ComfyUI-GGUF.git"},
        ],
    },
    {
        "id": "preset-flux1-schnell-fp8",
        "name": "Flux.1 Schnell FP8 4步极速包",
        "description": "【画布原生支持】4 步极速出图一体包 + T5/CLIP 文本编码器，适合画布快速预览与原型生成。",
        "gpu_tier": "T4 / L4",
        "comfy_args": "--fp8_e4m3fn-unet --preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [
            {
                "name": "FLUX.1-schnell FP8 Checkpoint",
                "url": "https://huggingface.co/Comfy-Org/flux1-schnell/resolve/main/flux1-schnell-fp8.safetensors",
                "source": "huggingface",
                "repo_id": "Comfy-Org/flux1-schnell",
                "repo_path": "flux1-schnell-fp8.safetensors",
                "model_type": "checkpoints",
                "filename": "flux1-schnell-fp8.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~16.0 GB",
            },
            {
                "name": "T5-XXL FP8 Text Encoder",
                "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp8_e4m3fn.safetensors",
                "source": "huggingface",
                "repo_id": "comfyanonymous/flux_text_encoders",
                "repo_path": "t5xxl_fp8_e4m3fn.safetensors",
                "model_type": "text_encoders",
                "filename": "t5xxl_fp8_e4m3fn.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~4.89 GB",
            },
            {
                "name": "CLIP-L Text Encoder",
                "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors",
                "source": "huggingface",
                "repo_id": "comfyanonymous/flux_text_encoders",
                "repo_path": "clip_l.safetensors",
                "model_type": "text_encoders",
                "filename": "clip_l.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~246 MB",
            },
        ],
        "nodes": [
            {"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"},
        ],
    },
    {
        "id": "preset-sdxl-fast",
        "name": "SDXL 极速出图套件（T4 16GB 友好）",
        "description": "【画布原生支持】经典 SDXL 1.0 底模 + Fix VAE + UltraSharp 放大 + Impact/ControlNet 辅助节点。",
        "gpu_tier": "T4 (16GB)",
        "comfy_args": "--normalvram --preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [
            {
                "name": "SDXL Base 1.0",
                "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
                "source": "huggingface",
                "repo_id": "stabilityai/stable-diffusion-xl-base-1.0",
                "repo_path": "sd_xl_base_1.0.safetensors",
                "model_type": "checkpoints",
                "filename": "sd_xl_base_1.0.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~6.94 GB",
            },
            {
                "name": "SDXL VAE FP16 Fix",
                "url": "https://huggingface.co/madebyollin/sdxl-vae-fp16-fix/resolve/main/sdxl_vae.safetensors",
                "source": "huggingface",
                "repo_id": "madebyollin/sdxl-vae-fp16-fix",
                "repo_path": "sdxl_vae.safetensors",
                "model_type": "vae",
                "filename": "sdxl_vae.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~335 MB",
            },
            {
                "name": "4x-UltraSharp Upscaler",
                "url": "https://huggingface.co/Kim2091/UltraSharp/resolve/main/4x-UltraSharp.pth",
                "source": "huggingface",
                "repo_id": "Kim2091/UltraSharp",
                "repo_path": "4x-UltraSharp.pth",
                "model_type": "upscale_models",
                "filename": "4x-UltraSharp.pth",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~67 MB",
            },
        ],
        "nodes": [
            {"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"},
            {"name": "ComfyUI-Impact-Pack", "repo_url": "https://github.com/ltdrdata/ComfyUI-Impact-Pack.git"},
            {"name": "comfyui_controlnet_aux", "repo_url": "https://github.com/Fannovel16/comfyui_controlnet_aux.git"},
        ],
    },
    {
        "id": "preset-wan21-video",
        "name": "Wan 2.1 视频生成套件（L4 / A100 推荐）",
        "description": "【画布原生支持】Wan 2.1 视频全套模型与 VideoHelperSuite / KJNodes 视频工作流节点（支持运镜提示词）。",
        "gpu_tier": "L4 / A100",
        "comfy_args": "--highvram --preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [
            {
                "name": "Wan 2.1 T2V 1.3B FP16",
                "url": "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
                "source": "huggingface",
                "repo_id": "Comfy-Org/Wan_2.1_ComfyUI_repackaged",
                "repo_path": "split_files/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
                "model_type": "diffusion_models",
                "filename": "wan2.1_t2v_1.3B_fp16.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~2.84 GB",
            },
            {
                "name": "UMT5-XXL FP8 Scaled",
                "url": "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "source": "huggingface",
                "repo_id": "Comfy-Org/Wan_2.1_ComfyUI_repackaged",
                "repo_path": "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "model_type": "text_encoders",
                "filename": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~6.74 GB",
            },
            {
                "name": "Wan 2.1 VAE",
                "url": "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors",
                "source": "huggingface",
                "repo_id": "Comfy-Org/Wan_2.1_ComfyUI_repackaged",
                "repo_path": "split_files/vae/wan_2.1_vae.safetensors",
                "model_type": "vae",
                "filename": "wan_2.1_vae.safetensors",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~254 MB",
            },
        ],
        "nodes": [
            {"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"},
            {"name": "ComfyUI-VideoHelperSuite", "repo_url": "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git"},
            {"name": "ComfyUI-KJNodes", "repo_url": "https://github.com/kijai/ComfyUI-KJNodes.git"},
        ],
    },
    {
        "id": "preset-llamacpp-qwen3",
        "name": "llama.cpp 主力推理包（Qwen3-14B / Gemma3-12B GGUF）",
        "description": "面向 llama-server 的 GGUF 推理模型包（含 Qwen3-14B Q4_K_M 与 Gemma-3-12B-IT Q4_K_M），适合 T4/L4 部署 OpenAI 兼容接口。",
        "gpu_tier": "T4 / L4",
        "comfy_args": "--preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [
            {
                "name": "Qwen3-14B (Q4_K_M)",
                "url": "https://huggingface.co/unsloth/Qwen3-14B-GGUF/resolve/main/Qwen3-14B-Q4_K_M.gguf",
                "source": "huggingface",
                "repo_id": "unsloth/Qwen3-14B-GGUF",
                "repo_path": "Qwen3-14B-Q4_K_M.gguf",
                "model_type": "gguf",
                "filename": "Qwen3-14B-Q4_K_M.gguf",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~8.38 GB",
            },
            {
                "name": "Gemma-3-12B-IT (Q4_K_M)",
                "url": "https://huggingface.co/bartowski/google_gemma-3-12b-it-GGUF/resolve/main/google_gemma-3-12b-it-Q4_K_M.gguf",
                "source": "huggingface",
                "repo_id": "bartowski/google_gemma-3-12b-it-GGUF",
                "repo_path": "google_gemma-3-12b-it-Q4_K_M.gguf",
                "model_type": "gguf",
                "filename": "google_gemma-3-12b-it-Q4_K_M.gguf",
                "storage_strategy": "drive_symlink",
                "engine": "hf_transfer",
                "size_hint": "~6.80 GB",
            },
        ],
        "nodes": [],
    },
    {
        "id": "preset-minimal-clean",
        "name": "极简干净底包（ComfyUI + Manager）",
        "description": "不预拉大模型，仅初始化 ComfyUI 与 ComfyUI-Manager，适合快速测试或手动投喂模型。",
        "gpu_tier": "任意 GPU",
        "comfy_args": "--preview-method auto",
        "drive_strategy_default": "drive_symlink",
        "models": [],
        "nodes": [
            {"name": "ComfyUI-Manager", "repo_url": "https://github.com/ltdrdata/ComfyUI-Manager.git"},
        ],
    },
]


def _insert_preset(conn: Any, preset: dict[str, Any], ts: str) -> None:
    conn.execute(
        """
        INSERT INTO presets (id, name, description, gpu_tier, comfy_args, drive_strategy_default, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            preset["id"],
            preset["name"],
            preset["description"],
            preset["gpu_tier"],
            preset["comfy_args"],
            preset["drive_strategy_default"],
            ts,
            ts,
        ),
    )
    for idx, m in enumerate(preset["models"]):
        conn.execute(
            """
            INSERT INTO preset_models (
                id, preset_id, name, url, source, repo_id, repo_path, model_type,
                filename, storage_strategy, engine, size_hint, enabled, sort_order
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                uuid.uuid4().hex[:12],
                preset["id"],
                m["name"],
                m["url"],
                m["source"],
                m["repo_id"],
                m["repo_path"],
                m["model_type"],
                m["filename"],
                m["storage_strategy"],
                m["engine"],
                m["size_hint"],
                idx,
            ),
        )
    for idx, n in enumerate(preset["nodes"]):
        conn.execute(
            """
            INSERT INTO preset_nodes (id, preset_id, name, repo_url, branch, enabled, sort_order)
            VALUES (?, ?, ?, ?, '', 1, ?)
            """,
            (
                uuid.uuid4().hex[:12],
                preset["id"],
                n["name"],
                n["repo_url"],
                idx,
            ),
        )


def seed_presets_if_empty(db_path: Path | None = None) -> None:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM presets").fetchone()
        if row and row["cnt"] > 0:
            return
        ts = now_iso()
        for preset in DEFAULT_PRESETS:
            _insert_preset(conn, preset, ts)


def seed_missing_builtin_presets(db_path: Path | None = None) -> int:
    """一次性迁移辅助：向已存在的数据库补充缺失的新内置预设（不覆盖已有记录）。"""
    added = 0
    with get_conn(db_path) as conn:
        existing_ids = {r["id"] for r in conn.execute("SELECT id FROM presets").fetchall()}
        ts = now_iso()
        for preset in DEFAULT_PRESETS:
            if preset["id"] not in existing_ids:
                _insert_preset(conn, preset, ts)
                added += 1
    return added
