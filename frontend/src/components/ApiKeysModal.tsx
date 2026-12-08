import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  Copy,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Webhook,
  X,
} from "lucide-react";
import { hubApi, type ApiKeyRecord, type GatewayStatus, type TunnelProvider } from "../hub/api";
import { formatRelativeTime } from "../hub/helpers";

export interface ApiKeysModalProps {
  open: boolean;
  gateway: GatewayStatus | null;
  onGatewayUpdated: (gw: GatewayStatus) => void;
  onKeyCreated?: (rawKey: string) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
  onClose: () => void;
}

export const ApiKeysModal: React.FC<ApiKeysModalProps> = ({
  open,
  gateway,
  onGatewayUpdated,
  onKeyCreated,
  onToast,
  onClose,
}) => {
  const [keys, setKeys] = useState<ApiKeyRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState("");
  const [newRpm, setNewRpm] = useState(60);
  const [creating, setCreating] = useState(false);
  const [justCreated, setJustCreated] = useState<string>("");
  const [copied, setCopied] = useState(false);
  const [cfToken, setCfToken] = useState("");
  const [customUrl, setCustomUrl] = useState("");
  const [whSecretInput, setWhSecretInput] = useState("");
  const [justRotatedWh, setJustRotatedWh] = useState("");
  const [copiedWh, setCopiedWh] = useState(false);
  const [savingCfg, setSavingCfg] = useState(false);

  const loadKeys = async () => {
    setLoading(true);
    try {
      setKeys(await hubApi.listApiKeys());
    } catch {
      // ignore
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      setJustCreated("");
      setJustRotatedWh("");
      setCfToken("");
      setWhSecretInput("");
      void loadKeys();
    }
  }, [open]);

  useEffect(() => {
    if (open) {
      setCustomUrl(gateway?.custom_public_url || "");
    }
  }, [open, gateway?.custom_public_url]);

  if (!open) return null;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    try {
      const created = await hubApi.createApiKey(newName.trim() || "External App", newRpm);
      setNewName("");
      if (created.api_key) {
        setJustCreated(created.api_key);
        onKeyCreated?.(created.api_key);
      }
      await loadKeys();
      onGatewayUpdated(await hubApi.gatewayStatus());
      onToast(`已生成 API Key「${created.name}」`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "创建失败", "err");
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      onToast("已复制到剪贴板");
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      onToast("复制失败，请手动选中复制", "err");
    }
  };

  const handleToggle = async (k: ApiKeyRecord) => {
    try {
      await hubApi.toggleApiKey(k.id, !k.enabled);
      await loadKeys();
      onGatewayUpdated(await hubApi.gatewayStatus());
    } catch (err) {
      onToast(err instanceof Error ? err.message : "操作失败", "err");
    }
  };

  const handleDelete = async (k: ApiKeyRecord) => {
    try {
      await hubApi.deleteApiKey(k.id);
      await loadKeys();
      onGatewayUpdated(await hubApi.gatewayStatus());
      onToast(`已吊销 API Key「${k.name}」`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "删除失败", "err");
    }
  };

  const updateCfg = async (patch: Parameters<typeof hubApi.updateGatewayConfig>[0]) => {
    setSavingCfg(true);
    try {
      const gw = await hubApi.updateGatewayConfig(patch);
      onGatewayUpdated(gw);
      onToast("网关配置已更新");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "保存配置失败", "err");
    } finally {
      setSavingCfg(false);
    }
  };

  const handleRotateWebhookSecret = async () => {
    setSavingCfg(true);
    try {
      const res = await hubApi.rotateWebhookSecret();
      setJustRotatedWh(res.webhook_secret);
      onGatewayUpdated(res.gateway);
      onToast("已生成新的 Webhook HMAC 签名密钥");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "轮换失败", "err");
    } finally {
      setSavingCfg(false);
    }
  };

  const handleCopyWh = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedWh(true);
      onToast("Webhook 密钥已复制");
      window.setTimeout(() => setCopiedWh(false), 1800);
    } catch {
      onToast("复制失败", "err");
    }
  };

  const curProvider: TunnelProvider = gateway?.tunnel?.provider || "cloudflared";

  return (
    <div
      className="fixed inset-0 z-[82] flex items-center justify-center bg-black/48 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="apikeys-title"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-2xl flex-col rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-6 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]">
              <KeyRound className="h-4 w-4" />
            </span>
            <div>
              <h3 id="apikeys-title" className="text-base font-bold text-[var(--text-primary)]">
                API Key 与公网网关安全设置
              </h3>
              <p className="text-xs text-[var(--text-secondary)]">
                Key 以 SHA-256 哈希存储；独立网关 :{gateway?.port || 8788} 强制 Bearer 鉴权且仅暴露 /v1/*。
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="关闭"
            className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-4">
          {/* Newly created plaintext key banner */}
          {justCreated && (
            <div className="rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] p-3.5 text-xs">
              <div className="flex items-center gap-1.5 font-bold text-[var(--warn)]">
                <AlertTriangle className="h-4 w-4" />
                请立即复制保存！明文 API Key 仅显示这一次：
              </div>
              <div className="mt-2 flex items-center gap-2">
                <code className="min-w-0 flex-1 select-all truncate rounded-lg border border-[var(--warn-border)] bg-[var(--bg-elevated)] px-3 py-2 font-mono text-xs font-bold text-[var(--text-primary)]">
                  {justCreated}
                </code>
                <button
                  type="button"
                  onClick={() => void handleCopy(justCreated)}
                  className="cs-btn-primary shrink-0 px-3 py-2 text-xs"
                >
                  {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied ? "已复制" : "复制 Key"}
                </button>
              </div>
            </div>
          )}

          {/* Create Key Form */}
          <form onSubmit={handleCreate} className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
            <div className="sm:col-span-6">
              <label className="cs-label">新 Key 名称</label>
              <input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="例如：Cherry Studio / n8n / 线上脚本"
                className="cs-input w-full py-1.5 text-xs"
              />
            </div>
            <div className="sm:col-span-3">
              <label className="cs-label">限流 (次/分钟)</label>
              <input
                type="number"
                min={1}
                max={6000}
                value={newRpm}
                onChange={(e) => setNewRpm(Math.max(1, Number(e.target.value) || 60))}
                className="cs-input w-full py-1.5 font-mono text-xs tabular-nums"
              />
            </div>
            <div className="flex items-end sm:col-span-3">
              <button type="submit" disabled={creating} className="cs-btn-primary w-full py-2 text-xs">
                {creating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                生成 API Key
              </button>
            </div>
          </form>

          {/* Key List */}
          <div>
            <div className="mb-2 text-xs font-bold text-[var(--text-secondary)]">
              已有 API Key ({keys.length})
            </div>
            {loading && keys.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--text-muted)]">加载中…</div>
            ) : keys.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 py-6 text-center text-xs text-[var(--text-muted)]">
                暂无 API Key。开启公网隧道或通过 :{gateway?.port || 8788} 局域网调用前，请先生成一个 Key。
              </div>
            ) : (
              <div className="space-y-2">
                {keys.map((k) => (
                  <div
                    key={k.id}
                    className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${
                      k.enabled
                        ? "border-[var(--border-subtle)] bg-[var(--bg-surface)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-well)] opacity-60"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-bold text-[var(--text-primary)]">{k.name}</span>
                        <code className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                          {k.key_prefix}
                        </code>
                        <span className="cs-badge font-mono text-[10px] tabular-nums">
                          {k.rate_limit_rpm} rpm
                        </span>
                      </div>
                      <div className="mt-0.5 text-[11px] text-[var(--text-muted)] tabular-nums">
                        累计调用 {k.request_count} 次 ·{" "}
                        {k.last_used_at ? `最近 ${formatRelativeTime(k.last_used_at)}` : "尚未使用"}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => void handleToggle(k)}
                        className="cs-btn-secondary px-2.5 py-1 text-[11px]"
                      >
                        {k.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(k)}
                        aria-label="吊销 Key"
                        className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Public tunnel provider & security toggles */}
          <div className="space-y-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs">
            <div className="flex items-center gap-1.5 font-bold text-[var(--text-primary)]">
              <ShieldCheck className="h-4 w-4 text-[var(--brand)]" />
              公网隧道驱动与鉴权策略
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              {[
                { id: "cloudflared", title: "Cloudflare 临时公网", desc: "免注册，首次自动下载客户端" },
                { id: "cloudflared_token", title: "CF Zero Trust 固定域名", desc: "永不变域名、无限流 429" },
                { id: "ngrok", title: "ngrok 隧道", desc: "复用设置里的 ngrok Token" },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  disabled={savingCfg}
                  onClick={() => void updateCfg({ api_tunnel_provider: opt.id as TunnelProvider })}
                  className={`rounded-xl border p-2.5 text-left transition ${
                    curProvider === opt.id
                      ? "border-[var(--brand)] bg-[var(--brand-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="font-semibold text-[var(--text-primary)]">{opt.title}</div>
                  <div className="mt-0.5 text-[10px] text-[var(--text-muted)]">{opt.desc}</div>
                </button>
              ))}
            </div>

            {curProvider === "cloudflared_token" && (
              <div className="flex items-center gap-2 pt-1">
                <input
                  type="password"
                  value={cfToken}
                  onChange={(e) => setCfToken(e.target.value)}
                  placeholder={
                    gateway?.has_cf_tunnel_token
                      ? "已保存 Tunnel Token（输入新值覆盖，通过环境变量传入进程）"
                      : "粘贴 Cloudflare Zero Trust TUNNEL_TOKEN…"
                  }
                  className="cs-input flex-1 py-1.5 font-mono text-xs"
                />
                <button
                  type="button"
                  disabled={savingCfg || !cfToken.trim()}
                  onClick={async () => {
                    await updateCfg({ cloudflared_tunnel_token: cfToken.trim() });
                    setCfToken("");
                  }}
                  className="cs-btn-secondary shrink-0 px-3 py-1.5 text-xs"
                >
                  保存 Token
                </button>
              </div>
            )}

            {/* Fixed Custom Public Domain (Cloudflare Zero Trust / Caddy / Nginx) */}
            <div className="space-y-1 pt-1">
              <label className="block text-[11px] font-semibold text-[var(--text-secondary)]">
                固定公网域名（可选 · Zero Trust 或自有反代）
              </label>
              <div className="flex items-center gap-2">
                <input
                  type="url"
                  value={customUrl}
                  onChange={(e) => setCustomUrl(e.target.value)}
                  placeholder="https://comfy.example.com（自动用于代码片段与签名图链）"
                  className="cs-input flex-1 py-1.5 font-mono text-xs"
                />
                <button
                  type="button"
                  disabled={savingCfg || customUrl.trim() === (gateway?.custom_public_url || "")}
                  onClick={() => void updateCfg({ api_custom_public_url: customUrl.trim() })}
                  className="cs-btn-secondary shrink-0 px-3 py-1.5 text-xs"
                >
                  保存域名
                </button>
              </div>
            </div>

            <label className="flex cursor-pointer items-center justify-between gap-2 pt-1">
              <span className="text-[var(--text-secondary)]">
                启动 ColabStudio 时自动拉起公网隧道（需至少 1 个启用中的 API Key）
              </span>
              <input
                type="checkbox"
                checked={Boolean(gateway?.tunnel_autostart)}
                disabled={savingCfg}
                onChange={(e) => void updateCfg({ api_tunnel_autostart: e.target.checked })}
                className="h-4 w-4 accent-[var(--brand)]"
              />
            </label>

            <label className="flex cursor-pointer items-center justify-between gap-2">
              <span className="text-[var(--text-secondary)]">
                本机主端口 ({window.location.host}/v1) 也强制校验 API Key（:{gateway?.port || 8788} 始终强制）
              </span>
              <input
                type="checkbox"
                checked={Boolean(gateway?.require_key_local)}
                disabled={savingCfg}
                onChange={(e) => void updateCfg({ api_require_key_local: e.target.checked })}
                className="h-4 w-4 accent-[var(--brand)]"
              />
            </label>
          </div>

          {/* Webhook HMAC Signing Secret */}
          <div className="space-y-2.5 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-bold text-[var(--text-primary)]">
                <Webhook className="h-4 w-4 text-[var(--info)]" />
                Webhook HMAC-SHA256 签名密钥
              </div>
              <div className="flex items-center gap-1.5">
                {gateway?.has_webhook_secret && (
                  <button
                    type="button"
                    disabled={savingCfg}
                    onClick={async () => {
                      await updateCfg({ api_webhook_secret: "" });
                      setJustRotatedWh("");
                    }}
                    className="cs-btn-secondary h-7 px-2.5 text-[11px] text-[var(--text-muted)] hover:text-[var(--danger)]"
                  >
                    清除
                  </button>
                )}
                <button
                  type="button"
                  disabled={savingCfg}
                  onClick={() => void handleRotateWebhookSecret()}
                  className="cs-btn-secondary h-7 px-2.5 text-[11px]"
                >
                  <RefreshCw className={`h-3 w-3 ${savingCfg ? "animate-spin" : ""}`} />
                  {gateway?.has_webhook_secret ? "轮换 Secret" : "生成 Secret"}
                </button>
              </div>
            </div>

            {justRotatedWh && (
              <div className="rounded-xl border border-[var(--warn-border)] bg-[var(--warn-soft)] p-2.5">
                <div className="text-[11px] font-bold text-[var(--warn)]">
                  请立即复制保存！新签名密钥仅显示这一次：
                </div>
                <div className="mt-1.5 flex items-center gap-2">
                  <code className="min-w-0 flex-1 select-all truncate rounded-lg border border-[var(--warn-border)] bg-[var(--bg-elevated)] px-2.5 py-1.5 font-mono text-[11px] font-bold text-[var(--text-primary)]">
                    {justRotatedWh}
                  </code>
                  <button
                    type="button"
                    onClick={() => void handleCopyWh(justRotatedWh)}
                    className="cs-btn-primary h-7 shrink-0 px-2.5 text-[11px]"
                  >
                    {copiedWh ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                    {copiedWh ? "已复制" : "复制"}
                  </button>
                </div>
              </div>
            )}

            <div className="flex items-center gap-2">
              <input
                type="password"
                value={whSecretInput}
                onChange={(e) => setWhSecretInput(e.target.value)}
                placeholder={
                  gateway?.has_webhook_secret
                    ? `已启用 (${gateway.webhook_secret_prefix}) · 输入新值覆盖（≥8 字符）`
                    : "可选：手动输入签名密钥，或点右上角自动生成…"
                }
                className="cs-input flex-1 py-1.5 font-mono text-xs"
              />
              <button
                type="button"
                disabled={savingCfg || whSecretInput.trim().length < 8}
                onClick={async () => {
                  await updateCfg({ api_webhook_secret: whSecretInput.trim() });
                  setWhSecretInput("");
                  setJustRotatedWh("");
                }}
                className="cs-btn-secondary shrink-0 px-3 py-1.5 text-xs"
              >
                保存密钥
              </button>
            </div>
            <p className="text-[10.5px] leading-relaxed text-[var(--text-muted)]">
              配置后，回调自动附带{" "}
              <code className="rounded bg-[var(--bg-elevated)] px-1 py-0.5 font-mono text-[10px]">
                X-ColabStudio-Signature: t=&lt;unix&gt;,v1=&lt;hmac_sha256(t.body)&gt;
              </code>
              ，遇网络抖动 / 429 / 5xx 自动指数退避重试 3 次（0s / 2s / 6s）。
            </p>
          </div>
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border-subtle)] px-6 py-3 text-[11px] text-[var(--text-muted)]">
          <span>安全隔离：管理界面 (/api/*) 与原生 ComfyUI (:8188) 永远不会暴露到公网隧道。</span>
          <button onClick={onClose} className="cs-btn-secondary px-4 py-1.5 text-xs">
            完成
          </button>
        </div>
      </div>
    </div>
  );
};
