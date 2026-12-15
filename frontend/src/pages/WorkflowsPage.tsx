import React, { useMemo, useRef, useState } from "react";
import {
  Check,
  CloudUpload,
  Code2,
  Copy,
  Cpu,
  Download,
  ExternalLink,
  FileJson,
  FileUp,
  Film,
  Globe,
  Image as ImageIcon,
  KeyRound,
  Layers,
  Loader2,
  MoreHorizontal,
  Network,
  Pencil,
  Power,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Upload,
  Wand2,
  Workflow,
  Zap,
} from "lucide-react";
import type { GatewayStatus, RunnerStatus, WorkflowRecord } from "../hub/api";
import { categoryCoverClass, isWorkflowRunnable, WORKFLOW_CATEGORIES } from "../hub/helpers";
import { ApiJobsPanel } from "../components/ApiJobsPanel";

const CloudPublishModal = React.lazy(() => import("../components/CloudPublishModal"));

export interface WorkflowsPageProps {
  workflows: WorkflowRecord[];
  loading: boolean;
  runner: RunnerStatus | null;
  gateway: GatewayStatus | null;
  galleryCount: number;
  jobsRefreshSignal?: number;
  tunnelBusy: boolean;
  onGalleryUpdated: () => void;
  onOpenInComfy: (wf: WorkflowRecord) => void;
  onOpenBlankComfy: () => void;
  onOpenApiModal: (wf: WorkflowRecord) => void;
  onInspectWorkflow: (wf: WorkflowRecord) => void;
  onEditWorkflow: (wf: WorkflowRecord) => void;
  onCloneWorkflow: (wf: WorkflowRecord) => void;
  onDeleteWorkflow: (wf: WorkflowRecord) => void;
  onExportWorkflow: (wf: WorkflowRecord, fmt: "prompt" | "workflow" | "bundle") => void;
  onImportFile: (file: File) => void;
  onRequestWake: () => void;
  onOpenApiKeys: () => void;
  onToggleAutoWake: (next: boolean) => void;
  onToggleLan: (next: boolean) => void;
  onTogglePublicTunnel: () => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

function categoryIcon(category: string, id = "") {
  if (category === "图生视频" || id.includes("svd")) return <Film className="h-6 w-6 opacity-80" />;
  if (category === "图生图" || id.includes("img2img")) return <Wand2 className="h-6 w-6 opacity-80" />;
  if (id.includes("flux")) return <Zap className="h-6 w-6 opacity-80" />;
  return <ImageIcon className="h-6 w-6 opacity-80" />;
}

export const WorkflowsPage: React.FC<WorkflowsPageProps> = ({
  workflows,
  loading,
  runner,
  gateway,
  galleryCount,
  jobsRefreshSignal = 0,
  tunnelBusy,
  onGalleryUpdated,
  onOpenInComfy,
  onOpenBlankComfy,
  onOpenApiModal,
  onInspectWorkflow,
  onEditWorkflow,
  onCloneWorkflow,
  onDeleteWorkflow,
  onExportWorkflow,
  onImportFile,
  onRequestWake,
  onOpenApiKeys,
  onToggleAutoWake,
  onToggleLan,
  onTogglePublicTunnel,
  onToast,
}) => {
  const [publishing, setPublishing] = useState<WorkflowRecord | null>(null);
  const [category, setCategory] = useState<string>("全部");
  const [query, setQuery] = useState("");
  const [dragActive, setDragActive] = useState(false);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string>("");
  const fileRef = useRef<HTMLInputElement | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return workflows.filter((w) => {
      if (category === "我的工作流" && w.is_builtin) return false;
      if (category !== "全部" && category !== "我的工作流" && w.category !== category) return false;
      if (!q) return true;
      const modelText = (w.deps?.models || []).map((m) => m.filename).join(" ").toLowerCase();
      return (
        w.name.toLowerCase().includes(q) ||
        w.slug.toLowerCase().includes(q) ||
        w.description.toLowerCase().includes(q) ||
        modelText.includes(q)
      );
    });
  }, [workflows, category, query]);

  const customCount = useMemo(() => workflows.filter((w) => !w.is_builtin).length, [workflows]);

  const copyText = async (id: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(id);
      onToast(`已复制 ${value}`);
      window.setTimeout(() => setCopiedKey((prev) => (prev === id ? "" : prev)), 1500);
    } catch {
      onToast("复制失败", "err");
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragActive(false);
    const f = e.dataTransfer.files?.[0];
    if (f) onImportFile(f);
  };

  const comfyPort = runner?.proxy?.port || 8188;
  const comfyLocal = `http://127.0.0.1:${comfyPort}`;
  const gwPort = gateway?.port || 8788;
  const gwLocalV1 = gateway?.v1_local_url || `http://127.0.0.1:${gwPort}/v1`;
  const tState = gateway?.tunnel?.state || "stopped";
  const tActive = tState === "running";
  const tStarting = tState === "starting" || tState === "downloading" || tunnelBusy;
  const publicV1 = gateway?.tunnel?.v1_public_url || "";
  const customV1 = gateway?.v1_custom_public_url || "";
  const displayPublicV1 = publicV1 || customV1;
  const isCustomOnly = !publicV1 && Boolean(customV1);

  return (
    <div
      className="relative mx-auto max-w-[1440px] px-5 pb-14 pt-6"
      onDragOver={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragActive(false);
      }}
      onDrop={handleDrop}
      onClick={() => openMenuId && setOpenMenuId(null)}
    >
      <input
        ref={fileRef}
        type="file"
        accept=".json,.png"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onImportFile(f);
          e.target.value = "";
        }}
      />

      {dragActive && (
        <div
          className="fixed inset-4 z-[70] flex flex-col items-center justify-center rounded-3xl border-2 border-dashed border-[var(--brand)] bg-[var(--bg-glass)] backdrop-blur-md"
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
        >
          <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-[var(--brand-soft)] text-[var(--brand)]">
            <FileUp className="h-8 w-8" />
          </span>
          <p className="mt-4 text-lg font-bold text-[var(--text-primary)]">
            松开鼠标即可导入 ComfyUI 工作流
          </p>
          <div className="mt-1 text-sm text-[var(--text-secondary)]">
            支持标准 ComfyUI{" "}
            <code className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 text-xs">workflow.json</code> /{" "}
            <code className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 text-xs">api.json</code> 以及含工作流元数据的{" "}
            <code className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 text-xs">.png</code>
          </div>
        </div>
      )}

      {/* Compact Editorial Gateway + ComfyUI Hero */}
      <section className="hub-hero px-6 py-5 sm:px-7 sm:py-6">
        <div className="hub-hero-grid pointer-events-none absolute inset-0" />
        <div className="relative flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
          <div className="max-w-2xl">
            <div className="inline-flex items-center gap-2 rounded-full border border-[var(--brand-border)] bg-[var(--brand-soft)] px-3 py-1 text-xs font-semibold text-[var(--brand)]">
              <ShieldCheck className="h-3.5 w-3.5" />
              Colab 静默托管 · 原生 ComfyUI + 对外 API 网关
            </div>
            <h1 className="mt-2.5 text-2xl font-extrabold text-[var(--text-primary)] sm:text-[1.68rem]">
              直接用原生 ComfyUI，同时把工作流变成对外 API
            </h1>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)] sm:text-sm">
              按需唤醒 Colab GPU、Drive 快照恢复、空闲看门狗自动关机。外部工具既可直连原生{" "}
              <code className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 text-xs">:{comfyPort}</code>，也可通过带 Bearer 鉴权的{" "}
              <code className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 text-xs">/v1</code> 接口（含 OpenAI Images 兼容）与公网 HTTPS 隧道调用。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button onClick={() => fileRef.current?.click()} className="cs-btn-secondary px-3.5 py-2 text-xs sm:text-sm">
              <Upload className="h-4 w-4" />
              导入 JSON / PNG
            </button>
            <button type="button" disabled={!workflows.length} aria-haspopup="dialog"
              className="cs-btn-secondary px-3 py-2 text-xs"
              onClick={() => setPublishing(workflows.find(w => w.slug === "z-image-turbo") ?? workflows[0])}>
              <CloudUpload size={16} /> 云端发布
            </button>
            <button onClick={onOpenApiKeys} className="cs-btn-secondary px-3.5 py-2 text-xs sm:text-sm">
              <KeyRound className="h-4 w-4 text-[var(--info)]" />
              API Key ({gateway?.keys_count || 0})
            </button>
            <button onClick={onOpenBlankComfy} className="cs-btn-primary px-4 py-2 text-xs sm:text-sm">
              <Workflow className="h-4 w-4" />
              {runner?.state === "READY" ? "进入 ComfyUI" : "打开 ComfyUI"}
            </button>
            {!runner?.has_live_gpu && (
              <button
                onClick={onRequestWake}
                title="提前在后台预热 Colab GPU 与 Drive 快照"
                className="cs-btn-secondary px-3 py-2 text-xs text-[var(--brand)] sm:text-sm"
              >
                <Zap className="h-4 w-4" />
                预热
              </button>
            )}
          </div>
        </div>

        {/* 3-Layer Endpoint Gateway Strip */}
        <div className="relative mt-5 grid grid-cols-1 gap-3 lg:grid-cols-3">
          {/* L1: Native ComfyUI Proxy :8188 */}
          <div className="flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/90 p-3.5 backdrop-blur-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-bold text-[var(--text-primary)]">
                <Workflow className="h-3.5 w-3.5 text-[var(--brand)]" />
                L1 · 原生 ComfyUI 协议
              </span>
              <label
                title="外部插件向 :8188 发送 POST /prompt 时，若 GPU 离线则自动静默开机再转发"
                className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-[var(--text-secondary)]"
              >
                <span>懒唤醒</span>
                <input
                  type="checkbox"
                  checked={gateway?.comfy_auto_wake ?? true}
                  onChange={(e) => onToggleAutoWake(e.target.checked)}
                  className="h-3.5 w-3.5 accent-[var(--brand)]"
                />
              </label>
            </div>
            <div className="mt-2 flex items-center gap-1.5">
              <code className="min-w-0 flex-1 truncate rounded-lg bg-[var(--bg-well)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-primary)]">
                {comfyLocal}
              </code>
              <button
                onClick={() => void copyText("l1", comfyLocal)}
                aria-label="复制 ComfyUI 地址"
                className="cs-btn-secondary h-7 w-7 shrink-0 p-0"
              >
                {copiedKey === "l1" ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
              </button>
              <a
                href={comfyLocal}
                target="_blank"
                rel="noreferrer"
                title="新窗口打开 :8188"
                className="cs-btn-secondary h-7 w-7 shrink-0 p-0"
              >
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </div>
            <p className="mt-1.5 text-[10.5px] text-[var(--text-muted)]">
              仅限本机 · 供 Krita AI / PS / n8n / 现有 ComfyUI 脚本零改动直连
            </p>
          </div>

          {/* L2/L3: Isolated Local/LAN API Gateway :8788/v1 */}
          <div className="flex flex-col justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/90 p-3.5 backdrop-blur-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-bold text-[var(--text-primary)]">
                <Network className="h-3.5 w-3.5 text-[var(--info)]" />
                L2/L3 · 隔离 API 网关
              </span>
              <label
                title="开启后绑定 0.0.0.0 允许局域网其他设备通过 Bearer API Key 访问 /v1/*"
                className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-[var(--text-secondary)]"
              >
                <span>局域网 LAN</span>
                <input
                  type="checkbox"
                  checked={Boolean(gateway?.lan_enabled)}
                  onChange={(e) => onToggleLan(e.target.checked)}
                  className="h-3.5 w-3.5 accent-[var(--brand)]"
                />
              </label>
            </div>
            <div className="mt-2 flex items-center gap-1.5">
              <code className="min-w-0 flex-1 truncate rounded-lg bg-[var(--bg-well)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-primary)]">
                {gateway?.lan_enabled && gateway.lan_url ? gateway.lan_url : gwLocalV1}
              </code>
              <button
                onClick={() =>
                  void copyText("l2", gateway?.lan_enabled && gateway.lan_url ? gateway.lan_url : gwLocalV1)
                }
                aria-label="复制 API 网关地址"
                className="cs-btn-secondary h-7 w-7 shrink-0 p-0"
              >
                {copiedKey === "l2" ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
              </button>
              <a
                href={`http://127.0.0.1:${gwPort}/v1/docs`}
                target="_blank"
                rel="noreferrer"
                title="查看 OpenAPI / Swagger 文档"
                className="cs-btn-secondary h-7 px-2 text-[10px] font-mono"
              >
                Docs
              </a>
            </div>
            <p className="mt-1.5 text-[10.5px] text-[var(--text-muted)]">
              强制 Bearer Key · 支持 Workflow API、raw prompt 与 OpenAI /images/generations
            </p>
          </div>

          {/* Public HTTPS Tunnel */}
          <div
            className={`flex flex-col justify-between rounded-xl border p-3.5 backdrop-blur-xs ${
              tActive
                ? "border-[var(--brand-border)] bg-[var(--brand-soft)]"
                : tState === "error"
                  ? "border-[var(--danger-border)] bg-[var(--danger-soft)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/90"
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex min-w-0 items-center gap-1.5 text-xs font-bold text-[var(--text-primary)]">
                <Globe className={`h-3.5 w-3.5 shrink-0 ${tActive ? "text-[var(--brand)]" : "text-[var(--text-muted)]"}`} />
                <span className="truncate">公网 HTTPS 隧道</span>
                {tActive && <span className="h-2 w-2 shrink-0 rounded-full bg-[var(--brand)]" />}
                {gateway?.custom_public_url && (
                  <span className="shrink-0 rounded-full border border-[var(--brand-border)] bg-[var(--brand-soft)] px-1.5 py-0 text-[9.5px] font-semibold text-[var(--brand)]">
                    固定域名
                  </span>
                )}
                {gateway?.tunnel_autostart && (
                  <span className="shrink-0 rounded-full border border-[var(--border-strong)] bg-[var(--bg-well)] px-1.5 py-0 text-[9.5px] font-medium text-[var(--text-secondary)]">
                    自启
                  </span>
                )}
              </span>
              <button
                type="button"
                disabled={tunnelBusy}
                onClick={onTogglePublicTunnel}
                className={`inline-flex h-6 items-center gap-1 rounded-full px-2.5 text-[11px] font-semibold transition ${
                  tActive || tStarting
                    ? "border border-[var(--danger-border)] bg-[var(--bg-elevated)] text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                    : "bg-[var(--brand)] text-[var(--brand-ink)] hover:opacity-90"
                }`}
              >
                {tStarting ? (
                  <>
                    <Loader2 className="h-3 w-3 animate-spin" />
                    停止
                  </>
                ) : tActive ? (
                  <>
                    <Power className="h-3 w-3" />
                    关闭公网
                  </>
                ) : (
                  "开启公网"
                )}
              </button>
            </div>
            <div className="mt-2 flex items-center gap-1.5">
              {displayPublicV1 && tState !== "error" ? (
                <>
                  <code
                    title={isCustomOnly ? "已配置固定域名（隧道当前未开启，或由自有反代转发）" : displayPublicV1}
                    className={`min-w-0 flex-1 truncate rounded-lg px-2.5 py-1 font-mono text-[11px] ${
                      isCustomOnly
                        ? "bg-[var(--bg-well)] text-[var(--text-secondary)]"
                        : "bg-[var(--bg-elevated)] font-semibold text-[var(--brand)]"
                    }`}
                  >
                    {displayPublicV1}
                  </code>
                  <button
                    onClick={() => void copyText("pub", displayPublicV1)}
                    aria-label="复制公网 API 地址"
                    className="cs-btn-secondary h-7 w-7 shrink-0 p-0"
                  >
                    {copiedKey === "pub" ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
                  </button>
                </>
              ) : (
                <div className="min-w-0 flex-1 truncate rounded-lg bg-[var(--bg-well)] px-2.5 py-1 text-[11px] text-[var(--text-secondary)]">
                  {tState === "error"
                    ? gateway?.tunnel?.error || "启动失败"
                    : gateway?.tunnel?.message || "未开启（点击右上角一键暴露 /v1/*）"}
                </div>
              )}
            </div>
            <p className="mt-1.5 truncate text-[10.5px] text-[var(--text-muted)]">
              仅穿透 :{gwPort} 鉴权网关 · 绝不暴露管理台与原生 :{comfyPort}
            </p>
          </div>
        </div>

        {/* Stat line */}
        <div className="relative mt-4 flex flex-wrap items-center gap-x-6 gap-y-1 text-xs text-[var(--text-secondary)] tabular-nums">
          <span>
            工作流 <strong className="text-[var(--text-primary)]">{workflows.length}</strong> 个
          </span>
          <span>
            我的工作流 <strong className="text-[var(--text-primary)]">{customCount}</strong> 个
          </span>
          <span>
            离线作品 <strong className="text-[var(--text-primary)]">{galleryCount}</strong> 项
          </span>
          <span className="hidden text-[var(--text-muted)] sm:inline">
            提示：可直接拖入 ComfyUI workflow.json / api.json / 含工作流的 .png
          </span>
        </div>
      </section>

      {/* Collapsible Live API Jobs & History Panel */}
      <ApiJobsPanel
        refreshSignal={jobsRefreshSignal}
        onGalleryUpdated={onGalleryUpdated}
        onToast={onToast}
      />

      {/* Filter & Search Toolbar */}
      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-1.5">
          {WORKFLOW_CATEGORIES.map((cat) => {
            const active = category === cat;
            const count =
              cat === "全部"
                ? workflows.length
                : cat === "我的工作流"
                  ? customCount
                  : workflows.filter((w) => w.category === cat).length;
            return (
              <button
                key={cat}
                onClick={() => setCategory(cat)}
                className={`inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs font-semibold transition ${
                  active
                    ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                }`}
              >
                {cat}
                <span className="font-mono text-[10px] opacity-75 tabular-nums">{count}</span>
              </button>
            );
          })}
        </div>

        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索名称、slug 或模型…"
            aria-label="搜索工作流"
            className="cs-input w-full py-2 pl-9 pr-3 text-xs"
          />
        </div>
      </div>

      {/* Workflows Grid */}
      {loading && workflows.length === 0 ? (
        <div className="mt-6 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="cs-card h-72 animate-pulse bg-[var(--bg-surface)]" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="mt-8 rounded-2xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-elevated)] px-6 py-16 text-center">
          <Layers className="mx-auto h-9 w-9 text-[var(--text-muted)]" />
          <p className="mt-3 text-sm font-bold text-[var(--text-primary)]">
            {query.trim() ? "没有匹配的工作流" : "此分类下还没有工作流"}
          </p>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            拖入 ComfyUI .json / .png，或在原生 ComfyUI 顶栏点击「存为 API 工作流」。
          </p>
          <div className="mt-4 flex justify-center gap-2">
            {(query.trim() || category !== "全部") && (
              <button
                onClick={() => {
                  setQuery("");
                  setCategory("全部");
                }}
                className="cs-btn-secondary px-3.5 py-2 text-xs"
              >
                重置筛选
              </button>
            )}
            <button onClick={() => fileRef.current?.click()} className="cs-btn-primary px-3.5 py-2 text-xs">
              <Upload className="h-3.5 w-3.5" />
              导入工作流
            </button>
          </div>
        </div>
      ) : (
        <div className="mt-5 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {filtered.map((wf) => {
            const runnable = isWorkflowRunnable(wf);
            const firstModel = wf.deps?.models?.[0]?.filename || "";
            const menuOpen = openMenuId === wf.id;
            return (
              <article
                key={wf.id}
                className="cs-card cs-card-hover group relative flex flex-col overflow-hidden"
              >
                <div
                  onClick={() => onOpenInComfy(wf)}
                  className={`hub-cover cursor-pointer ${wf.cover_url ? "bg-[var(--bg-well)]" : categoryCoverClass(wf.category, wf.id)}`}
                >
                  {wf.cover_url ? (
                    <img
                      src={wf.cover_url}
                      alt={wf.name}
                      loading="lazy"
                      className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]"
                    />
                  ) : (
                    <div className="flex h-full w-full flex-col items-center justify-center p-5 text-center text-[var(--text-primary)]">
                      <div className="flex h-13 w-13 items-center justify-center rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-glass)] text-[var(--text-primary)] shadow-sm backdrop-blur-md">
                        {categoryIcon(wf.category, wf.id)}
                      </div>
                      <span className="mt-2.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-glass)] px-2.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--text-primary)] backdrop-blur-md">
                        {firstModel ? firstModel.replace(/\.(safetensors|ckpt)$/i, "") : "ComfyUI Workflow"}
                      </span>
                    </div>
                  )}

                  <div className="pointer-events-none absolute inset-x-3 top-3 flex items-center justify-between gap-2">
                    <span className="rounded-full border border-black/10 bg-[var(--bg-glass)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-primary)] backdrop-blur-md">
                      {wf.category}
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-full border border-black/10 bg-[var(--bg-glass)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--text-secondary)] backdrop-blur-md">
                      <Cpu className="h-3 w-3 text-[var(--brand)]" />
                      {wf.gpu_tier}
                    </span>
                  </div>

                  <span
                    className={`pointer-events-none absolute bottom-2.5 left-3 rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold shadow-xs ${
                      runnable
                        ? "bg-[var(--brand)] text-[var(--brand-ink)]"
                        : "bg-black/60 text-white"
                    }`}
                  >
                    {runnable ? wf.slug : "仅 UI 画布"}
                  </span>
                </div>

                <div className="flex flex-1 flex-col p-4">
                  <div className="flex items-start justify-between gap-2">
                    <h3
                      title={wf.name}
                      onClick={() => onOpenInComfy(wf)}
                      className="cursor-pointer truncate text-[0.95rem] font-bold text-[var(--text-primary)] hover:text-[var(--brand)]"
                    >
                      {wf.name}
                    </h3>
                    <div className="relative shrink-0" onClick={(e) => e.stopPropagation()}>
                      <button
                        aria-label="更多操作"
                        onClick={() => setOpenMenuId(menuOpen ? null : wf.id)}
                        className="rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                      >
                        <MoreHorizontal className="h-4 w-4" />
                      </button>
                      {menuOpen && (
                        <div className="absolute right-0 top-7 z-30 w-48 overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] py-1 text-xs shadow-[var(--shadow-float)]">
                          {isWorkflowRunnable(wf) && (
                            <button type="button"
                              onClick={() => { setOpenMenuId(null); setPublishing(wf); }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--text-primary)] hover:bg-[var(--bg-hover)]">
                              <CloudUpload size={14} className="text-[var(--brand)]" />发布到云端
                            </button>
                          )}
                          <button
                            onClick={() => {
                              setOpenMenuId(null);
                              onInspectWorkflow(wf);
                            }}
                            className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                          >
                            <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--info)]" />
                            依赖体检与补缺
                          </button>
                          {!wf.is_builtin && (
                            <button
                              onClick={() => {
                                setOpenMenuId(null);
                                onEditWorkflow(wf);
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                            >
                              <Pencil className="h-3.5 w-3.5 text-[var(--brand)]" />
                              重命名 / 修改 slug
                            </button>
                          )}
                          <button
                            onClick={() => {
                              setOpenMenuId(null);
                              onCloneWorkflow(wf);
                            }}
                            className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                          >
                            <Copy className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
                            复制为我的工作流
                          </button>
                          {wf.has_prompt && (
                            <button
                              onClick={() => {
                                setOpenMenuId(null);
                                onExportWorkflow(wf, "prompt");
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                            >
                              <FileJson className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
                              导出 API prompt.json
                            </button>
                          )}
                          {wf.has_workflow && (
                            <button
                              onClick={() => {
                                setOpenMenuId(null);
                                onExportWorkflow(wf, "workflow");
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                            >
                              <Download className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
                              导出 UI workflow.json
                            </button>
                          )}
                          {!wf.is_builtin && (
                            <>
                              <div className="my-1 border-t border-[var(--border-subtle)]" />
                              <button
                                onClick={() => {
                                  setOpenMenuId(null);
                                  onDeleteWorkflow(wf);
                                }}
                                className="flex w-full items-center gap-2 px-3 py-2 text-left text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                                删除工作流
                              </button>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  </div>

                  <p className="line-clamp-2 mt-1.5 min-h-[2.45rem] text-xs leading-relaxed text-[var(--text-secondary)]">
                    {wf.description || "标准 ComfyUI 工作流，支持原生编辑与 /v1 API 调用。"}
                  </p>

                  <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-muted)]">
                    <span className="cs-badge tabular-nums">{wf.node_count} 节点</span>
                    {(wf.deps?.models?.length || 0) > 0 && (
                      <span className="cs-badge tabular-nums">{wf.deps.models!.length} 模型</span>
                    )}
                    {!wf.is_builtin && <span className="cs-badge cs-badge-info">自定义</span>}
                  </div>

                  <div className="mt-4 flex items-center gap-2 pt-1">
                    <button
                      onClick={() => onOpenInComfy(wf)}
                      className="cs-btn-primary flex-1 px-3 py-2 text-xs"
                    >
                      <Workflow className="h-3.5 w-3.5" />
                      打开 ComfyUI
                    </button>
                    <button
                      onClick={() => onOpenApiModal(wf)}
                      disabled={!runnable}
                      title={runnable ? "查看 cURL / Python / OpenAI 调用代码并在线测试" : "请先在 ComfyUI 中存为 API 工作流"}
                      className="cs-btn-secondary px-3 py-2 text-xs"
                    >
                      <Code2 className="h-3.5 w-3.5 text-[var(--info)]" />
                      API
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
      {publishing && (
        <React.Suspense fallback={null}>
          <CloudPublishModal workflows={workflows} initial={publishing} onClose={() => setPublishing(null)} />
        </React.Suspense>
      )}
    </div>
  );
};
