import React, { useEffect, useRef, useState } from "react";
import { Send, Terminal, X } from "lucide-react";
import { api } from "../api/client";
import type { ColabInstance, LogEntry } from "../types";

interface TerminalDrawerProps {
  open: boolean;
  onClose: () => void;
  activeInstance: ColabInstance | null;
}

const SOURCES = ["all", "comfy", "llama", "download", "nodes", "agent"] as const;

export const TerminalDrawer: React.FC<TerminalDrawerProps> = ({ open, onClose, activeInstance }) => {
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [source, setSource] = useState<string>("all");
  const [streamMode, setStreamMode] = useState<"sse" | "poll">("sse");
  const [cmd, setCmd] = useState("");
  const [cmdOut, setCmdOut] = useState<string>("");
  const [running, setRunning] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open || !activeInstance) return;
    let live = true;
    let timer: number | undefined;
    let es: EventSource | null = null;
    setLogs([]);

    const startPolling = () => {
      if (!live) return;
      setStreamMode("poll");
      const fetchLogs = async () => {
        try {
          const res = await api.getLogs(activeInstance.id, 200, "all");
          if (live) setLogs(res.items);
        } catch {
          // ignore
        }
      };
      void fetchLogs();
      timer = window.setInterval(() => {
        if (!document.hidden) void fetchLogs();
      }, 2500);
    };

    if (typeof EventSource !== "undefined" && activeInstance.status === "online") {
      setStreamMode("sse");
      try {
        es = new EventSource(`/api/instances/${activeInstance.id}/logs/stream`);
        es.onmessage = (evt) => {
          if (!live) return;
          try {
            const entry = JSON.parse(evt.data) as LogEntry;
            setLogs((prev) => {
              if (entry.seq && prev.some((p) => p.seq === entry.seq)) return prev;
              const next = [...prev, entry];
              return next.length > 400 ? next.slice(-400) : next;
            });
          } catch {
            // ignore
          }
        };
        es.onerror = () => {
          es?.close();
          es = null;
          startPolling();
        };
      } catch {
        startPolling();
      }
    } else {
      startPolling();
    }

    return () => {
      live = false;
      clearInterval(timer);
      es?.close();
    };
  }, [open, activeInstance?.id, activeInstance?.status]);

  const visibleLogs = source === "all" ? logs : logs.filter((l) => l.source === source);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [visibleLogs.length]);

  const handleExec = async () => {
    if (!activeInstance || !cmd.trim()) return;
    setRunning(true);
    try {
      const res = await api.execCommand(activeInstance.id, cmd.trim());
      setCmdOut(`$ ${cmd.trim()}\n${res.stdout}${res.stderr ? `\n[stderr]\n${res.stderr}` : ""}`);
      setCmd("");
    } catch (err) {
      setCmdOut(`执行错误: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRunning(false);
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-x-0 bottom-0 z-50 border-t border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[0_-14px_38px_rgba(0,0,0,0.2)] backdrop-blur-md">
      <div className="mx-auto max-w-[1440px] px-5 py-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <span className="flex items-center gap-2 text-sm font-bold text-[var(--brand)]">
              <Terminal className="h-4 w-4" />
              实时日志与远程终端
            </span>
            <span className="cs-badge font-mono text-[10px]">
              {streamMode === "sse" ? "SSE 实时流" : "轮询"}
            </span>
            <div className="flex flex-wrap gap-1.5">
              {SOURCES.map((s) => (
                <button
                  key={s}
                  onClick={() => setSource(s)}
                  className={`rounded-lg border px-2.5 py-1 font-mono text-xs font-semibold transition ${
                    source === s
                      ? "border-[var(--brand)] bg-[var(--brand-soft)] text-[var(--brand)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="关闭终端抽屉"
            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1.5 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
          <div className="h-60 overflow-auto rounded-xl border border-[#24332c] bg-[#101614] p-3 font-mono text-xs leading-6 text-[#dce7df]">
            {visibleLogs.length === 0 ? (
              <div className="text-[#7e9286]">暂无日志输出…</div>
            ) : (
              visibleLogs.map((l, idx) => (
                <div key={l.seq || idx} className="whitespace-pre-wrap break-all">
                  <span className="text-[#7e9286]">{l.ts ? l.ts.slice(11, 19) : "--:--:--"}</span>{" "}
                  <span className="font-semibold text-[#5ab1f2]">[{l.source}]</span> {l.message}
                </div>
              ))
            )}
            <div ref={bottomRef} />
          </div>

          <div className="flex h-60 flex-col rounded-xl border border-[#24332c] bg-[#101614] p-3">
            <pre className="flex-1 overflow-auto whitespace-pre-wrap font-mono text-xs leading-6 text-[#bce8b4]">
              {cmdOut || "输入 Shell 命令直接操作远端 Colab（如：nvidia-smi、ls -lh /content/ComfyUI/models）"}
            </pre>
            <div className="mt-2.5 flex gap-2 border-t border-[#24332c] pt-2.5">
              <input
                value={cmd}
                onChange={(e) => setCmd(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleExec()}
                placeholder="输入远端命令，回车执行…"
                disabled={!activeInstance}
                className="flex-1 rounded-lg border border-[#2c3f36] bg-[#0b100e] px-3 py-1.5 font-mono text-xs text-[#eef4ef] placeholder:text-[#72867a] focus:border-[#34b87c] focus:outline-none"
              />
              <button
                onClick={handleExec}
                disabled={running || !activeInstance || !cmd.trim()}
                className="cs-btn-primary px-3.5 py-1.5 text-xs"
              >
                <Send className="h-3.5 w-3.5" />
                执行
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
