export type StorageStrategy = "drive_symlink" | "drive_copy" | "local_ssd";
export type DownloadEngine = "auto" | "hf_transfer" | "aria2c" | "urllib";
export type TabId = "dashboard" | "llama" | "presets" | "launcher" | "downloads" | "settings";

export interface PresetModel {
  id?: string;
  preset_id?: string;
  name: string;
  url: string;
  source: string;
  repo_id: string;
  repo_path: string;
  model_type: string;
  filename: string;
  storage_strategy: StorageStrategy;
  engine: DownloadEngine;
  size_hint: string;
  enabled: boolean;
  sort_order?: number;
}

export interface PresetNode {
  id?: string;
  preset_id?: string;
  name: string;
  repo_url: string;
  branch: string;
  enabled: boolean;
  sort_order?: number;
}

export interface Preset {
  id: string;
  name: string;
  description: string;
  gpu_tier: string;
  comfy_args: string;
  drive_strategy_default: StorageStrategy;
  created_at: string;
  updated_at: string;
  models: PresetModel[];
  nodes: PresetNode[];
}

export interface UrlResolveResult {
  source: string;
  normalized_url: string;
  repo_id: string;
  repo_path: string;
  filename: string;
  model_type: string;
  size_hint: string;
  engine: DownloadEngine;
}

export interface DiskMetrics {
  path: string;
  total_gb: number;
  used_gb: number;
  free_gb: number;
  percent: number;
}

export interface LlamaMetrics {
  installed: boolean;
  binary_path: string | null;
  installing: boolean;
  install_status?: {
    status: string;
    message: string;
    progress: number;
    updated_at: string;
  };
  running: boolean;
  pid: number | null;
  port: number;
  public_url: string | null;
  model_path: string;
  mmproj_path: string;
  health?: {
    ready: boolean;
    loading: boolean;
    busy_slots: number;
    total_slots: number;
    prompt_tokens: number;
    pred_tokens: number;
  } | null;
}

export interface InstanceMetrics {
  agent_version?: string;
  uptime_sec?: number;
  hostname?: string;
  gpu?: {
    available: boolean;
    name?: string;
    vram_used_mb?: number;
    vram_total_mb?: number;
    vram_percent?: number;
    utilization_gpu?: number;
    temperature_c?: number | null;
  };
  ram?: {
    total_gb: number;
    used_gb: number;
    free_gb: number;
    percent: number;
  } | null;
  disk?: {
    workspace?: DiskMetrics | null;
    drive?: DiskMetrics | null;
  };
  drive?: {
    mounted: boolean;
    drive_root: string;
    symlink_count: number;
  };
  comfyui?: {
    installed: boolean;
    installing: boolean;
    running: boolean;
    pid: number | null;
    port: number;
    public_url: string | null;
    args: string[];
    health?: {
      ready: boolean;
      queue_running: number;
      queue_pending: number;
    } | null;
  };
  llamacpp?: LlamaMetrics;
  downloads?: {
    active_count: number;
    queued_count: number;
    completed_count: number;
    failed_count: number;
  };
  nodes_sync?: {
    running: boolean;
    total: number;
    completed: number;
    current: string | null;
    error: string | null;
  };
}

export interface ColabInstance {
  id: string;
  name: string;
  mode: "mcp_managed" | "agent_tunnel" | "jupyter_proxy";
  runtime_name: string;
  agent_url: string;
  jupyter_url: string;
  preset_id: string | null;
  comfy_url: string;
  llama_url: string;
  drive_root: string;
  last_metrics: InstanceMetrics;
  status: "online" | "offline";
  last_seen_at: string;
  created_at: string;
}

export interface DownloadJob {
  id: string;
  name: string;
  url: string;
  model_type: string;
  filename: string;
  strategy: StorageStrategy;
  engine: string;
  status: "queued" | "downloading" | "copying" | "cached" | "completed" | "failed" | "cancelled";
  progress: number;
  downloaded_mb: number;
  total_mb: number;
  speed_mbps: number;
  eta_sec: number | null;
  target_path: string;
  cache_path: string;
  warning: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface LogEntry {
  seq: number;
  ts: string;
  source: string;
  message: string;
}

export interface SettingItem {
  value: string;
  is_set: boolean;
  is_secret: boolean;
  updated_at: string;
}

export interface McpRuntime {
  name: string;
  state?: string;
  runtimeSpec?: {
    variant?: string;
    accelerator?: string;
    shape?: string;
  };
  createTime?: string;
  [key: string]: unknown;
}

export interface McpSpec {
  key?: {variant: string; accelerator: string; shape: string};
  eligible?: boolean;
  variant?: string;
  accelerator?: string;
  shape?: string;
  available?: boolean;
  [key: string]: unknown;
}

export interface McpOverview {
  token: {
    ok: boolean;
    quota_project: string | null;
    error: string | null;
    retryable?: boolean;
  };
  subscription: Record<string, unknown> | null;
  runtimes: McpRuntime[];
  specs: McpSpec[];
  errors: Partial<Record<"specs" | "runtimes" | "subscription", string>>;
  mcp_error: string | null;
}

export interface RemoteModel {
  path: string;
  filename: string;
  app: "llamacpp" | "comfyui" | "drive";
  category: string;
  size_bytes: number;
  mtime: number;
  is_mmproj: boolean;
  is_symlink: boolean;
}

export interface RemoteNodeDetail {
  dir_name: string;
  display_name: string;
  enabled: boolean;
  has_git: boolean;
  repo_url: string;
  branch: string;
  commit: string;
  updated_at: number | null;
  has_requirements: boolean;
}

export interface HfModelResult {
  repo_id: string;
  downloads: number;
  likes: number;
  tags: string[];
  last_modified?: string;
  private: boolean;
}

export interface HfRepoFile {
  path: string;
  filename: string;
  size_bytes: number;
  download_url: string;
  app: "llamacpp" | "comfyui";
  suggested_category: string;
  quant: string;
  is_mmproj: boolean;
}

export interface RegistryNode {
  id: string;
  title: string;
  author: string;
  description: string;
  reference: string;
  git_url: string;
  install_type: string;
}

export interface WatchdogStatus {
  running: boolean;
  pid: number | null;
  mode: "comfyui" | "llamacpp" | "agent" | null;
  runtime: string | null;
  target_url: string | null;
  idle_minutes: number | null;
  poll_seconds: number | null;
  started_at: number | null;
  latest_log: string | null;
}

export interface DesktopInfo {
  frozen: boolean;
  app_dir: string;
  data_dir: string;
  executable: string;
  cli_executable: string | null;
  has_client_secret: boolean;
  has_token: boolean;
  mcp_command: string;
  mcp_args: string[];
  mcp_config_snippet: string;
}

export interface OAuthLoginStatus {
  running: boolean;
  ok: boolean | null;
  message: string;
  error: string | null;
  updated_at: number | null;
}
