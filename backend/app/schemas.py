from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

StorageStrategy = Literal["drive_symlink", "drive_copy", "local_ssd"]
DownloadEngine = Literal["auto", "hf_transfer", "aria2c", "urllib"]
InstanceMode = Literal["mcp_managed", "agent_tunnel", "jupyter_proxy"]


class PresetModelIn(BaseModel):
    id: str | None = None
    name: str
    url: str
    source: str = "direct"
    repo_id: str = ""
    repo_path: str = ""
    model_type: str = "checkpoints"
    filename: str
    storage_strategy: StorageStrategy = "drive_symlink"
    engine: DownloadEngine = "auto"
    size_hint: str = ""
    enabled: bool = True
    sort_order: int = 0


class PresetModelOut(PresetModelIn):
    id: str
    preset_id: str


class PresetNodeIn(BaseModel):
    id: str | None = None
    name: str
    repo_url: str
    branch: str = ""
    enabled: bool = True
    sort_order: int = 0


class PresetNodeOut(PresetNodeIn):
    id: str
    preset_id: str


class PresetCreate(BaseModel):
    name: str
    description: str = ""
    gpu_tier: str = "T4 / L4"
    comfy_args: str = "--fp8_e4m3fn-unet --preview-method auto"
    drive_strategy_default: StorageStrategy = "drive_symlink"
    models: list[PresetModelIn] = Field(default_factory=list)
    nodes: list[PresetNodeIn] = Field(default_factory=list)


class PresetUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    gpu_tier: str | None = None
    comfy_args: str | None = None
    drive_strategy_default: StorageStrategy | None = None
    models: list[PresetModelIn] | None = None
    nodes: list[PresetNodeIn] | None = None


class PresetOut(BaseModel):
    id: str
    name: str
    description: str
    gpu_tier: str
    comfy_args: str
    drive_strategy_default: str
    created_at: str
    updated_at: str
    models: list[PresetModelOut] = Field(default_factory=list)
    nodes: list[PresetNodeOut] = Field(default_factory=list)


class UrlResolveRequest(BaseModel):
    url: str


class UrlResolveResponse(BaseModel):
    source: str
    normalized_url: str
    repo_id: str = ""
    repo_path: str = ""
    filename: str
    model_type: str
    size_hint: str = ""
    engine: str = "auto"


class InstanceCreate(BaseModel):
    name: str = "Colab 实例"
    mode: InstanceMode = "agent_tunnel"
    runtime_name: str = ""
    agent_url: str = ""
    agent_token: str = ""
    jupyter_url: str = ""
    jupyter_token: str = ""
    preset_id: str | None = None
    drive_root: str = "/content/drive/MyDrive/ColabStudio"


class ConnectCodeRequest(BaseModel):
    code: str
    name: str | None = None
    preset_id: str | None = None


class JupyterTestRequest(BaseModel):
    jupyter_url: str
    jupyter_token: str


class JupyterBootstrapRequest(BaseModel):
    name: str = "Colab Jupyter 实例"
    jupyter_url: str
    jupyter_token: str
    preset_id: str | None = None
    drive_root: str = "/content/drive/MyDrive/ColabStudio"
    mount_drive: bool = True
    tunnel_provider: Literal["cloudflared", "ngrok"] = "cloudflared"


class McpCreateRuntimeRequest(BaseModel):
    variant: str = "VARIANT_GPU"
    accelerator: str = "T4"
    shape: str = "SHAPE_STANDARD"
    version: str | None = None


class McpLaunchRequest(BaseModel):
    name: str | None = None
    variant: str = "VARIANT_GPU"
    accelerator: str = "T4"
    shape: str = "SHAPE_STANDARD"
    version: str | None = None
    preset_id: str | None = None
    drive_root: str = "/content/drive/MyDrive/ColabStudio"
    tunnel_provider: Literal["cloudflared", "ngrok"] = "cloudflared"


class McpAttachRequest(BaseModel):
    name: str | None = None
    preset_id: str | None = None
    drive_root: str = "/content/drive/MyDrive/ColabStudio"
    tunnel_provider: Literal["cloudflared", "ngrok"] = "cloudflared"


class NotebookGenerateRequest(BaseModel):
    preset_id: str | None = None
    mount_drive: bool = True
    drive_root: str = "/content/drive/MyDrive/ColabStudio"
    tunnel_provider: Literal["cloudflared", "ngrok"] = "cloudflared"
    embed_tokens: bool = False
    auto_deploy_preset: bool = False


class QuickDownloadRequest(BaseModel):
    url: str
    name: str | None = None
    filename: str | None = None
    model_type: str | None = None
    storage_strategy: StorageStrategy = "drive_symlink"
    engine: DownloadEngine = "auto"


class DeployPresetRequest(BaseModel):
    preset_id: str
    sync_nodes: bool = True
    download_models: bool = True
    setup_drive: bool = True


class ComfyStartRequest(BaseModel):
    extra_args: list[str] = Field(default_factory=list)
    args_text: str | None = None
    launch_tunnel: bool = True


class LlamaStartRequest(BaseModel):
    model_path: str
    mmproj_path: str | None = None
    ctx_size: int = 8192
    gpu_layers: int = 99
    parallel: int = 2
    flash_attn: bool = True
    cache_type_k: str = "q8_0"
    cache_type_v: str = "q8_0"
    jinja: bool = True
    port: int = 18080
    enable_tunnel: bool = True
    extra_args: str = ""


class LlamaChatTestRequest(BaseModel):
    target_url: str | None = None
    prompt: str
    system_prompt: str | None = None
    max_tokens: int = 256
    temperature: float = 0.7


class MoveModelRequest(BaseModel):
    src_path: str
    target_app: str = "comfyui"
    target_category: str = "checkpoints"


class NodesInstallRequest(BaseModel):
    urls: list[str] = Field(default_factory=list)


class NodesUpdateRequest(BaseModel):
    dir_names: list[str] = Field(default_factory=list)


class ToggleNodeRequest(BaseModel):
    dir_name: str
    enable: bool = True


class WatchdogStartRequest(BaseModel):
    mode: Literal["comfyui", "llamacpp", "agent"] = "comfyui"
    runtime: str
    target_url: str
    instance_id: str | None = None
    idle_minutes: float = 15.0
    poll_seconds: float = 30.0


class ExecCommandRequest(BaseModel):
    command: str
    timeout: int = 30


class SettingsUpdateRequest(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)
    clear_keys: list[str] = Field(default_factory=list)
    raw: dict[str, Any] | None = None
