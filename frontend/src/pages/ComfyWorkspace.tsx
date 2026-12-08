import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Aperture,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  ExternalLink,
  FileCode2,
  FolderHeart,
  LayoutGrid,
  Loader2,
  Moon,
  PackageCheck,
  Power,
  RefreshCw,
  Save,
  ShieldCheck,
  Sun,
  Terminal,
  Zap,
} from "lucide-react";
import type { RunnerStatus } from "../hub/api";
import { formatDuration, stageBadgeText, stageIndex, WAKE_STEPS } from "../hub/helpers";
import type { ThemeMode } from "../theme";

export interface PendingComfyWorkflow {
  title: string;
  workflow: Record<string, unknown>;
}

export interface ComfyWorkspaceProps {
  runner: RunnerStatus | null;
  pendingWorkflow: PendingComfyWorkflow | null;
  onConsumePendingWorkflow: () => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onNavigate: (view: "home" | "gallery") => void;
  onOpenComputeDrawer: () => void;
  onOpenNotebookMode: () => void;
  onOpenTerminal: () => void;
  onRequestWake: () => void;
  onRequestRelease: () => void;
  onSaveGraphAsWorkflow: (payload: {
    title: string;
    workflow: Record<string, unknown>;
    prompt: Record<string, unknown>;
  }) => void;
  onInspectGraph: (payload: {
    title: string;
    workflow: Record<string, unknown>;
    prompt: Record<string, unknown>;
  }) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const ComfyWorkspace: React.FC<ComfyWorkspaceProps> = ({
  runner,
  pendingWorkflow,
  onConsumePendingWorkflow,
  theme,
  onToggleTheme,
  onNavigate,
  onOpenComputeDrawer,
  onOpenNotebookMode,
  onOpenTerminal,
  onRequestWake,
  onRequestRelease,
  onSaveGraphAsWorkflow,
  onInspectGraph,
  onToast,
}) => {
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [iframeKey, setIframeKey] = useState(0);
  const [appReady, setAppReady] = useState(false);
  const [exportingAction, setExportingAction] = useState<"" | "pack" | "inspect">("");
  const [activeTitle, setActiveTitle] = useState("ComfyUI 原生工作台");
  const [logsExpanded, setLogsExpanded] = useState(false);
  const pendingReqRef = useRef<{
    id: string;
    resolve: (data: Record<string, unknown>) => void;
    reject: (err: Error) => void;
    timer: number;
  } | null>(null);

  const state = runner?.state || "COLD";
  const isReady = state === "READY" && Boolean(runner?.proxy?.local_url);
  const proxyUrl = runner?.proxy?.local_url || "http://127.0.0.1:8188";
  const proxyOrigin = (() => {
    try {
      return new URL(proxyUrl).origin;
    } catch {
      return "http://127.0.0.1:8188";
    }
  })();

  const sendBridgeCommand = (type: string, extra?: Record<string, unknown>): Promise<Record<string, unknown>> => {
    const win = iframeRef.current?.contentWindow;
    if (!win) {
      return Promise.reject(new Error("ComfyUI 画布尚未加载"));
    }
    const requestId = `cs-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    return new Promise((resolve, reject) => {
      if (pendingReqRef.current) {
        window.clearTimeout(pendingReqRef.current.timer);
        pendingReqRef.current.reject(new Error("请求被新操作取代"));
      }
      const timer = window.setTimeout(() => {
        if (pendingReqRef.current?.id === requestId) {
          pendingReqRef.current = null;
          reject(new Error("等待 ComfyUI 桥接响应超时，请稍候 2 秒或刷新画布后重试"));
        }
      }, 8000);
      pendingReqRef.current = { id: requestId, resolve, reject, timer };
      win.postMessage({ type, requestId, ...(extra || {}) }, proxyOrigin);
    });
  };

  useEffect(() => {
    const onMessage = (evt: MessageEvent) => {
      if (evt.origin !== proxyOrigin) return;
      const msg = evt.data;
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "CS_APP_READY") {
        setAppReady(true);
        return;
      }
      if (msg.type === "CS_BRIDGE_READY") {
        return;
      }
      const pending = pendingReqRef.current;
      if (pending && msg.requestId === pending.id) {
        window.clearTimeout(pending.timer);
        pendingReqRef.current = null;
        if (msg.ok === false) {
          pending.reject(new Error(String(msg.error || "ComfyUI 返回失败")));
        } else {
          pending.resolve(msg as Record<string, unknown>);
        }
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [proxyOrigin]);

  // Reset appReady state if proxy disconnects or iframe reloads
  useEffect(() => {
    if (!isReady) setAppReady(false);
  }, [isReady, iframeKey]);

  // Push pending workflow from Plaza/Gallery once real ComfyUI app.loadGraphData is actually ready
  useEffect(() => {
    if (!isReady || !appReady || !pendingWorkflow) return;
    let cancelled = false;
    const wf = pendingWorkflow;
    const timer = window.setTimeout(() => {
      sendBridgeCommand("CS_LOAD_WORKFLOW", { workflow: wf.workflow })
        .then(() => {
          if (cancelled) return;
          setActiveTitle(wf.title || "ComfyUI 原生工作台");
          onConsumePendingWorkflow();
          onToast(`已将「${wf.title}」载入 ComfyUI 画布`);
        })
        .catch(() => {
          // Retry softly once more if LiteGraph finishes mounting a second later
          window.setTimeout(() => {
            if (cancelled) return;
            sendBridgeCommand("CS_LOAD_WORKFLOW", { workflow: wf.workflow })
              .then(() => {
                setActiveTitle(wf.title || "ComfyUI 原生工作台");
                onConsumePendingWorkflow();
                onToast(`已将「${wf.title}」载入 ComfyUI 画布`);
              })
              .catch((err) => {
                onConsumePendingWorkflow();
                onToast(`自动载入工作流未完成：${err instanceof Error ? err.message : "请手动拖入"}`, "err");
              });
          }, 2000);
        });
    }, 500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [isReady, appReady, pendingWorkflow]);

  const handleExportAction = async (kind: "pack" | "inspect") => {
    setExportingAction(kind);
    try {
      const res = await sendBridgeCommand("CS_EXPORT_GRAPH");
      const workflow = (res.workflow as Record<string, unknown>) || {};
      const prompt = (res.prompt as Record<string, unknown>) || {};
      const payload = {
        title: activeTitle === "ComfyUI 原生工作台" ? "我的 ComfyUI 工作流" : activeTitle,
        workflow,
        prompt,
      };
      if (kind === "pack") onSaveGraphAsWorkflow(payload);
      else onInspectGraph(payload);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "读取 ComfyUI 当前画布失败", "err");
    } finally {
      setExportingAction("");
    }
  };

  const gpu = runner?.gpu;
  const lp = runner?.proxy?.live_progress;
  const curIdx = stageIndex(state);

  // Full-bleed native ComfyUI view when READY
  if (isReady) {
    return (
      <div className="comfy-stage">
        {/* Ultra-slim 42px unified bar */}
        <header className="comfy-slimbar">
          <div className="flex min-w-0 items-center gap-2">
            <button
              onClick={() => onNavigate("home")}
              title="返回工作流与 API 网关（GPU 保持后台运行）"
              className="flex items-center gap-1.5 rounded-lg px-1.5 py-1 text-xs font-bold text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
            >
              <span className="brand-mark !h-6 !w-6 !rounded-md">
                <Aperture className="h-3.5 w-3.5" />
              </span>
              <span className="hidden sm:inline">ColabStudio</span>
            </button>

            <span className="text-[var(--border-strong)]">/</span>

            <nav className="flex items-center gap-1">
              <button
                onClick={() => onNavigate("home")}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <LayoutGrid className="h-3.5 w-3.5" />
                <span className="hidden md:inline">工作流 & API</span>
              </button>
              <button
                onClick={() => onNavigate("gallery")}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <FolderHeart className="h-3.5 w-3.5" />
                <span className="hidden md:inline">作品库</span>
              </button>
            </nav>

            <span className="hidden truncate rounded-md bg-[var(--bg-well)] px-2 py-0.5 text-xs font-semibold text-[var(--text-primary)] lg:inline max-w-[200px]" title={activeTitle}>
              {activeTitle}
            </span>

            {/* Live telemetry pill (clickable to open ComputeDrawer) */}
            <button
              onClick={onOpenComputeDrawer}
              title="点击展开云端算力与 Drive 快照抽屉"
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--brand-border)] bg-[var(--brand-soft)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--brand)] hover:opacity-90 tabular-nums"
            >
              <span className="h-2 w-2 rounded-full bg-[var(--brand)]" />
              <span className="truncate max-w-[110px]">{gpu?.name?.replace(/^Tesla |^NVIDIA /i, "") || runner?.gpu_tier || "GPU"}</span>
              {gpu?.vram_total_mb ? (
                <span className="hidden font-mono sm:inline">
                  {(gpu.vram_used_mb! / 1024).toFixed(1)}/{(gpu.vram_total_mb / 1024).toFixed(0)}G
                </span>
              ) : null}
              {lp?.executing && lp.max > 0 ? (
                <span className="rounded bg-[var(--brand)] px-1.5 py-0 text-[10px] text-[var(--brand-ink)]">
                  Step {lp.value}/{lp.max}
                </span>
              ) : runner?.uptime_sec ? (
                <span className="hidden font-mono text-[10px] opacity-80 xl:inline">
                  {formatDuration(runner.uptime_sec)}
                </span>
              ) : null}
              {runner?.watchdog?.running && (
                <ShieldCheck className="hidden h-3 w-3 xl:inline" aria-label="看门狗保护中" />
              )}
            </button>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              onClick={() => handleExportAction("inspect")}
              disabled={exportingAction !== ""}
              title="扫描当前画布缺失的自定义节点与模型并一键安装"
              className="cs-btn-secondary h-7 px-2.5 text-[11px]"
            >
              {exportingAction === "inspect" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <PackageCheck className="h-3.5 w-3.5 text-[var(--info)]" />
              )}
              <span className="hidden sm:inline">体检补缺</span>
            </button>

            <button
              onClick={() => handleExportAction("pack")}
              disabled={exportingAction !== ""}
              title="将当前 ComfyUI 画布保存为 API 工作流，立即可通过 /v1/workflows/{slug}/run 调用"
              className="cs-btn-primary h-7 px-2.5 py-0 text-[11px]"
            >
              {exportingAction === "pack" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              存为 API 工作流
            </button>

            <button
              onClick={() => setIframeKey((k) => k + 1)}
              title="重新加载 ComfyUI 界面"
              aria-label="刷新 ComfyUI"
              className="cs-btn-secondary h-7 w-7 p-0"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>

            <a
              href={proxyUrl}
              target="_blank"
              rel="noreferrer"
              title={`在外部浏览器新窗口打开 ${proxyUrl}`}
              className="cs-btn-secondary h-7 px-2 text-[11px]"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              <span className="hidden font-mono lg:inline">:{runner?.proxy?.port || 8188}</span>
            </a>

            <button
              onClick={onOpenTerminal}
              title="查看远端日志与终端"
              aria-label="远端日志"
              className="cs-btn-secondary h-7 w-7 p-0"
            >
              <Terminal className="h-3.5 w-3.5" />
            </button>

            <button
              onClick={onToggleTheme}
              title="切换浅色/暗色外壳"
              aria-label="切换主题"
              className="cs-btn-secondary h-7 w-7 p-0"
            >
              {theme === "light" ? <Moon className="h-3.5 w-3.5" /> : <Sun className="h-3.5 w-3.5" />}
            </button>

            <button
              onClick={onRequestRelease}
              title="立即释放云端 GPU 停止计费"
              className="cs-btn-danger h-7 px-2 text-[11px]"
            >
              <Power className="h-3.5 w-3.5" />
              <span className="hidden md:inline">释放 GPU</span>
            </button>
          </div>
        </header>

        {/* Native ComfyUI root-path proxy iframe */}
        <iframe
          key={iframeKey}
          ref={iframeRef}
          src={proxyUrl}
          title="ComfyUI 原生工作台"
          className="comfy-iframe"
          allow="clipboard-read; clipboard-write"
        />
      </div>
    );
  }

  // Calm 6-stage silent wake view when COLD / waking / ERROR
  return (
    <div className="mx-auto flex max-w-3xl flex-col items-center px-5 pb-16 pt-10">
      <div className="cs-card w-full p-7 sm:p-8">
        <div className="flex flex-col items-start justify-between gap-4 sm:flex-row sm:items-center">
          <div className="flex items-center gap-3.5">
            <span
              className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border ${
                state === "ERROR"
                  ? "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]"
                  : runner?.busy
                    ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                    : "border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--text-secondary)]"
              }`}
            >
              {state === "ERROR" ? (
                <AlertTriangle className="h-6 w-6" />
              ) : runner?.busy ? (
                <Loader2 className="h-6 w-6 animate-spin" />
              ) : (
                <Cpu className="h-6 w-6" />
              )}
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-extrabold text-[var(--text-primary)]">
                  {runner?.busy
                    ? "正在静默准备云端 ComfyUI"
                    : state === "ERROR"
                      ? "云端 ComfyUI 启动遇到问题"
                      : "原生 ComfyUI 工作台"}
                </h1>
                <span
                  className={`cs-badge ${
                    state === "ERROR"
                      ? "cs-badge-danger"
                      : runner?.busy
                        ? "cs-badge-warn"
                        : ""
                  }`}
                >
                  {stageBadgeText(state)}
                </span>
              </div>
              <p className="mt-1 text-xs text-[var(--text-secondary)]">
                {pendingWorkflow
                  ? `就绪后将自动载入工作流「${pendingWorkflow.title}」`
                  : runner?.message || "启动后将通过本地根路径 127.0.0.1:8188 透明接入，100% 兼容第三方插件。"}
              </p>
            </div>
          </div>

          {!runner?.busy && (
            <button onClick={onRequestWake} className="cs-btn-primary shrink-0 px-4 py-2.5 text-sm">
              <Zap className="h-4 w-4" />
              {state === "ERROR" ? "重新唤醒 GPU" : "唤醒云端 GPU"}
            </button>
          )}
        </div>

        {/* Progress bar */}
        {(runner?.busy || state === "ERROR") && (
          <div className="mt-6">
            <div className="mb-1.5 flex items-center justify-between text-xs">
              <span className="font-semibold text-[var(--text-primary)]">{runner?.message}</span>
              <span className="font-mono font-bold text-[var(--brand)] tabular-nums">
                {runner?.progress || 0}%
              </span>
            </div>
            <div className="cs-progress-track h-2.5">
              <div
                className={`h-full rounded-full transition-all duration-500 ${
                  state === "ERROR" ? "bg-[var(--danger)]" : "bg-[var(--brand)]"
                }`}
                style={{ width: `${Math.max(state === "ERROR" ? 100 : 6, runner?.progress || 0)}%` }}
              />
            </div>
          </div>
        )}

        {runner?.error && (
          <div className="mt-4 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] px-4 py-3 text-xs leading-relaxed text-[var(--danger)]">
            {runner.error}
          </div>
        )}

        {/* 6-Stage Stepper */}
        <div className="mt-6 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {WAKE_STEPS.map((step, i) => {
            const done = curIdx > i || state === "READY";
            const active = curIdx === i && runner?.busy;
            return (
              <div
                key={step.id}
                className={`flex items-start gap-3 rounded-xl border px-3.5 py-3 transition ${
                  active
                    ? "border-[var(--brand)] bg-[var(--brand-soft)]"
                    : done
                      ? "border-[var(--brand-border)] bg-[var(--bg-surface)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-surface)] opacity-75"
                }`}
              >
                <span
                  className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full font-mono text-[11px] font-bold ${
                    done
                      ? "bg-[var(--brand)] text-[var(--brand-ink)]"
                      : active
                        ? "border border-[var(--brand)] bg-[var(--bg-elevated)] text-[var(--brand)]"
                        : "bg-[var(--bg-well)] text-[var(--text-muted)]"
                  }`}
                >
                  {done ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : active ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    i + 1
                  )}
                </span>
                <div className="min-w-0">
                  <div className="text-xs font-bold text-[var(--text-primary)]">{step.label}</div>
                  <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">{step.hint}</div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Collapsible mini log */}
        {runner?.logs && runner.logs.length > 0 && (
          <div className="mt-5 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            <button
              type="button"
              onClick={() => setLogsExpanded((v) => !v)}
              className="flex w-full items-center justify-between px-3.5 py-2 text-xs font-semibold text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            >
              <span>后台启动日志（最近 {runner.logs.length} 条）</span>
              {logsExpanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>
            {logsExpanded && (
              <div className="max-h-40 space-y-1 overflow-y-auto border-t border-[var(--border-subtle)] bg-[var(--bg-well)] px-3.5 py-2.5 font-mono text-[11px] text-[var(--text-secondary)]">
                {runner.logs.map((l, idx) => (
                  <div key={idx} className="truncate">
                    <span className="text-[var(--text-muted)]">[{l.stage}]</span> {l.message}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Helpful footer tips */}
        <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] pt-4 text-xs text-[var(--text-secondary)]">
          <div className="flex flex-wrap items-center gap-3">
            <button
              onClick={onOpenNotebookMode}
              className="inline-flex items-center gap-1 font-medium text-[var(--info)] hover:underline"
            >
              <FileCode2 className="h-3.5 w-3.5" />
              改用 .ipynb 笔记本零配置接入
            </button>
            <span className="hidden text-[var(--text-muted)] sm:inline">
              · 外部 Krita / PS 插件可直连 <code className="font-mono">{proxyUrl}</code>
            </span>
          </div>
          {runner?.busy ? (
            <button onClick={() => onNavigate("home")} className="cs-btn-secondary px-3 py-1.5 text-xs">
              等待期间先看工作流与 API
            </button>
          ) : (
            <button onClick={onOpenComputeDrawer} className="cs-btn-secondary px-3 py-1.5 text-xs">
              打开算力与快照抽屉
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
