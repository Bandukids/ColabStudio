import React, { useMemo, useRef, useState } from "react";
import {
  Download,
  Film,
  FolderHeart,
  Heart,
  Maximize2,
  Save,
  Search,
  Sparkles,
  Trash2,
  Upload,
  Workflow,
} from "lucide-react";
import type { GalleryItem } from "../hub/api";
import { formatFileSize, formatRelativeTime } from "../hub/helpers";

export interface GalleryProps {
  items: GalleryItem[];
  loading: boolean;
  onRefresh: () => void;
  onImportFile: (file: File) => void;
  onToggleFavorite: (item: GalleryItem) => void;
  onDeleteItem: (item: GalleryItem) => void;
  onGc: () => void;
  onOpenInComfy: (item: GalleryItem) => void;
  onSaveAsWorkflow: (item: GalleryItem) => void;
  onPreview: (items: GalleryItem[], index: number) => void;
}

type GalleryFilter = "all" | "image" | "video" | "favorite" | "api" | "comfy";

const FILTERS: { id: GalleryFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "image", label: "图像" },
  { id: "video", label: "视频" },
  { id: "favorite", label: "已收藏" },
  { id: "api", label: "来自 API" },
  { id: "comfy", label: "来自 ComfyUI" },
];

export const Gallery: React.FC<GalleryProps> = ({
  items,
  loading,
  onImportFile,
  onToggleFavorite,
  onDeleteItem,
  onGc,
  onOpenInComfy,
  onSaveAsWorkflow,
  onPreview,
}) => {
  const [filter, setFilter] = useState<GalleryFilter>("all");
  const [query, setQuery] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((it) => {
      if (filter === "image" && it.kind !== "image") return false;
      if (filter === "video" && it.kind !== "video") return false;
      if (filter === "favorite" && !it.favorite) return false;
      if (filter === "api" && it.source !== "api" && it.source !== "app") return false;
      if (filter === "comfy" && it.source !== "comfy") return false;
      if (!q) return true;
      return (
        it.filename.toLowerCase().includes(q) ||
        it.prompt_summary.toLowerCase().includes(q) ||
        it.app_name.toLowerCase().includes(q) ||
        it.seed.toLowerCase().includes(q)
      );
    });
  }, [items, filter, query]);

  const totalBytes = useMemo(() => items.reduce((acc, it) => acc + (it.bytes || 0), 0), [items]);

  return (
    <div className="mx-auto max-w-[1440px] px-5 pb-14 pt-6">
      <input
        ref={fileRef}
        type="file"
        accept="image/*,video/mp4,video/webm"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onImportFile(f);
          e.target.value = "";
        }}
      />

      {/* Header */}
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-extrabold text-[var(--text-primary)]">离线作品库</h1>
            <span className="cs-badge cs-badge-brand tabular-nums">{items.length} 项</span>
            <span className="cs-badge font-mono tabular-nums">{formatFileSize(totalBytes)}</span>
          </div>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            通过原生 ComfyUI 或外部 <code className="rounded bg-[var(--bg-well)] px-1 py-0.5">/v1</code> API 生成的成图与视频都会自动落盘至本地 <code className="rounded bg-[var(--bg-well)] px-1 py-0.5">data/gallery/</code>，含 PNG 内嵌工作流可一键复现。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button onClick={onGc} className="cs-btn-secondary px-3 py-2 text-xs" title="清理无索引引用的孤立文件">
            <Sparkles className="h-3.5 w-3.5" />
            清理孤立缓存
          </button>
          <button onClick={() => fileRef.current?.click()} className="cs-btn-primary px-3.5 py-2 text-xs">
            <Upload className="h-3.5 w-3.5" />
            导入 PNG / MP4
          </button>
        </div>
      </div>

      {/* Filters & Search */}
      <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-1.5">
          {FILTERS.map((f) => {
            const active = filter === f.id;
            return (
              <button
                key={f.id}
                onClick={() => setFilter(f.id)}
                className={`rounded-full border px-3.5 py-1.5 text-xs font-semibold transition ${
                  active
                    ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                }`}
              >
                {f.label}
              </button>
            );
          })}
        </div>

        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索提示词、Seed、工作流名…"
            aria-label="搜索作品"
            className="cs-input w-full py-2 pl-9 pr-3 text-xs"
          />
        </div>
      </div>

      {/* Grid */}
      {loading && items.length === 0 ? (
        <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="cs-card h-64 animate-pulse bg-[var(--bg-surface)]" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="mt-8 rounded-2xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-elevated)] px-6 py-16 text-center">
          <FolderHeart className="mx-auto h-9 w-9 text-[var(--text-muted)]" />
          <p className="mt-3 text-sm font-bold text-[var(--text-primary)]">
            {items.length === 0 ? "作品库还是空的" : "没有符合当前筛选条件的作品"}
          </p>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            {items.length === 0
              ? "在 ComfyUI 中出图或通过 /v1 API 调用后，作品会自动落盘在这里（Colab 关机后依然随时可浏览与 A/B 对比）。"
              : "试试切换筛选条件或清空搜索关键词。"}
          </p>
          {items.length === 0 && (
            <button onClick={() => fileRef.current?.click()} className="cs-btn-secondary mt-4 px-3.5 py-2 text-xs">
              <Upload className="h-3.5 w-3.5" />
              先手动导入一张 ComfyUI 成图
            </button>
          )}
        </div>
      ) : (
        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {filtered.map((item, idx) => (
            <article
              key={item.id}
              className="cs-card cs-card-hover group flex flex-col overflow-hidden"
            >
              {/* Aspect-safe media preview */}
              <div
                onClick={() => onPreview(filtered, idx)}
                className="relative aspect-[4/3] cursor-zoom-in overflow-hidden border-b border-[var(--border-subtle)] bg-[var(--bg-well)]"
              >
                {item.kind === "video" ? (
                  <>
                    <video
                      src={item.url}
                      muted
                      loop
                      playsInline
                      preload="metadata"
                      className="h-full w-full object-contain transition duration-300 group-hover:scale-[1.02]"
                    />
                    <span className="pointer-events-none absolute left-2.5 top-2.5 inline-flex items-center gap-1 rounded-full bg-black/65 px-2 py-0.5 text-[10px] font-semibold text-white">
                      <Film className="h-3 w-3" />
                      视频
                    </span>
                  </>
                ) : (
                  <img
                    src={item.url}
                    alt={item.filename}
                    loading="lazy"
                    decoding="async"
                    className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]"
                  />
                )}

                {/* Favorite button */}
                <button
                  type="button"
                  aria-label={item.favorite ? "取消收藏" : "收藏作品"}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleFavorite(item);
                  }}
                  className={`absolute right-2.5 top-2.5 flex h-8 w-8 items-center justify-center rounded-full backdrop-blur-md transition ${
                    item.favorite
                      ? "bg-rose-500/90 text-white shadow-sm"
                      : "bg-black/45 text-white/90 opacity-0 group-hover:opacity-100 hover:bg-black/70"
                  }`}
                >
                  <Heart className={`h-3.5 w-3.5 ${item.favorite ? "fill-white" : ""}`} />
                </button>

                {/* Workflow tag */}
                {(item.has_workflow || item.has_prompt) && (
                  <span className="pointer-events-none absolute bottom-2.5 left-2.5 inline-flex items-center gap-1 rounded-full bg-black/62 px-2 py-0.5 text-[10px] font-medium text-emerald-200 backdrop-blur-xs">
                    <Workflow className="h-3 w-3" />
                    可复现工作流
                  </span>
                )}

                {/* Quick zoom pill */}
                <span className="pointer-events-none absolute bottom-2.5 right-2.5 inline-flex items-center gap-1 rounded-full bg-black/62 px-2 py-0.5 text-[10px] font-medium text-white opacity-0 backdrop-blur-xs transition group-hover:opacity-100">
                  <Maximize2 className="h-3 w-3" />
                  预览 / 对比
                </span>
              </div>

              {/* Meta & actions */}
              <div className="flex flex-1 flex-col p-3.5">
                <p
                  className="line-clamp-2 min-h-[2.3rem] text-xs leading-relaxed text-[var(--text-primary)]"
                  title={item.prompt_summary || item.filename}
                >
                  {item.prompt_summary || item.filename}
                </p>

                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px] text-[var(--text-muted)]">
                  <span className="cs-badge px-2 py-0.5 text-[10px]">
                    {item.source === "api" || item.source === "app"
                      ? item.app_name || "API"
                      : item.source === "comfy"
                        ? "ComfyUI"
                        : "导入"}
                  </span>
                  {item.width > 0 && item.height > 0 && (
                    <span className="font-mono tabular-nums">
                      {item.width}×{item.height}
                    </span>
                  )}
                  {item.seed && <span className="font-mono tabular-nums">#{item.seed}</span>}
                </div>

                <div className="mt-3 flex items-center justify-between gap-1 border-t border-[var(--border-subtle)] pt-2.5">
                  <span className="text-[10px] text-[var(--text-muted)]">
                    {formatRelativeTime(item.created_at)}
                  </span>
                  <div className="flex items-center gap-1">
                    {item.has_workflow && (
                      <button
                        onClick={() => onOpenInComfy(item)}
                        title="送回 ComfyUI 画布编辑"
                        className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--brand)]"
                      >
                        <Workflow className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {item.has_prompt && (
                      <button
                        onClick={() => onSaveAsWorkflow(item)}
                        title="存为 API 工作流"
                        className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--brand)]"
                      >
                        <Save className="h-3.5 w-3.5" />
                      </button>
                    )}
                    <a
                      href={item.url}
                      download={item.filename}
                      title="下载原文件"
                      className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      <Download className="h-3.5 w-3.5" />
                    </a>
                    <button
                      onClick={() => onDeleteItem(item)}
                      title="删除作品"
                      className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
};
