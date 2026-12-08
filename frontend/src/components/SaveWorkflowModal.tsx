import React, { useEffect, useState } from "react";
import { Loader2, Save, X } from "lucide-react";
import { hubApi, type WorkflowDraft, type WorkflowRecord } from "../hub/api";
import { slugify } from "../hub/helpers";

export interface SaveWorkflowModalProps {
  open: boolean;
  initialDraft: WorkflowDraft | null;
  onSaved: (wf: WorkflowRecord) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
  onClose: () => void;
}

const CATEGORIES = ["文生图", "图生图", "图生视频", "修复放大", "其他"];
const GPU_TIERS = ["T4 / L4", "T4", "L4 / A100", "A100"];

export const SaveWorkflowModal: React.FC<SaveWorkflowModalProps> = ({
  open,
  initialDraft,
  onSaved,
  onToast,
  onClose,
}) => {
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugTouched, setSlugTouched] = useState(false);
  const [category, setCategory] = useState("文生图");
  const [gpuTier, setGpuTier] = useState("T4 / L4");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open || !initialDraft) return;
    setError("");
    setName(initialDraft.name || "我的工作流");
    setSlug(initialDraft.slug || slugify(initialDraft.name || "", "my-workflow"));
    setSlugTouched(Boolean(initialDraft.id || initialDraft.slug));
    setCategory(initialDraft.category || "文生图");
    setGpuTier(initialDraft.gpu_tier || "T4 / L4");
    setDescription(initialDraft.description || "");
  }, [open, initialDraft]);

  if (!open || !initialDraft) return null;

  const hasPrompt = Object.keys(initialDraft.prompt || {}).length > 0;
  const modelList = initialDraft.deps?.models || [];
  const nodeCount = hasPrompt
    ? Object.keys(initialDraft.prompt || {}).length
    : Array.isArray((initialDraft.workflow as { nodes?: unknown[] })?.nodes)
      ? ((initialDraft.workflow as { nodes?: unknown[] }).nodes?.length ?? 0)
      : 0;

  const handleSave = async () => {
    if (!name.trim()) {
      setError("请填写工作流名称");
      return;
    }
    const cleanSlug = slugify(slug || name, "workflow");
    setSaving(true);
    setError("");
    try {
      const payload = {
        name: name.trim(),
        slug: cleanSlug,
        category,
        description: description.trim(),
        gpu_tier: gpuTier,
        cover_url: initialDraft.cover_url || "",
        deps: initialDraft.deps || { nodes: [], models: [] },
        workflow: initialDraft.workflow || {},
        prompt: initialDraft.prompt || {},
      };
      const saved = initialDraft.id
        ? await hubApi.updateWorkflow(initialDraft.id, payload)
        : await hubApi.createWorkflow(payload);
      onToast(
        initialDraft.id
          ? `已更新工作流「${saved.name}」`
          : `已保存为 API 工作流 /v1/workflows/${saved.slug}/run`,
      );
      onSaved(saved);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[82] flex items-center justify-center bg-black/48 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="save-wf-title"
      onClick={() => !saving && onClose()}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-6 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]">
              <Save className="h-4 w-4" />
            </span>
            <div>
              <h3 id="save-wf-title" className="text-base font-bold text-[var(--text-primary)]">
                {initialDraft.id ? "编辑工作流信息" : "存为 API 工作流"}
              </h3>
              <p className="text-xs text-[var(--text-secondary)]">
                同时保留原生 ComfyUI 画布与 API prompt，保存后立即开放{" "}
                <code className="rounded bg-[var(--bg-well)] px-1 py-0.5 text-[11px]">/v1</code> 调用。
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={saving}
            aria-label="关闭"
            className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3.5 px-6 py-4">
          {error && (
            <div className="rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] px-3.5 py-2.5 text-xs text-[var(--danger)]">
              {error}
            </div>
          )}

          {!hasPrompt && (
            <div className="rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3.5 py-2.5 text-xs leading-relaxed text-[var(--warn)]">
              当前文件仅含 UI 画布（workflow），不含 API prompt。可先保存并在 ComfyUI 中打开，再点顶栏「存为 API 工作流」即可开启接口调用。
            </div>
          )}

          <div>
            <label className="cs-label">工作流名称</label>
            <input
              value={name}
              onChange={(e) => {
                const v = e.target.value;
                setName(v);
                if (!slugTouched) setSlug(slugify(v, "workflow"));
              }}
              placeholder="例如：Flux 胶片人像"
              className="cs-input w-full"
            />
          </div>

          <div>
            <label className="cs-label">API Slug（英文标识，用作路径与 OpenAI model 名）</label>
            <div className="flex items-center gap-1.5">
              <span className="shrink-0 font-mono text-[11px] text-[var(--text-muted)]">/v1/workflows/</span>
              <input
                value={slug}
                onChange={(e) => {
                  setSlugTouched(true);
                  setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, "-"));
                }}
                placeholder="flux-portrait"
                className="cs-input min-w-0 flex-1 py-1.5 font-mono text-xs"
              />
              <span className="shrink-0 font-mono text-[11px] text-[var(--text-muted)]">/run</span>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="cs-label">分类</label>
              <select value={category} onChange={(e) => setCategory(e.target.value)} className="cs-input w-full">
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="cs-label">推荐 GPU</label>
              <select value={gpuTier} onChange={(e) => setGpuTier(e.target.value)} className="cs-input w-full">
                {GPU_TIERS.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="cs-label">备注 / 说明（可选）</label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="简述用途、分辨率或模型说明…"
              className="cs-input w-full"
            />
          </div>

          <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-[11px]">
            <span className={`cs-badge ${hasPrompt ? "cs-badge-brand" : "cs-badge-warn"}`}>
              {hasPrompt ? "API 就绪" : "仅 UI 画布"}
            </span>
            <span className="cs-badge tabular-nums">{nodeCount} 个节点</span>
            <span className="cs-badge tabular-nums">{modelList.length} 个模型依赖</span>
            {modelList.slice(0, 3).map((m) => (
              <span key={m.filename} className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                {m.filename}
              </span>
            ))}
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-[var(--border-subtle)] px-6 py-3.5">
          <button type="button" onClick={onClose} disabled={saving} className="cs-btn-secondary px-4 py-2 text-xs">
            取消
          </button>
          <button type="button" onClick={handleSave} disabled={saving} className="cs-btn-primary px-4 py-2 text-xs">
            {saving ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                保存中…
              </>
            ) : initialDraft.id ? (
              "保存修改"
            ) : (
              "确认保存"
            )}
          </button>
        </div>
      </div>
    </div>
  );
};
