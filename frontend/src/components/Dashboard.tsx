import React, { useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Bot,
  Check,
  Copy,
  Cpu,
  Download,
  ExternalLink,
  FolderSync,
  GitBranch,
  HardDrive,
  Play,
  Plus,
  Power,
  RefreshCw,
  Rocket,
  RotateCcw,
  ShieldAlert,
  Square,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import type { ColabInstance, Preset, RemoteNodeDetail, TabId } from "../types";
import { ConfirmDialog } from "./ConfirmDialog";

interface DashboardProps {
  instances: ColabInstance[];
  activeInstance: ColabInstance | null;
  presets: Preset[];
  defaultIdleMinutes: number;
  onSelectInstance: (id: string) => void;
  onRefreshInstances: () => Promise<void>;
  onWatchdogUpdated: () => Promise<void>;
  onNavigate: (tab: TabId) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

const VRAM_PROFILES = [
  { label: "T4 FP8 省显存", args: "--fp8_e4m3fn-unet --preview-method auto" },
  { label: "L4 平衡模式", args: "--normalvram --preview-method auto" },
  { label: "A100 高显存极速", args: "--highvram --preview-method auto" },
  { label: "极限低显存", args: "--lowvram --preview-method none" },
];

type PendingConfirm =
  | { kind: "destroy_gpu"; instance: ColabInstance }
  | { kind: "remove_local"; instance: ColabInstance }
  | { kind: "delete_node"; node: RemoteNodeDetail };

export const Dashboard: React.FC<DashboardProps> = ({
  instances,
  activeInstance,
  presets,
  defaultIdleMinutes,
  onSelectInstance,
  onRefreshInstances,
  onWatchdogUpdated,
  onNavigate,
  onToast,
}) => {
  const [argsText, setArgsText] = useState("--fp8_e4m3fn-unet --preview-method auto");
  const [selectedPresetId, setSelectedPresetId] = useState<string>("");
  const [busy, setBusy] = useState<string | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);
  const [nodesDetail, setNodesDetail] = useState<RemoteNodeDetail[]>([]);
  const [confirmState, setConfirmState] = useState<PendingConfirm | null>(null);

  useEffect(() => {
    if (presets.length > 0 && !selectedPresetId) {
      setSelectedPresetId(activeInstance?.preset_id || presets[0].id);
    }
  }, [presets, activeInstance, selectedPresetId]);

  useEffect(() => {
    const p = presets.find((x) => x.id === (activeInstance?.preset_id || selectedPresetId));
    if (p?.comfy_args) {
      setArgsText(p.comfy_args);
    }
  }, [activeInstance?.id, selectedPresetId, presets]);

  const loadNodes = async () => {
    if (!activeInstance || activeInstance.status !== "online") {
      setNodesDetail([]);
      return;
    }
    try {
      const res = await api.getNodesStatus(activeInstance.id);
      setNodesDetail(res.nodes_detail || []);
    } catch {
      // ignore offline
    }
  };

  useEffect(() => {
    void loadNodes();
  }, [activeInstance?.id, activeInstance?.status]);

  const metrics = activeInstance?.last_metrics || {};
  const gpu = metrics.gpu;
  const diskWs = metrics.disk?.workspace;
  const drive = metrics.drive;
  const comfy = metrics.comfyui;
  const llama = metrics.llamacpp;
  const dlSummary = metrics.downloads;
  const comfyPublicUrl = comfy?.public_url || activeInstance?.comfy_url || "";
  const diskLow = diskWs ? diskWs.free_gb < 15 : false;

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    try {
      await fn();
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setBusy(null);
    }
  };

  const handleCopyUrl = () => {
    if (!comfyPublicUrl) return;
    navigator.clipboard.writeText(comfyPublicUrl);
    setCopiedUrl(true);
    setTimeout(() => setCopiedUrl(false), 1500);
  };

  const modeBadge = (mode: ColabInstance["mode"]) => {
    if (mode === "mcp_managed") return "MCP 托管";
    if (mode === "jupyter_proxy") return "Jupyter 直连";
    return "Agent 隧道";
  };

  const executeConfirm = async () => {
    if (!confirmState) return;
    const item = confirmState;
    setConfirmState(null);
    if (item.kind === "destroy_gpu") {
      await runAction("release-remote", async () => {
        await api.deleteInstance(item.instance.id, true);
        await onRefreshInstances();
        onToast("已销毁云端 Colab GPU 实例并移除记录");
      });
    } else if (item.kind === "remove_local") {
      await runAction(`del-${item.instance.id}`, async () => {
        await api.deleteInstance(item.instance.id, false);
        await onRefreshInstances();
        onToast("已移除本地实例记录（未销毁云端实例）");
      });
    } else if (item.kind === "delete_node" && activeInstance) {
      await runAction(`del-node-${item.node.dir_name}`, async () => {
        await api.deleteNode(activeInstance.id, item.node.dir_name);
        await loadNodes();
        onToast(`已删除自定义节点 ${item.node.display_name}`);
      });
    }
  };

  return (
    <div className="space-y-6">
      {/* Instance Pool */}
      <section className="cs-card p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="h-5 w-1 rounded-full bg-[var(--brand)]" />
            <Activity className="h-5 w-5 text-[var(--brand)]" />
            <h2 className="text-base font-bold text-[var(--text-primary)]">Colab 算力实例</h2>
            <span className="cs-badge font-mono">{instances.length} 台</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {activeInstance && (
              <>
                <button
                  onClick={() =>
                    runAction("refresh", async () => {
                      await api.getMetrics(activeInstance.id);
                      await onRefreshInstances();
                      await loadNodes();
                      onToast("硬件与服务遥测已刷新");
                    })
                  }
                  disabled={busy === "refresh"}
                  className="cs-btn-secondary px-3.5 py-2 text-xs"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${busy === "refresh" ? "animate-spin" : ""}`} />
                  刷新状态
                </button>
                {activeInstance.runtime_name && (
                  <button
                    onClick={() => setConfirmState({ kind: "destroy_gpu", instance: activeInstance })}
                    disabled={busy === "release-remote"}
                    className="cs-btn-danger px-3.5 py-2 text-xs"
                  >
                    <Power className="h-3.5 w-3.5" />
                    销毁云端 GPU
                  </button>
                )}
              </>
            )}
            <button onClick={() => onNavigate("launcher")} className="cs-btn-primary text-xs">
              <Plus className="h-4 w-4" />
              接入新 Colab
            </button>
          </div>
        </div>

        {instances.length === 0 ? (
          <div className="cs-panel flex flex-col items-center justify-center border-dashed py-12 text-center">
            <Rocket className="mb-3 h-10 w-10 text-[var(--brand)]" />
            <p className="text-base font-bold text-[var(--text-primary)]">还没有连接的 Google Colab 实例</p>
            <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
              前往【连接与云端实例】通过 Colab MCP 一键建机，或生成 .ipynb 粘贴连接码。
            </p>
            <button onClick={() => onNavigate("launcher")} className="cs-btn-primary mt-5 px-5 py-2.5">
              立即连接 Colab
            </button>
          </div>
        ) : (
          <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
            {instances.map((inst) => {
              const isSelected = inst.id === activeInstance?.id;
              const isOnline = inst.status === "online";
              const gName =
                inst.last_metrics?.gpu?.name ||
                (inst.last_metrics?.gpu?.available === false ? "CPU" : "未采样");
              return (
                <div
                  key={inst.id}
                  onClick={() => onSelectInstance(inst.id)}
                  className={`group cursor-pointer rounded-xl border p-4 transition ${
                    isSelected
                      ? "border-[var(--brand)] bg-[var(--brand-soft)] shadow-sm"
                      : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2.5">
                        <span
                          className={`h-2.5 w-2.5 rounded-full ${
                            isOnline
                              ? "bg-[var(--brand)] shadow-[0_0_0_3px_var(--brand-soft)]"
                              : "bg-[var(--text-muted)]"
                          }`}
                        />
                        <span className="truncate text-sm font-bold text-[var(--text-primary)]">
                          {inst.name}
                        </span>
                      </div>
                      <div className="mt-2 flex items-center gap-2 font-mono text-xs text-[var(--text-secondary)]">
                        <span className="cs-badge">{gName}</span>
                        <span>{modeBadge(inst.mode)}</span>
                      </div>
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        setConfirmState({ kind: "remove_local", instance: inst });
                      }}
                      title="仅移除本地记录"
                      aria-label="移除本地记录"
                      className="rounded-lg p-1.5 text-[var(--text-muted)] opacity-0 transition hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] group-hover:opacity-100"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {activeInstance && (
        <>
          {/* 4-Card Hardware Telemetry */}
          <section className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            <div className="cs-card cs-card-hover p-5">
              <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
                <span className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-[var(--info)]" />
                  GPU 算力核心
                </span>
                {gpu?.temperature_c != null && (
                  <span className="font-mono font-bold text-[var(--warn)]">{gpu.temperature_c}°C</span>
                )}
              </div>
              <div className="mt-2 truncate font-mono text-lg font-bold text-[var(--text-primary)]">
                {gpu?.available ? gpu.name : "无 GPU / 未检测到"}
              </div>
              <div className="mt-3.5 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                <span>GPU 利用率</span>
                <span className="font-mono font-bold text-[var(--text-primary)]">
                  {gpu?.utilization_gpu ?? 0}%
                </span>
              </div>
              <div className="cs-progress-track mt-2">
                <div
                  className="h-full bg-[var(--info)] transition-all"
                  style={{ width: `${Math.min(100, gpu?.utilization_gpu ?? 0)}%` }}
                />
              </div>
            </div>

            <div className="cs-card cs-card-hover p-5">
              <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
                <span>VRAM 显存占用</span>
                <span className="font-mono font-bold text-[var(--brand)]">{gpu?.vram_percent ?? 0}%</span>
              </div>
              <div className="mt-2 font-mono text-lg font-bold text-[var(--text-primary)]">
                {gpu?.available
                  ? `${((gpu.vram_used_mb || 0) / 1024).toFixed(1)} / ${((gpu.vram_total_mb || 0) / 1024).toFixed(1)} GB`
                  : "—"}
              </div>
              <div className="mt-3.5 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                <span>系统内存</span>
                <span className="font-mono font-semibold text-[var(--text-primary)]">
                  {metrics.ram ? `${metrics.ram.used_gb}/${metrics.ram.total_gb} GB` : "—"}
                </span>
              </div>
              <div className="cs-progress-track mt-2">
                <div
                  className="h-full bg-[var(--brand)] transition-all"
                  style={{ width: `${Math.min(100, gpu?.vram_percent ?? 0)}%` }}
                />
              </div>
            </div>

            <div className="cs-card cs-card-hover p-5">
              <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
                <span className="flex items-center gap-2">
                  <HardDrive className={`h-4 w-4 ${diskLow ? "text-[var(--warn)]" : "text-[var(--brand)]"}`} />
                  Colab SSD 空间
                </span>
                {diskLow && (
                  <span className="cs-badge cs-badge-warn">
                    <AlertTriangle className="h-3 w-3" /> 空间偏低
                  </span>
                )}
              </div>
              <div className="mt-2 font-mono text-lg font-bold text-[var(--text-primary)]">
                {diskWs ? `剩余 ${diskWs.free_gb} GB` : "—"}
              </div>
              <div className="mt-3.5 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                <span>{diskWs ? `已用 ${diskWs.used_gb} / ${diskWs.total_gb} GB` : "等待遥测"}</span>
                <button
                  onClick={() =>
                    runAction("clean", async () => {
                      const res = await api.cleanCache(activeInstance.id);
                      await api.getMetrics(activeInstance.id);
                      await onRefreshInstances();
                      onToast(`已清理缓存，释放 ${res.freed_mb} MB`);
                    })
                  }
                  disabled={busy === "clean"}
                  className="font-semibold text-[var(--warn)] hover:underline disabled:opacity-50"
                >
                  {busy === "clean" ? "清理中…" : "清理缓存"}
                </button>
              </div>
              <div className="cs-progress-track mt-2">
                <div
                  className={`h-full transition-all ${diskLow ? "bg-[var(--warn)]" : "bg-[var(--brand)]"}`}
                  style={{ width: `${Math.min(100, diskWs?.percent ?? 0)}%` }}
                />
              </div>
            </div>

            <div className="cs-card cs-card-hover p-5">
              <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
                <span className="flex items-center gap-2">
                  <FolderSync className="h-4 w-4 text-[var(--brand)]" />
                  Google Drive 软链
                </span>
                <span className={`cs-badge ${drive?.mounted ? "cs-badge-brand" : ""}`}>
                  {drive?.mounted ? "已挂载" : "未挂载"}
                </span>
              </div>
              <div className="mt-2 font-mono text-lg font-bold text-[var(--text-primary)]">
                {drive?.symlink_count ?? 0} 个模型软链
              </div>
              <div className="mt-3.5 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                <span>
                  下载：进行 {dlSummary?.active_count ?? 0} · 完成 {dlSummary?.completed_count ?? 0}
                </span>
                <button
                  onClick={() => onNavigate("downloads")}
                  className="font-semibold text-[var(--brand)] hover:underline"
                >
                  详情
                </button>
              </div>
              <div className="mt-2 truncate font-mono text-xs text-[var(--text-muted)]">
                {drive?.drive_root || activeInstance.drive_root}
              </div>
            </div>
          </section>

          {/* ComfyUI Console + One-Click Deploy */}
          <section className="grid gap-5 lg:grid-cols-3">
            <div className="cs-card p-6 lg:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2.5">
                    <span className="h-5 w-1 rounded-full bg-[var(--info)]" />
                    <h3 className="text-base font-bold text-[var(--text-primary)]">ComfyUI 控制台</h3>
                  </div>
                  <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
                    状态：
                    <span className={comfy?.running ? "font-bold text-[var(--brand)]" : "font-semibold text-[var(--text-primary)]"}>
                      {comfy?.running
                        ? `运行中${comfy.pid ? ` (PID ${comfy.pid}${comfy.health?.ready ? ` · 队列 ${comfy.health.queue_running}/${comfy.health.queue_pending}` : ""})` : comfy.health?.ready ? ` (队列 ${comfy.health.queue_running}/${comfy.health.queue_pending})` : ""}`
                        : comfy?.installing
                          ? "正在安装 ComfyUI…"
                          : comfy?.installed
                            ? "已安装 · 未启动"
                            : "尚未安装 ComfyUI"}
                    </span>
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {!comfy?.installed && (
                    <button
                      onClick={() =>
                        runAction("install-comfy", async () => {
                          const res = await api.installComfy(activeInstance.id);
                          onToast(res.message);
                        })
                      }
                      disabled={busy === "install-comfy"}
                      className="cs-btn-secondary px-3.5 py-2 text-xs text-[var(--info)]"
                    >
                      <Download className="h-4 w-4" />
                      安装 ComfyUI
                    </button>
                  )}

                  {!comfy?.running ? (
                    <button
                      onClick={() =>
                        runAction("start-comfy", async () => {
                          await api.startComfy(activeInstance.id, argsText, true);
                          await api.getMetrics(activeInstance.id);
                          await onRefreshInstances();
                          onToast("ComfyUI 已启动，隧道建立中（约 5 秒后刷新可见公网地址）");
                        })
                      }
                      disabled={busy === "start-comfy"}
                      className="cs-btn-primary text-xs"
                    >
                      <Play className="h-4 w-4" />
                      启动 ComfyUI
                    </button>
                  ) : (
                    <>
                      <button
                        onClick={() =>
                          runAction("restart-comfy", async () => {
                            await api.restartComfy(activeInstance.id, argsText, true);
                            await api.getMetrics(activeInstance.id);
                            await onRefreshInstances();
                            onToast("ComfyUI 正在重启");
                          })
                        }
                        disabled={busy === "restart-comfy"}
                        className="cs-btn-warn px-3.5 py-2 text-xs"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        重启
                      </button>
                      <button
                        onClick={() =>
                          runAction("stop-comfy", async () => {
                            await api.stopComfy(activeInstance.id);
                            await api.getMetrics(activeInstance.id);
                            await onRefreshInstances();
                            onToast("ComfyUI 已停止");
                          })
                        }
                        disabled={busy === "stop-comfy"}
                        className="cs-btn-danger px-3.5 py-2 text-xs"
                      >
                        <Square className="h-3.5 w-3.5" />
                        停止
                      </button>
                    </>
                  )}
                </div>
              </div>

              <div className="mt-5">
                <div className="mb-2 text-xs font-semibold text-[var(--text-secondary)]">
                  显存启动预设（点击填入）：
                </div>
                <div className="flex flex-wrap gap-2">
                  {VRAM_PROFILES.map((prof) => (
                    <button
                      key={prof.label}
                      onClick={() => setArgsText(prof.args)}
                      className={`rounded-xl border px-3 py-1.5 text-xs font-semibold transition ${
                        argsText === prof.args
                          ? "border-[var(--brand)] bg-[var(--brand-soft)] text-[var(--brand)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                      }`}
                    >
                      {prof.label}
                    </button>
                  ))}
                </div>
                <input
                  value={argsText}
                  onChange={(e) => setArgsText(e.target.value)}
                  placeholder="ComfyUI 启动参数，例如 --fp8_e4m3fn-unet --preview-method auto"
                  className="cs-input mt-3 w-full font-mono text-xs"
                />
              </div>

              <div className="cs-panel mt-5 flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-medium text-[var(--text-muted)]">ComfyUI WebUI 公网地址</div>
                  <div className="mt-0.5 truncate font-mono text-sm font-semibold text-[var(--brand)]">
                    {comfyPublicUrl || "启动后自动通过 Cloudflared 生成（如未出现请点上方刷新状态）"}
                  </div>
                </div>
                {comfyPublicUrl && (
                  <div className="flex flex-wrap items-center gap-2">
                    <button onClick={handleCopyUrl} className="cs-btn-secondary px-3 py-1.5 text-xs">
                      {copiedUrl ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
                      复制
                    </button>
                    {activeInstance.runtime_name && (
                      <button
                        onClick={() =>
                          runAction("wd-comfy", async () => {
                            const useAgent = Boolean(activeInstance.agent_url);
                            await api.startWatchdog({
                              mode: useAgent ? "agent" : "comfyui",
                              runtime: activeInstance.runtime_name,
                              target_url: useAgent ? activeInstance.agent_url : comfyPublicUrl,
                              instance_id: activeInstance.id,
                              idle_minutes: defaultIdleMinutes,
                              poll_seconds: 30,
                            });
                            await onWatchdogUpdated();
                            onToast(`已开启 ${defaultIdleMinutes} 分钟统一空闲自动关机看门狗`);
                          })
                        }
                        className="cs-btn-warn px-3 py-1.5 text-xs"
                      >
                        <ShieldAlert className="h-3.5 w-3.5" />
                        看门狗 ({defaultIdleMinutes}m)
                      </button>
                    )}
                    <a
                      href={comfyPublicUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="cs-btn-info px-3.5 py-1.5 text-xs"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      打开 ComfyUI
                    </a>
                  </div>
                )}
              </div>
            </div>

            {/* Right Column: One-Click Preset Deploy + llama.cpp Summary */}
            <div className="space-y-5">
              <div className="cs-card p-6">
                <h3 className="text-base font-bold text-[var(--text-primary)]">一键部署工作流预设</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                  自动初始化 Drive、同步自定义节点并多线程拉取启用模型（命中缓存自动跳过）。
                </p>

                <select
                  value={selectedPresetId}
                  onChange={(e) => setSelectedPresetId(e.target.value)}
                  className="cs-input mt-3.5 w-full text-sm"
                >
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>

                <button
                  onClick={() =>
                    runAction("deploy", async () => {
                      if (!selectedPresetId) return;
                      await api.deployPreset(activeInstance.id, selectedPresetId);
                      onToast("已下发预设同步与高速下载任务！");
                      onNavigate("downloads");
                    })
                  }
                  disabled={busy === "deploy" || !selectedPresetId}
                  className="cs-btn-primary mt-3.5 w-full py-2.5 text-sm"
                >
                  <Rocket className="h-4 w-4" />
                  {busy === "deploy" ? "正在下发…" : "同步节点 + 拉取模型"}
                </button>

                <button
                  onClick={() =>
                    runAction("drive-setup", async () => {
                      const res = await api.setupDrive(activeInstance.id);
                      await api.getMetrics(activeInstance.id);
                      await onRefreshInstances();
                      onToast(res.mounted ? "Drive 模型目录初始化成功" : "当前环境未挂载 Drive");
                    })
                  }
                  disabled={busy === "drive-setup"}
                  className="cs-btn-secondary mt-2.5 w-full py-2.5 text-xs"
                >
                  <FolderSync className="h-4 w-4" />
                  仅初始化 Drive 软链目录
                </button>
              </div>

              <div className="cs-card p-5">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-sm font-bold text-[var(--text-primary)]">
                    <Bot className="h-4 w-4 text-[var(--brand)]" />
                    llama.cpp 推理服务
                  </span>
                  <span className={`cs-badge ${llama?.running ? "cs-badge-brand" : ""}`}>
                    {llama?.running ? "运行中" : llama?.installed ? "已安装" : "未安装"}
                  </span>
                </div>
                <p className="mt-2 truncate font-mono text-xs text-[var(--text-secondary)]">
                  {llama?.running ? llama.public_url || `port ${llama.port}` : "支持 GGUF + CPU 伴随模式 + OpenAI 兼容 API"}
                </p>
                <button
                  onClick={() => onNavigate("llama")}
                  className="cs-btn-secondary mt-3.5 w-full py-2 text-xs text-[var(--brand)]"
                >
                  进入 llama.cpp 面板 →
                </button>
              </div>
            </div>
          </section>

          {/* Installed Remote Custom Nodes */}
          <section className="cs-card p-6">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <span className="h-5 w-1 rounded-full bg-[var(--info)]" />
                <GitBranch className="h-5 w-5 text-[var(--info)]" />
                <h3 className="text-base font-bold text-[var(--text-primary)]">
                  远端已安装自定义节点 ({nodesDetail.length})
                </h3>
              </div>
              <div className="flex items-center gap-2">
                <button onClick={loadNodes} className="cs-btn-secondary px-3 py-1.5 text-xs">
                  刷新列表
                </button>
                <button
                  onClick={() =>
                    runAction("update-all-nodes", async () => {
                      const res = await api.updateNodes(activeInstance.id, []);
                      onToast(`已启动更新 ${res.total} 个 Git 节点`);
                    })
                  }
                  disabled={busy === "update-all-nodes" || nodesDetail.length === 0}
                  className="cs-btn-info px-3.5 py-1.5 text-xs"
                >
                  全部更新 (git pull)
                </button>
              </div>
            </div>

            {nodesDetail.length === 0 ? (
              <div className="cs-panel border-dashed py-8 text-center text-sm text-[var(--text-secondary)]">
                暂无已安装的 ComfyUI 自定义节点（可前往【预设与商店】浏览节点商店或部署预设）
              </div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {nodesDetail.map((n) => (
                  <div
                    key={n.dir_name}
                    className="cs-panel flex items-center justify-between gap-2.5 px-3.5 py-2.5"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span
                          className={`h-2 w-2 rounded-full ${n.enabled ? "bg-[var(--brand)]" : "bg-[var(--text-muted)]"}`}
                        />
                        <span
                          className={`truncate font-mono text-xs font-bold ${
                            n.enabled
                              ? "text-[var(--text-primary)]"
                              : "text-[var(--text-muted)] line-through"
                          }`}
                        >
                          {n.display_name}
                        </span>
                      </div>
                      <div className="mt-1 truncate font-mono text-[11px] text-[var(--text-muted)]">
                        {n.commit ? `${n.branch || "main"} @ ${n.commit}` : n.has_git ? "git" : "local"}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <button
                        onClick={() =>
                          runAction(`toggle-${n.dir_name}`, async () => {
                            await api.toggleNode(activeInstance.id, n.dir_name, !n.enabled);
                            await loadNodes();
                            onToast(`节点 ${n.display_name} 已${n.enabled ? "禁用" : "启用"}`);
                          })
                        }
                        className={n.enabled ? "cs-btn-warn px-2.5 py-1 text-xs" : "cs-btn-secondary px-2.5 py-1 text-xs text-[var(--brand)]"}
                      >
                        {n.enabled ? "禁用" : "启用"}
                      </button>
                      <button
                        onClick={() => setConfirmState({ kind: "delete_node", node: n })}
                        title="删除节点"
                        className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}

      <ConfirmDialog
        open={Boolean(confirmState)}
        title={
          confirmState?.kind === "destroy_gpu"
            ? `确认销毁云端 GPU「${confirmState.instance.name}」？`
            : confirmState?.kind === "remove_local"
              ? `移除本地记录「${confirmState.instance.name}」？`
              : confirmState?.kind === "delete_node"
                ? `删除自定义节点「${confirmState.node.display_name}」？`
                : ""
        }
        description={
          confirmState?.kind === "destroy_gpu"
            ? "这将立即调用 Google Colab delete_runtime 释放云端算力，未持久化到 Google Drive 的临时盘文件将会丢失。正在进行的生成任务会被中断。"
            : confirmState?.kind === "remove_local"
              ? "仅从本机列表中移除该实例记录，不会自动销毁远端 Colab GPU 运行时。"
              : "将从远端 custom_nodes 目录永久移除该自定义节点目录，重启 ComfyUI 后生效。"
        }
        confirmLabel={
          confirmState?.kind === "destroy_gpu" ? "确认销毁 GPU" : "确认删除"
        }
        tone={confirmState?.kind === "remove_local" ? "warn" : "danger"}
        onConfirm={() => void executeConfirm()}
        onCancel={() => setConfirmState(null)}
      />
    </div>
  );
};
