import React, { useEffect, useMemo, useState } from "react";
import {
  Bot,
  Check,
  Copy,
  Cpu,
  Download,
  ExternalLink,
  MessageSquare,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  Square,
  Zap,
} from "lucide-react";
import { api } from "../api/client";
import type { ColabInstance, RemoteModel } from "../types";

interface LlamaPanelProps {
  activeInstance: ColabInstance | null;
  defaultIdleMinutes: number;
  onRefreshInstances: () => Promise<void>;
  onWatchdogUpdated: () => Promise<void>;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const LlamaPanel: React.FC<LlamaPanelProps> = ({
  activeInstance,
  defaultIdleMinutes,
  onRefreshInstances,
  onWatchdogUpdated,
  onToast,
}) => {
  const [models, setModels] = useState<RemoteModel[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);

  const [modelPath, setModelPath] = useState("");
  const [mmprojPath, setMmprojPath] = useState("");
  const [ctxSize, setCtxSize] = useState(8192);
  const [gpuLayers, setGpuLayers] = useState(0);
  const [parallel, setParallel] = useState(2);
  const [flashAttn, setFlashAttn] = useState(true);
  const [cacheTypeK, setCacheTypeK] = useState("q8_0");
  const [cacheTypeV, setCacheTypeV] = useState("q8_0");
  const [jinja, setJinja] = useState(true);
  const [port, setPort] = useState(18080);
  const [enableTunnel, setEnableTunnel] = useState(true);
  const [extraArgs, setExtraArgs] = useState("");

  const [busy, setBusy] = useState<string | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);

  const [systemPrompt, setSystemPrompt] = useState("You are a helpful AI assistant.");
  const [prompt, setPrompt] = useState("用三句话介绍你自己，并给出一个 Python 快速排序示例。");
  const [maxTokens, setMaxTokens] = useState(256);
  const [temperature, setTemperature] = useState(0.7);
  const [chatResult, setChatResult] = useState<{
    reply: string;
    model?: string;
    usage?: Record<string, unknown>;
    latency_ms: number;
  } | null>(null);

  const loadModels = async () => {
    if (!activeInstance || activeInstance.status !== "online") {
      setModels([]);
      return;
    }
    setLoadingModels(true);
    try {
      const res = await api.listRemoteModels(activeInstance.id);
      setModels(res.models);
    } catch {
      // ignore
    } finally {
      setLoadingModels(false);
    }
  };

  // Clear stale paths immediately when switching instances
  useEffect(() => {
    setModelPath("");
    setMmprojPath("");
    setChatResult(null);
    void loadModels();
  }, [activeInstance?.id]);

  const ggufModels = useMemo(
    () => models.filter((m) => m.filename.toLowerCase().endsWith(".gguf") && !m.is_mmproj),
    [models],
  );
  const mmprojModels = useMemo(
    () => models.filter((m) => m.filename.toLowerCase().endsWith(".gguf") && m.is_mmproj),
    [models],
  );

  useEffect(() => {
    if (!modelPath && ggufModels.length > 0) {
      setModelPath(ggufModels[0].path);
    }
  }, [ggufModels, modelPath]);

  if (!activeInstance) {
    return (
      <div className="cs-card py-16 text-center text-sm font-medium text-[var(--text-secondary)]">
        请先在顶部或【连接与云端实例】接入至少一个在线 Colab 实例
      </div>
    );
  }

  const llama = activeInstance.last_metrics?.llamacpp;
  const llamaPublicUrl = llama?.public_url || activeInstance.llama_url || "";
  const health = llama?.health;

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

  return (
    <div className="space-y-6">
      <section className="cs-card p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="h-5 w-1 rounded-full bg-[var(--brand)]" />
              <Bot className="h-5 w-5 text-[var(--brand)]" />
              <h2 className="text-base font-bold text-[var(--text-primary)]">
                llama.cpp (llama-server) 推理控制台
              </h2>
              <span
                className={`cs-badge font-mono ${
                  llama?.running
                    ? "cs-badge-brand"
                    : llama?.installing
                      ? "cs-badge-warn"
                      : llama?.installed
                        ? "cs-badge-info"
                        : ""
                }`}
              >
                {llama?.running
                  ? `运行中 (PID ${llama.pid})`
                  : llama?.installing
                    ? `安装中 (${llama.install_status?.progress ?? 0}%)`
                    : llama?.installed
                      ? "已安装 · 待命"
                      : "未安装"}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-[var(--text-secondary)]">
              {llama?.installing && llama.install_status?.message
                ? llama.install_status.message
                : llama?.binary_path
                  ? `二进制路径：${llama.binary_path}`
                  : "一键拉取官方最新 Linux x64/CUDA 预编译包（失败自动回退源码编译）"}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button onClick={loadModels} disabled={loadingModels} className="cs-btn-secondary px-3.5 py-2 text-xs">
              <RefreshCw className={`h-3.5 w-3.5 ${loadingModels ? "animate-spin" : ""}`} />
              刷新 GGUF 列表
            </button>
            <button
              onClick={() =>
                runAction("install", async () => {
                  const res = await api.installLlama(activeInstance.id);
                  await api.getMetrics(activeInstance.id);
                  await onRefreshInstances();
                  onToast(res.message);
                })
              }
              disabled={busy === "install" || Boolean(llama?.installing)}
              className="cs-btn-info px-3.5 py-2 text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              {llama?.installed ? "重装 / 更新 llama.cpp" : "一键安装 llama.cpp"}
            </button>
          </div>
        </div>

        <div className="mt-5 grid gap-4 lg:grid-cols-12">
          <div className="cs-panel flex flex-wrap items-center justify-between gap-2 px-4 py-3 lg:col-span-7">
            <div className="min-w-0 flex-1">
              <div className="text-xs font-medium text-[var(--text-muted)]">
                OpenAI 兼容 API 公网基址 (/v1/chat/completions)
              </div>
              <div className="mt-0.5 truncate font-mono text-sm font-semibold text-[var(--brand)]">
                {llamaPublicUrl || "启动 llama-server 并启用隧道后自动生成"}
              </div>
            </div>
            {llamaPublicUrl && (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={() => {
                    navigator.clipboard.writeText(llamaPublicUrl);
                    setCopiedUrl(true);
                    setTimeout(() => setCopiedUrl(false), 1500);
                  }}
                  className="cs-btn-secondary px-2.5 py-1.5 text-xs"
                >
                  {copiedUrl ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
                  复制
                </button>
                <a href={llamaPublicUrl} target="_blank" rel="noreferrer" className="cs-btn-info px-3 py-1.5 text-xs">
                  <ExternalLink className="h-3.5 w-3.5" />
                  WebUI
                </a>
                {activeInstance.runtime_name && (
                  <button
                    onClick={() =>
                      runAction("wd", async () => {
                        const useAgent = Boolean(activeInstance.agent_url);
                        await api.startWatchdog({
                          mode: useAgent ? "agent" : "llamacpp",
                          runtime: activeInstance.runtime_name,
                          target_url: useAgent ? activeInstance.agent_url : llamaPublicUrl,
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
              </div>
            )}
          </div>

          <div className="cs-panel grid grid-cols-3 gap-2 px-4 py-3 text-center font-mono lg:col-span-5">
            <div>
              <div className="text-xs text-[var(--text-muted)]">推理槽位</div>
              <div className="mt-1 text-base font-bold text-[var(--text-primary)]">
                {health ? `${health.busy_slots} / ${health.total_slots}` : llama?.running ? "加载中…" : "—"}
              </div>
            </div>
            <div>
              <div className="text-xs text-[var(--text-muted)]">Prompt Tokens</div>
              <div className="mt-1 text-base font-bold text-[var(--info)]">{health?.prompt_tokens ?? 0}</div>
            </div>
            <div>
              <div className="text-xs text-[var(--text-muted)]">生成 Tokens</div>
              <div className="mt-1 text-base font-bold text-[var(--brand)]">{health?.pred_tokens ?? 0}</div>
            </div>
          </div>
        </div>
      </section>

      <div className="grid gap-5 lg:grid-cols-12">
        <section className="cs-card space-y-4 p-6 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-bold text-[var(--text-primary)]">模型与启动参数</h3>
            <span className="text-xs text-[var(--text-muted)]">快捷显存模式：</span>
          </div>

          {/* VRAM Coexistence Mode Presets */}
          <div className="grid gap-2.5 sm:grid-cols-2">
            <button
              type="button"
              onClick={() => {
                setGpuLayers(0);
                setCtxSize(4096);
                setParallel(1);
                onToast("已切换为「与 ComfyUI 共存」纯 CPU 模式 (gpu_layers=0)，防止 T4 爆显存");
              }}
              className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition ${
                gpuLayers === 0
                  ? "border-[var(--brand)] bg-[var(--brand-soft)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
              }`}
            >
              <Cpu className="mt-0.5 h-4 w-4 shrink-0 text-[var(--brand)]" />
              <div>
                <div className="text-xs font-bold text-[var(--text-primary)]">与 ComfyUI 共存（推荐 T4）</div>
                <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">纯 CPU 跑分镜 (gpu_layers=0)，零显存争抢</div>
              </div>
            </button>
            <button
              type="button"
              onClick={() => {
                setGpuLayers(99);
                setCtxSize(8192);
                setParallel(2);
                onToast("已切换为「独享 GPU 极速」模式 (gpu_layers=99)");
              }}
              className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition ${
                gpuLayers > 0
                  ? "border-[var(--info)] bg-[var(--info-soft)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
              }`}
            >
              <Zap className="mt-0.5 h-4 w-4 shrink-0 text-[var(--info)]" />
              <div>
                <div className="text-xs font-bold text-[var(--text-primary)]">独享 GPU 极速模式</div>
                <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">全层卸载至 GPU (gpu_layers=99)</div>
              </div>
            </button>
          </div>

          <div className="space-y-3.5">
            <div>
              <label className="cs-label">选择主模型 (.gguf)</label>
              {ggufModels.length > 0 && (
                <select
                  value={ggufModels.some((m) => m.path === modelPath) ? modelPath : ""}
                  onChange={(e) => e.target.value && setModelPath(e.target.value)}
                  className="cs-input mb-2 w-full font-mono text-xs"
                >
                  <option value="">-- 从远端已下载 GGUF 中选择 --</option>
                  {ggufModels.map((m) => (
                    <option key={m.path} value={m.path}>
                      {m.filename} ({(m.size_bytes / 1024 ** 3).toFixed(2)} GB · {m.app})
                    </option>
                  ))}
                </select>
              )}
              <input
                value={modelPath}
                onChange={(e) => setModelPath(e.target.value)}
                placeholder="/content/models/gguf/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf"
                className="cs-input w-full font-mono text-xs"
              />
            </div>

            <div>
              <label className="cs-label">多模态 mmproj 投影文件（可选）</label>
              {mmprojModels.length > 0 && (
                <select
                  value={mmprojModels.some((m) => m.path === mmprojPath) ? mmprojPath : ""}
                  onChange={(e) => setMmprojPath(e.target.value)}
                  className="cs-input mb-2 w-full font-mono text-xs"
                >
                  <option value="">不使用 mmproj</option>
                  {mmprojModels.map((m) => (
                    <option key={m.path} value={m.path}>
                      {m.filename}
                    </option>
                  ))}
                </select>
              )}
              <input
                value={mmprojPath}
                onChange={(e) => setMmprojPath(e.target.value)}
                placeholder="留空不加载，或填 mmproj-*.gguf 路径"
                className="cs-input w-full font-mono text-xs"
              />
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div>
                <label className="cs-label">Ctx Size</label>
                <input type="number" value={ctxSize} onChange={(e) => setCtxSize(Number(e.target.value) || 8192)} className="cs-input w-full font-mono" />
              </div>
              <div>
                <label className="cs-label">GPU Layers</label>
                <input type="number" value={gpuLayers} onChange={(e) => setGpuLayers(Math.max(0, Number(e.target.value) || 0))} className="cs-input w-full font-mono" />
              </div>
              <div>
                <label className="cs-label">并发槽 (-np)</label>
                <input type="number" value={parallel} onChange={(e) => setParallel(Number(e.target.value) || 1)} className="cs-input w-full font-mono" />
              </div>
              <div>
                <label className="cs-label">端口</label>
                <input type="number" value={port} onChange={(e) => setPort(Number(e.target.value) || 18080)} className="cs-input w-full font-mono" />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="cs-label">KV Cache K</label>
                <select value={cacheTypeK} onChange={(e) => setCacheTypeK(e.target.value)} className="cs-input w-full font-mono">
                  {["f16", "q8_0", "q5_0", "q4_0"].map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="cs-label">KV Cache V</label>
                <select value={cacheTypeV} onChange={(e) => setCacheTypeV(e.target.value)} className="cs-input w-full font-mono">
                  {["f16", "q8_0", "q5_0", "q4_0"].map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap gap-5 text-xs font-semibold text-[var(--text-secondary)]">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={flashAttn} onChange={(e) => setFlashAttn(e.target.checked)} className="h-4 w-4 accent-[var(--brand)]" />
                Flash Attention
              </label>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={jinja} onChange={(e) => setJinja(e.target.checked)} className="h-4 w-4 accent-[var(--brand)]" />
                --jinja 模板
              </label>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={enableTunnel} onChange={(e) => setEnableTunnel(e.target.checked)} className="h-4 w-4 accent-[var(--brand)]" />
                自动创建 Cloudflared 隧道
              </label>
            </div>

            <div>
              <label className="cs-label">额外 CLI 参数</label>
              <input value={extraArgs} onChange={(e) => setExtraArgs(e.target.value)} placeholder="例如 --reasoning-format deepseek" className="cs-input w-full font-mono text-xs" />
            </div>

            <div className="flex gap-2.5 pt-1">
              <button
                onClick={() =>
                  runAction("start", async () => {
                    if (!modelPath.trim()) throw new Error("请先选择或输入 GGUF 模型路径");
                    await api.startLlama(activeInstance.id, {
                      model_path: modelPath.trim(),
                      mmproj_path: mmprojPath.trim() || null,
                      ctx_size: ctxSize,
                      gpu_layers: gpuLayers,
                      parallel,
                      flash_attn: flashAttn,
                      cache_type_k: cacheTypeK,
                      cache_type_v: cacheTypeV,
                      jinja,
                      port,
                      enable_tunnel: enableTunnel,
                      extra_args: extraArgs,
                    });
                    await api.getMetrics(activeInstance.id);
                    await onRefreshInstances();
                    onToast("llama-server 已启动！");
                  })
                }
                disabled={busy === "start"}
                className="cs-btn-primary flex-1 py-2.5"
              >
                <Play className="h-4 w-4" />
                {busy === "start" ? "正在启动…" : llama?.running ? "重启 llama-server" : "启动 llama-server"}
              </button>
              {llama?.running && (
                <button
                  onClick={() =>
                    runAction("stop", async () => {
                      await api.stopLlama(activeInstance.id);
                      await api.getMetrics(activeInstance.id);
                      await onRefreshInstances();
                      onToast("llama-server 已停止");
                    })
                  }
                  disabled={busy === "stop"}
                  className="cs-btn-danger px-4 py-2.5"
                >
                  <Square className="h-4 w-4" />
                  停止
                </button>
              )}
            </div>
          </div>
        </section>

        <section className="cs-card space-y-4 p-6 lg:col-span-6">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-base font-bold text-[var(--text-primary)]">
              <MessageSquare className="h-5 w-5 text-[var(--info)]" />
              OpenAI 兼容接口对话测试
            </h3>
            {chatResult && (
              <span className="font-mono text-xs font-semibold text-[var(--brand)]">
                耗时 {chatResult.latency_ms} ms
              </span>
            )}
          </div>

          <div>
            <label className="cs-label">System Prompt</label>
            <input value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)} className="cs-input w-full" />
          </div>

          <div>
            <label className="cs-label">User Prompt</label>
            <textarea rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} className="cs-input w-full" />
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-xs font-semibold text-[var(--text-secondary)]">
              Max Tokens
              <input type="number" value={maxTokens} onChange={(e) => setMaxTokens(Number(e.target.value) || 256)} className="cs-input w-24 py-1.5 font-mono" />
            </label>
            <label className="flex items-center gap-2 text-xs font-semibold text-[var(--text-secondary)]">
              Temp
              <input type="number" step="0.1" value={temperature} onChange={(e) => setTemperature(Number(e.target.value))} className="cs-input w-20 py-1.5 font-mono" />
            </label>
            <button
              onClick={() =>
                runAction("chat", async () => {
                  const res = await api.chatTestLlama(activeInstance.id, {
                    target_url: llamaPublicUrl || null,
                    prompt,
                    system_prompt: systemPrompt || null,
                    max_tokens: maxTokens,
                    temperature,
                  });
                  setChatResult(res);
                })
              }
              disabled={busy === "chat" || !llamaPublicUrl || !prompt.trim()}
              className="cs-btn-info ml-auto px-4 py-2 text-xs"
            >
              <Send className="h-3.5 w-3.5" />
              {busy === "chat" ? "请求中…" : "发送测试"}
            </button>
          </div>

          <div className="cs-panel min-h-[200px] p-4">
            {chatResult ? (
              <div className="space-y-2.5">
                <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-[var(--text-primary)]">
                  {chatResult.reply || "(空回复)"}
                </pre>
                {chatResult.usage && (
                  <div className="border-t border-[var(--border-subtle)] pt-2 font-mono text-xs text-[var(--text-muted)]">
                    usage: {JSON.stringify(chatResult.usage)}
                  </div>
                )}
              </div>
            ) : (
              <div className="py-12 text-center text-sm text-[var(--text-secondary)]">
                启动 llama-server 并建立隧道后，可直接在此验证推理速度与输出质量
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
};
