import React, { useEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  Heart,
  MoveHorizontal,
  Play,
  Save,
  SlidersHorizontal,
  Workflow,
  X,
} from "lucide-react";
import type { GalleryItem } from "../hub/api";
import { formatFileSize, formatRelativeTime } from "../hub/helpers";

export interface MediaLightboxProps {
  items: GalleryItem[];
  index: number;
  onClose: () => void;
  onIndexChange: (next: number) => void;
  onToggleFavorite?: (item: GalleryItem) => void;
  onOpenInComfy?: (item: GalleryItem) => void;
  onSaveAsWorkflow?: (item: GalleryItem) => void;
}

type CompareMode = "single" | "wipe" | "split";

export const MediaLightbox: React.FC<MediaLightboxProps> = ({
  items,
  index,
  onClose,
  onIndexChange,
  onToggleFavorite,
  onOpenInComfy,
  onSaveAsWorkflow,
}) => {
  const [mode, setMode] = useState<CompareMode>("single");
  const [compareIdx, setCompareIdx] = useState<number>(index > 0 ? index - 1 : Math.min(items.length - 1, 1));
  const [wipePct, setWipePct] = useState(50);
  const draggingRef = useRef(false);
  const stageRef = useRef<HTMLDivElement | null>(null);

  const item = items[index];
  const canCompare = items.length >= 2 && item?.kind === "image";
  const imageIndices = items
    .map((it, i) => (it.kind === "image" && i !== index ? i : -1))
    .filter((i) => i >= 0);
  const compareItem =
    canCompare && items[compareIdx]?.kind === "image" && compareIdx !== index
      ? items[compareIdx]
      : imageIndices.length > 0
        ? items[imageIndices[0]]
        : null;

  useEffect(() => {
    if (!item) return;
    if (item.kind !== "image" || imageIndices.length === 0) {
      setMode("single");
    } else if (compareIdx === index || items[compareIdx]?.kind !== "image") {
      setCompareIdx(imageIndices[0]);
    }
  }, [index, item?.id, items.length]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft" && index > 0) onIndexChange(index - 1);
      if (e.key === "ArrowRight" && index < items.length - 1) onIndexChange(index + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [index, items.length, onClose, onIndexChange]);

  const updateWipeFromClientX = (clientX: number) => {
    const el = stageRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = ((clientX - rect.left) / rect.width) * 100;
    setWipePct(Math.max(2, Math.min(98, pct)));
  };

  if (!item) return null;

  return (
    <div
      className="fixed inset-0 z-[90] flex flex-col bg-black/90 text-white backdrop-blur-md"
      role="dialog"
      aria-modal="true"
      aria-label="作品预览"
      onClick={onClose}
    >
      {/* Top toolbar */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-black/45 px-4 py-2.5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="truncate text-sm font-semibold">{item.app_name || item.filename}</span>
          <span className="rounded-full bg-white/10 px-2 py-0.5 font-mono text-[11px] text-white/75 tabular-nums">
            {index + 1} / {items.length}
          </span>
          {item.width > 0 && item.height > 0 && (
            <span className="hidden rounded-full bg-white/10 px-2 py-0.5 font-mono text-[11px] text-white/75 sm:inline tabular-nums">
              {item.width} × {item.height}
            </span>
          )}
          <span className="hidden text-xs text-white/55 md:inline">{formatFileSize(item.bytes)}</span>
          {item.seed && (
            <span className="hidden rounded-full border border-white/15 px-2 py-0.5 font-mono text-[11px] text-white/75 lg:inline tabular-nums">
              Seed {item.seed}
            </span>
          )}
          {(item.has_workflow || item.has_prompt) && (
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-200">
              <Workflow className="h-3 w-3" />
              含工作流
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {canCompare && compareItem && (
            <div className="mr-1 inline-flex items-center rounded-lg border border-white/15 bg-white/5 p-0.5 text-xs">
              <button
                onClick={() => setMode("single")}
                className={`rounded-md px-2.5 py-1 font-medium transition ${
                  mode === "single" ? "bg-white text-black" : "text-white/80 hover:text-white"
                }`}
              >
                单图
              </button>
              <button
                onClick={() => setMode("wipe")}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
                  mode === "wipe" ? "bg-white text-black" : "text-white/80 hover:text-white"
                }`}
              >
                <SlidersHorizontal className="h-3 w-3" />
                卷帘对比
              </button>
              <button
                onClick={() => setMode("split")}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
                  mode === "split" ? "bg-white text-black" : "text-white/80 hover:text-white"
                }`}
              >
                <Columns2 className="h-3 w-3" />
                并排对比
              </button>
            </div>
          )}

          {mode !== "single" && imageIndices.length > 0 && (
            <select
              value={compareItem ? items.indexOf(compareItem) : imageIndices[0]}
              onChange={(e) => setCompareIdx(Number(e.target.value))}
              aria-label="选择对比图像"
              className="rounded-lg border border-white/20 bg-black/60 px-2 py-1 text-xs text-white focus:outline-none"
            >
              {imageIndices.map((idx) => (
                <option key={items[idx].id} value={idx} className="bg-zinc-900">
                  对比 #{idx + 1} · {(items[idx].seed ? `Seed ${items[idx].seed}` : items[idx].filename).slice(0, 22)}
                </option>
              ))}
            </select>
          )}

          {onToggleFavorite && (
            <button
              onClick={() => onToggleFavorite(item)}
              className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                item.favorite
                  ? "border-rose-400/50 bg-rose-500/20 text-rose-200"
                  : "border-white/15 bg-white/10 text-white/85 hover:bg-white/20"
              }`}
            >
              <Heart className={`h-3.5 w-3.5 ${item.favorite ? "fill-rose-400 text-rose-400" : ""}`} />
              {item.favorite ? "已收藏" : "收藏"}
            </button>
          )}

          {onOpenInComfy && item.has_workflow && (
            <button
              onClick={() => {
                onClose();
                onOpenInComfy(item);
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-white/10 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-white/20"
            >
              <Play className="h-3.5 w-3.5" />
              送回 ComfyUI
            </button>
          )}

          {onSaveAsWorkflow && item.has_prompt && (
            <button
              onClick={() => {
                onClose();
                onSaveAsWorkflow(item);
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-400/40 bg-emerald-500/20 px-2.5 py-1.5 text-xs font-medium text-emerald-100 hover:bg-emerald-500/30"
            >
              <Save className="h-3.5 w-3.5" />
              存为 API 工作流
            </button>
          )}

          <a
            href={item.url}
            download={item.filename}
            className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-white/10 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-white/20"
          >
            <Download className="h-3.5 w-3.5" />
            下载
          </a>

          <button
            onClick={onClose}
            aria-label="关闭预览"
            className="rounded-lg border border-white/15 bg-white/10 p-1.5 text-white hover:bg-white/20"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Main viewport */}
      <div className="relative flex min-h-0 flex-1 items-center justify-center p-4">
        {index > 0 && mode === "single" && (
          <button
            aria-label="上一张"
            onClick={(e) => {
              e.stopPropagation();
              onIndexChange(index - 1);
            }}
            className="absolute left-4 z-10 rounded-full border border-white/20 bg-black/55 p-2.5 text-white hover:bg-black/80"
          >
            <ChevronLeft className="h-5 w-5" />
          </button>
        )}

        <div
          className="flex h-full w-full items-center justify-center"
          onClick={(e) => e.stopPropagation()}
        >
          {item.kind === "video" ? (
            <video
              src={item.url}
              controls
              autoPlay
              loop
              className="max-h-full max-w-full rounded-xl shadow-2xl"
            />
          ) : mode === "wipe" && compareItem ? (
            <div
              ref={stageRef}
              className="relative inline-flex max-h-full max-w-full select-none overflow-hidden rounded-xl shadow-2xl cursor-ew-resize"
              onPointerDown={(e) => {
                draggingRef.current = true;
                (e.currentTarget as HTMLDivElement).setPointerCapture(e.pointerId);
                updateWipeFromClientX(e.clientX);
              }}
              onPointerMove={(e) => {
                if (draggingRef.current) updateWipeFromClientX(e.clientX);
              }}
              onPointerUp={() => {
                draggingRef.current = false;
              }}
            >
              <img
                src={compareItem.url}
                alt={compareItem.filename}
                draggable={false}
                className="block max-h-[78vh] max-w-[88vw] object-contain"
              />
              <div
                className="pointer-events-none absolute inset-0 overflow-hidden"
                style={{ clipPath: `inset(0 ${100 - wipePct}% 0 0)` }}
              >
                <img
                  src={item.url}
                  alt={item.filename}
                  draggable={false}
                  className="h-full w-full object-contain"
                />
              </div>
              <span className="pointer-events-none absolute left-3 top-3 rounded-md bg-black/65 px-2 py-0.5 text-[11px] font-semibold">
                A · 当前 #{index + 1}
              </span>
              <span className="pointer-events-none absolute right-3 top-3 rounded-md bg-black/65 px-2 py-0.5 text-[11px] font-semibold">
                B · 对比 #{items.indexOf(compareItem) + 1}
              </span>
              <div className="lb-wipe-line" style={{ left: `${wipePct}%` }}>
                <div className="lb-wipe-knob">
                  <MoveHorizontal className="h-4 w-4" />
                </div>
              </div>
            </div>
          ) : mode === "split" && compareItem ? (
            <div className="grid h-full w-full max-w-[1400px] grid-cols-1 gap-3 md:grid-cols-2">
              {[
                { label: `A · 当前 #${index + 1}`, it: item },
                { label: `B · 对比 #${items.indexOf(compareItem) + 1}`, it: compareItem },
              ].map((pane) => (
                <div
                  key={pane.label}
                  className="relative flex min-h-0 flex-col items-center justify-center rounded-xl border border-white/10 bg-black/40 p-2"
                >
                  <span className="absolute left-3 top-3 rounded-md bg-black/70 px-2 py-0.5 text-[11px] font-semibold">
                    {pane.label} {pane.it.seed ? `· Seed ${pane.it.seed}` : ""}
                  </span>
                  <img
                    src={pane.it.url}
                    alt={pane.it.filename}
                    className="max-h-[74vh] max-w-full rounded-lg object-contain"
                  />
                </div>
              ))}
            </div>
          ) : (
            <img
              src={item.url}
              alt={item.filename}
              className="max-h-[78vh] max-w-[90vw] rounded-xl object-contain shadow-2xl"
            />
          )}
        </div>

        {index < items.length - 1 && mode === "single" && (
          <button
            aria-label="下一张"
            onClick={(e) => {
              e.stopPropagation();
              onIndexChange(index + 1);
            }}
            className="absolute right-4 z-10 rounded-full border border-white/20 bg-black/55 p-2.5 text-white hover:bg-black/80"
          >
            <ChevronRight className="h-5 w-5" />
          </button>
        )}
      </div>

      {/* Caption bar */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 bg-black/50 px-5 py-2.5 text-xs text-white/75"
        onClick={(e) => e.stopPropagation()}
      >
        <p className="max-w-4xl truncate" title={item.prompt_summary || item.filename}>
          {item.prompt_summary || `文件：${item.filename}`}
        </p>
        <span className="shrink-0 text-white/50">
          {item.source === "api" || item.source === "app"
            ? "来自 /v1 API"
            : item.source === "comfy"
              ? "自动捕获自 ComfyUI"
              : "手动导入"}
          {" · "}
          {formatRelativeTime(item.created_at)}
        </span>
      </div>
    </div>
  );
};
