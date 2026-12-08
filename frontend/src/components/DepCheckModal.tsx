import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CloudDownload,
  Download,
  HardDrive,
  Loader2,
  PackageCheck,
  RefreshCw,
  X,
} from "lucide-react";
import {
  hubApi,
  type DepInspectReport,
  type WorkflowModelDep,
  type WorkflowNodeDep,
} from "../hub/api";

export interface DepCheckModalProps {
  open: boolean;
  title?: string;
  workflowId?: string;
  prompt?: Record<string, unknown>;
  workflow?: Record<string, unknown>;
  declaredDeps?: { nodes?: WorkflowNodeDep[]; models?: WorkflowModelDep[] };
  runnerReady: boolean;
  onRequestWake: () => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
  onClose: () => void;
}

export const DepCheckModal: React.FC<DepCheckModalProps> = ({
  open,
  title = "工作流依赖体检",
  workflowId,
  prompt,
  workflow,
  declaredDeps,
  runnerReady,
  onRequestWake,
  onToast,
  onClose,
}) => {
  const [loading, setLoading] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState<DepInspectReport | null>(null);
  const [selectedRepos, setSelectedRepos] = useState<Record<string, boolean>>({});
  const [modelUrls, setModelUrls] = useState<Record<string, string>>({});
  const [selectedModels, setSelectedModels] = useState<Record<string, boolean>>({});
  const [autoRestart, setAutoRestart] = useState(true);

  const runInspect = async () => {
    setLoading(true);
    setError("");
    try {
      const res = await hubApi.inspectDeps({
        workflow_id: workflowId,
        prompt,
        workflow,
        declared_deps: declaredDeps,
        lookup_registry: true,
      });
      setReport(res);
      const rSel: Record<string, boolean> = {};
      for (const nr of res.missing_node_repos) rSel[nr.repo_url] = true;
      setSelectedRepos(rSel);
      const mSel: Record<string, boolean> = {};
      const mUrls: Record<string, string> = {};
      for (const mm of res.missing_models) {
        mUrls[mm.filename] = mm.url || "";
        mSel[mm.filename] = Boolean(mm.in_drive_cache || mm.url);
      }
      setSelectedModels(mSel);
      setModelUrls(mUrls);
    } catch (e) {
      setError(e instanceof Error ? e.message : "体检失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) void runInspect();
  }, [open, workflowId]);

  const handleInstall = async () => {
    if (!report) return;
    if (!runnerReady && !report.instance_id) {
      onRequestWake();
      return;
    }
    const nodes = report.missing_node_repos.filter((r) => selectedRepos[r.repo_url]);
    const models = report.missing_models
      .filter((m) => selectedModels[m.filename])
      .map((m) => ({
        ...m,
        url: (modelUrls[m.filename] || m.url || "").trim(),
      }))
      .filter((m) => m.in_drive_cache || m.url);

    if (nodes.length === 0 && models.length === 0) {
      onToast("请先勾选至少一个可安装的插件或带下载链接的模型", "err");
      return;
    }
    setInstalling(true);
    setError("");
    try {
      const res = await hubApi.installDeps({
        instance_id: report.instance_id || undefined,
        nodes,
        models,
        auto_restart_comfy: autoRestart,
      });
      const parts: string[] = [];
      if (res.nodes_synced > 0) parts.push(`已同步 ${res.nodes_synced} 个节点仓库`);
      if (res.drive_pulled.length > 0) parts.push(`已从 Drive 拉取 ${res.drive_pulled.length} 个模型`);
      if (res.download_queued > 0) parts.push(`已加入 ${res.download_queued} 个直连下载任务`);
      if (res.comfy_restarted) parts.push("已重启 ComfyUI");
      onToast(parts.join("，") || "依赖补齐任务已提交");
      await runInspect();
    } catch (e) {
      setError(e instanceof Error ? e.message : "一键补齐失败");
    } finally {
      setInstalling(false);
    }
  };

  if (!open) return null;

  const missingNodeCount = report?.missing_node_types.length || 0;
  const missingModelCount = report?.missing_models.length || 0;
  const hasActionable =
    (report?.missing_node_repos.some((r) => selectedRepos[r.repo_url]) ?? false) ||
    (report?.missing_models.some(
      (m) => selectedModels[m.filename] && (m.in_drive_cache || (modelUrls[m.filename] || "").trim()),
    ) ??
      false);

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="dep-modal-title"
      onClick={() => !installing && onClose()}
    >
      <div
        className="flex max-h-[86vh] w-full max-w-2xl flex-col rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-6 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)]">
              <PackageCheck className="h-4 w-4" />
            </span>
            <div>
              <h3 id="dep-modal-title" className="text-base font-bold text-[var(--text-primary)]">
                {title}
              </h3>
              <p className="text-xs text-[var(--text-secondary)]">
                {report
                  ? report.live_checked
                    ? `已对比云端 ComfyUI 实时节点 (${report.total_node_types} 种) 与模型目录`
                    : `离线静态扫描 (${report.total_node_types} 种节点) · 唤醒 GPU 后可核验远端已装状态`
                  : "正在解析工作流节点与模型依赖…"}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              onClick={runInspect}
              disabled={loading || installing}
              className="cs-btn-secondary px-2.5 py-1.5 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              重检
            </button>
            <button
              onClick={onClose}
              disabled={installing}
              aria-label="关闭"
              className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-4">
          {error && (
            <div className="rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] px-4 py-3 text-xs text-[var(--danger)]">
              {error}
            </div>
          )}

          {loading && !report ? (
            <div className="flex items-center justify-center gap-2 py-12 text-sm text-[var(--text-muted)]">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在扫描节点与匹配 ComfyUI-Manager 索引…
            </div>
          ) : report ? (
            <>
              {report.all_ready ? (
                <div className="flex items-center gap-3 rounded-xl border border-[var(--brand-border)] bg-[var(--brand-soft)] px-4 py-3.5 text-sm font-semibold text-[var(--brand)]">
                  <CheckCircle2 className="h-5 w-5 shrink-0" />
                  所有节点与模型权重均已就绪，可以直接运行！
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className={`cs-badge ${missingNodeCount > 0 ? "cs-badge-warn" : "cs-badge-brand"}`}>
                    {missingNodeCount > 0 ? `缺失/待核验节点 ${missingNodeCount} 种` : "节点完整"}
                  </span>
                  <span className={`cs-badge ${missingModelCount > 0 ? "cs-badge-warn" : "cs-badge-brand"}`}>
                    {missingModelCount > 0 ? `待补齐模型 ${missingModelCount} 个` : "模型完整"}
                  </span>
                  {!report.live_checked && (
                    <span className="cs-badge">当前离线 · 唤醒算力后支持一键安装</span>
                  )}
                </div>
              )}

              {/* Custom node repos */}
              <section>
                <h4 className="mb-2 text-xs font-bold uppercase tracking-wider text-[var(--text-muted)]">
                  自定义节点仓库 ({report.missing_node_repos.length})
                </h4>
                {report.missing_node_repos.length === 0 && report.unknown_node_types.length === 0 ? (
                  <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs text-[var(--text-secondary)]">
                    无需额外安装自定义节点（全部为 ComfyUI 核心节点或已安装）。
                  </p>
                ) : (
                  <div className="space-y-2">
                    {report.missing_node_repos.map((nr) => (
                      <label
                        key={nr.repo_url}
                        className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 text-xs hover:border-[var(--border-strong)]"
                      >
                        <input
                          type="checkbox"
                          checked={Boolean(selectedRepos[nr.repo_url])}
                          onChange={(e) =>
                            setSelectedRepos((prev) => ({ ...prev, [nr.repo_url]: e.target.checked }))
                          }
                          className="mt-0.5 h-3.5 w-3.5 accent-[var(--brand)]"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="font-semibold text-[var(--text-primary)]">{nr.name}</div>
                          <div className="truncate font-mono text-[11px] text-[var(--text-muted)]">
                            {nr.repo_url}
                          </div>
                          {nr.node_types && nr.node_types.length > 0 && (
                            <div className="mt-1 flex flex-wrap gap-1">
                              {nr.node_types.map((nt) => (
                                <span
                                  key={nt}
                                  className="rounded bg-[var(--bg-well)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]"
                                >
                                  {nt}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      </label>
                    ))}
                    {report.unknown_node_types.length > 0 && (
                      <div className="rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3.5 py-2.5 text-xs text-[var(--warn)]">
                        <div className="flex items-center gap-1.5 font-semibold">
                          <AlertTriangle className="h-3.5 w-3.5" />
                          未在 ComfyUI-Manager 索引中找到的节点：
                        </div>
                        <div className="mt-1 flex flex-wrap gap-1 font-mono text-[11px]">
                          {report.unknown_node_types.map((nt) => (
                            <span key={nt} className="rounded bg-black/10 px-1.5 py-0.5">
                              {nt}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </section>

              {/* Models */}
              <section>
                <h4 className="mb-2 text-xs font-bold uppercase tracking-wider text-[var(--text-muted)]">
                  模型权重清单 ({report.models.length})
                </h4>
                {report.models.length === 0 ? (
                  <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs text-[var(--text-secondary)]">
                    未检测到显式模型文件引用。
                  </p>
                ) : (
                  <div className="space-y-2">
                    {report.models.map((m) => (
                      <div
                        key={m.filename}
                        className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <label className="flex min-w-0 cursor-pointer items-center gap-2">
                            {!m.installed ? (
                              <input
                                type="checkbox"
                                checked={Boolean(selectedModels[m.filename])}
                                onChange={(e) =>
                                  setSelectedModels((prev) => ({
                                    ...prev,
                                    [m.filename]: e.target.checked,
                                  }))
                                }
                                className="h-3.5 w-3.5 accent-[var(--brand)]"
                              />
                            ) : (
                              <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--brand)]" />
                            )}
                            <span className="truncate font-mono font-semibold text-[var(--text-primary)]">
                              {m.filename}
                            </span>
                          </label>
                          <div className="flex items-center gap-1.5">
                            <span className="cs-badge font-mono text-[10px]">{m.category}</span>
                            {m.size_hint && <span className="text-[11px] text-[var(--text-muted)]">{m.size_hint}</span>}
                            {m.installed ? (
                              <span className="cs-badge cs-badge-brand">已安装</span>
                            ) : m.in_drive_cache ? (
                              <span className="cs-badge cs-badge-info">
                                <HardDrive className="h-3 w-3" />
                                Drive 缓存命中
                              </span>
                            ) : (
                              <span className="cs-badge cs-badge-warn">
                                <CloudDownload className="h-3 w-3" />
                                待下载
                              </span>
                            )}
                          </div>
                        </div>
                        {!m.installed && !m.in_drive_cache && (
                          <input
                            type="url"
                            value={modelUrls[m.filename] || ""}
                            onChange={(e) => {
                              const val = e.target.value;
                              setModelUrls((prev) => ({ ...prev, [m.filename]: val }));
                              if (val.trim()) {
                                setSelectedModels((prev) => ({ ...prev, [m.filename]: true }));
                              }
                            }}
                            placeholder="粘贴 HuggingFace / Civitai / 直链 URL（内置模型已自动填充）"
                            className="cs-input mt-2 w-full py-1.5 font-mono text-[11px]"
                          />
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {report.missing_node_repos.length > 0 && (
                <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-secondary)]">
                  <input
                    type="checkbox"
                    checked={autoRestart}
                    onChange={(e) => setAutoRestart(e.target.checked)}
                    className="h-3.5 w-3.5 accent-[var(--brand)]"
                  />
                  安装自定义节点后自动重启远端 ComfyUI 使节点生效
                </label>
              )}
            </>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] px-6 py-3.5">
          <span className="text-[11px] text-[var(--text-muted)]">
            Drive 命中模型将直连拉取，其余通过 HF / aria2c 并行下到云端 SSD。
          </span>
          <div className="flex items-center gap-2">
            <button onClick={onClose} disabled={installing} className="cs-btn-secondary px-4 py-2 text-xs">
              关闭
            </button>
            {report && !report.all_ready && (
              <button
                onClick={handleInstall}
                disabled={installing || (runnerReady && !hasActionable)}
                className="cs-btn-primary px-4 py-2 text-xs"
              >
                {installing ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    正在提交安装…
                  </>
                ) : !runnerReady && !report.instance_id ? (
                  "先唤醒云端 GPU"
                ) : (
                  <>
                    <Download className="h-3.5 w-3.5" />
                    一键补齐所选依赖
                  </>
                )}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
