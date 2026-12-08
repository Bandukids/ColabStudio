import React, { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  KeyRound,
  Loader2,
  Play,
  RotateCcw,
  Square,
  Terminal,
  X,
} from "lucide-react";
import { hubApi, type GatewayStatus, type V1Job, type WorkflowRecord } from "../hub/api";
import {
  buildCurlSnippet,
  buildOpenAISnippet,
  buildPythonSnippet,
  buildSampleOverrides,
} from "../hub/helpers";

export interface WorkflowApiModalProps {
  open: boolean;
  workflow: WorkflowRecord | null;
  gateway: GatewayStatus | null;
  sessionApiKey: string;
  onOpenApiKeys: () => void;
  onGalleryUpdated: () => void;
  onJobSubmitted?: () => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
  onClose: () => void;
}

type CodeTab = "curl_async" | "curl_sync" | "python" | "openai" | "native";
type EndpointTarget = "public" | "lan" | "gateway" | "local";

export const WorkflowApiModal: React.FC<WorkflowApiModalProps> = ({
  open,
  workflow,
  gateway,
  sessionApiKey,
  onOpenApiKeys,
  onGalleryUpdated,
  onJobSubmitted,
  onToast,
  onClose,
}) => {
  const [codeTab, setCodeTab] = useState<CodeTab>("curl_async");
  const [target, setTarget] = useState<EndpointTarget>("gateway");
  const [copied, setCopied] = useState(false);
  const [jsonText, setJsonText] = useState("{}");
  const [testKey, setTestKey] = useState("");
  const [idempKey, setIdempKey] = useState("");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [sending, setSending] = useState(false);
  const [testError, setTestError] = useState("");
  const [activeJob, setActiveJob] = useState<V1Job | null>(null);

  useEffect(() => {
    if (!open || !workflow) return;
    setTestError("");
    setActiveJob(null);
    setTestKey(sessionApiKey || "");
    setIdempKey("");
    setWebhookUrl("");
    const sample = buildSampleOverrides(workflow.override_fields || []);
    setJsonText(JSON.stringify(sample, null, 2));
    if (gateway?.tunnel?.v1_public_url || gateway?.v1_custom_public_url) setTarget("public");
    else if (gateway?.lan_url) setTarget("lan");
    else setTarget("gateway");
  }, [open, workflow?.id]);

  // Poll active test job until terminal
  useEffect(() => {
    if (!open || !activeJob) return;
    if (["done", "failed", "stopped"].includes(activeJob.state)) return;
    const timer = window.setInterval(async () => {
      try {
        const latest = await hubApi.getV1Job(activeJob.id, testKey.trim() || undefined);
        setActiveJob(latest);
        if (latest.state === "done") {
          onGalleryUpdated();
          onToast("API 测试任务完成，输出已存入离线作品库");
        }
      } catch {
        // ignore transient errors
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [open, activeJob?.id, activeJob?.state, testKey]);

  const effectivePublicV1 = gateway?.tunnel?.v1_public_url || gateway?.v1_custom_public_url || "";

  const v1Base = useMemo(() => {
    if (target === "public" && effectivePublicV1) return effectivePublicV1;
    if (target === "lan" && gateway?.lan_url) return gateway.lan_url;
    if (target === "local") return `${window.location.origin}/v1`;
    return gateway?.v1_local_url || "http://127.0.0.1:8788/v1";
  }, [target, gateway, effectivePublicV1]);

  const sampleOverrides = useMemo(() => {
    try {
      const parsed = JSON.parse(jsonText);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed as Record<string, unknown>;
    } catch {
      // fall back to built sample
    }
    return buildSampleOverrides(workflow?.override_fields || []);
  }, [jsonText, workflow?.override_fields]);

  const hasImageInput = useMemo(
    () => Boolean(workflow?.override_fields?.some((f) => f.type === "image")),
    [workflow?.override_fields],
  );

  const snippet = useMemo(() => {
    if (!workflow) return "";
    const k = testKey.trim() || sessionApiKey || "";
    if (codeTab === "curl_async") {
      return buildCurlSnippet(v1Base, workflow.slug, k, sampleOverrides, true, hasImageInput);
    }
    if (codeTab === "curl_sync") {
      return buildCurlSnippet(v1Base, workflow.slug, k, sampleOverrides, false, hasImageInput);
    }
    if (codeTab === "python") {
      return buildPythonSnippet(v1Base, workflow.slug, k, sampleOverrides, hasImageInput);
    }
    if (codeTab === "openai") {
      return buildOpenAISnippet(v1Base, workflow.slug, k);
    }
    const comfyPort = gateway?.comfy_proxy?.port || 8188;
    return `# Layer 1 — 原生 ComfyUI 协议（Krita AI / PS / n8n / Dify / Python 脚本零改动直连）
Base URL: http://127.0.0.1:${comfyPort}

# 开启「懒唤醒」后，直接 POST /prompt 会自动唤醒云端 Colab GPU 再转发：
curl -X POST "http://127.0.0.1:${comfyPort}/prompt" \\
  -H "Content-Type: application/json" \\
  -d '{"prompt": <导出的 ${workflow.slug}.api.json 内容>}'

# 若需跨公网执行任意原生 prompt JSON（走 Bearer 鉴权网关）：
curl -X POST "${v1Base}/comfy/run" \\
  -H "Authorization: Bearer ${k || "cs_live_YOUR_API_KEY"}" \\
  -H "Content-Type: application/json" \\
  -d '{"prompt": <ComfyUI API prompt JSON>, "auto_wake": true, "wait": false}'`;
  }, [workflow, codeTab, v1Base, sampleOverrides, hasImageInput, testKey, sessionApiKey, gateway?.comfy_proxy?.port]);

  if (!open || !workflow) return null;

  const copySnippet = async () => {
    try {
      await navigator.clipboard.writeText(snippet);
      setCopied(true);
      onToast("调用代码已复制");
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      onToast("复制失败", "err");
    }
  };

  const handleTestRun = async () => {
    setTestError("");
    let overrides: Record<string, unknown>;
    try {
      const parsed = JSON.parse(jsonText);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("overrides 必须是 JSON 对象");
      }
      overrides = parsed as Record<string, unknown>;
    } catch (e) {
      setTestError(`JSON 格式有误：${e instanceof Error ? e.message : "请检查语法"}`);
      return;
    }
    setSending(true);
    try {
      const job = await hubApi.triggerV1Workflow(
        workflow.slug,
        {
          overrides,
          auto_wake: true,
          wait: false,
          ...(webhookUrl.trim() ? { webhook_url: webhookUrl.trim() } : {}),
        },
        testKey.trim() || undefined,
        idempKey.trim() || undefined,
      );
      setActiveJob(job);
      onJobSubmitted?.();
      onToast(`测试任务已入队 (${job.id})`);
    } catch (e) {
      setTestError(e instanceof Error ? e.message : "请求失败");
    } finally {
      setSending(false);
    }
  };

  const handleCancelTest = async () => {
    if (!activeJob) return;
    try {
      await hubApi.cancelV1Job(activeJob.id, testKey.trim() || undefined);
      setActiveJob((prev) => (prev ? { ...prev, state: "stopped", message: "已取消任务" } : null));
    } catch (e) {
      onToast(e instanceof Error ? e.message : "取消失败", "err");
    }
  };

  const handleRetryTest = async () => {
    if (!activeJob) return;
    setSending(true);
    setTestError("");
    try {
      const next = await hubApi.retryGatewayJob(activeJob.id, true);
      setActiveJob(next);
      onJobSubmitted?.();
      onToast(`已重试任务 (${next.id})`);
    } catch (e) {
      setTestError(e instanceof Error ? e.message : "重试失败");
    } finally {
      setSending(false);
    }
  };

  const endpoints: { id: EndpointTarget; label: string; enabled: boolean }[] = [
    {
      id: "public",
      label: !gateway?.tunnel?.v1_public_url && gateway?.v1_custom_public_url ? "固定域名" : "公网 HTTPS",
      enabled: Boolean(effectivePublicV1),
    },
    { id: "lan", label: "局域网 LAN", enabled: Boolean(gateway?.lan_url) },
    { id: "gateway", label: `独立网关 :${gateway?.port || 8788}`, enabled: true },
    { id: "local", label: "本机主端口", enabled: true },
  ];

  const isJobRunning = activeJob && ["waking", "queued", "running"].includes(activeJob.state);

  return (
    <div
      className="fixed inset-0 z-[82] flex items-center justify-center bg-black/48 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="wf-api-title"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90vh] w-full max-w-4xl flex-col rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-6 py-4">
          <div className="flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)]">
              <Code2 className="h-4 w-4" />
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 id="wf-api-title" className="text-base font-bold text-[var(--text-primary)]">
                  API 调用 · {workflow.name}
                </h3>
                <code className="rounded-full border border-[var(--brand-border)] bg-[var(--brand-soft)] px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[var(--brand)]">
                  {workflow.slug}
                </code>
              </div>
              <p className="mt-0.5 font-mono text-[11px] text-[var(--text-muted)]">
                POST {v1Base}/workflows/{workflow.slug}/run
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button onClick={onOpenApiKeys} className="cs-btn-secondary px-3 py-1.5 text-xs">
              <KeyRound className="h-3.5 w-3.5" />
              管理 API Key ({gateway?.keys_count || 0})
            </button>
            <button
              onClick={onClose}
              aria-label="关闭"
              className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-4">
          {/* Target endpoint selector + code tabs */}
          <div className="space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1">
                {(
                  [
                    { id: "curl_async", label: "cURL (异步推荐)" },
                    { id: "curl_sync", label: "cURL (同步)" },
                    { id: "python", label: "Python" },
                    { id: "openai", label: "OpenAI SDK" },
                    { id: "native", label: "原生 :8188 / raw" },
                  ] as const
                ).map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setCodeTab(t.id)}
                    className={`rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
                      codeTab === t.id
                        ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                        : "border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-1 text-[11px]">
                {endpoints.map((ep) => (
                  <button
                    key={ep.id}
                    type="button"
                    disabled={!ep.enabled}
                    onClick={() => setTarget(ep.id)}
                    className={`rounded-full border px-2.5 py-0.5 font-medium transition disabled:opacity-35 ${
                      target === ep.id
                        ? "border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)]"
                        : "border-[var(--border-subtle)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {ep.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="relative overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--bg-well)]">
              <button
                type="button"
                onClick={() => void copySnippet()}
                className="cs-btn-secondary absolute right-2.5 top-2.5 h-7 px-2.5 text-[11px]"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? "已复制" : "复制"}
              </button>
              <pre className="max-h-60 overflow-auto p-4 pr-24 font-mono text-[11.5px] leading-relaxed text-[var(--text-primary)]">
                <code>{snippet}</code>
              </pre>
            </div>
          </div>

          {/* Overridable node paths + Built-in live tester */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Overridable paths table */}
            <div className="lg:col-span-7">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h4 className="shrink-0 whitespace-nowrap text-xs font-bold text-[var(--text-primary)]">
                  可覆盖节点字段 ({workflow.override_fields?.length || 0})
                </h4>
                <span className="text-[10px] text-[var(--text-muted)]">
                  亦支持简写：prompt / negative / seed / steps / cfg / width / height / image
                </span>
              </div>
              <div className="max-h-60 overflow-y-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
                {(workflow.override_fields || []).length === 0 ? (
                  <p className="p-4 text-center text-xs text-[var(--text-muted)]">
                    无可用字段（请先在 ComfyUI 中点击「存为 API 工作流」生成 API prompt）。
                  </p>
                ) : (
                  <table className="w-full text-left text-[11px]">
                    <thead className="sticky top-0 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[10px] text-[var(--text-muted)]">
                      <tr>
                        <th className="px-3 py-2 font-semibold">Path</th>
                        <th className="px-3 py-2 font-semibold">节点</th>
                        <th className="px-3 py-2 font-semibold">默认值</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {workflow.override_fields.map((f) => (
                        <tr
                          key={f.path}
                          onClick={() => {
                            try {
                              const obj = JSON.parse(jsonText);
                              obj[f.path] = f.field === "seed" ? -1 : f.default;
                              setJsonText(JSON.stringify(obj, null, 2));
                            } catch {
                              // ignore
                            }
                          }}
                          title="点击插入到右侧测试 JSON"
                          className="cursor-pointer transition hover:bg-[var(--bg-hover)]"
                        >
                          <td className="whitespace-nowrap px-3 py-1.5 font-mono font-semibold text-[var(--brand)]">
                            {f.path}
                          </td>
                          <td className="max-w-[150px] truncate px-3 py-1.5 text-[var(--text-secondary)]">
                            {f.title}
                          </td>
                          <td className="max-w-[170px] truncate px-3 py-1.5 font-mono text-[10px] text-[var(--text-muted)]">
                            {String(f.default ?? "")}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>

            {/* Live API test runner */}
            <div className="flex flex-col lg:col-span-5">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-bold text-[var(--text-primary)]">
                <Terminal className="h-3.5 w-3.5 text-[var(--brand)]" />
                在线发送测试请求（异步）
              </div>
              <textarea
                rows={7}
                value={jsonText}
                onChange={(e) => setJsonText(e.target.value)}
                spellCheck={false}
                aria-label="overrides JSON"
                className="cs-input w-full flex-1 resize-y font-mono text-[11px] leading-relaxed"
              />
              <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                <input
                  value={idempKey}
                  onChange={(e) => setIdempKey(e.target.value)}
                  placeholder="可选 Idempotency-Key"
                  aria-label="Idempotency-Key"
                  className="cs-input py-1 font-mono text-[10.5px]"
                />
                <input
                  type="url"
                  value={webhookUrl}
                  onChange={(e) => setWebhookUrl(e.target.value)}
                  placeholder="可选 Webhook URL"
                  aria-label="Webhook URL"
                  className="cs-input py-1 font-mono text-[10.5px]"
                />
              </div>
              {gateway?.require_key_local && (
                <input
                  type="password"
                  value={testKey}
                  onChange={(e) => setTestKey(e.target.value)}
                  placeholder="粘贴 Bearer API Key (cs_live_...)"
                  className="cs-input mt-2 w-full py-1.5 font-mono text-[11px]"
                />
              )}

              {testError && (
                <div className="mt-2 flex items-start gap-1.5 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] px-3 py-2 text-[11px] text-[var(--danger)]">
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{testError}</span>
                </div>
              )}

              {activeJob && (
                <div className="mt-2 space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 text-[11px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                      {activeJob.state === "done" ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-[var(--brand)]" />
                      ) : activeJob.state === "failed" ? (
                        <AlertCircle className="h-3.5 w-3.5 text-[var(--danger)]" />
                      ) : isJobRunning ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--info)]" />
                      ) : null}
                      {activeJob.state} · {Math.round(activeJob.progress)}%
                    </span>
                    <code className="font-mono text-[10px] text-[var(--text-muted)]">{activeJob.id}</code>
                  </div>
                  <div className="truncate text-[var(--text-secondary)]">
                    {activeJob.error || activeJob.message}
                  </div>
                  {activeJob.outputs?.length > 0 && (
                    <div className="flex gap-2 overflow-x-auto pt-1">
                      {activeJob.outputs.map((o) => (
                        <a
                          key={o.id}
                          href={`/api/gallery/${encodeURIComponent(o.id)}/file`}
                          target="_blank"
                          rel="noreferrer"
                          className="block shrink-0"
                        >
                          <img
                            src={`/api/gallery/${encodeURIComponent(o.id)}/file`}
                            alt={o.filename}
                            className="h-16 w-24 rounded-lg border border-[var(--border-subtle)] object-cover"
                          />
                        </a>
                      ))}
                    </div>
                  )}
                </div>
              )}

              <div className="mt-2.5 flex gap-2">
                {isJobRunning ? (
                  <button onClick={() => void handleCancelTest()} className="cs-btn-danger w-full py-2 text-xs">
                    <Square className="h-3.5 w-3.5" />
                    取消测试任务
                  </button>
                ) : (
                  <>
                    <button
                      onClick={() => void handleTestRun()}
                      disabled={sending || !workflow.runnable}
                      title={`POST /v1/workflows/${workflow.slug}/run`}
                      className="cs-btn-primary min-w-0 flex-1 whitespace-nowrap py-2 text-xs"
                    >
                      {sending ? (
                        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                      ) : (
                        <Play className="h-3.5 w-3.5 shrink-0" />
                      )}
                      <span className="truncate">
                        {activeJob?.can_retry ? "重新发送请求" : `POST /v1/workflows/${workflow.slug}/run`}
                      </span>
                    </button>
                    {activeJob?.can_retry && (
                      <button
                        type="button"
                        disabled={sending}
                        onClick={() => void handleRetryTest()}
                        title="用相同参数重新提交一次"
                        className="cs-btn-secondary shrink-0 px-3 py-2 text-xs"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        重试
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
