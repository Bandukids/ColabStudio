import { req } from "../api/client";

export type RunnerStage =
  | "COLD"
  | "ALLOCATING"
  | "BOOTSTRAPPING"
  | "RESTORING_SNAPSHOT"
  | "SYNCING_DEPS"
  | "STARTING_COMFY"
  | "READY"
  | "RELEASING"
  | "ERROR";

export interface RunnerLiveProgress {
  executing: boolean;
  prompt_id: string;
  node: string;
  value: number;
  max: number;
  updated_at?: number;
}

export interface RunnerProxyStatus {
  running: boolean;
  port: number;
  local_url: string;
  upstream_bound: boolean;
  upstream_url?: string;
  instance_id: string;
  ws_clients: number;
  live_progress: RunnerLiveProgress;
}

export interface RunnerLogEntry {
  ts: string;
  stage: string;
  message: string;
}

export interface RunnerStatus {
  state: RunnerStage;
  busy: boolean;
  progress: number;
  message: string;
  error: string;
  instance_id: string;
  instance_name: string;
  instance_mode: string;
  runtime_name: string;
  gpu_tier: string;
  gpu: {
    name?: string;
    vram_used_mb?: number;
    vram_total_mb?: number;
    util_pct?: number;
    utilization_gpu?: number;
    temp_c?: number;
    temperature_c?: number;
  } | null;
  uptime_sec: number | null;
  comfy: {
    installed: boolean;
    installing: boolean;
    running: boolean;
    ready: boolean;
    public_url: string;
  };
  drive: {
    mounted: boolean;
    snapshot_used: boolean;
    snapshot_status: {
      running?: boolean;
      mode?: string;
      progress?: number;
      message?: string;
      error?: string;
      tag?: string;
      file_id?: string;
    };
  };
  downloads: {
    active?: number;
    queued?: number;
    done?: number;
    failed?: number;
  };
  proxy: RunnerProxyStatus;
  watchdog: {
    running: boolean;
    mode?: string;
    idle_minutes?: number;
    pid?: number;
  };
  has_live_gpu: boolean;
  updated_at: string;
  version: number;
  logs: RunnerLogEntry[];
}

export interface DriveState {
  connected: boolean;
  authorizing: boolean;
  error: string;
}

export interface DriveCacheEntry {
  id?: string;
  drive_file_id?: string;
  name?: string;
  filename?: string;
  env_tag?: string;
  category?: string;
  size_bytes?: number;
  size?: number;
  modified_time?: string;
  updated_at?: string;
}

export interface DriveCacheOverview {
  connected: boolean;
  error?: string;
  quota?: {
    connected?: boolean;
    unlimited?: boolean;
    limit_gb?: number;
    usage_gb?: number;
    free_gb?: number;
    enough_for_snapshot?: boolean;
  };
  snapshots: DriveCacheEntry[];
  models: DriveCacheEntry[];
  folder_name?: string;
}

export interface WorkflowModelDep {
  filename: string;
  raw_value?: string;
  category: string;
  node_type?: string;
  url?: string;
  size_hint?: string;
  installed?: boolean;
  in_drive_cache?: boolean;
  drive_file_id?: string;
}

export interface WorkflowNodeDep {
  name: string;
  repo_url: string;
  branch?: string;
  node_types?: string[];
  enabled?: boolean;
}

export interface OverrideFieldInfo {
  path: string;
  node_id: string;
  title: string;
  class_type: string;
  field: string;
  type: "string" | "integer" | "number" | "boolean" | "image";
  default: unknown;
}

export interface WorkflowRecord {
  id: string;
  slug: string;
  name: string;
  category: string;
  description: string;
  gpu_tier: string;
  cover_url: string;
  is_builtin: boolean;
  deps: {
    nodes?: WorkflowNodeDep[];
    models?: WorkflowModelDep[];
  };
  has_workflow: boolean;
  has_prompt: boolean;
  runnable: boolean;
  node_count: number;
  override_fields: OverrideFieldInfo[];
  workflow?: Record<string, unknown>;
  prompt?: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface WorkflowDraft {
  id?: string;
  slug: string;
  name: string;
  category: string;
  description: string;
  gpu_tier: string;
  cover_url?: string;
  deps: {
    nodes?: WorkflowNodeDep[];
    models?: WorkflowModelDep[];
  };
  workflow: Record<string, unknown>;
  prompt: Record<string, unknown>;
  override_fields?: OverrideFieldInfo[];
}

export interface DepInspectReport {
  live_checked: boolean;
  total_node_types: number;
  missing_node_types: string[];
  missing_node_repos: WorkflowNodeDep[];
  unknown_node_types: string[];
  models: WorkflowModelDep[];
  missing_models: WorkflowModelDep[];
  all_ready: boolean;
  instance_id: string;
  upstream_bound: boolean;
}

export interface ApiKeyRecord {
  id: string;
  name: string;
  key_prefix: string;
  api_key?: string; // returned ONCE on creation
  enabled: boolean;
  rate_limit_rpm: number;
  request_count: number;
  last_used_at: string;
  created_at: string;
}

export type TunnelProvider = "cloudflared" | "cloudflared_token" | "ngrok";

export interface GatewayStatus {
  running: boolean;
  host: string;
  port: number;
  local_url: string;
  v1_local_url: string;
  lan_enabled: boolean;
  lan_ip: string;
  lan_url: string;
  custom_public_url: string;
  v1_custom_public_url: string;
  tunnel_autostart: boolean;
  comfy_auto_wake: boolean;
  require_key_local: boolean;
  cloudflared_installed: boolean;
  has_cf_tunnel_token: boolean;
  has_ngrok_token: boolean;
  has_webhook_secret: boolean;
  webhook_secret_prefix: string;
  keys_count: number;
  tunnel: {
    state: "stopped" | "downloading" | "starting" | "running" | "error";
    provider: TunnelProvider;
    public_url: string;
    v1_public_url: string;
    using_custom_domain?: boolean;
    message: string;
    error: string;
  };
  comfy_proxy?: RunnerProxyStatus;
}

export interface V1JobOutput {
  id: string;
  filename: string;
  mime: string;
  kind: "image" | "video";
  width: number;
  height: number;
  bytes: number;
  seed: string;
  url: string;
  b64_json?: string;
}

export interface V1Job {
  id: string;
  workflow_id: string;
  workflow_name: string;
  prompt_id: string;
  source?: "api" | "openai" | "raw" | "app" | string;
  api_key_name?: string;
  state: "waking" | "queued" | "running" | "done" | "failed" | "stopped";
  progress: number;
  step_current: number;
  step_total: number;
  message: string;
  outputs: V1JobOutput[];
  error: string;
  poll_url: string;
  events_url: string;
  cancel_url?: string;
  retry_url?: string;
  webhook_url?: string;
  webhook_status?: "" | "pending" | "delivered" | "failed" | "skipped" | string;
  webhook_attempts?: number;
  webhook_error?: string;
  idempotency_key?: string;
  retry_of?: string;
  duration_ms?: number;
  finished_at?: string;
  can_retry?: boolean;
  still_running?: boolean;
  timed_out?: boolean;
  timeout_clamped?: boolean;
  waited_sec?: number;
  created_at: string;
  updated_at: string;
}

export interface GalleryItem {
  id: string;
  sha256: string;
  filename: string;
  mime: string;
  kind: "image" | "video";
  bytes: number;
  width: number;
  height: number;
  source: "comfy" | "api" | "app" | "import";
  app_id: string;
  app_name: string;
  prompt_id: string;
  prompt_summary: string;
  seed: string;
  favorite: boolean;
  has_workflow: boolean;
  has_prompt: boolean;
  url: string;
  created_at: string;
  workflow?: Record<string, unknown> | null;
  prompt?: Record<string, unknown> | null;
}

async function uploadForm<T>(url: string, formData: FormData): Promise<T> {
  const resp = await fetch(url, { method: "POST", body: formData });
  const text = await resp.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!resp.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : typeof data === "string" && data
          ? data
          : `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export const hubApi = {
  // Google Drive OAuth (desktop token, independent of Colab runtime)
  driveStatus: () => req<DriveState>("/api/drive/oauth"),
  authorizeDrive: () => req<DriveState>("/api/drive/oauth/authorize", { method: "POST" }),

  // Runner & lifecycle
  runnerStatus: () => req<RunnerStatus>("/api/runner/status"),
  wakeRunner: (body: {
    gpu_type?: string;
    machine_shape?: string;
    remember_choice?: boolean;
    instance_id?: string;
    use_drive_snapshot?: boolean;
    required_nodes?: WorkflowNodeDep[];
    required_models?: WorkflowModelDep[];
  }) => req<RunnerStatus>("/api/runner/wake", { method: "POST", body: JSON.stringify(body) }),
  attachInstance: (instance_id: string) =>
    req<RunnerStatus>("/api/runner/attach", { method: "POST", body: JSON.stringify({ instance_id }) }),
  releaseRunner: (instance_id?: string) =>
    req<RunnerStatus>("/api/runner/release", {
      method: "POST",
      body: JSON.stringify(instance_id ? { instance_id } : {}),
    }),
  cacheOverview: (refresh = false) =>
    req<DriveCacheOverview>(`/api/runner/cache/overview${refresh ? "?refresh=1" : ""}`),
  saveSnapshot: (instance_id?: string) =>
    req<Record<string, unknown>>("/api/runner/cache/snapshot/save", {
      method: "POST",
      body: JSON.stringify(instance_id ? { instance_id } : {}),
    }),
  restoreSnapshot: (instance_id?: string) =>
    req<Record<string, unknown>>("/api/runner/cache/snapshot/restore", {
      method: "POST",
      body: JSON.stringify(instance_id ? { instance_id } : {}),
    }),

  // Workflow library (/api/workflows/*)
  listWorkflows: (params?: { category?: string; q?: string }) => {
    const sp = new URLSearchParams();
    if (params?.category && params.category !== "全部") sp.set("category", params.category);
    if (params?.q?.trim()) sp.set("q", params.q.trim());
    const qs = sp.toString();
    return req<WorkflowRecord[]>(`/api/workflows${qs ? `?${qs}` : ""}`);
  },
  getWorkflow: (idOrSlug: string) =>
    req<WorkflowRecord>(`/api/workflows/${encodeURIComponent(idOrSlug)}`),
  createWorkflow: (body: Omit<WorkflowDraft, "id" | "override_fields">) =>
    req<WorkflowRecord>("/api/workflows", { method: "POST", body: JSON.stringify(body) }),
  updateWorkflow: (idOrSlug: string, body: Omit<WorkflowDraft, "id" | "override_fields">) =>
    req<WorkflowRecord>(`/api/workflows/${encodeURIComponent(idOrSlug)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteWorkflow: (idOrSlug: string) =>
    req<{ deleted: boolean; id: string }>(`/api/workflows/${encodeURIComponent(idOrSlug)}`, {
      method: "DELETE",
    }),
  cloneWorkflow: (idOrSlug: string) =>
    req<WorkflowRecord>(`/api/workflows/${encodeURIComponent(idOrSlug)}/clone`, { method: "POST" }),
  exportWorkflowUrl: (idOrSlug: string, fmt: "prompt" | "workflow" | "bundle" = "prompt") =>
    `/api/workflows/${encodeURIComponent(idOrSlug)}/export?fmt=${fmt}`,
  importWorkflowFile: (file: File, save = false) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("save", save ? "true" : "false");
    return uploadForm<{
      source_kind: "bundle" | "api_prompt" | "ui_workflow" | "png";
      saved: boolean;
      workflow?: WorkflowRecord;
      draft: WorkflowDraft;
    }>("/api/workflows/import", fd);
  },
  inspectDeps: (body: {
    workflow_id?: string;
    prompt?: Record<string, unknown>;
    workflow?: Record<string, unknown>;
    declared_deps?: Record<string, unknown>;
    instance_id?: string;
    lookup_registry?: boolean;
  }) =>
    req<DepInspectReport>("/api/workflows/inspect", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  installDeps: (body: {
    instance_id?: string;
    nodes: WorkflowNodeDep[];
    models: WorkflowModelDep[];
    auto_restart_comfy?: boolean;
  }) =>
    req<{
      ok: boolean;
      nodes_synced: number;
      drive_pulled: string[];
      download_queued: number;
      skipped_models: string[];
      comfy_restarted: boolean;
    }>("/api/workflows/install-deps", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // API Gateway & Public Tunnel Admin (/api/gateway/*)
  gatewayStatus: () => req<GatewayStatus>("/api/gateway/status"),
  updateGatewayConfig: (body: {
    comfy_auto_wake?: boolean;
    api_bind_lan?: boolean;
    api_require_key_local?: boolean;
    api_tunnel_provider?: TunnelProvider;
    api_custom_public_url?: string;
    api_tunnel_autostart?: boolean;
    cloudflared_tunnel_token?: string;
    api_webhook_secret?: string;
  }) => req<GatewayStatus>("/api/gateway/config", { method: "POST", body: JSON.stringify(body) }),
  rotateWebhookSecret: () =>
    req<{
      webhook_secret: string;
      has_webhook_secret: boolean;
      webhook_secret_prefix: string;
      gateway: GatewayStatus;
    }>("/api/gateway/webhook-secret/rotate", { method: "POST", body: "{}" }),
  listGatewayJobs: (params?: { state?: string; workflow_id?: string; limit?: number }) => {
    const sp = new URLSearchParams();
    if (params?.state) sp.set("state", params.state);
    if (params?.workflow_id) sp.set("workflow_id", params.workflow_id);
    if (params?.limit) sp.set("limit", String(params.limit));
    const qs = sp.toString();
    return req<{ items: V1Job[] }>(`/api/gateway/jobs${qs ? `?${qs}` : ""}`);
  },
  cancelGatewayJob: (jobId: string) =>
    req<{ id: string; state: string }>(`/api/gateway/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
      body: "{}",
    }),
  retryGatewayJob: (jobId: string, autoWake = true) =>
    req<V1Job>(
      `/api/gateway/jobs/${encodeURIComponent(jobId)}/retry?auto_wake=${autoWake ? "true" : "false"}`,
      { method: "POST", body: "{}" },
    ),
  clearFinishedGatewayJobs: () =>
    req<{ deleted: number }>("/api/gateway/jobs/finished", { method: "DELETE" }),
  startPublicTunnel: (provider?: TunnelProvider) =>
    req<GatewayStatus>("/api/gateway/tunnel/start", {
      method: "POST",
      body: JSON.stringify(provider ? { provider } : {}),
    }),
  stopPublicTunnel: () =>
    req<GatewayStatus>("/api/gateway/tunnel/stop", { method: "POST", body: "{}" }),
  listApiKeys: () => req<ApiKeyRecord[]>("/api/gateway/keys"),
  createApiKey: (name: string, rate_limit_rpm = 60) =>
    req<ApiKeyRecord>("/api/gateway/keys", {
      method: "POST",
      body: JSON.stringify({ name, rate_limit_rpm }),
    }),
  toggleApiKey: (keyId: string, enabled: boolean) =>
    req<ApiKeyRecord>(`/api/gateway/keys/${encodeURIComponent(keyId)}/toggle`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
  deleteApiKey: (keyId: string) =>
    req<{ deleted: boolean; id: string }>(`/api/gateway/keys/${encodeURIComponent(keyId)}`, {
      method: "DELETE",
    }),

  // Built-in /v1 API playground helpers
  triggerV1Workflow: (
    slug: string,
    body: {
      overrides: Record<string, unknown>;
      images?: Record<string, string>;
      auto_wake?: boolean;
      wait?: boolean;
      webhook_url?: string;
    },
    apiKey?: string,
    idempotencyKey?: string,
  ) => {
    const headers: Record<string, string> = {};
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
    if (idempotencyKey?.trim()) headers["Idempotency-Key"] = idempotencyKey.trim();
    return req<V1Job>(`/v1/workflows/${encodeURIComponent(slug)}/run`, {
      method: "POST",
      headers: Object.keys(headers).length ? headers : undefined,
      body: JSON.stringify(body),
    });
  },
  getV1Job: (jobId: string, apiKey?: string) =>
    req<V1Job>(`/v1/jobs/${encodeURIComponent(jobId)}`, {
      headers: apiKey ? { Authorization: `Bearer ${apiKey}` } : undefined,
    }),
  cancelV1Job: (jobId: string, apiKey?: string) =>
    req<{ id: string; state: string }>(`/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
      headers: apiKey ? { Authorization: `Bearer ${apiKey}` } : undefined,
    }),
  listV1Jobs: (limit = 15, apiKey?: string) =>
    req<{ object: string; data: V1Job[] }>(`/v1/jobs?limit=${limit}`, {
      headers: apiKey ? { Authorization: `Bearer ${apiKey}` } : undefined,
    }),

  // Offline Gallery (/api/gallery/*)
  listGallery: (params?: {
    kind?: string;
    source?: string;
    favorites?: boolean;
    q?: string;
    limit?: number;
  }) => {
    const sp = new URLSearchParams();
    if (params?.kind) sp.set("kind", params.kind);
    if (params?.source) sp.set("source", params.source);
    if (params?.favorites) sp.set("favorites", "true");
    if (params?.q?.trim()) sp.set("q", params.q.trim());
    if (params?.limit) sp.set("limit", String(params.limit));
    const qs = sp.toString();
    return req<GalleryItem[]>(`/api/gallery${qs ? `?${qs}` : ""}`);
  },
  getGalleryItem: (itemId: string, includeGraphs = true) =>
    req<GalleryItem>(
      `/api/gallery/${encodeURIComponent(itemId)}?include_graphs=${includeGraphs ? "true" : "false"}`,
    ),
  importGalleryFile: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return uploadForm<GalleryItem>("/api/gallery/import", fd);
  },
  toggleFavorite: (itemId: string, favorite: boolean) =>
    req<GalleryItem>(`/api/gallery/${encodeURIComponent(itemId)}/favorite`, {
      method: "POST",
      body: JSON.stringify({ favorite }),
    }),
  deleteGalleryItem: (itemId: string) =>
    req<{ deleted: boolean; id: string }>(`/api/gallery/${encodeURIComponent(itemId)}`, {
      method: "DELETE",
    }),
  gcGallery: () =>
    req<{ removed_count: number; freed_bytes: number }>("/api/gallery/gc", { method: "POST" }),
};
