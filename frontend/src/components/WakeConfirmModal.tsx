import React, { useState } from "react";
import { Cpu, FileCode2, ShieldCheck, Sparkles, X, Zap } from "lucide-react";

export interface WakeConfirmModalProps {
  open: boolean;
  defaultGpu?: string;
  reason?: string;
  busy?: boolean;
  onConfirm: (opts: { gpu_type: string; remember_choice: boolean; use_drive_snapshot: boolean }) => void;
  onOpenNotebookMode: () => void;
  onOpenAuth: () => void;
  onClose: () => void;
}

const GPU_OPTIONS = [
  {
    id: "T4",
    title: "NVIDIA T4",
    vram: "16 GB 显存",
    tag: "性价比推荐",
    desc: "适合 SDXL、Flux.1 Schnell FP8、图生图与日常工作流，消耗算力单元最低。",
  },
  {
    id: "L4",
    title: "NVIDIA L4",
    vram: "24 GB 显存",
    tag: "进阶均衡",
    desc: "适合 Flux Dev、SVD/Wan 图生视频与高分辨率 ControlNet，推理更快。",
  },
  {
    id: "A100",
    title: "NVIDIA A100",
    vram: "40 GB 显存",
    tag: "旗舰算力",
    desc: "适合大模型全精度推理与长视频生成（需 Colab Pro / Pro+ 算力余额）。",
  },
];

export const WakeConfirmModal: React.FC<WakeConfirmModalProps> = ({
  open,
  defaultGpu = "T4",
  reason = "执行当前操作需要云端 ComfyUI 算力引擎",
  busy = false,
  onConfirm,
  onOpenNotebookMode,
  onOpenAuth,
  onClose,
}) => {
  const [gpu, setGpu] = useState(defaultGpu || "T4");
  const [remember, setRemember] = useState(true);
  const [useSnapshot, setUseSnapshot] = useState(true);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="wake-modal-title"
      onClick={() => !busy && onClose()}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-6 shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl border border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]">
              <Zap className="h-5 w-5" />
            </span>
            <div>
              <h3 id="wake-modal-title" className="text-base font-bold text-[var(--text-primary)]">
                唤醒云端 Colab GPU
              </h3>
              <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{reason}</p>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={busy}
            aria-label="关闭"
            className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-5 grid gap-2.5">
          {GPU_OPTIONS.map((opt) => {
            const active = gpu === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => setGpu(opt.id)}
                className={`flex items-start gap-3 rounded-xl border p-3.5 text-left transition ${
                  active
                    ? "border-[var(--brand)] bg-[var(--brand-soft)] shadow-xs"
                    : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                }`}
              >
                <div
                  className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border ${
                    active
                      ? "border-[var(--brand-border)] bg-[var(--brand)] text-[var(--brand-ink)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                  }`}
                >
                  <Cpu className="h-4 w-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-bold text-[var(--text-primary)]">{opt.title}</span>
                    <span className="font-mono text-xs text-[var(--text-secondary)]">{opt.vram}</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                        opt.id === "T4"
                          ? "bg-[var(--brand-soft)] text-[var(--brand)]"
                          : "bg-[var(--bg-well)] text-[var(--text-secondary)]"
                      }`}
                    >
                      {opt.tag}
                    </span>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">{opt.desc}</p>
                </div>
              </button>
            );
          })}
        </div>

        <div className="mt-4 space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-3 text-xs">
          <label className="flex cursor-pointer items-center gap-2 text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={useSnapshot}
              onChange={(e) => setUseSnapshot(e.target.checked)}
              className="h-3.5 w-3.5 accent-[var(--brand)]"
            />
            <Sparkles className="h-3.5 w-3.5 text-[var(--brand)]" />
            <span>优先从 Google Drive 恢复 ComfyUI 环境快照（冷启动加速，无快照时自动回退）</span>
          </label>
          <label className="flex cursor-pointer items-center gap-2 text-[var(--text-primary)]">
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => setRemember(e.target.checked)}
              className="h-3.5 w-3.5 accent-[var(--brand)]"
            />
            <span>记住此 GPU 规格，下次点击直接静默开机（可在算力抽屉随时修改）</span>
          </label>
          <div className="flex items-center gap-1.5 pt-0.5 text-[11px] text-[var(--text-muted)]">
            <ShieldCheck className="h-3.5 w-3.5 text-[var(--brand)]" />
            开机后自动启动空闲看门狗（默认 15 分钟无推理自动释放 GPU，防烧额度）。
          </div>
        </div>

        <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3 text-xs">
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenNotebookMode();
              }}
              className="inline-flex items-center gap-1 font-medium text-[var(--info)] hover:underline"
            >
              <FileCode2 className="h-3.5 w-3.5" />
              改用 .ipynb 零配置模式
            </button>
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenAuth();
              }}
              className="font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:underline"
            >
              检查 Google 授权
            </button>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} disabled={busy} className="cs-btn-secondary px-4 py-2 text-xs">
              取消
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                onConfirm({
                  gpu_type: gpu,
                  remember_choice: remember,
                  use_drive_snapshot: useSnapshot,
                })
              }
              className="cs-btn-primary px-4 py-2 text-xs"
            >
              <Zap className="h-3.5 w-3.5" />
              {busy ? "正在唤醒…" : `启动 ${gpu} 并接入 ComfyUI`}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
