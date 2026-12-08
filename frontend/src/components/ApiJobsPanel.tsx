import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Fingerprint,
  Loader2,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  Webhook,
} from "lucide-react";
import { hubApi, type V1Job } from "../hub/api";
import { formatDurationMs, formatRelativeTime } from "../hub/helpers";

export interface ApiJobsPanelProps {
  refreshSignal?: number;
  onGalleryUpdated: () => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

type JobFilter = "all" | "active" | "done" | "failed";

const ACTIVE_STATES = new Set(["waking", "queued", "running"]);

function stateMeta(state: V1Job["state"]): { label: string; cls: string; icon: React.ReactNode } {
  switch (state) {
    case "waking":
      return {
        label: "唤醒 GPU",
        cls: "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]",
        icon: <Loader2 className="h-3 w-3 animate-spin" />,
      };
    case "queued":
      return {
        label: "排队中",
        cls: "border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)]",
        icon: <Clock className="h-3 w-3" />,
      };
    case "running":
      return {
        label: "运行中",
        cls: "border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)]",
        icon: <Loader2 className="h-3 w-3 animate-spin" />,
      };
    case "done":
      return {
        label: "已完成",
        cls: "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]",
        icon: <CheckCircle2 className="h-3 w-3" />,
      };
    case "failed":
      return {
        label: "失败",
        cls: "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]",
        icon: <AlertCircle className="h-3 w-3" />,
      };
    case "stopped":
      return {
        label: "已取消",
        cls: "border-[var(--border-strong)] bg-[var(--bg-well)] text-[var(--text-muted)]",
        icon: <Ban className="h-3 w-3" />,
      };
  }
}

function sourceLabel(src?: string): string {
  if (src === "openai") return "OpenAI";
  if (src === "raw") return "Raw";
  return "API";
}

export const ApiJobsPanel: React.FC<ApiJobsPanelProps> = ({
  refreshSignal = 0,
  onGalleryUpdated,
  onToast,
}) => {
  const [jobs, setJobs] = useState<V1Job[]>([]);
  const [expanded, setExpanded] = useState(false);
  const [filter, setFilter] = useState<JobFilter>("all");
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState("");
  const knownDoneRef = useRef<Set<string> | null>(null);

  const loadJobs = useCallback(
    async (silent = true) => {
      if (!silent) setLoading(true);
      try {
        const res = await hubApi.listGatewayJobs({ limit: 30 });
        const list = res.items || [];
        setJobs(list);
        const doneIds = new Set(list.filter((j) => j.state === "done").map((j) => j.id));
        if (knownDoneRef.current !== null) {
          for (const id of doneIds) {
            if (!knownDoneRef.current.has(id)) {
              onGalleryUpdated();
              break;
            }
          }
        }
        knownDoneRef.current = doneIds;
      } catch {
        // ignore transient offline error
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [onGalleryUpdated],
  );

  useEffect(() => {
    void loadJobs(true);
  }, [loadJobs, refreshSignal]);

  const activeCount = useMemo(
    () => jobs.filter((j) => ACTIVE_STATES.has(j.state)).length,
    [jobs],
  );
  const doneCount = useMemo(() => jobs.filter((j) => j.state === "done").length, [jobs]);
  const failedCount = useMemo(() => jobs.filter((j) => j.state === "failed").length, [jobs]);
  const finishedCount = jobs.length - activeCount;

  // Poll rapidly while active jobs run; lightly while expanded
  useEffect(() => {
    if (activeCount === 0 && !expanded) return;
    const intervalMs = activeCount > 0 ? 2000 : 6000;
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadJobs(true);
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [activeCount, expanded, loadJobs]);

  const filtered = useMemo(() => {
    if (filter === "active") return jobs.filter((j) => ACTIVE_STATES.has(j.state));
    if (filter === "done") return jobs.filter((j) => j.state === "done");
    if (filter === "failed") return jobs.filter((j) => j.state === "failed" || j.state === "stopped");
    return jobs;
  }, [jobs, filter]);

  const handleCancel = async (job: V1Job) => {
    setBusyId(job.id);
    try {
      await hubApi.cancelGatewayJob(job.id);
      onToast(`已取消任务 ${job.id}`);
      await loadJobs(true);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "取消任务失败", "err");
    } finally {
      setBusyId("");
    }
  };

  const handleRetry = async (job: V1Job) => {
    setBusyId(job.id);
    try {
      const created = await hubApi.retryGatewayJob(job.id, true);
      onToast(`已重新提交任务 ${created.id}`);
      await loadJobs(true);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "重试任务失败", "err");
    } finally {
      setBusyId("");
    }
  };

  const handleClearFinished = async () => {
    setLoading(true);
    try {
      const res = await hubApi.clearFinishedGatewayJobs();
      onToast(`已清空 ${res.deleted} 条已结束任务记录（不影响作品库）`);
      await loadJobs(true);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "清空失败", "err");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-label="API 任务队列与历史"
      className="mt-4 overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] shadow-[var(--shadow-xs)]"
    >
      {/* Compact single-row summary bar */}
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left transition hover:bg-[var(--bg-hover)]"
      >
        <div className="flex min-w-0 flex-wrap items-center gap-2.5 text-xs">
          <span className="inline-flex items-center gap-1.5 font-bold text-[var(--text-primary)]">
            <Activity
              className={`h-3.5 w-3.5 ${activeCount > 0 ? "text-[var(--info)]" : "text-[var(--text-muted)]"}`}
            />
            API 任务队列
          </span>
          {activeCount > 0 ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-[var(--info-border)] bg-[var(--info-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--info)] tabular-nums">
              <Loader2 className="h-3 w-3 animate-spin" />
              {activeCount} 进行中
            </span>
          ) : (
            <span className="text-[11px] text-[var(--text-muted)]">空闲</span>
          )}
          <span className="text-[11px] text-[var(--text-secondary)] tabular-nums">
            最近 {jobs.length} 条
            {doneCount > 0 ? ` · ${doneCount} 成功` : ""}
            {failedCount > 0 ? ` · ${failedCount} 失败` : ""}
          </span>
          {activeCount > 0 && !expanded && jobs[0] && (
            <span className="hidden truncate font-mono text-[11px] text-[var(--text-muted)] md:inline">
              {jobs[0].workflow_name} ({Math.round(jobs[0].progress)}%)
            </span>
          )}
        </div>
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-[var(--text-secondary)]">
          {expanded ? "收起" : "展开"}
          {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </span>
      </button>

      {expanded && (
        <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3">
          {/* Controls */}
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1">
              {(
                [
                  { id: "all", label: `全部 (${jobs.length})` },
                  { id: "active", label: `进行中 (${activeCount})` },
                  { id: "done", label: `已完成 (${doneCount})` },
                  { id: "failed", label: `失败/取消 (${jobs.length - activeCount - doneCount})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setFilter(tab.id)}
                  className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tabular-nums transition ${
                    filter === tab.id
                      ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={loading}
                onClick={() => void loadJobs(false)}
                className="cs-btn-secondary h-7 px-2.5 text-[11px]"
              >
                <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
                刷新
              </button>
              {finishedCount > 0 && (
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => void handleClearFinished()}
                  className="cs-btn-secondary h-7 px-2.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--danger)]"
                >
                  <Trash2 className="h-3 w-3" />
                  清空已结束
                </button>
              )}
            </div>
          </div>

          {filtered.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-elevated)] px-4 py-6 text-center text-xs text-[var(--text-muted)]">
              {jobs.length === 0
                ? "暂无 /v1 API 调用记录。通过外部脚本、OpenAI SDK 或点工作流「API」按钮发送测试请求后会实时显示在这里。"
                : "当前筛选条件下没有任务记录。"}
            </div>
          ) : (
            <div className="max-h-80 space-y-2 overflow-y-auto pr-0.5">
              {filtered.map((job) => {
                const meta = stateMeta(job.state);
                const isActive = ACTIVE_STATES.has(job.state);
                const isBusy = busyId === job.id;
                const whStatus = job.webhook_status || "";
                return (
                  <div
                    key={job.id}
                    className="flex flex-col gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10.5px] font-semibold ${meta.cls}`}
                        >
                          {meta.icon}
                          {meta.label}
                        </span>
                        <span className="truncate font-bold text-[var(--text-primary)]">
                          {job.workflow_name || job.workflow_id}
                        </span>
                        <span className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--text-secondary)]">
                          {sourceLabel(job.source)}
                        </span>
                        {job.retry_of && (
                          <span
                            title={`重试自 ${job.retry_of}`}
                            className="rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]"
                          >
                            重试
                          </span>
                        )}
                        {job.api_key_name && (
                          <span className="text-[10.5px] text-[var(--text-muted)]">
                            · {job.api_key_name}
                          </span>
                        )}
                        {job.idempotency_key && (
                          <span
                            title={`Idempotency-Key: ${job.idempotency_key}`}
                            className="inline-flex max-w-[140px] items-center gap-0.5 truncate rounded bg-[var(--bg-well)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)]"
                          >
                            <Fingerprint className="h-2.5 w-2.5 shrink-0" />
                            <span className="truncate">{job.idempotency_key}</span>
                          </span>
                        )}
                        {whStatus && (
                          <span
                            title={
                              job.webhook_error
                                ? `Webhook ${job.webhook_url || ""}：${job.webhook_error}`
                                : `Webhook 已投递（第 ${job.webhook_attempts || 1} 次）`
                            }
                            className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 font-mono text-[10px] ${
                              whStatus === "delivered"
                                ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                                : whStatus === "failed"
                                  ? "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]"
                                  : "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]"
                            }`}
                          >
                            <Webhook className="h-2.5 w-2.5" />
                            {whStatus === "delivered"
                              ? "WH ✓"
                              : whStatus === "failed"
                                ? `WH ✗ (${job.webhook_attempts || 0}x)`
                                : `WH ${job.webhook_attempts || 0}x`}
                          </span>
                        )}
                      </div>

                      {isActive && (
                        <div className="flex items-center gap-2 pt-0.5">
                          <div className="h-1.5 max-w-xs flex-1 overflow-hidden rounded-full bg-[var(--bg-well)]">
                            <div
                              className="h-full rounded-full bg-[var(--brand)] transition-all duration-300"
                              style={{ width: `${Math.max(4, Math.min(100, Math.round(job.progress)))}%` }}
                            />
                          </div>
                          <span className="font-mono text-[10.5px] text-[var(--text-secondary)] tabular-nums">
                            {Math.round(job.progress)}%
                            {job.step_total > 0 ? ` · ${job.step_current}/${job.step_total}` : ""}
                          </span>
                        </div>
                      )}

                      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-[var(--text-muted)] tabular-nums">
                        <code className="font-mono text-[10px]">{job.id}</code>
                        <span>耗时 {formatDurationMs(job.duration_ms)}</span>
                        <span>{formatRelativeTime(job.created_at)}</span>
                        {job.error ? (
                          <span className="truncate font-medium text-[var(--danger)]" title={job.error}>
                            {job.error}
                          </span>
                        ) : job.message ? (
                          <span className="truncate text-[var(--text-secondary)]">{job.message}</span>
                        ) : null}
                      </div>
                    </div>

                    {/* Output thumbs + actions */}
                    <div className="flex shrink-0 items-center gap-2">
                      {job.outputs && job.outputs.length > 0 && (
                        <div className="flex items-center gap-1">
                          {job.outputs.slice(0, 3).map((out) => (
                            <a
                              key={out.id}
                              href={`/api/gallery/${encodeURIComponent(out.id)}/file`}
                              target="_blank"
                              rel="noreferrer"
                              title={`查看 ${out.filename}`}
                              className="block overflow-hidden rounded-md border border-[var(--border-subtle)] bg-[var(--bg-well)]"
                            >
                              {out.kind === "video" ? (
                                <span className="flex h-9 w-12 items-center justify-center font-mono text-[9px] text-[var(--text-secondary)]">
                                  MP4
                                </span>
                              ) : (
                                <img
                                  src={`/api/gallery/${encodeURIComponent(out.id)}/file`}
                                  alt={out.filename}
                                  loading="lazy"
                                  className="h-9 w-12 object-cover"
                                />
                              )}
                            </a>
                          ))}
                        </div>
                      )}

                      {isActive ? (
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleCancel(job)}
                          className="cs-btn-secondary h-7 px-2.5 text-[11px] text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                        >
                          {isBusy ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Square className="h-3 w-3" />
                          )}
                          取消
                        </button>
                      ) : job.can_retry ? (
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleRetry(job)}
                          className="cs-btn-secondary h-7 px-2.5 text-[11px]"
                        >
                          {isBusy ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <RotateCcw className="h-3 w-3" />
                          )}
                          重试
                        </button>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
