import React, { useEffect, useState } from "react";
import {
  Activity,
  Bot,
  ChevronRight,
  Cloud,
  Cpu,
  Download,
  ExternalLink,
  FileCode2,
  HardDrive,
  Layers,
  Loader2,
  Power,
  RefreshCw,
  RotateCcw,
  Save,
  Settings as SettingsIcon,
  ShieldCheck,
  Terminal,
  X,
  Zap,
} from "lucide-react";
import { hubApi, type DriveCacheOverview, type RunnerStatus } from "../hub/api";
import { formatDuration, stageBadgeText } from "../hub/helpers";
import type { ColabInstance, TabId } from "../types";

export interface ComputeDrawerProps {
  open: boolean;
  runner: RunnerStatus | null;
  instances: ColabInstance[];
  onClose: () => void;
  onRequestWake: () => void;
  onRequestRelease: () => void;
  onAttachInstance: (instId: string) => void;
  onOpenAuth: () => void;
  onOpenAdvancedTab: (tab: TabId) => void;
  onOpenTerminal: () => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const ComputeDrawer: React.FC<ComputeDrawerProps> = ({
  open,
  runner,
  instances,
  onClose,
  onRequestWake,
  onRequestRelease,
  onAttachInstance,
  onOpenAuth,
  onOpenAdvancedTab,
  onOpenTerminal,
  onToast,
}) => {
  const [cache, setCache] = useState<DriveCacheOverview | null>(null);
  const [cacheLoading, setCacheLoading] = useState(false);
  const [snapBusy, setSnapBusy] = useState<"" | "save" | "restore">("");

  const loadCache = async (forceRefresh = false) => {
    setCacheLoading(true);
    try {
      const ov = await hubApi.cacheOverview(forceRefresh);
      setCache(ov);
    } catch {
      // ignore offline errors
    } finally {
      setCacheLoading(false);
    }
  };

  useEffect(() => {
    if (open) void loadCache(false);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const state = runner?.state || "COLD";
  const gpu = runner?.gpu;
  const vramPct =
    gpu?.vram_total_mb && gpu.vram_used_mb !== undefined
      ? Math.min(100, Math.round((gpu.vram_used_mb / gpu.vram_total_mb) * 100))
      : 0;
  const quota = cache?.quota;
  const quotaPct =
    quota?.limit_gb && quota.usage_gb !== undefined && quota.limit_gb > 0
      ? Math.min(100, Math.round((quota.usage_gb / quota.limit_gb) * 100))
      : 0;
  const onlineInstances = instances.filter((i) => i.status === "online");
  const snapStatus = runner?.drive?.snapshot_status;

  const handleSaveSnapshot = async () => {
    setSnapBusy("save");
    try {
      await hubApi.saveSnapshot();
      onToast("已开始打包 ComfyUI + 插件环境快照并上传至 Google Drive");
      void loadCache(true);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "制作快照失败", "err");
    } finally {
      setSnapBusy("");
    }
  };

  const handleRestoreSnapshot = async () => {
    setSnapBusy("restore");
    try {
      await hubApi.restoreSnapshot();
      onToast("已触发从 Google Drive 恢复匹配的环境快照");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "恢复快照失败", "err");
    } finally {
      setSnapBusy("");
    }
  };

  const advShortcuts: { tab: TabId; label: string; desc: string; icon: React.ReactNode }[] = [
    { tab: "launcher", label: ".ipynb 零配置接入 / 实例", desc: "免费/Pro 笔记本连接码", icon: <FileCode2 className="h-4 w-4" /> },
    { tab: "presets", label: "预设与模型商店", desc: "管理内置/自定义模型清单", icon: <Layers className="h-4 w-4" /> },
    { tab: "downloads", label: "下载队列与模型管理", desc: "aria2c / HF 实时进度", icon: <Download className="h-4 w-4" /> },
    { tab: "settings", label: "设置、密钥与看门狗", desc: "HF Token / 空闲释放时长", icon: <SettingsIcon className="h-4 w-4" /> },
    { tab: "llama", label: "llama.cpp 推理（进阶）", desc: "可选 GGUF 文本模型服务", icon: <Bot className="h-4 w-4" /> },
    { tab: "dashboard", label: "完整运维总览", desc: "底层 Agent 与服务控制", icon: <Activity className="h-4 w-4" /> },
  ];

  return (
    <div
      className="fixed inset-0 z-[75] flex justify-end bg-black/40 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="后台算力与缓存抽屉"
      onClick={onClose}
    >
      <aside
        className="hub-drawer-panel flex h-full w-full max-w-[420px] flex-col border-l border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]">
              <Cpu className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-bold text-[var(--text-primary)]">云端算力与缓存</h2>
              <p className="text-[11px] text-[var(--text-muted)]">Colab 后台静默托管 · 按需计费</p>
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="关闭抽屉"
            className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Scroll body */}
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {/* GPU State Card */}
          <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <span
                    className={`h-2.5 w-2.5 rounded-full ${
                      state === "READY"
                        ? "bg-[var(--brand)] shadow-[0_0_0_3px_var(--brand-soft)]"
                        : state === "ERROR"
                          ? "bg-[var(--danger)]"
                          : runner?.busy
                            ? "bg-[var(--warn)] cs-dot-pulse"
                            : "bg-[var(--text-muted)]"
                    }`}
                  />
                  <span className="text-sm font-bold text-[var(--text-primary)]">
                    {gpu?.name || runner?.gpu_tier || stageBadgeText(state)}
                  </span>
                </div>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  {runner?.message || "云端算力待命中（离线零费用）"}
                </p>
              </div>
              <span
                className={`cs-badge shrink-0 ${
                  state === "READY"
                    ? "cs-badge-brand"
                    : state === "ERROR"
                      ? "cs-badge-danger"
                      : runner?.busy
                        ? "cs-badge-warn"
                        : ""
                }`}
              >
                {stageBadgeText(state)}
              </span>
            </div>

            {runner?.busy && (
              <div className="mt-3">
                <div className="cs-progress-track">
                  <div
                    className="h-full rounded-full bg-[var(--brand)] transition-all duration-300"
                    style={{ width: `${Math.max(6, runner.progress)}%` }}
                  />
                </div>
                <div className="mt-1 flex justify-between font-mono text-[10px] text-[var(--text-muted)] tabular-nums">
                  <span>{state}</span>
                  <span>{runner.progress}%</span>
                </div>
              </div>
            )}

            {gpu && gpu.vram_total_mb ? (
              <div className="mt-3 space-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-[var(--text-secondary)]">显存占用</span>
                  <span className="font-mono font-semibold text-[var(--text-primary)] tabular-nums">
                    {Math.round((gpu.vram_used_mb || 0) / 102.4) / 10} /{" "}
                    {Math.round(gpu.vram_total_mb / 102.4) / 10} GB ({vramPct}%)
                  </span>
                </div>
                <div className="cs-progress-track">
                  <div
                    className="h-full rounded-full bg-[var(--brand)]"
                    style={{ width: `${vramPct}%` }}
                  />
                </div>
                <div className="flex items-center justify-between pt-0.5 text-[11px] text-[var(--text-muted)] tabular-nums">
                  <span>利用率 {Math.round(gpu.utilization_gpu ?? gpu.util_pct ?? 0)}%</span>
                  <span>
                    温度 {gpu.temperature_c !== undefined ? `${Math.round(gpu.temperature_c)}°C` : gpu.temp_c !== undefined ? `${Math.round(gpu.temp_c)}°C` : "--°C"}
                  </span>
                  <span>已运行 {formatDuration(runner?.uptime_sec)}</span>
                </div>
              </div>
            ) : null}

            {/* Proxy & Watchdog meta */}
            <div className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2">
                <div className="text-[var(--text-muted)]">本地 ComfyUI 反代</div>
                <div className="mt-0.5 flex items-center justify-between gap-1 font-mono font-semibold text-[var(--text-primary)]">
                  <span className="truncate">:{runner?.proxy?.port || 8188}</span>
                  {runner?.proxy?.local_url && state === "READY" && (
                    <a
                      href={runner.proxy.local_url}
                      target="_blank"
                      rel="noreferrer"
                      title="在浏览器新窗口打开"
                      className="text-[var(--info)] hover:underline"
                    >
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2">
                <div className="text-[var(--text-muted)]">空闲自动关机</div>
                <div className="mt-0.5 flex items-center gap-1 font-semibold">
                  <ShieldCheck
                    className={`h-3.5 w-3.5 ${
                      runner?.watchdog?.running ? "text-[var(--brand)]" : "text-[var(--text-muted)]"
                    }`}
                  />
                  <span className={runner?.watchdog?.running ? "text-[var(--brand)]" : "text-[var(--text-secondary)]"}>
                    {runner?.watchdog?.running
                      ? `${runner.watchdog.idle_minutes || 15}m 保护中`
                      : "未启动"}
                  </span>
                </div>
              </div>
            </div>

            {runner?.error && (
              <div className="mt-3 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
                {runner.error}
              </div>
            )}

            <div className="mt-3 flex flex-wrap gap-2">
              {!runner?.has_live_gpu ? (
                <button
                  onClick={() => {
                    onClose();
                    onRequestWake();
                  }}
                  className="cs-btn-primary flex-1 px-3 py-2 text-xs"
                >
                  <Zap className="h-3.5 w-3.5" />
                  立即唤醒 GPU
                </button>
              ) : (
                <>
                  <button onClick={onOpenTerminal} className="cs-btn-secondary flex-1 px-3 py-2 text-xs">
                    <Terminal className="h-3.5 w-3.5" />
                    日志 / 终端
                  </button>
                  <button onClick={onRequestRelease} className="cs-btn-danger flex-1 px-3 py-2 text-xs">
                    <Power className="h-3.5 w-3.5" />
                    释放 GPU
                  </button>
                </>
              )}
            </div>
          </section>

          {/* Existing online instances quick-attach (e.g. .ipynb mode) */}
          {onlineInstances.length > 0 && (
            <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5">
              <div className="mb-2 text-xs font-bold text-[var(--text-secondary)]">
                已连接的在线实例 ({onlineInstances.length})
              </div>
              <div className="space-y-1.5">
                {onlineInstances.map((inst) => {
                  const bound = runner?.instance_id === inst.id;
                  return (
                    <div
                      key={inst.id}
                      className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-semibold text-[var(--text-primary)]">{inst.name}</div>
                        <div className="font-mono text-[10px] text-[var(--text-muted)]">
                          {inst.last_metrics?.gpu?.name || inst.mode}
                        </div>
                      </div>
                      {bound ? (
                        <span className="cs-badge cs-badge-brand">当前挂载</span>
                      ) : (
                        <button
                          onClick={() => onAttachInstance(inst.id)}
                          className="cs-btn-secondary px-2.5 py-1 text-[11px]"
                        >
                          切到此实例
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          )}

          {/* Google Drive Snapshot & Model Cache */}
          <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <HardDrive className="h-4 w-4 text-[var(--info)]" />
                <span className="text-xs font-bold text-[var(--text-primary)]">Google Drive 环境缓存</span>
              </div>
              <button
                onClick={() => void loadCache(true)}
                disabled={cacheLoading}
                className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
                title="刷新缓存状态"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${cacheLoading ? "animate-spin" : ""}`} />
              </button>
            </div>

            {cacheLoading && !cache ? (
              <div className="mt-2.5 flex items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2.5 text-xs text-[var(--text-muted)]">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                正在读取 Google Drive 空间配额与快照…
              </div>
            ) : !cache?.connected ? (
              <div className="mt-2.5 flex items-center justify-between gap-2 rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-elevated)] px-3 py-2.5 text-xs">
                <span className="text-[var(--text-secondary)]">未连接 Drive（将自动直连 HF 下载）</span>
                <button
                  onClick={() => {
                    onClose();
                    onOpenAuth();
                  }}
                  className="inline-flex shrink-0 items-center gap-1 font-semibold text-[var(--brand)] hover:underline"
                >
                  <Cloud className="h-3.5 w-3.5" />
                  授权
                </button>
              </div>
            ) : (
              <div className="mt-2.5 space-y-2.5 text-xs">
                {quota && (quota.limit_gb || 0) > 0 && (
                  <div>
                    <div className="mb-1 flex justify-between text-[11px]">
                      <span className="text-[var(--text-secondary)]">可用空间</span>
                      <span
                        className={`font-mono font-semibold tabular-nums ${
                          quota.enough_for_snapshot === false
                            ? "text-[var(--warn)]"
                            : "text-[var(--text-primary)]"
                        }`}
                      >
                        剩余 {quota.free_gb?.toFixed(2) ?? "0"} / {quota.limit_gb?.toFixed(1) ?? "0"} GB
                      </span>
                    </div>
                    <div className="cs-progress-track">
                      <div
                        className={`h-full rounded-full ${
                          quota.enough_for_snapshot === false ? "bg-[var(--warn)]" : "bg-[var(--info)]"
                        }`}
                        style={{ width: `${quotaPct}%` }}
                      />
                    </div>
                    {quota.enough_for_snapshot === false && (
                      <p className="mt-1 text-[10px] text-[var(--warn)]">
                        剩余不足 3 GB，开机时将自动回退直连 SSD 下载。
                      </p>
                    )}
                  </div>
                )}

                <div className="flex items-center justify-between text-[11px] text-[var(--text-secondary)]">
                  <span>环境快照：{cache.snapshots?.length || 0} 份</span>
                  <span>缓存模型：{cache.models?.length || 0} 个</span>
                </div>

                {snapStatus?.running && (
                  <div className="rounded-lg border border-[var(--info-border)] bg-[var(--info-soft)] px-2.5 py-2 text-[11px] text-[var(--info)]">
                    <div className="flex items-center gap-1.5 font-semibold">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      {snapStatus.message || "正在同步环境快照…"} ({snapStatus.progress ?? 0}%)
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={handleSaveSnapshot}
                    disabled={state !== "READY" || snapBusy !== "" || Boolean(snapStatus?.running)}
                    className="cs-btn-secondary px-2.5 py-1.5 text-[11px]"
                    title="将当前 ComfyUI 与已装插件打包存到 Drive（仅下发短期 access_token）"
                  >
                    {snapBusy === "save" ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Save className="h-3 w-3" />
                    )}
                    保存环境快照
                  </button>
                  <button
                    onClick={handleRestoreSnapshot}
                    disabled={!runner?.has_live_gpu || snapBusy !== "" || (cache.snapshots?.length || 0) === 0}
                    className="cs-btn-secondary px-2.5 py-1.5 text-[11px]"
                  >
                    {snapBusy === "restore" ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3 w-3" />
                    )}
                    恢复匹配快照
                  </button>
                </div>
              </div>
            )}
          </section>

          {/* Advanced Console Links (hidden cleanly away from main nav) */}
          <section>
            <div className="mb-2 px-1 text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              高级控制台
            </div>
            <div className="divide-y divide-[var(--border-subtle)] overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
              {advShortcuts.map((item) => (
                <button
                  key={item.tab}
                  onClick={() => {
                    onClose();
                    onOpenAdvancedTab(item.tab);
                  }}
                  className="flex w-full items-center gap-3 px-3.5 py-2.5 text-left transition hover:bg-[var(--bg-hover)]"
                >
                  <span className="text-[var(--text-secondary)]">{item.icon}</span>
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-semibold text-[var(--text-primary)]">{item.label}</div>
                    <div className="truncate text-[11px] text-[var(--text-muted)]">{item.desc}</div>
                  </div>
                  <ChevronRight className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                </button>
              ))}
            </div>
          </section>
        </div>
      </aside>
    </div>
  );
};
