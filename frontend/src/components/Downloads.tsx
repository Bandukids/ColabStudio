import React, { useEffect, useState } from "react";
import {
  ArrowDownToLine,
  Ban,
  CheckCircle2,
  FolderOpen,
  HardDrive,
  HardDriveDownload,
  Link2,
  RefreshCw,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import { api } from "../api/client";
import type { ColabInstance, DownloadEngine, DownloadJob, RemoteModel, StorageStrategy } from "../types";
import { ConfirmDialog } from "./ConfirmDialog";

interface DownloadsProps {
  activeInstance: ColabInstance | null;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

const MODEL_TYPES = [
  "checkpoints",
  "diffusion_models",
  "text_encoders",
  "clip",
  "vae",
  "loras",
  "controlnet",
  "model_patches",
  "upscale_models",
  "latent_upscale_models",
  "clip_vision",
  "audio_encoders",
  "embeddings",
  "sams",
  "LLM",
  "unet",
  "gguf",
];

export const Downloads: React.FC<DownloadsProps> = ({ activeInstance, onToast }) => {
  const [jobs, setJobs] = useState<DownloadJob[]>([]);
  const [remoteModels, setRemoteModels] = useState<RemoteModel[]>([]);
  const [appFilter, setAppFilter] = useState<"all" | "comfyui" | "llamacpp" | "drive">("all");
  const [moveCats, setMoveCats] = useState<Record<string, string>>({});
  const [deleteTarget, setDeleteTarget] = useState<RemoteModel | null>(null);

  const [url, setUrl] = useState("");
  const [modelType, setModelType] = useState("loras");
  const [filename, setFilename] = useState("");
  const [strategy, setStrategy] = useState<StorageStrategy>("drive_symlink");
  const [engine, setEngine] = useState<DownloadEngine>("auto");
  const [submitting, setSubmitting] = useState(false);

  const loadJobs = async () => {
    if (!activeInstance || activeInstance.status !== "online") return;
    try {
      const res = await api.listDownloads(activeInstance.id);
      setJobs(res.items.slice().reverse());
    } catch {
      // ignore
    }
  };

  const loadRemoteModels = async () => {
    if (!activeInstance || activeInstance.status !== "online") return;
    try {
      const res = await api.listRemoteModels(activeInstance.id);
      setRemoteModels(res.models);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    void loadJobs();
    void loadRemoteModels();
    if (!activeInstance) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadJobs();
    }, 3000);
    return () => clearInterval(timer);
  }, [activeInstance?.id, activeInstance?.status]);

  const handleResolve = async () => {
    if (!url.trim()) return;
    try {
      const res = await api.resolveUrl(url.trim());
      setFilename(res.filename);
      setModelType(res.model_type);
      setEngine(res.engine);
      setUrl(res.normalized_url);
      onToast(`识别为 ${res.model_type} / ${res.filename}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const handleSubmit = async () => {
    if (!activeInstance || !url.trim()) return;
    setSubmitting(true);
    try {
      await api.quickDownload(activeInstance.id, {
        url: url.trim(),
        filename: filename.trim() || undefined,
        model_type: modelType,
        storage_strategy: strategy,
        engine,
      });
      setUrl("");
      setFilename("");
      await loadJobs();
      onToast("已加入远端高速下载队列");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setSubmitting(false);
    }
  };

  const confirmDeleteModel = async () => {
    if (!activeInstance || !deleteTarget) return;
    const target = deleteTarget;
    setDeleteTarget(null);
    try {
      await api.deleteRemoteModel(activeInstance.id, target.path);
      await loadRemoteModels();
      onToast(`已删除 ${target.filename}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  if (!activeInstance) {
    return (
      <div className="cs-card py-16 text-center text-sm font-medium text-[var(--text-secondary)]">
        请先在顶部或【连接与云端实例】接入至少一个在线 Colab 实例
      </div>
    );
  }

  const filteredModels = remoteModels.filter((m) => appFilter === "all" || m.app === appFilter);
  const formatSize = (bytes: number) => {
    if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
    if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
    return `${(bytes / 1024).toFixed(0)} KB`;
  };

  return (
    <div className="space-y-6">
      {/* Quick Download Bar */}
      <section className="cs-card p-5">
        <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-base font-bold text-[var(--text-primary)]">
            <HardDriveDownload className="h-5 w-5 text-[var(--brand)]" />
            快速投喂模型到当前 Colab ({activeInstance.name})
          </h2>
          <button
            onClick={() => {
              void loadJobs();
              void loadRemoteModels();
            }}
            className="cs-btn-secondary px-3 py-1.5 text-xs"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            刷新队列与文件
          </button>
        </div>

        <div className="grid gap-3 lg:grid-cols-12">
          <div className="flex gap-2 lg:col-span-5">
            <input
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="粘贴 HuggingFace / Civitai / 直链 URL"
              className="cs-input w-full"
            />
            <button onClick={handleResolve} title="智能识别模型类型" className="cs-btn-secondary shrink-0 px-3 text-[var(--info)]">
              <Sparkles className="h-4 w-4" />
            </button>
          </div>
          <input
            value={filename}
            onChange={(e) => setFilename(e.target.value)}
            placeholder="保存文件名（留空自动）"
            className="cs-input font-mono text-xs lg:col-span-2"
          />
          <select value={modelType} onChange={(e) => setModelType(e.target.value)} className="cs-input font-mono text-xs lg:col-span-2">
            {MODEL_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
          <select value={strategy} onChange={(e) => setStrategy(e.target.value as StorageStrategy)} className="cs-input text-xs lg:col-span-2">
            <option value="drive_symlink">Drive 软链 (持久省盘)</option>
            <option value="drive_copy">Drive 缓存→SSD</option>
            <option value="local_ssd">仅本地 SSD (临时)</option>
          </select>
          <button onClick={handleSubmit} disabled={submitting || !url.trim()} className="cs-btn-primary text-xs lg:col-span-1">
            <ArrowDownToLine className="h-4 w-4" />
            下载
          </button>
        </div>
      </section>

      {/* Active Queue */}
      <section className="space-y-3">
        <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--text-secondary)]">
          下载队列 ({jobs.length})
        </h3>
        {jobs.length === 0 ? (
          <div className="cs-card border-dashed py-10 text-center text-sm text-[var(--text-secondary)]">
            当前实例暂无下载任务
          </div>
        ) : (
          jobs.map((job) => {
            const isDone = job.status === "completed" || job.status === "cached";
            const isErr = job.status === "failed" || job.status === "cancelled";
            return (
              <div key={job.id} className="cs-card p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      {isDone && <CheckCircle2 className="h-4 w-4 text-[var(--brand)]" />}
                      {isErr && <XCircle className="h-4 w-4 text-[var(--danger)]" />}
                      <span className="truncate font-mono text-sm font-bold text-[var(--text-primary)]">{job.filename}</span>
                      <span className="cs-badge cs-badge-info font-mono">{job.model_type}</span>
                      <span className="cs-badge font-mono">{job.engine}</span>
                      <span className="cs-badge">{job.strategy}</span>
                    </div>
                    <div className="mt-1 truncate font-mono text-xs text-[var(--text-muted)]">{job.target_path}</div>
                  </div>

                  <div className="flex items-center gap-2.5 font-mono text-xs">
                    {job.status === "downloading" && (
                      <span className="font-semibold text-[var(--brand)]">
                        {job.speed_mbps.toFixed(1)} MB/s {job.eta_sec != null ? `· ETA ${job.eta_sec}s` : ""}
                      </span>
                    )}
                    <span
                      className={`cs-badge ${
                        isDone ? "cs-badge-brand" : job.status === "failed" ? "cs-badge-danger" : "cs-badge-info"
                      }`}
                    >
                      {job.status === "cached" ? "Drive 缓存命中" : job.status}
                    </span>
                    {(job.status === "queued" || job.status === "downloading") && (
                      <button
                        onClick={async () => {
                          await api.cancelDownload(activeInstance.id, job.id);
                          await loadJobs();
                        }}
                        className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                        title="取消下载"
                      >
                        <Ban className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-3 flex items-center gap-3">
                  <div className="cs-progress-track flex-1">
                    <div
                      className={`h-full transition-all ${
                        isErr ? "bg-[var(--danger)]" : isDone ? "bg-[var(--brand)]" : "bg-[var(--info)]"
                      }`}
                      style={{ width: `${Math.min(100, job.progress)}%` }}
                    />
                  </div>
                  <span className="w-44 text-right font-mono text-xs font-semibold text-[var(--text-secondary)]">
                    {job.downloaded_mb.toFixed(1)} / {job.total_mb > 0 ? `${job.total_mb.toFixed(1)} MB` : "?"} (
                    {job.progress.toFixed(0)}%)
                  </span>
                </div>

                {(job.error || job.warning) && (
                  <div className={`mt-2 text-xs font-semibold ${job.error ? "text-[var(--danger)]" : "text-[var(--warn)]"}`}>
                    {job.error || job.warning}
                  </div>
                )}
              </div>
            );
          })
        )}
      </section>

      {/* Remote Model Asset Browser */}
      <section className="cs-card space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <FolderOpen className="h-5 w-5 text-[var(--info)]" />
            <h3 className="text-base font-bold text-[var(--text-primary)]">
              远端已存模型文件 ({filteredModels.length})
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {(["all", "comfyui", "llamacpp", "drive"] as const).map((f) => (
              <button
                key={f}
                onClick={() => setAppFilter(f)}
                className={`rounded-lg border px-3 py-1 font-mono text-xs font-semibold transition ${
                  appFilter === f
                    ? "border-[var(--brand)] bg-[var(--brand-soft)] text-[var(--brand)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                }`}
              >
                {f}
              </button>
            ))}
            <button onClick={loadRemoteModels} className="cs-btn-secondary ml-1 px-3 py-1 text-xs">
              扫描刷新
            </button>
          </div>
        </div>

        {filteredModels.length === 0 ? (
          <div className="cs-panel border-dashed py-10 text-center text-sm text-[var(--text-secondary)]">
            暂无已扫描到的远端模型文件
          </div>
        ) : (
          <div className="cs-panel overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-well)] text-xs text-[var(--text-secondary)]">
                <tr>
                  <th className="px-3.5 py-2.5 font-semibold">文件名与存储性质</th>
                  <th className="px-3.5 py-2.5 font-semibold">所属 / 目录</th>
                  <th className="px-3.5 py-2.5 font-semibold">大小</th>
                  <th className="px-3.5 py-2.5 font-semibold">移动分类</th>
                  <th className="px-3.5 py-2.5 font-semibold">删除</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {filteredModels.map((m) => {
                  const targetCat = moveCats[m.path] || m.category;
                  const isDriveOrigin = m.app === "drive" && !m.is_symlink;
                  return (
                    <tr key={m.path} className="hover:bg-[var(--bg-hover)]/50">
                      <td className="px-3.5 py-2.5">
                        <div className="flex flex-wrap items-center gap-2 font-mono text-xs font-bold text-[var(--text-primary)]">
                          <span>{m.filename}</span>
                          {m.is_symlink && (
                            <span className="cs-badge cs-badge-brand">
                              <Link2 className="h-3 w-3" /> 软链
                            </span>
                          )}
                          {isDriveOrigin && (
                            <span className="cs-badge cs-badge-warn">
                              <HardDrive className="h-3 w-3" /> Drive 持久化真身
                            </span>
                          )}
                          {m.is_mmproj && <span className="cs-badge cs-badge-info">mmproj</span>}
                        </div>
                        <div className="mt-0.5 max-w-[360px] truncate font-mono text-[11px] text-[var(--text-muted)]">
                          {m.path}
                        </div>
                      </td>
                      <td className="px-3.5 py-2.5 font-mono text-xs text-[var(--text-secondary)]">
                        {m.app} / {m.category}
                      </td>
                      <td className="px-3.5 py-2.5 font-mono text-xs font-semibold text-[var(--text-secondary)]">
                        {formatSize(m.size_bytes)}
                      </td>
                      <td className="px-3.5 py-2.5">
                        <div className="flex items-center gap-2">
                          <select
                            value={targetCat}
                            onChange={(e) => setMoveCats((prev) => ({ ...prev, [m.path]: e.target.value }))}
                            className="cs-input py-1 font-mono text-xs"
                          >
                            {MODEL_TYPES.map((t) => (
                              <option key={t} value={t}>
                                {t}
                              </option>
                            ))}
                          </select>
                          <button
                            onClick={async () => {
                              try {
                                const appTarget = targetCat === "gguf" ? "llamacpp" : "comfyui";
                                await api.moveRemoteModel(activeInstance.id, m.path, appTarget, targetCat);
                                await loadRemoteModels();
                                onToast(
                                  isDriveOrigin
                                    ? `已在 Drive 内归类至 ${targetCat} 并同步软链（本体保留在 Drive）`
                                    : `已移动到 ${targetCat}`,
                                );
                              } catch (err) {
                                onToast(err instanceof Error ? err.message : String(err), "err");
                              }
                            }}
                            className="cs-btn-secondary px-2.5 py-1 text-xs text-[var(--info)]"
                          >
                            移动
                          </button>
                        </div>
                      </td>
                      <td className="px-3.5 py-2.5">
                        <button
                          onClick={() => setDeleteTarget(m)}
                          aria-label={`删除 ${m.filename}`}
                          className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                        >
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={
          deleteTarget?.is_symlink
            ? `移除软链「${deleteTarget.filename}」？`
            : `永久删除模型「${deleteTarget?.filename || ""}」？`
        }
        description={
          deleteTarget?.is_symlink
            ? "这是一个指向 Drive 的符号链接。移除软链不会删除 Google Drive 中的模型本体，可随时重新映射。"
            : deleteTarget?.app === "drive"
              ? `警告：这是 Google Drive 里的持久化本体文件（${formatSize(deleteTarget.size_bytes)}）！删除后无法撤销，下次使用需要重新下载。`
              : `将从 Colab 磁盘永久删除该模型文件（${deleteTarget ? formatSize(deleteTarget.size_bytes) : ""}）。`
        }
        confirmLabel={deleteTarget?.is_symlink ? "移除软链" : "确认永久删除"}
        tone={deleteTarget?.is_symlink ? "warn" : "danger"}
        onConfirm={() => void confirmDeleteModel()}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
};
