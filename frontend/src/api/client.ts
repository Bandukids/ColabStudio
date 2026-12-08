import type {
  ColabInstance,
  DesktopInfo,
  DownloadEngine,
  DownloadJob,
  HfModelResult,
  HfRepoFile,
  LogEntry,
  McpOverview,
  McpRuntime,
  McpSpec,
  OAuthLoginStatus,
  Preset,
  RegistryNode,
  RemoteModel,
  RemoteNodeDetail,
  SettingItem,
  StorageStrategy,
  UrlResolveResult,
  WatchdogStatus,
} from "../types";

export async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const isBinaryBody =
    init?.body instanceof Blob ||
    init?.body instanceof FormData ||
    init?.body instanceof ArrayBuffer ||
    ArrayBuffer.isView(init?.body);
  const baseHeaders: Record<string, string> = isBinaryBody
    ? {}
    : { "Content-Type": "application/json" };
  const mergedHeaders = new Headers(baseHeaders);
  if (init?.headers) {
    new Headers(init.headers).forEach((value, key) => {
      mergedHeaders.set(key, value);
    });
  }
  const resp = await fetch(url, {
    ...init,
    headers: mergedHeaders,
  });
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`;
    const raw = await resp.text();
    try {
      const data = JSON.parse(raw);
      const detail = data.detail || data.error;
      if (typeof detail === "string") msg = detail;
      else if (Array.isArray(detail)) msg = detail.map(item => item.msg).join("；");
    } catch { if (raw && !raw.startsWith("<")) msg = raw.slice(0,240); }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  // Presets
  listPresets: () => req<{ items: Preset[] }>("/api/presets"),
  createPreset: (body: Omit<Preset, "id" | "created_at" | "updated_at">) =>
    req<Preset>("/api/presets", { method: "POST", body: JSON.stringify(body) }),
  updatePreset: (id: string, body: Partial<Preset>) =>
    req<Preset>(`/api/presets/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  clonePreset: (id: string) => req<Preset>(`/api/presets/${id}/clone`, { method: "POST" }),
  deletePreset: (id: string) => req<{ deleted: boolean }>(`/api/presets/${id}`, { method: "DELETE" }),
  resolveUrl: (url: string) =>
    req<UrlResolveResult>("/api/presets/resolve-url", { method: "POST", body: JSON.stringify({ url }) }),

  // Instances
  listInstances: () => req<{ items: ColabInstance[] }>("/api/instances"),
  createInstance: (body: {
    name: string;
    mode: "mcp_managed" | "agent_tunnel" | "jupyter_proxy";
    runtime_name?: string;
    agent_url?: string;
    agent_token?: string;
    jupyter_url?: string;
    jupyter_token?: string;
    preset_id?: string | null;
    drive_root?: string;
  }) => req<ColabInstance>("/api/instances", { method: "POST", body: JSON.stringify(body) }),
  connectByCode: (code: string, name?: string, preset_id?: string | null) =>
    req<ColabInstance>("/api/instances/connect-code", {
      method: "POST",
      body: JSON.stringify({ code, name: name || null, preset_id: preset_id || null }),
    }),
  getMetrics: (id: string) =>
    req<{ status: string; metrics: ColabInstance["last_metrics"]; instance: ColabInstance }>(
      `/api/instances/${id}/metrics`,
    ),
  deleteInstance: (id: string, deleteRemote = false) =>
    req<{ deleted: boolean; remote_deleted?: boolean }>(
      `/api/instances/${id}?delete_remote=${deleteRemote ? "true" : "false"}`,
      { method: "DELETE" },
    ),
  cleanCache: (id: string) =>
    req<{ freed_mb: number; cleaned: string[] }>(`/api/instances/${id}/clean`, { method: "POST" }),
  execCommand: (id: string, command: string, timeout = 30) =>
    req<{ returncode: number; stdout: string; stderr: string }>(`/api/instances/${id}/exec`, {
      method: "POST",
      body: JSON.stringify({ command, timeout }),
    }),

  // MCP Runtimes
  getMcpOverview: () => req<McpOverview>("/api/mcp/overview"),
  listMcpSpecs: () => req<{ runtimeSpecs: McpSpec[] }>("/api/mcp/specs"),
  listMcpRuntimes: () => req<{ runtimes: McpRuntime[] }>("/api/mcp/runtimes"),
  launchMcpRuntime: (body: {
    name?: string;
    variant: string;
    accelerator: string;
    shape: string;
    preset_id?: string | null;
    drive_root: string;
    tunnel_provider: "cloudflared" | "ngrok";
  }) =>
    req<{ runtime: McpRuntime; instance: ColabInstance }>("/api/mcp/runtimes/launch", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  attachMcpRuntime: (
    runtimeId: string,
    body: {
      name?: string;
      preset_id?: string | null;
      drive_root: string;
      tunnel_provider: "cloudflared" | "ngrok";
    },
  ) =>
    req<{ instance: ColabInstance }>(
      `/api/mcp/runtimes/${encodeURIComponent(runtimeId)}/attach`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  deleteMcpRuntime: (runtimeId: string) =>
    req<Record<string, unknown>>(`/api/mcp/runtimes/${encodeURIComponent(runtimeId)}`, { method: "DELETE" }),

  // Jupyter Proxy
  testJupyter: (jupyter_url: string, jupyter_token: string) =>
    req<{ ok: boolean; sessions_count: number; kernels_count: number }>("/api/instances/jupyter/test", {
      method: "POST",
      body: JSON.stringify({ jupyter_url, jupyter_token }),
    }),
  bootstrapJupyter: (body: {
    name: string;
    jupyter_url: string;
    jupyter_token: string;
    preset_id?: string | null;
    drive_root: string;
    mount_drive: boolean;
    tunnel_provider: "cloudflared" | "ngrok";
  }) =>
    req<{ instance: ColabInstance }>("/api/instances/jupyter/bootstrap", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Notebook
  generateNotebook: (body: {
    preset_id?: string | null;
    mount_drive: boolean;
    drive_root: string;
    tunnel_provider: "cloudflared" | "ngrok";
    embed_tokens: boolean;
    auto_deploy_preset: boolean;
  }) =>
    req<{ filename: string; notebook: unknown; single_cell_snippet: string }>(
      "/api/notebook/generate",
      { method: "POST", body: JSON.stringify(body) },
    ),

  // Deploy & Downloads & Remote Models
  deployPreset: (id: string, preset_id: string) =>
    req<Record<string, unknown>>(`/api/instances/${id}/deploy-preset`, {
      method: "POST",
      body: JSON.stringify({ preset_id, sync_nodes: true, download_models: true, setup_drive: true }),
    }),
  listDownloads: (id: string) => req<{ items: DownloadJob[] }>(`/api/instances/${id}/downloads`),
  quickDownload: (
    id: string,
    body: {
      url: string;
      name?: string;
      filename?: string;
      model_type?: string;
      storage_strategy: StorageStrategy;
      engine: DownloadEngine;
    },
  ) =>
    req<{ queued: number; items: DownloadJob[] }>(`/api/instances/${id}/downloads/quick`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  cancelDownload: (id: string, job_id: string) =>
    req<DownloadJob>(`/api/instances/${id}/downloads/${job_id}`, { method: "DELETE" }),
  listRemoteModels: (id: string) => req<{ models: RemoteModel[] }>(`/api/instances/${id}/models`),
  moveRemoteModel: (id: string, src_path: string, target_app: string, target_category: string) =>
    req<{ moved: boolean; src: string; dest: string }>(`/api/instances/${id}/models/move`, {
      method: "POST",
      body: JSON.stringify({ src_path, target_app, target_category }),
    }),
  deleteRemoteModel: (id: string, path: string) =>
    req<{ deleted: boolean; path: string }>(
      `/api/instances/${id}/models?path=${encodeURIComponent(path)}`,
      { method: "DELETE" },
    ),

  // ComfyUI, Nodes & Logs
  installComfy: (id: string) =>
    req<{ started: boolean; message: string }>(`/api/instances/${id}/comfy/install`, { method: "POST" }),
  startComfy: (id: string, args_text: string, launch_tunnel = true) =>
    req<{ started: boolean; pid?: number; public_url?: string | null; message?: string }>(
      `/api/instances/${id}/comfy/start`,
      { method: "POST", body: JSON.stringify({ args_text, launch_tunnel }) },
    ),
  stopComfy: (id: string) => req<{ stopped: boolean }>(`/api/instances/${id}/comfy/stop`, { method: "POST" }),
  restartComfy: (id: string, args_text: string, launch_tunnel = true) =>
    req<{ started: boolean; pid?: number; public_url?: string | null }>(
      `/api/instances/${id}/comfy/restart`,
      { method: "POST", body: JSON.stringify({ args_text, launch_tunnel }) },
    ),
  getNodesStatus: (id: string) =>
    req<{ installed_nodes: string[]; nodes_detail?: RemoteNodeDetail[]; sync: Record<string, unknown> }>(
      `/api/instances/${id}/nodes`,
    ),
  installNodes: (id: string, urls: string[]) =>
    req<{ started: boolean; total: number }>(`/api/instances/${id}/nodes/install`, {
      method: "POST",
      body: JSON.stringify({ urls }),
    }),
  updateNodes: (id: string, dir_names: string[] = []) =>
    req<{ started: boolean; total: number }>(`/api/instances/${id}/nodes/update`, {
      method: "POST",
      body: JSON.stringify({ dir_names }),
    }),
  toggleNode: (id: string, dir_name: string, enable: boolean) =>
    req<{ toggled: boolean; old_name: string; new_name: string; enabled: boolean }>(
      `/api/instances/${id}/nodes/toggle`,
      { method: "POST", body: JSON.stringify({ dir_name, enable }) },
    ),
  deleteNode: (id: string, dir_name: string) =>
    req<{ deleted: boolean; dir_name: string }>(
      `/api/instances/${id}/nodes/${encodeURIComponent(dir_name)}`,
      { method: "DELETE" },
    ),
  getLogs: (id: string, tail = 200, source = "all") =>
    req<{ items: LogEntry[] }>(`/api/instances/${id}/logs?tail=${tail}&source=${source}`),
  setupDrive: (id: string, drive_root?: string) =>
    req<{ mounted: boolean; drive_root: string; symlink_count: number }>(`/api/instances/${id}/drive/setup`, {
      method: "POST",
      body: JSON.stringify({ drive_root: drive_root || null }),
    }),

  // llama.cpp
  installLlama: (id: string) =>
    req<{ started: boolean; message: string }>(`/api/instances/${id}/llama/install`, { method: "POST" }),
  startLlama: (
    id: string,
    body: {
      model_path: string;
      mmproj_path?: string | null;
      ctx_size: number;
      gpu_layers: number;
      parallel: number;
      flash_attn: boolean;
      cache_type_k: string;
      cache_type_v: string;
      jinja: boolean;
      port: number;
      enable_tunnel: boolean;
      extra_args: string;
    },
  ) =>
    req<{ started: boolean; pid: number; port: number; public_url?: string | null }>(
      `/api/instances/${id}/llama/start`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  stopLlama: (id: string) => req<{ stopped: boolean }>(`/api/instances/${id}/llama/stop`, { method: "POST" }),
  chatTestLlama: (
    id: string,
    body: {
      target_url?: string | null;
      prompt: string;
      system_prompt?: string | null;
      max_tokens: number;
      temperature: number;
    },
  ) =>
    req<{ reply: string; model?: string; usage?: Record<string, unknown>; latency_ms: number }>(
      `/api/instances/${id}/llama/chat-test`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  // Registry (HF & ComfyUI-Manager)
  searchHfModels: (q = "", app = "", limit = 15) =>
    req<{ models: HfModelResult[] }>(
      `/api/hf/search?q=${encodeURIComponent(q)}&app=${encodeURIComponent(app)}&limit=${limit}`,
    ),
  listHfRepoFiles: (repoId: string) =>
    req<{ repo_id: string; files: HfRepoFile[] }>(
      `/api/hf/repo-files?repo_id=${encodeURIComponent(repoId)}`,
    ),
  searchNodeRegistry: (q = "", limit = 40) =>
    req<{ total: number; nodes: RegistryNode[] }>(
      `/api/nodes/registry?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),

  // Watchdog
  getWatchdogStatus: () => req<WatchdogStatus>("/api/watchdog"),
  startWatchdog: (body: {
    mode: "comfyui" | "llamacpp" | "agent";
    runtime: string;
    target_url: string;
    instance_id?: string;
    idle_minutes: number;
    poll_seconds: number;
  }) => req<WatchdogStatus>("/api/watchdog/start", { method: "POST", body: JSON.stringify(body) }),
  stopWatchdog: () => req<{ stopped: boolean; status: WatchdogStatus }>("/api/watchdog/stop", { method: "POST" }),
  getWatchdogLogs: (lines = 120) => req<{ text: string }>(`/api/watchdog/logs?lines=${lines}`),

  // Settings
  getSettings: () =>
    req<{ items: Record<string, SettingItem> }>("/api/settings"),
  updateSettings: (values: Record<string, string>, clear_keys: string[] = []) =>
    req<{ items: Record<string, SettingItem> }>("/api/settings", {
      method: "PUT",
      body: JSON.stringify({ values, clear_keys }),
    }),

  // Desktop & OAuth Helper
  getDesktopInfo: () => req<DesktopInfo>("/api/desktop/info"),
  openDataDir: () => req<{ opened: boolean; path: string }>("/api/desktop/open-data-dir", { method: "POST" }),
  uploadClientSecret: (content: string) =>
    req<{ saved: boolean; project_id: string; path: string }>("/api/desktop/client-secret", {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
  startOAuthLogin: () =>
    req<{ started: boolean; status: OAuthLoginStatus }>("/api/desktop/oauth/start", { method: "POST" }),
  getOAuthStatus: () => req<OAuthLoginStatus>("/api/desktop/oauth/status"),
};
