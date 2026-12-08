import React, { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  GitBranch,
  Link2,
  Plus,
  Rocket,
  Save,
  Search,
  Sparkles,
  Store,
  Trash2,
  Upload,
} from "lucide-react";
import { api } from "../api/client";
import type {
  ColabInstance,
  DownloadEngine,
  HfModelResult,
  HfRepoFile,
  Preset,
  PresetModel,
  PresetNode,
  RegistryNode,
  StorageStrategy,
} from "../types";
import { ConfirmDialog } from "./ConfirmDialog";

interface PresetsProps {
  presets: Preset[];
  activeInstance: ColabInstance | null;
  onRefreshPresets: () => Promise<void>;
  onGoLauncher: (presetId: string) => void;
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

type SubTabId = "models" | "nodes" | "config" | "hf_search" | "node_store";

function CompatBadge({ preset }: { preset: Preset }) {
  const models = preset.models || [];
  const hasGguf = models.some((m) => m.model_type === "gguf");
  const hasComfy = models.some((m) => m.model_type !== "gguf");
  if (hasGguf && !hasComfy) {
    return <span className="cs-badge cs-badge-info">llama.cpp GGUF</span>;
  }
  return <span className="cs-badge cs-badge-brand">ComfyUI 预设</span>;
}

export const Presets: React.FC<PresetsProps> = ({
  presets,
  activeInstance,
  onRefreshPresets,
  onGoLauncher,
  onToast,
}) => {
  const [selectedId, setSelectedId] = useState<string>("");
  const [draft, setDraft] = useState<Preset | null>(null);
  const [subTab, setSubTab] = useState<SubTabId>("models");
  const [pendingSwitchId, setPendingSwitchId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  // URL 智能添加
  const [smartUrl, setSmartUrl] = useState("");
  const [resolving, setResolving] = useState(false);

  // 新节点输入
  const [newNodeUrl, setNewNodeUrl] = useState("");
  const [newNodeName, setNewNodeName] = useState("");
  const [saving, setSaving] = useState(false);

  // HuggingFace 模型搜索
  const [hfQuery, setHfQuery] = useState("Qwen3 GGUF");
  const [hfApp, setHfApp] = useState<"" | "llamacpp" | "comfyui">("");
  const [hfLoading, setHfLoading] = useState(false);
  const [hfResults, setHfResults] = useState<HfModelResult[]>([]);
  const [expandedRepo, setExpandedRepo] = useState<string | null>(null);
  const [repoFiles, setRepoFiles] = useState<Record<string, HfRepoFile[]>>({});
  const [loadingRepo, setLoadingRepo] = useState<string | null>(null);

  // ComfyUI-Manager 节点商店
  const [nodeQuery, setNodeQuery] = useState("");
  const [nodeLoading, setNodeLoading] = useState(false);
  const [registryNodes, setRegistryNodes] = useState<RegistryNode[]>([]);

  useEffect(() => {
    if (presets.length > 0 && (!selectedId || !presets.some((p) => p.id === selectedId))) {
      setSelectedId(presets[0].id);
    }
  }, [presets, selectedId]);

  const savedPreset = useMemo(
    () => presets.find((p) => p.id === selectedId) || null,
    [presets, selectedId],
  );

  useEffect(() => {
    if (savedPreset) {
      setDraft(JSON.parse(JSON.stringify(savedPreset)));
    } else {
      setDraft(null);
    }
  }, [savedPreset]);

  const hasUnsaved = useMemo(() => {
    if (!draft || !savedPreset) return false;
    return JSON.stringify(draft) !== JSON.stringify(savedPreset);
  }, [draft, savedPreset]);

  const requestSelectPreset = (nextId: string) => {
    if (nextId === selectedId) return;
    if (hasUnsaved) {
      setPendingSwitchId(nextId);
      return;
    }
    setSelectedId(nextId);
  };

  const handleSave = async () => {
    if (!draft) return;
    setSaving(true);
    try {
      await api.updatePreset(draft.id, {
        name: draft.name,
        description: draft.description,
        gpu_tier: draft.gpu_tier,
        comfy_args: draft.comfy_args,
        drive_strategy_default: draft.drive_strategy_default,
        models: draft.models,
        nodes: draft.nodes,
      });
      await onRefreshPresets();
      onToast("预设已保存");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setSaving(false);
    }
  };

  const handleCreateNew = async () => {
    try {
      const created = await api.createPreset({
        name: "新建自定义预设",
        description: "自定义 ComfyUI / llama.cpp 模型与节点组合",
        gpu_tier: "T4 / L4",
        comfy_args: "--fp8_e4m3fn-unet --preview-method auto",
        drive_strategy_default: "drive_symlink",
        models: [],
        nodes: [
          {
            name: "ComfyUI-Manager",
            repo_url: "https://github.com/ltdrdata/ComfyUI-Manager.git",
            branch: "",
            enabled: true,
          },
        ],
      });
      await onRefreshPresets();
      setSelectedId(created.id);
      onToast("已创建新预设");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const handleDeleteConfirmed = async () => {
    if (!draft) return;
    setConfirmDelete(false);
    try {
      await api.deletePreset(draft.id);
      await onRefreshPresets();
      onToast("预设已删除");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const handleResolveAndAdd = async () => {
    if (!smartUrl.trim() || !draft) return;
    setResolving(true);
    try {
      const res = await api.resolveUrl(smartUrl.trim());
      const newModel: PresetModel = {
        name: res.filename.replace(/\.(safetensors|ckpt|pth|pt|bin|gguf)$/i, ""),
        url: res.normalized_url,
        source: res.source,
        repo_id: res.repo_id,
        repo_path: res.repo_path,
        model_type: res.model_type,
        filename: res.filename,
        storage_strategy: draft.drive_strategy_default || "drive_symlink",
        engine: res.engine || "auto",
        size_hint: res.size_hint,
        enabled: true,
      };
      setDraft({ ...draft, models: [...draft.models, newModel] });
      setSmartUrl("");
      onToast(`已识别 ${res.source} 模型 (${res.model_type})，记得点保存`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setResolving(false);
    }
  };

  const handleAddNode = () => {
    if (!newNodeUrl.trim() || !draft) return;
    const url = newNodeUrl.trim();
    const inferred =
      url.replace(/\/+$/, "").split("/").pop()?.replace(/\.git$/, "") || "custom-node";
    const node: PresetNode = {
      name: newNodeName.trim() || inferred,
      repo_url: url,
      branch: "",
      enabled: true,
    };
    setDraft({ ...draft, nodes: [...draft.nodes, node] });
    setNewNodeUrl("");
    setNewNodeName("");
  };

  const handleSearchHf = async () => {
    setHfLoading(true);
    try {
      const res = await api.searchHfModels(hfQuery, hfApp, 15);
      setHfResults(res.models);
      setExpandedRepo(null);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setHfLoading(false);
    }
  };

  const handleToggleRepoFiles = async (repoId: string) => {
    if (expandedRepo === repoId) {
      setExpandedRepo(null);
      return;
    }
    setExpandedRepo(repoId);
    if (repoFiles[repoId]) return;
    setLoadingRepo(repoId);
    try {
      const res = await api.listHfRepoFiles(repoId);
      setRepoFiles((prev) => ({ ...prev, [repoId]: res.files }));
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setLoadingRepo(null);
    }
  };

  const handleSearchNodeStore = async () => {
    setNodeLoading(true);
    try {
      const res = await api.searchNodeRegistry(nodeQuery, 40);
      setRegistryNodes(res.nodes);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setNodeLoading(false);
    }
  };

  useEffect(() => {
    if (subTab === "node_store" && registryNodes.length === 0) {
      void handleSearchNodeStore();
    }
  }, [subTab]);

  const handleExportJson = () => {
    if (!draft) return;
    const blob = new Blob([JSON.stringify(draft, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${draft.name.replace(/\s+/g, "_")}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  };

  const handleImportJson = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const parsed = JSON.parse(String(reader.result));
        const created = await api.createPreset({
          name: parsed.name || file.name.replace(".json", ""),
          description: parsed.description || "",
          gpu_tier: parsed.gpu_tier || "T4 / L4",
          comfy_args: parsed.comfy_args || "--preview-method auto",
          drive_strategy_default: parsed.drive_strategy_default || "drive_symlink",
          models: parsed.models || [],
          nodes: parsed.nodes || [],
        });
        await onRefreshPresets();
        setSelectedId(created.id);
        onToast("预设 JSON 导入成功");
      } catch (err) {
        onToast(`导入失败: ${err instanceof Error ? err.message : String(err)}`, "err");
      }
    };
    reader.readAsText(file);
    e.target.value = "";
  };

  const formatSize = (bytes: number) => {
    if (!bytes) return "";
    if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
    if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
    return `${(bytes / 1024).toFixed(0)} KB`;
  };

  return (
    <div className="grid gap-5 md:grid-cols-12">
      {/* 左侧预设列表 */}
      <aside className="space-y-3.5 md:col-span-4 xl:col-span-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-bold text-[var(--text-primary)]">工作流预设包</h2>
          <div className="flex items-center gap-2">
            <label
              className="cs-btn-secondary cursor-pointer p-2"
              title="导入 JSON"
            >
              <Upload className="h-4 w-4" />
              <input type="file" accept=".json" onChange={handleImportJson} className="hidden" />
            </label>
            <button onClick={handleCreateNew} className="cs-btn-primary px-3 py-2 text-xs">
              <Plus className="h-4 w-4" />
              新建
            </button>
          </div>
        </div>

        <div className="space-y-2.5">
          {presets.map((p) => {
            const active = p.id === selectedId;
            return (
              <div
                key={p.id}
                onClick={() => requestSelectPreset(p.id)}
                className={`cursor-pointer rounded-2xl border p-4 transition ${
                  active
                    ? "border-[var(--brand)] bg-[var(--brand-soft)] shadow-sm"
                    : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="text-sm font-bold leading-snug text-[var(--text-primary)]">
                    {p.name}
                  </div>
                  <span className="shrink-0 rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--text-secondary)]">
                    {p.gpu_tier}
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <CompatBadge preset={p} />
                </div>
                <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                  {p.description}
                </p>
                <div className="mt-2.5 flex items-center gap-2.5 font-mono text-xs text-[var(--text-muted)]">
                  <span>{p.models.length} 模型</span>
                  <span>·</span>
                  <span>{p.nodes.length} 节点</span>
                </div>
              </div>
            );
          })}
        </div>
      </aside>

      {/* 右侧编辑器 & 商店 */}
      <section className="cs-card p-6 md:col-span-8 xl:col-span-9">
        {draft ? (
          <div className="space-y-5">
            {/* 头部操作条 */}
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-lg font-bold text-[var(--text-primary)]">{draft.name}</h3>
                  <CompatBadge preset={draft} />
                  {hasUnsaved && (
                    <span className="cs-badge cs-badge-warn inline-flex items-center gap-1">
                      <AlertCircle className="h-3 w-3" />
                      未保存
                    </span>
                  )}
                </div>
                <p className="mt-1 text-sm text-[var(--text-secondary)]">{draft.description}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={handleSave}
                  disabled={saving}
                  className="cs-btn-primary px-3.5 py-2 text-sm"
                >
                  <Save className="h-4 w-4" />
                  {saving ? "保存中..." : hasUnsaved ? "保存修改 *" : "保存修改"}
                </button>
                {activeInstance && (
                  <button
                    onClick={async () => {
                      try {
                        await handleSave();
                        await api.deployPreset(activeInstance.id, draft.id);
                        onToast("已下发部署到当前 Colab 实例");
                      } catch (err) {
                        onToast(err instanceof Error ? err.message : String(err), "err");
                      }
                    }}
                    className="cs-btn-secondary px-3.5 py-2 text-sm text-[var(--info)]"
                  >
                    <Rocket className="h-4 w-4" />
                    部署到当前实例
                  </button>
                )}
                <button
                  onClick={() => onGoLauncher(draft.id)}
                  className="cs-btn-secondary px-3.5 py-2 text-sm"
                >
                  生成启动器
                </button>
                <button
                  onClick={async () => {
                    const cloned = await api.clonePreset(draft.id);
                    await onRefreshPresets();
                    setSelectedId(cloned.id);
                    onToast("已克隆预设");
                  }}
                  title="克隆预设"
                  aria-label="克隆预设"
                  className="cs-btn-secondary p-2"
                >
                  <Copy className="h-4 w-4" />
                </button>
                <button
                  onClick={handleExportJson}
                  title="导出 JSON"
                  aria-label="导出 JSON"
                  className="cs-btn-secondary p-2"
                >
                  <Download className="h-4 w-4" />
                </button>
                <button
                  onClick={() => setConfirmDelete(true)}
                  title="删除预设"
                  aria-label="删除预设"
                  className="cs-btn-danger p-2"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>

            {/* 子页签 */}
            <div className="flex flex-wrap gap-2 border-b border-[var(--border-subtle)] pb-3">
              {[
                { id: "models", label: `模型清单 (${draft.models.length})` },
                { id: "nodes", label: `自定义节点 (${draft.nodes.length})` },
                { id: "hf_search", label: "HuggingFace 模型搜索" },
                { id: "node_store", label: "ComfyUI 节点商店" },
                { id: "config", label: "基础信息与参数" },
              ].map((t) => (
                <button
                  key={t.id}
                  onClick={() => setSubTab(t.id as SubTabId)}
                  className={`rounded-xl border px-3.5 py-2 text-sm font-semibold transition ${
                    subTab === t.id
                      ? "border-[var(--brand)] bg-[var(--brand-soft)] text-[var(--brand)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {subTab === "models" && (
              <div className="space-y-4">
                <div className="cs-panel flex flex-wrap gap-2.5 p-3.5">
                  <div className="flex min-w-[260px] flex-1 items-center gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-input)] px-3.5">
                    <Link2 className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                    <input
                      value={smartUrl}
                      onChange={(e) => setSmartUrl(e.target.value)}
                      onKeyDown={(e) => e.key === "Enter" && handleResolveAndAdd()}
                      placeholder="粘贴 HuggingFace / Civitai / 直链 URL，自动识别目录与加速引擎..."
                      className="w-full bg-transparent py-2.5 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
                    />
                  </div>
                  <button
                    onClick={handleResolveAndAdd}
                    disabled={resolving || !smartUrl.trim()}
                    className="cs-btn-primary px-4 py-2.5 text-sm"
                  >
                    <Sparkles className="h-4 w-4" />
                    {resolving ? "解析中..." : "自动解析并添加"}
                  </button>
                </div>

                <div className="cs-panel overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)]">
                      <tr>
                        <th className="px-3.5 py-2.5 font-semibold">启用</th>
                        <th className="px-3.5 py-2.5 font-semibold">文件名 / 名称</th>
                        <th className="px-3.5 py-2.5 font-semibold">目标目录</th>
                        <th className="px-3.5 py-2.5 font-semibold">存储策略</th>
                        <th className="px-3.5 py-2.5 font-semibold">加速引擎</th>
                        <th className="px-3.5 py-2.5 font-semibold">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {draft.models.length === 0 ? (
                        <tr>
                          <td
                            colSpan={6}
                            className="py-10 text-center text-sm text-[var(--text-muted)]"
                          >
                            暂无模型，可粘贴链接或在【HuggingFace 模型搜索】中添加
                          </td>
                        </tr>
                      ) : (
                        draft.models.map((m, idx) => (
                          <tr key={idx} className="hover:bg-[var(--bg-surface)]/70">
                            <td className="px-3.5 py-2.5">
                              <input
                                type="checkbox"
                                checked={m.enabled}
                                onChange={(e) => {
                                  const next = [...draft.models];
                                  next[idx] = { ...m, enabled: e.target.checked };
                                  setDraft({ ...draft, models: next });
                                }}
                                className="h-4 w-4 accent-[var(--brand)]"
                              />
                            </td>
                            <td className="px-3.5 py-2.5">
                              <div className="font-mono font-semibold text-[var(--text-primary)]">
                                {m.filename}
                              </div>
                              <div
                                className="max-w-[280px] truncate text-xs text-[var(--text-muted)]"
                                title={m.url}
                              >
                                {m.size_hint ? `${m.size_hint} · ` : ""}
                                {m.url}
                              </div>
                            </td>
                            <td className="px-3.5 py-2.5">
                              <select
                                value={m.model_type}
                                onChange={(e) => {
                                  const next = [...draft.models];
                                  next[idx] = { ...m, model_type: e.target.value };
                                  setDraft({ ...draft, models: next });
                                }}
                                className="cs-input py-1 font-mono text-xs"
                              >
                                {MODEL_TYPES.map((t) => (
                                  <option key={t} value={t}>
                                    {t}
                                  </option>
                                ))}
                              </select>
                            </td>
                            <td className="px-3.5 py-2.5">
                              <select
                                value={m.storage_strategy}
                                onChange={(e) => {
                                  const next = [...draft.models];
                                  next[idx] = {
                                    ...m,
                                    storage_strategy: e.target.value as StorageStrategy,
                                  };
                                  setDraft({ ...draft, models: next });
                                }}
                                className="cs-input py-1 text-xs"
                              >
                                <option value="drive_symlink">Drive 软链 (省SSD)</option>
                                <option value="drive_copy">Drive 缓存→SSD (最快)</option>
                                <option value="local_ssd">仅本地 SSD (临时)</option>
                              </select>
                            </td>
                            <td className="px-3.5 py-2.5">
                              <select
                                value={m.engine}
                                onChange={(e) => {
                                  const next = [...draft.models];
                                  next[idx] = { ...m, engine: e.target.value as DownloadEngine };
                                  setDraft({ ...draft, models: next });
                                }}
                                className="cs-input py-1 font-mono text-xs"
                              >
                                <option value="auto">auto</option>
                                <option value="hf_transfer">hf_transfer</option>
                                <option value="aria2c">aria2c 16x</option>
                                <option value="urllib">urllib</option>
                              </select>
                            </td>
                            <td className="px-3.5 py-2.5">
                              <button
                                onClick={() => {
                                  const next = draft.models.filter((_, i) => i !== idx);
                                  setDraft({ ...draft, models: next });
                                }}
                                aria-label="移除模型"
                                className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                              >
                                <Trash2 className="h-4 w-4" />
                              </button>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {subTab === "nodes" && (
              <div className="space-y-4">
                <div className="cs-panel flex flex-wrap gap-2.5 p-3.5">
                  <input
                    value={newNodeName}
                    onChange={(e) => setNewNodeName(e.target.value)}
                    placeholder="节点名称（可选）"
                    className="cs-input w-44"
                  />
                  <input
                    value={newNodeUrl}
                    onChange={(e) => setNewNodeUrl(e.target.value)}
                    placeholder="GitHub 仓库 URL，如 https://github.com/ltdrdata/ComfyUI-Manager.git"
                    className="cs-input min-w-[240px] flex-1 font-mono"
                  />
                  <button
                    onClick={handleAddNode}
                    disabled={!newNodeUrl.trim()}
                    className="cs-btn-primary px-4 py-2.5 text-sm"
                  >
                    <Plus className="h-4 w-4" />
                    添加节点
                  </button>
                </div>

                <div className="space-y-2.5">
                  {draft.nodes.map((n, idx) => (
                    <div
                      key={idx}
                      className="cs-panel flex items-center justify-between gap-3 px-4 py-3"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <input
                          type="checkbox"
                          checked={n.enabled}
                          onChange={(e) => {
                            const next = [...draft.nodes];
                            next[idx] = { ...n, enabled: e.target.checked };
                            setDraft({ ...draft, nodes: next });
                          }}
                          className="h-4 w-4 accent-[var(--brand)]"
                        />
                        <GitBranch className="h-4 w-4 shrink-0 text-[var(--info)]" />
                        <div className="min-w-0">
                          <div className="text-sm font-bold text-[var(--text-primary)]">
                            {n.name}
                          </div>
                          <div className="truncate font-mono text-xs text-[var(--text-muted)]">
                            {n.repo_url}
                          </div>
                        </div>
                      </div>
                      <button
                        onClick={() =>
                          setDraft({ ...draft, nodes: draft.nodes.filter((_, i) => i !== idx) })
                        }
                        aria-label="移除节点"
                        className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {subTab === "hf_search" && (
              <div className="space-y-4">
                <div className="cs-panel flex flex-wrap gap-2.5 p-3.5">
                  <div className="flex min-w-[220px] flex-1 items-center gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-input)] px-3.5">
                    <Search className="h-4 w-4 text-[var(--text-muted)]" />
                    <input
                      value={hfQuery}
                      onChange={(e) => setHfQuery(e.target.value)}
                      onKeyDown={(e) => e.key === "Enter" && handleSearchHf()}
                      placeholder="搜索 HuggingFace 仓库，如 Qwen3 GGUF, flux1-dev, wan2.1"
                      className="w-full bg-transparent py-2.5 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
                    />
                  </div>
                  <select
                    value={hfApp}
                    onChange={(e) => setHfApp(e.target.value as "" | "llamacpp" | "comfyui")}
                    className="cs-input"
                  >
                    <option value="">全部类型</option>
                    <option value="llamacpp">仅 GGUF (llama.cpp)</option>
                    <option value="comfyui">ComfyUI 模型</option>
                  </select>
                  <button
                    onClick={handleSearchHf}
                    disabled={hfLoading}
                    className="cs-btn-primary px-4 py-2.5 text-sm"
                  >
                    {hfLoading ? "搜索中..." : "搜索仓库"}
                  </button>
                </div>

                <div className="space-y-2.5">
                  {hfResults.length === 0 ? (
                    <div className="cs-panel border-dashed py-12 text-center text-sm text-[var(--text-muted)]">
                      输入关键词点击搜索，可展开仓库文件树并一键加入预设或直接下载
                    </div>
                  ) : (
                    hfResults.map((repo) => {
                      const isOpen = expandedRepo === repo.repo_id;
                      const files = repoFiles[repo.repo_id] || [];
                      return (
                        <div key={repo.repo_id} className="cs-panel overflow-hidden">
                          <button
                            onClick={() => handleToggleRepoFiles(repo.repo_id)}
                            className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-[var(--bg-surface)]"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              {isOpen ? (
                                <ChevronDown className="h-4 w-4 shrink-0 text-[var(--brand)]" />
                              ) : (
                                <ChevronRight className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                              )}
                              <span className="truncate font-mono text-sm font-bold text-[var(--text-primary)]">
                                {repo.repo_id}
                              </span>
                            </div>
                            <div className="flex shrink-0 items-center gap-3 font-mono text-xs text-[var(--text-muted)]">
                              <span>↓ {repo.downloads.toLocaleString()}</span>
                              <span>♥ {repo.likes.toLocaleString()}</span>
                            </div>
                          </button>

                          {isOpen && (
                            <div className="border-t border-[var(--border-subtle)] px-4 py-3">
                              {loadingRepo === repo.repo_id ? (
                                <div className="py-4 text-center text-sm text-[var(--text-muted)]">
                                  正在读取仓库文件树...
                                </div>
                              ) : files.length === 0 ? (
                                <div className="py-4 text-center text-sm text-[var(--text-muted)]">
                                  未发现常见模型权重文件
                                </div>
                              ) : (
                                <div className="space-y-2">
                                  {files.map((f) => (
                                    <div
                                      key={f.path}
                                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-sm"
                                    >
                                      <div className="min-w-0">
                                        <div className="flex items-center gap-2">
                                          <span className="truncate font-mono font-semibold text-[var(--text-primary)]">
                                            {f.filename}
                                          </span>
                                          {f.quant && (
                                            <span className="cs-badge cs-badge-info font-mono text-[11px]">
                                              {f.quant}
                                            </span>
                                          )}
                                          {f.is_mmproj && (
                                            <span className="cs-badge cs-badge-warn font-mono text-[11px]">
                                              mmproj
                                            </span>
                                          )}
                                        </div>
                                        <div className="mt-0.5 font-mono text-xs text-[var(--text-muted)]">
                                          {f.suggested_category} · {formatSize(f.size_bytes)}
                                        </div>
                                      </div>

                                      <div className="flex items-center gap-2">
                                        <button
                                          onClick={() => {
                                            const model: PresetModel = {
                                              name: f.filename.replace(
                                                /\.(safetensors|ckpt|pth|pt|bin|gguf)$/i,
                                                "",
                                              ),
                                              url: `https://huggingface.co/${repo.repo_id}/resolve/main/${f.path}`,
                                              source: "huggingface",
                                              repo_id: repo.repo_id,
                                              repo_path: f.path,
                                              model_type: f.suggested_category,
                                              filename: f.filename,
                                              storage_strategy:
                                                draft.drive_strategy_default || "drive_symlink",
                                              engine: "hf_transfer",
                                              size_hint: formatSize(f.size_bytes),
                                              enabled: true,
                                            };
                                            setDraft({
                                              ...draft,
                                              models: [...draft.models, model],
                                            });
                                            onToast(`已将 ${f.filename} 加入当前预设（记得点保存）`);
                                          }}
                                          className="cs-btn-secondary px-2.5 py-1 text-xs text-[var(--brand)]"
                                        >
                                          + 加入预设
                                        </button>
                                        {activeInstance && (
                                          <button
                                            onClick={async () => {
                                              try {
                                                await api.quickDownload(activeInstance.id, {
                                                  url: `https://huggingface.co/${repo.repo_id}/resolve/main/${f.path}`,
                                                  filename: f.filename,
                                                  model_type: f.suggested_category,
                                                  storage_strategy: "drive_symlink",
                                                  engine: "hf_transfer",
                                                });
                                                onToast(`已推送 ${f.filename} 到下载队列`);
                                              } catch (err) {
                                                onToast(
                                                  err instanceof Error ? err.message : String(err),
                                                  "err",
                                                );
                                              }
                                            }}
                                            className="cs-btn-primary px-2.5 py-1 text-xs"
                                          >
                                            立即下载
                                          </button>
                                        )}
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            )}

            {subTab === "node_store" && (
              <div className="space-y-4">
                <div className="cs-panel flex flex-wrap gap-2.5 p-3.5">
                  <div className="flex min-w-[220px] flex-1 items-center gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-input)] px-3.5">
                    <Store className="h-4 w-4 text-[var(--text-muted)]" />
                    <input
                      value={nodeQuery}
                      onChange={(e) => setNodeQuery(e.target.value)}
                      onKeyDown={(e) => e.key === "Enter" && handleSearchNodeStore()}
                      placeholder="搜索 ComfyUI-Manager 官方节点索引（如 Impact, ControlNet, KJNodes, GGUF）"
                      className="w-full bg-transparent py-2.5 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
                    />
                  </div>
                  <button
                    onClick={handleSearchNodeStore}
                    disabled={nodeLoading}
                    className="cs-btn-primary px-4 py-2.5 text-sm"
                  >
                    {nodeLoading ? "加载中..." : "搜索节点商店"}
                  </button>
                </div>

                <div className="grid gap-3 sm:grid-cols-2">
                  {registryNodes.map((n) => (
                    <div
                      key={`${n.id}-${n.git_url}`}
                      className="cs-panel flex flex-col justify-between p-4"
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <div className="text-sm font-bold text-[var(--text-primary)]">
                            {n.title}
                          </div>
                          {n.author && (
                            <span className="cs-badge shrink-0 font-mono text-[11px]">
                              {n.author}
                            </span>
                          )}
                        </div>
                        <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                          {n.description}
                        </p>
                        <div className="mt-2 truncate font-mono text-xs text-[var(--text-muted)]">
                          {n.git_url}
                        </div>
                      </div>

                      <div className="mt-3.5 flex items-center gap-2">
                        <button
                          onClick={() => {
                            const inferred =
                              n.git_url
                                .replace(/\/+$/, "")
                                .split("/")
                                .pop()
                                ?.replace(/\.git$/, "") || n.title;
                            if (draft.nodes.some((x) => x.repo_url === n.git_url)) {
                              onToast("该节点已在当前预设中");
                              return;
                            }
                            setDraft({
                              ...draft,
                              nodes: [
                                ...draft.nodes,
                                { name: inferred, repo_url: n.git_url, branch: "", enabled: true },
                              ],
                            });
                            onToast(`已将 ${inferred} 加入预设（记得点保存）`);
                          }}
                          className="cs-btn-secondary px-3 py-1.5 text-xs text-[var(--brand)]"
                        >
                          + 加入预设
                        </button>
                        {activeInstance && (
                          <button
                            onClick={async () => {
                              try {
                                await api.installNodes(activeInstance.id, [n.git_url]);
                                onToast(`已下发安装节点 ${n.title}`);
                              } catch (err) {
                                onToast(err instanceof Error ? err.message : String(err), "err");
                              }
                            }}
                            className="cs-btn-primary px-3 py-1.5 text-xs"
                          >
                            安装到当前实例
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {subTab === "config" && (
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label className="cs-label">预设名称</label>
                  <input
                    value={draft.name}
                    onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                    className="cs-input w-full"
                  />
                </div>
                <div>
                  <label className="cs-label">推荐显卡等级</label>
                  <input
                    value={draft.gpu_tier}
                    onChange={(e) => setDraft({ ...draft, gpu_tier: e.target.value })}
                    className="cs-input w-full"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="cs-label">描述说明</label>
                  <textarea
                    rows={2}
                    value={draft.description}
                    onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                    className="cs-input w-full"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="cs-label">默认 ComfyUI 启动参数</label>
                  <input
                    value={draft.comfy_args}
                    onChange={(e) => setDraft({ ...draft, comfy_args: e.target.value })}
                    className="cs-input w-full font-mono"
                  />
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="py-12 text-center text-sm text-[var(--text-muted)]">请选择左侧预设</div>
        )}
      </section>

      <ConfirmDialog
        open={pendingSwitchId !== null}
        title="放弃未保存的预设修改？"
        description="当前预设存在尚未保存的模型、节点或参数更改。直接切换将会丢失这些修改。"
        confirmLabel="放弃并切换"
        tone="warn"
        onCancel={() => setPendingSwitchId(null)}
        onConfirm={() => {
          const next = pendingSwitchId;
          setPendingSwitchId(null);
          if (next) setSelectedId(next);
        }}
      />

      <ConfirmDialog
        open={confirmDelete}
        title="删除此工作流预设？"
        description={`确定删除「${draft?.name || ""}」吗？该操作无法撤销，但不会删除已下载到 Google Drive 的模型文件。`}
        confirmLabel="确认删除"
        tone="danger"
        onCancel={() => setConfirmDelete(false)}
        onConfirm={handleDeleteConfirmed}
      />
    </div>
  );
};
