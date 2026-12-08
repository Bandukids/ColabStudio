from __future__ import annotations

import json
import os
from pathlib import Path
import sys

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])).resolve()
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parents[2]

BASE_DIR = APP_DIR
PROJECT_ROOT = BUNDLE_DIR
BACKEND_DIR = BUNDLE_DIR / "backend"
AGENT_FILE = BACKEND_DIR / "agent" / "colab_agent.py"
DATA_DIR = Path(os.environ.get("COLABSTUDIO_DATA_DIR") or (APP_DIR / "data"))
DB_PATH = Path(os.environ.get("COLABSTUDIO_DB_PATH") or (DATA_DIR / "colabstudio.db"))
TOKEN_PATH = Path(os.environ.get("COLAB_TOKEN_PATH") or (DATA_DIR / "token.json"))
CLIENT_SECRET_PATH = Path(os.environ.get("COLAB_CLIENT_SECRET_PATH") or (DATA_DIR / "client_secret.json"))
WATCHDOG_LOG_PATH = DATA_DIR / "watchdog.log"
WATCHDOG_PID_PATH = DATA_DIR / "watchdog.pid"
FRONTEND_DIST = BUNDLE_DIR / "frontend" / "dist"

DEFAULT_MODEL_DIR_MAP: dict[str, str] = {
    "checkpoints": "models/checkpoints",
    "diffusion_models": "models/diffusion_models",
    "unet": "models/unet",
    "text_encoders": "models/text_encoders",
    "clip": "models/clip",
    "vae": "models/vae",
    "loras": "models/loras",
    "controlnet": "models/controlnet",
    "model_patches": "models/model_patches",
    "upscale_models": "models/upscale_models",
    "latent_upscale_models": "models/latent_upscale_models",
    "clip_vision": "models/clip_vision",
    "audio_encoders": "models/audio_encoders",
    "embeddings": "models/embeddings",
    "sams": "models/sams",
    "LLM": "models/LLM",
    "gguf": "models/gguf",
}

DEFAULT_LLAMA_PARAMS: dict[str, object] = {
    "ctx_size": 8192,
    "gpu_layers": 99,
    "parallel": 2,
    "flash_attn": True,
    "cache_type_k": "q8_0",
    "cache_type_v": "q8_0",
    "jinja": True,
    "port": 18080,
    "enable_tunnel": True,
    "extra_args": "",
}

DEFAULT_SETTINGS: list[tuple[str, str, int]] = [
    ("drive_root", "/content/drive/MyDrive/ColabStudio", 0),
    ("default_comfy_args", "--fp8_e4m3fn-unet --preview-method auto", 0),
    ("tunnel_provider", "cloudflared", 0),
    ("hf_endpoint", "https://huggingface.co", 0),
    ("default_idle_minutes", "15", 0),
    ("llama_defaults", json.dumps(DEFAULT_LLAMA_PARAMS, ensure_ascii=False), 0),
    ("model_dir_map", json.dumps(DEFAULT_MODEL_DIR_MAP, ensure_ascii=False), 0),
    ("hf_token", "", 1),
    ("civitai_api_key", "", 1),
    ("ngrok_token", "", 1),
    ("story_llm_provider", "colab_llama", 0),
    ("story_llm_base_url", "", 0),
    ("story_llm_model", "", 0),
    ("story_llm_api_key", "", 1),
    ("default_gpu_tier", "T4", 0),
    ("default_machine_shape", "SHAPE_STANDARD", 0),
    ("remember_wake_gpu", "0", 0),
    ("auto_drive_snapshot", "1", 0),
    ("auto_save_gallery", "1", 0),
    ("comfy_proxy_port", "8188", 0),
    ("comfy_auto_wake", "1", 0),
    ("api_gateway_port", "8788", 0),
    ("api_bind_lan", "0", 0),
    ("api_require_key_local", "0", 0),
    ("api_tunnel_provider", "cloudflared", 0),
    ("api_custom_public_url", "", 0),
    ("api_tunnel_autostart", "0", 0),
    ("cloudflared_tunnel_token", "", 1),
    ("api_signing_secret", "", 1),
    ("api_webhook_secret", "", 1),
]
