import React, { lazy, Suspense, useCallback, useEffect, useState } from "react";
import {
  Activity,
  Aperture,
  ArrowLeft,
  Bot,
  Cloud,
  Cpu,
  Download,
  FolderHeart,
  Globe,
  Layers,
  LayoutGrid,
  Loader2,
  Moon,
  Rocket,
  Settings as SettingsIcon,
  ShieldCheck,
  Sun,
  Terminal,
  Workflow,
} from "lucide-react";
import { api } from "./api/client";
import { ApiKeysModal } from "./components/ApiKeysModal";
import { ComputeDrawer } from "./components/ComputeDrawer";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { DepCheckModal } from "./components/DepCheckModal";
import { GoogleAuthModal } from "./components/GoogleAuthModal";
import { MediaLightbox } from "./components/MediaLightbox";
import { SaveWorkflowModal } from "./components/SaveWorkflowModal";
import { TerminalDrawer } from "./components/TerminalDrawer";
import { WakeConfirmModal } from "./components/WakeConfirmModal";
import { WorkflowApiModal } from "./components/WorkflowApiModal";
import {
  hubApi,
  type GalleryItem,
  type GatewayStatus,
  type DriveState,
  type RunnerStatus,
  type WorkflowDraft,
  type WorkflowModelDep,
  type WorkflowNodeDep,
  type WorkflowRecord,
} from "./hub/api";
import { slugify, stageBadgeText } from "./hub/helpers";
import { ComfyWorkspace, type PendingComfyWorkflow } from "./pages/ComfyWorkspace";
import { Gallery } from "./pages/Gallery";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { useTheme } from "./theme";
import type { ColabInstance, DesktopInfo, Preset, TabId, WatchdogStatus } from "./types";

// Lazy-load legacy power-user Colab ops panels (keeps main shell tiny; NO React Flow bundled!)
const Dashboard = lazy(() => import("./components/Dashboard").then((m) => ({ default: m.Dashboard })));
const Downloads = lazy(() => import("./components/Downloads").then((m) => ({ default: m.Downloads })));
const Launcher = lazy(() => import("./components/Launcher").then((m) => ({ default: m.Launcher })));
const LlamaPanel = lazy(() => import("./components/LlamaPanel").then((m) => ({ default: m.LlamaPanel })));
const Presets = lazy(() => import("./components/Presets").then((m) => ({ default: m.Presets })));
const Settings = lazy(() => import("./components/Settings").then((m) => ({ default: m.Settings })));

type MainView = "home" | "comfy" | "gallery";

interface ConfirmState {
  title: string;
  description: string;
  confirmLabel: string;
  tone: "danger" | "warn" | "brand";
  onConfirm: () => Promise<void> | void;
}

interface InspectTarget {
  title: string;
  workflowId?: string;
  prompt?: Record<string, unknown>;
  workflow?: Record<string, unknown>;
  declaredDeps?: { nodes?: WorkflowNodeDep[]; models?: WorkflowModelDep[] };
}

export function App() {
  const { theme, toggleTheme } = useTheme();

  // Minimalist 3-view shell: 工作流 & API / 原生 ComfyUI / 离线作品库
  const [view, setView] = useState<MainView>("home");
  const [pendingWorkflow, setPendingWorkflow] = useState<PendingComfyWorkflow | null>(null);

  // Core data
  const [runner, setRunner] = useState<RunnerStatus | null>(null);
  const [gateway, setGateway] = useState<GatewayStatus | null>(null);
  const [tunnelBusy, setTunnelBusy] = useState(false);
  const [sessionApiKey, setSessionApiKey] = useState("");
  const [workflows, setWorkflows] = useState<WorkflowRecord[]>([]);
  const [workflowsLoading, setWorkflowsLoading] = useState(true);
  const [gallery, setGallery] = useState<GalleryItem[]>([]);
  const [galleryLoading, setGalleryLoading] = useState(true);
  const [jobsRefreshSignal, setJobsRefreshSignal] = useState(0);

  // Keep native ComfyUI iframe mounted across tab switches once opened while READY (0ms switch, preserves unsaved nodes!)
  const [comfyMounted, setComfyMounted] = useState(false);
  useEffect(() => {
    if (view === "comfy" && runner?.state === "READY") {
      setComfyMounted(true);
    } else if (runner?.state === "COLD" || runner?.state === "RELEASING") {
      setComfyMounted(false);
    }
  }, [view, runner?.state]);

  // Auth & settings metadata
  const [drive, setDrive] = useState<DriveState>({ connected: false, authorizing: false, error: "" });
  const [desktopInfo, setDesktopInfo] = useState<DesktopInfo | null>(null);
  const [defaultGpu, setDefaultGpu] = useState("T4");
  const [rememberWakeGpu, setRememberWakeGpu] = useState(false);
  const [defaultIdleMinutes, setDefaultIdleMinutes] = useState(15);

  // Drawers & Modals
  const [computeOpen, setComputeOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [terminalOpen, setTerminalOpen] = useState(false);
  const [apiKeysOpen, setApiKeysOpen] = useState(false);
  const [apiModalWf, setApiModalWf] = useState<WorkflowRecord | null>(null);
  const [saveDraft, setSaveDraft] = useState<WorkflowDraft | null>(null);
  const [inspectTarget, setInspectTarget] = useState<InspectTarget | null>(null);
  const [wakeModal, setWakeModal] = useState<{ open: boolean; reason: string }>({
    open: false,
    reason: "",
  });
  const [wakeBusy, setWakeBusy] = useState(false);
  const [lightbox, setLightbox] = useState<{ items: GalleryItem[]; index: number } | null>(null);
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);

  // Advanced Colab Ops overlay (tucked behind ComputeDrawer)
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [advTab, setAdvTab] = useState<TabId>("launcher");
  const [presets, setPresets] = useState<Preset[]>([]);
  const [instances, setInstances] = useState<ColabInstance[]>([]);
  const [activeId, setActiveId] = useState("");
  const [launcherPresetId, setLauncherPresetId] = useState<string | undefined>(undefined);
  const [watchdog, setWatchdog] = useState<WatchdogStatus | null>(null);

  const [toast, setToast] = useState<{ msg: string; type: "ok" | "err" } | null>(null);
  const showToast = useCallback((msg: string, type: "ok" | "err" = "ok") => {
    setToast({ msg, type });
    window.setTimeout(
      () => setToast((prev) => (prev?.msg === msg ? null : prev)),
      type === "err" ? 6500 : 3800,
    );
  }, []);

  const refreshWorkflows = useCallback(async () => {
    setWorkflowsLoading(true);
    try {
      setWorkflows(await hubApi.listWorkflows());
    } catch (e) {
      showToast(e instanceof Error ? e.message : "加载工作流库失败", "err");
    } finally {
      setWorkflowsLoading(false);
    }
  }, [showToast]);

  const refreshGateway = useCallback(async () => {
    try {
      setGateway(await hubApi.gatewayStatus());
    } catch {
      // ignore offline
    }
  }, []);

  const refreshGallery = useCallback(async () => {
    setGalleryLoading(true);
    try {
      setGallery(await hubApi.listGallery({ limit: 200 }));
    } catch {
      // ignore offline
    } finally {
      setGalleryLoading(false);
    }
  }, []);

  const refreshInstances = useCallback(async () => {
    try {
      const res = await api.listInstances();
      setInstances(res.items);
      if (res.items.length > 0) {
        setActiveId((prev) => {
          if (prev && res.items.some((i) => i.id === prev)) return prev;
          return (res.items.find((i) => i.status === "online") || res.items[0]).id;
        });
      }
    } catch {
      // ignore
    }
  }, []);

  const refreshSettingsSummary = useCallback(async () => {
    try {
      const res = await api.getSettings();
      const gpu = res.items.default_gpu_tier?.value;
      if (gpu) setDefaultGpu(gpu.toUpperCase());
      setRememberWakeGpu(res.items.remember_wake_gpu?.value === "1");
      const mins = Number(res.items.default_idle_minutes?.value || "15");
      if (Number.isFinite(mins) && mins > 0) setDefaultIdleMinutes(mins);
    } catch {
      // ignore
    }
  }, []);

  const refreshAuthFast = useCallback(async () => {
    api
      .getDesktopInfo()
      .then((info) => setDesktopInfo(info))
      .catch(() => {});
    hubApi
      .driveStatus()
      .then((d) => setDrive(d))
      .catch(() => {});
  }, []);

  const refreshPresets = useCallback(async () => {
    try {
      const res = await api.listPresets();
      setPresets(res.items);
    } catch {
      // ignore
    }
  }, []);

  const refreshWatchdog = useCallback(async () => {
    try {
      setWatchdog(await api.getWatchdogStatus());
    } catch {
      // ignore
    }
  }, []);

  // Fast offline boot (zero remote Google calls blocking mount!)
  useEffect(() => {
    void refreshWorkflows();
    void refreshGateway();
    void refreshGallery();
    void refreshInstances();
    void refreshSettingsSummary();
    void refreshAuthFast();
    hubApi
      .runnerStatus()
      .then((st) => setRunner(st))
      .catch(() => {});
  }, [
    refreshWorkflows,
    refreshGateway,
    refreshGallery,
    refreshInstances,
    refreshSettingsSummary,
    refreshAuthFast,
  ]);

  // Poll gateway status rapidly while public tunnel is downloading/starting
  useEffect(() => {
    const ts = gateway?.tunnel?.state;
    if (ts !== "starting" && ts !== "downloading") return;
    const timer = window.setInterval(() => {
      if (!document.hidden) void refreshGateway();
    }, 1500);
    return () => clearInterval(timer);
  }, [gateway?.tunnel?.state, refreshGateway]);

  useEffect(() => {
    if (advancedOpen) {
      void refreshPresets();
      void refreshWatchdog();
      void refreshInstances();
    }
  }, [advancedOpen, refreshPresets, refreshWatchdog, refreshInstances]);

  // Live SSE runner status subscription with graceful fallback polling
  useEffect(() => {
    let es: EventSource | null = null;
    let fallbackTimer: number | null = null;
    let closed = false;

    const startFallback = () => {
      if (fallbackTimer !== null) return;
      fallbackTimer = window.setInterval(() => {
        if (document.hidden || closed) return;
        hubApi
          .runnerStatus()
          .then((st) => setRunner(st))
          .catch(() => {});
      }, 4500);
    };

    try {
      es = new EventSource("/api/runner/events");
      es.onmessage = (evt) => {
        try {
          const st = JSON.parse(evt.data) as RunnerStatus;
          setRunner(st);
          if (st.instance_id) setActiveId(st.instance_id);
        } catch {
          // ignore
        }
      };
      es.onerror = () => {
        startFallback();
      };
    } catch {
      startFallback();
    }

    return () => {
      closed = true;
      es?.close();
      if (fallbackTimer !== null) window.clearInterval(fallbackTimer);
    };
  }, []);

  // Wake & Release
  const triggerWake = async (opts: {
    gpu_type: string;
    remember_choice: boolean;
    use_drive_snapshot: boolean;
  }) => {
    setWakeBusy(true);
    try {
      const st = await hubApi.wakeRunner(opts);
      setRunner(st);
      if (opts.remember_choice) {
        setDefaultGpu(opts.gpu_type);
        setRememberWakeGpu(true);
      }
      setWakeModal({ open: false, reason: "" });
      showToast(`已开始后台静默唤醒 ${opts.gpu_type} GPU`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "唤醒算力失败", "err");
    } finally {
      setWakeBusy(false);
    }
  };

  const requestWake = (reason = "即将向 Google Colab 申请云端 GPU 并启动 ComfyUI", forceDialog = false) => {
    if (runner?.state === "READY" || runner?.busy) return;
    if (rememberWakeGpu && !forceDialog) {
      void triggerWake({ gpu_type: defaultGpu, remember_choice: true, use_drive_snapshot: true });
      return;
    }
    setWakeModal({ open: true, reason });
  };

  const requestRelease = () => {
    setConfirmState({
      title: "立即释放云端 GPU？",
      description:
        "释放后将终止当前 Colab 计费实例并断开本地 :8188 反代。\n已生成的作品保存在本地离线作品库中；如需保留新装插件，请先在算力抽屉保存 Drive 环境快照。",
      confirmLabel: "确认释放 GPU",
      tone: "danger",
      onConfirm: async () => {
        await hubApi.releaseRunner();
        setRunner(await hubApi.runnerStatus());
        await refreshInstances();
        showToast("云端 GPU 已释放，已恢复离线零费用状态");
      },
    });
  };

  // Gateway controls
  const handleToggleAutoWake = async (next: boolean) => {
    try {
      const gw = await hubApi.updateGatewayConfig({ comfy_auto_wake: next });
      setGateway(gw);
      showToast(next ? "已开启 :8188 POST /prompt 自动懒唤醒" : "已关闭 :8188 自动懒唤醒");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "更新失败", "err");
    }
  };

  const handleToggleLan = async (next: boolean) => {
    if (next && (gateway?.keys_count || 0) === 0) {
      setApiKeysOpen(true);
      showToast("开启局域网网关前，建议先创建一个 Bearer API Key", "err");
      return;
    }
    try {
      const gw = await hubApi.updateGatewayConfig({ api_bind_lan: next });
      setGateway(gw);
      showToast(next ? `独立网关已监听局域网 (${gw.lan_url || gw.v1_local_url})` : "独立网关已切回仅本机 127.0.0.1");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "切换失败", "err");
    }
  };

  const handleTogglePublicTunnel = async () => {
    const ts = gateway?.tunnel?.state || "stopped";
    if (ts === "running" || ts === "starting" || ts === "downloading") {
      setTunnelBusy(true);
      try {
        setGateway(await hubApi.stopPublicTunnel());
        showToast("公网 HTTPS 隧道已关闭");
      } catch (e) {
        showToast(e instanceof Error ? e.message : "关闭失败", "err");
      } finally {
        setTunnelBusy(false);
      }
      return;
    }
    if ((gateway?.keys_count || 0) === 0) {
      setApiKeysOpen(true);
      showToast("为确保安全，开启公网隧道前请先生成至少 1 个 API Key", "err");
      return;
    }
    setTunnelBusy(true);
    try {
      const gw = await hubApi.startPublicTunnel();
      setGateway(gw);
      showToast("正在启动公网 HTTPS 隧道（仅暴露带鉴权的 /v1/*）");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "开启公网隧道失败", "err");
    } finally {
      setTunnelBusy(false);
    }
  };

  // Workflow handlers
  const openWorkflowInComfy = async (wf: WorkflowRecord) => {
    try {
      const full = wf.workflow ? wf : await hubApi.getWorkflow(wf.id);
      if (full.workflow && Object.keys(full.workflow).length > 0) {
        setPendingWorkflow({ title: full.name, workflow: full.workflow });
      }
      setView("comfy");
      if (runner?.state !== "READY" && !runner?.busy) {
        requestWake(`在 ComfyUI 中打开「${full.name}」需要启动云端算力`);
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : "加载工作流失败", "err");
    }
  };

  const openGalleryInComfy = async (item: GalleryItem) => {
    try {
      const full = await hubApi.getGalleryItem(item.id, true);
      if (!full.workflow) {
        showToast("该作品不含可编辑的 ComfyUI workflow 元数据", "err");
        return;
      }
      setPendingWorkflow({ title: full.app_name || full.filename, workflow: full.workflow });
      setView("comfy");
      if (runner?.state !== "READY" && !runner?.busy) {
        requestWake("送回 ComfyUI 编辑需要先启动云端算力");
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : "读取作品工作流失败", "err");
    }
  };

  const saveGalleryAsWorkflow = async (item: GalleryItem) => {
    try {
      const full = await hubApi.getGalleryItem(item.id, true);
      if (!full.prompt) {
        showToast("该作品不含 API prompt 元数据，请先送回 ComfyUI 后点击「存为 API 工作流」", "err");
        return;
      }
      const baseName = (full.app_name || full.filename.replace(/\.[^.]+$/, "") || "gallery-workflow").slice(0, 60);
      setSaveDraft({
        name: baseName,
        slug: slugify(baseName, "png-workflow"),
        category: full.kind === "video" ? "图生视频" : "文生图",
        description: full.prompt_summary ? `源自作品：${full.prompt_summary.slice(0, 80)}` : "",
        gpu_tier: "T4 / L4",
        cover_url: full.kind === "image" ? full.url : "",
        deps: { nodes: [], models: [] },
        workflow: full.workflow || {},
        prompt: full.prompt,
      });
    } catch (e) {
      showToast(e instanceof Error ? e.message : "解析作品元数据失败", "err");
    }
  };

  const handleImportWorkflowFile = async (file: File) => {
    try {
      const res = await hubApi.importWorkflowFile(file, false);
      setSaveDraft(res.draft);
      const labels = {
        bundle: "工作流包",
        api_prompt: "ComfyUI API Prompt JSON",
        ui_workflow: "ComfyUI 画布 Workflow JSON",
        png: "PNG 内嵌工作流",
      };
      showToast(`已解析 ${labels[res.source_kind]}，确认名称与 slug 后保存`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "导入失败", "err");
    }
  };

  const handleEditWorkflow = async (wf: WorkflowRecord) => {
    try {
      const full = await hubApi.getWorkflow(wf.id);
      setSaveDraft({
        id: full.id,
        slug: full.slug,
        name: full.name,
        category: full.category,
        description: full.description,
        gpu_tier: full.gpu_tier,
        cover_url: full.cover_url,
        deps: full.deps,
        workflow: full.workflow || {},
        prompt: full.prompt || {},
        override_fields: full.override_fields,
      });
    } catch (e) {
      showToast(e instanceof Error ? e.message : "读取工作流失败", "err");
    }
  };

  const handleCloneWorkflow = async (wf: WorkflowRecord) => {
    try {
      const cloned = await hubApi.cloneWorkflow(wf.id);
      await refreshWorkflows();
      showToast(`已复制为「${cloned.name}」(${cloned.slug})`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "复制失败", "err");
    }
  };

  const handleDeleteWorkflow = (wf: WorkflowRecord) => {
    setConfirmState({
      title: `删除工作流「${wf.name}」？`,
      description: `删除后 /v1/workflows/${wf.slug}/run 将失效（已生成的作品仍保留在离线作品库中）。`,
      confirmLabel: "删除工作流",
      tone: "danger",
      onConfirm: async () => {
        await hubApi.deleteWorkflow(wf.id);
        await refreshWorkflows();
        showToast(`已删除「${wf.name}」`);
      },
    });
  };

  const handleToggleFavorite = async (item: GalleryItem) => {
    try {
      const updated = await hubApi.toggleFavorite(item.id, !item.favorite);
      setGallery((prev) => prev.map((it) => (it.id === item.id ? updated : it)));
      setLightbox((prev) =>
        prev
          ? { ...prev, items: prev.items.map((it) => (it.id === item.id ? updated : it)) }
          : null,
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : "操作失败", "err");
    }
  };

  const handleDeleteGalleryItem = (item: GalleryItem) => {
    setConfirmState({
      title: "删除该作品？",
      description: `将从离线作品库删除「${item.filename}」（如无其他记录引用，将同时释放本地磁盘文件）。`,
      confirmLabel: "确认删除",
      tone: "danger",
      onConfirm: async () => {
        await hubApi.deleteGalleryItem(item.id);
        setGallery((prev) => prev.filter((it) => it.id !== item.id));
        showToast("已删除作品");
      },
    });
  };

  const handleGcGallery = async () => {
    try {
      const res = await hubApi.gcGallery();
      showToast(
        res.removed_count === 0
          ? "本地作品库很干净，没有孤立缓存文件"
          : `已清理 ${res.removed_count} 个孤立文件，释放 ${(res.freed_bytes / (1024 * 1024)).toFixed(1)} MB`,
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : "清理失败", "err");
    }
  };

  const handleImportGalleryFile = async (file: File) => {
    try {
      const saved = await hubApi.importGalleryFile(file);
      setGallery((prev) => [saved, ...prev]);
      showToast(
        saved.has_workflow
          ? `已导入「${saved.filename}」（已自动提取内嵌 ComfyUI 工作流）`
          : `已导入「${saved.filename}」`,
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : "导入媒体失败", "err");
    }
  };

  const activeInstance = instances.find((i) => i.id === (runner?.instance_id || activeId)) || null;
  const runnerState = runner?.state || "COLD";
  const inFullBleedComfy = view === "comfy" && runnerState === "READY" && !advancedOpen;
  const colabAuthed = Boolean(desktopInfo?.has_token);
  const authReadyCount = (colabAuthed ? 1 : 0) + (drive.connected ? 1 : 0);
  const publicLive = gateway?.tunnel?.state === "running";

  const advNavItems: { id: TabId; label: string; icon: React.ReactNode }[] = [
    { id: "launcher", label: "连接与 .ipynb", icon: <Rocket className="h-3.5 w-3.5" /> },
    { id: "dashboard", label: "运维总览", icon: <Activity className="h-3.5 w-3.5" /> },
    { id: "presets", label: "预设与商店", icon: <Layers className="h-3.5 w-3.5" /> },
    { id: "downloads", label: "下载与模型", icon: <Download className="h-3.5 w-3.5" /> },
    { id: "llama", label: "llama.cpp", icon: <Bot className="h-3.5 w-3.5" /> },
    { id: "settings", label: "设置与看门狗", icon: <SettingsIcon className="h-3.5 w-3.5" /> },
  ];

  return (
    <div className={inFullBleedComfy ? "h-[100dvh] overflow-hidden" : "cs-shell"}>
      {/* Global 56px Top Navigation */}
      {!inFullBleedComfy && !advancedOpen && (
        <header className="hub-topbar">
          <div className="mx-auto flex h-full max-w-[1440px] items-center justify-between gap-3 px-5">
            <div className="flex min-w-0 items-center gap-4">
              <button
                onClick={() => setView("home")}
                className="flex shrink-0 items-center gap-2.5 text-left"
              >
                <span className="brand-mark">
                  <Aperture className="h-4.5 w-4.5" />
                </span>
                <span className="text-[1.05rem] font-extrabold text-[var(--text-primary)]">
                  Colab<span className="font-normal text-[var(--text-secondary)]">Studio</span>
                </span>
              </button>

              <nav aria-label="主导航" className="flex items-center gap-1">
                <button
                  onClick={() => setView("home")}
                  className={`hub-nav-pill ${view === "home" ? "active" : ""}`}
                >
                  <LayoutGrid className="h-3.5 w-3.5" />
                  工作流 & API
                  {publicLive && (
                    <Globe className="h-3 w-3 text-[var(--brand)]" aria-label="公网隧道在线" />
                  )}
                </button>
                <button
                  onClick={() => setView("comfy")}
                  className={`hub-nav-pill ${view === "comfy" ? "active" : ""}`}
                >
                  <Workflow className="h-3.5 w-3.5" />
                  ComfyUI
                  {runnerState === "READY" && (
                    <span className="h-2 w-2 rounded-full bg-[var(--brand)]" />
                  )}
                  {runner?.busy && (
                    <span className="h-2 w-2 rounded-full bg-[var(--warn)] cs-dot-pulse" />
                  )}
                </button>
                <button
                  onClick={() => {
                    setView("gallery");
                    void refreshGallery();
                  }}
                  className={`hub-nav-pill ${view === "gallery" ? "active" : ""}`}
                >
                  <FolderHeart className="h-3.5 w-3.5" />
                  作品库
                  {gallery.length > 0 && (
                    <span className="rounded-full bg-[var(--bg-well)] px-1.5 py-0 font-mono text-[10px] text-[var(--text-secondary)] tabular-nums">
                      {gallery.length}
                    </span>
                  )}
                </button>
              </nav>
            </div>

            <div className="flex shrink-0 items-center gap-2">
              <button
                onClick={() => setComputeOpen(true)}
                title="查看后台 Colab GPU 状态、Drive 环境快照与高级控制台"
                className={`inline-flex h-[34px] items-center gap-2 rounded-full border px-3 text-xs font-semibold transition tabular-nums ${
                  runnerState === "READY"
                    ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                    : runnerState === "ERROR"
                      ? "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]"
                      : runner?.busy
                        ? "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]"
                        : "border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--brand-border)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    runnerState === "READY"
                      ? "bg-[var(--brand)]"
                      : runnerState === "ERROR"
                        ? "bg-[var(--danger)]"
                        : runner?.busy
                          ? "bg-[var(--warn)] cs-dot-pulse"
                          : "bg-[var(--text-muted)]"
                  }`}
                />
                <Cpu className="hidden h-3.5 w-3.5 sm:inline" />
                <span className="max-w-[140px] truncate">
                  {runnerState === "READY"
                    ? runner?.gpu?.name?.replace(/^Tesla |^NVIDIA /i, "") || runner?.gpu_tier || "GPU 就绪"
                    : runner?.busy
                      ? `${stageBadgeText(runnerState)} ${runner.progress}%`
                      : "算力待命"}
                </span>
                {runnerState === "READY" && runner?.watchdog?.running && (
                  <ShieldCheck className="hidden h-3.5 w-3.5 md:inline" />
                )}
              </button>

              <button
                onClick={() => setAuthOpen(true)}
                title="管理 Google Colab 与 Google Drive 授权"
                className={`inline-flex h-[34px] items-center gap-1.5 rounded-full border px-3 text-xs font-semibold transition ${
                  authReadyCount === 2
                    ? "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--brand-border)] hover:text-[var(--text-primary)]"
                    : "border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)] hover:opacity-90"
                }`}
              >
                <Cloud className="h-3.5 w-3.5" />
                <span className="hidden md:inline">
                  {authReadyCount === 2 ? "Google 已连" : authReadyCount === 1 ? "授权 1/2" : "连接 Google"}
                </span>
              </button>

              <button
                onClick={toggleTheme}
                title={theme === "light" ? "切换暗色主题 (Obsidian Atelier)" : "切换浅色主题 (Atelier Paper)"}
                aria-label="切换主题"
                className="theme-btn"
              >
                {theme === "light" ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
              </button>
            </div>
          </div>
        </header>
      )}

      {/* Advanced Colab Ops Overlay */}
      {advancedOpen ? (
        <div className="min-h-[100dvh] pb-16">
          <header className="sticky top-0 z-40 border-b border-[var(--border-subtle)] bg-[var(--bg-header)] backdrop-blur-md">
            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2 px-5 py-3">
              <div className="flex items-center gap-3">
                <button
                  onClick={() => setAdvancedOpen(false)}
                  className="cs-btn-primary px-3 py-1.5 text-xs"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  返回主界面
                </button>
                <span className="text-sm font-bold text-[var(--text-primary)]">高级控制台</span>
                <span className="cs-badge font-mono text-[10px]">colab-runner 运维</span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setTerminalOpen(true)}
                  className="cs-btn-secondary px-3 py-1.5 text-xs"
                >
                  <Terminal className="h-3.5 w-3.5" />
                  日志 / 终端
                </button>
                <button onClick={toggleTheme} aria-label="切换主题" className="theme-btn">
                  {theme === "light" ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
                </button>
              </div>
            </div>
            <div className="mx-auto flex max-w-[1440px] gap-1 overflow-x-auto px-5 pb-2.5">
              {advNavItems.map((it) => (
                <button
                  key={it.id}
                  onClick={() => setAdvTab(it.id)}
                  className={`hub-nav-pill ${advTab === it.id ? "active" : ""}`}
                >
                  {it.icon}
                  {it.label}
                </button>
              ))}
            </div>
          </header>

          <main className="mx-auto max-w-[1440px] px-5 py-6">
            <Suspense
              fallback={
                <div className="flex items-center justify-center gap-2 py-20 text-sm text-[var(--text-muted)]">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  正在加载控制台模块…
                </div>
              }
            >
              {advTab === "dashboard" && (
                <Dashboard
                  instances={instances}
                  activeInstance={activeInstance}
                  presets={presets}
                  defaultIdleMinutes={defaultIdleMinutes}
                  onSelectInstance={setActiveId}
                  onRefreshInstances={refreshInstances}
                  onWatchdogUpdated={refreshWatchdog}
                  onNavigate={(t) => setAdvTab(t)}
                  onToast={showToast}
                />
              )}
              {advTab === "launcher" && (
                <Launcher
                  presets={presets}
                  initialPresetId={launcherPresetId}
                  onConnected={async (newId) => {
                    await refreshInstances();
                    setActiveId(newId);
                    try {
                      setRunner(await hubApi.attachInstance(newId));
                    } catch {
                      // ignore
                    }
                    setAdvancedOpen(false);
                    setView("comfy");
                    showToast("已接管实例，正在为你准备 ComfyUI 工作台！");
                  }}
                  onToast={showToast}
                />
              )}
              {advTab === "presets" && (
                <Presets
                  presets={presets}
                  activeInstance={activeInstance}
                  onRefreshPresets={refreshPresets}
                  onGoLauncher={(pid) => {
                    setLauncherPresetId(pid);
                    setAdvTab("launcher");
                  }}
                  onToast={showToast}
                />
              )}
              {advTab === "downloads" && (
                <Downloads activeInstance={activeInstance} onToast={showToast} />
              )}
              {advTab === "llama" && (
                <LlamaPanel
                  activeInstance={activeInstance}
                  defaultIdleMinutes={defaultIdleMinutes}
                  onRefreshInstances={refreshInstances}
                  onWatchdogUpdated={refreshWatchdog}
                  onToast={showToast}
                />
              )}
              {advTab === "settings" && (
                <Settings
                  activeInstance={activeInstance}
                  onWatchdogUpdated={refreshWatchdog}
                  onSettingsSaved={refreshSettingsSummary}
                  onToast={showToast}
                />
              )}
            </Suspense>
          </main>
        </div>
      ) : (
        <main>
          {view === "home" && (
            <WorkflowsPage
              workflows={workflows}
              loading={workflowsLoading}
              runner={runner}
              gateway={gateway}
              galleryCount={gallery.length}
              jobsRefreshSignal={jobsRefreshSignal}
              tunnelBusy={tunnelBusy}
              onGalleryUpdated={() => {
                void refreshGallery();
                void refreshWorkflows();
              }}
              onOpenInComfy={(wf) => void openWorkflowInComfy(wf)}
              onOpenBlankComfy={() => {
                setView("comfy");
                if (runnerState !== "READY" && !runner?.busy) {
                  requestWake("打开原生 ComfyUI 工作台需要启动云端 Colab GPU");
                }
              }}
              onOpenApiModal={(wf) => setApiModalWf(wf)}
              onInspectWorkflow={(wf) =>
                setInspectTarget({ title: `依赖体检 · ${wf.name}`, workflowId: wf.id })
              }
              onEditWorkflow={(wf) => void handleEditWorkflow(wf)}
              onCloneWorkflow={(wf) => void handleCloneWorkflow(wf)}
              onDeleteWorkflow={handleDeleteWorkflow}
              onExportWorkflow={(wf, fmt) => {
                window.location.href = hubApi.exportWorkflowUrl(wf.id, fmt);
              }}
              onImportFile={(f) => void handleImportWorkflowFile(f)}
              onRequestWake={() => requestWake("提前在后台预热 Colab GPU 与 Drive 环境快照", true)}
              onOpenApiKeys={() => setApiKeysOpen(true)}
              onToggleAutoWake={(next) => void handleToggleAutoWake(next)}
              onToggleLan={(next) => void handleToggleLan(next)}
              onTogglePublicTunnel={() => void handleTogglePublicTunnel()}
              onToast={showToast}
            />
          )}

          {(view === "comfy" || comfyMounted) && (
            <div hidden={view !== "comfy"}>
              <ComfyWorkspace
                runner={runner}
                pendingWorkflow={pendingWorkflow}
                onConsumePendingWorkflow={() => setPendingWorkflow(null)}
                theme={theme}
                onToggleTheme={toggleTheme}
                onNavigate={(next) => {
                  setView(next);
                  if (next === "gallery") void refreshGallery();
                }}
                onOpenComputeDrawer={() => setComputeOpen(true)}
                onOpenNotebookMode={() => {
                  setAdvTab("launcher");
                  setAdvancedOpen(true);
                }}
                onOpenTerminal={() => setTerminalOpen(true)}
                onRequestWake={() => requestWake("启动云端 GPU 并挂载本地 :8188 原生 ComfyUI", true)}
                onRequestRelease={requestRelease}
                onSaveGraphAsWorkflow={({ title, workflow, prompt }) =>
                  setSaveDraft({
                    name: title,
                    slug: slugify(title, "my-workflow"),
                    category: "文生图",
                    description: "从原生 ComfyUI 画布保存",
                    gpu_tier: "T4 / L4",
                    deps: { nodes: [], models: [] },
                    workflow,
                    prompt,
                  })
                }
                onInspectGraph={({ title, workflow, prompt }) =>
                  setInspectTarget({ title: `画布依赖体检 · ${title}`, workflow, prompt })
                }
                onToast={showToast}
              />
            </div>
          )}

          {view === "gallery" && (
            <Gallery
              items={gallery}
              loading={galleryLoading}
              onRefresh={() => void refreshGallery()}
              onImportFile={(f) => void handleImportGalleryFile(f)}
              onToggleFavorite={(it) => void handleToggleFavorite(it)}
              onDeleteItem={handleDeleteGalleryItem}
              onGc={() => void handleGcGallery()}
              onOpenInComfy={(it) => void openGalleryInComfy(it)}
              onSaveAsWorkflow={(it) => void saveGalleryAsWorkflow(it)}
              onPreview={(items, index) => setLightbox({ items, index })}
            />
          )}
        </main>
      )}

      {/* Drawers & Modals */}
      <ComputeDrawer
        open={computeOpen}
        runner={runner}
        instances={instances}
        onClose={() => setComputeOpen(false)}
        onRequestWake={() => requestWake("选择要唤醒的 Colab GPU 规格", true)}
        onRequestRelease={() => {
          setComputeOpen(false);
          requestRelease();
        }}
        onAttachInstance={async (instId) => {
          try {
            setRunner(await hubApi.attachInstance(instId));
            setComputeOpen(false);
            showToast("已切换挂载实例至本地 :8188 反代");
          } catch (e) {
            showToast(e instanceof Error ? e.message : "切换失败", "err");
          }
        }}
        onOpenAuth={() => setAuthOpen(true)}
        onOpenAdvancedTab={(t) => {
          setAdvTab(t);
          setAdvancedOpen(true);
        }}
        onOpenTerminal={() => {
          setComputeOpen(false);
          setTerminalOpen(true);
        }}
        onToast={showToast}
      />

      <GoogleAuthModal
        open={authOpen}
        onClose={() => {
          setAuthOpen(false);
          void refreshAuthFast();
        }}
        drive={drive}
        onDriveUpdated={setDrive}
        onToast={showToast}
      />

      <WakeConfirmModal
        open={wakeModal.open}
        defaultGpu={defaultGpu}
        reason={wakeModal.reason}
        busy={wakeBusy}
        onConfirm={(opts) => void triggerWake(opts)}
        onOpenNotebookMode={() => {
          setAdvTab("launcher");
          setAdvancedOpen(true);
        }}
        onOpenAuth={() => setAuthOpen(true)}
        onClose={() => setWakeModal({ open: false, reason: "" })}
      />

      <SaveWorkflowModal
        open={Boolean(saveDraft)}
        initialDraft={saveDraft}
        onSaved={(saved) => {
          void refreshWorkflows();
          if (apiModalWf?.id === saved.id) setApiModalWf(saved);
        }}
        onToast={showToast}
        onClose={() => setSaveDraft(null)}
      />

      <ApiKeysModal
        open={apiKeysOpen}
        gateway={gateway}
        onGatewayUpdated={setGateway}
        onKeyCreated={(rawKey) => setSessionApiKey(rawKey)}
        onToast={showToast}
        onClose={() => setApiKeysOpen(false)}
      />

      <WorkflowApiModal
        open={Boolean(apiModalWf)}
        workflow={apiModalWf}
        gateway={gateway}
        sessionApiKey={sessionApiKey}
        onOpenApiKeys={() => setApiKeysOpen(true)}
        onGalleryUpdated={() => {
          void refreshGallery();
          void refreshWorkflows();
          setJobsRefreshSignal((n) => n + 1);
        }}
        onJobSubmitted={() => setJobsRefreshSignal((n) => n + 1)}
        onToast={showToast}
        onClose={() => setApiModalWf(null)}
      />

      <DepCheckModal
        open={Boolean(inspectTarget)}
        title={inspectTarget?.title}
        workflowId={inspectTarget?.workflowId}
        prompt={inspectTarget?.prompt}
        workflow={inspectTarget?.workflow}
        declaredDeps={inspectTarget?.declaredDeps}
        runnerReady={runnerState === "READY"}
        onRequestWake={() => {
          setInspectTarget(null);
          requestWake("安装缺失节点或模型需要先唤醒云端 GPU", true);
        }}
        onToast={showToast}
        onClose={() => setInspectTarget(null)}
      />

      {lightbox && (
        <MediaLightbox
          items={lightbox.items}
          index={lightbox.index}
          onClose={() => setLightbox(null)}
          onIndexChange={(idx) => setLightbox((prev) => (prev ? { ...prev, index: idx } : null))}
          onToggleFavorite={(it) => void handleToggleFavorite(it)}
          onOpenInComfy={(it) => void openGalleryInComfy(it)}
          onSaveAsWorkflow={(it) => void saveGalleryAsWorkflow(it)}
        />
      )}

      <TerminalDrawer
        open={terminalOpen}
        onClose={() => setTerminalOpen(false)}
        activeInstance={activeInstance}
      />

      <ConfirmDialog
        open={Boolean(confirmState)}
        title={confirmState?.title || ""}
        description={confirmState?.description || ""}
        confirmLabel={confirmState?.confirmLabel || "确认"}
        tone={confirmState?.tone || "danger"}
        busy={confirmBusy}
        onCancel={() => setConfirmState(null)}
        onConfirm={async () => {
          if (!confirmState) return;
          setConfirmBusy(true);
          try {
            await confirmState.onConfirm();
            setConfirmState(null);
          } catch (e) {
            showToast(e instanceof Error ? e.message : "操作失败", "err");
          } finally {
            setConfirmBusy(false);
          }
        }}
      />

      {toast && (
        <div
          role="status"
          className={`fixed right-5 top-16 z-[95] max-w-md rounded-xl border px-4 py-2.5 text-xs font-semibold shadow-[var(--shadow-float)] backdrop-blur-md ${
            toast.type === "err"
              ? "border-[var(--danger-border)] bg-[var(--bg-elevated)] text-[var(--danger)]"
              : "border-[var(--brand-border)] bg-[var(--bg-elevated)] text-[var(--brand)]"
          }`}
        >
          {toast.msg}
        </div>
      )}
    </div>
  );
}

export default App;
