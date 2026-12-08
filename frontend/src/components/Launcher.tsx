import React, { useEffect, useState } from "react";
import {
  Check,
  Cloud,
  Code2,
  Copy,
  Download,
  Plug,
  RefreshCw,
  Rocket,
  Server,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import type { McpOverview, McpSpec, Preset } from "../types";
import { ConfirmDialog } from "./ConfirmDialog";

const specKey = (spec: McpSpec) => [spec.variant, spec.accelerator, spec.shape].join("/");

interface LauncherProps {
  presets: Preset[];
  initialPresetId?: string;
  onConnected: (instanceId: string) => Promise<void>;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const Launcher: React.FC<LauncherProps> = ({
  presets,
  initialPresetId,
  onConnected,
  onToast,
}) => {
  const [mode, setMode] = useState<"mcp" | "notebook" | "jupyter">("mcp");

  // Shared config
  const [presetId, setPresetId] = useState(initialPresetId || "");
  const [driveRoot, setDriveRoot] = useState("/content/drive/MyDrive/ColabStudio");
  const [tunnelProvider, setTunnelProvider] = useState<"cloudflared" | "ngrok">("cloudflared");

  // Mode A: MCP
  const [mcpOverview, setMcpOverview] = useState<McpOverview | null>(null);
  const [loadingMcp, setLoadingMcp] = useState(false);
  const [overviewUnavailable, setOverviewUnavailable] = useState(false);
  const [selectedSpec, setSelectedSpec] = useState("");
  const [mcpName, setMcpName] = useState("");
  const [launchingMcp, setLaunchingMcp] = useState(false);
  const [attachingRt, setAttachingRt] = useState<string | null>(null);
  const [releaseTarget, setReleaseTarget] = useState<string | null>(null);

  // Mode B: Notebook & Connect Code
  const [mountDrive, setMountDrive] = useState(true);
  const [embedTokens, setEmbedTokens] = useState(false);
  const [autoDeploy, setAutoDeploy] = useState(false);
  const [snippet, setSnippet] = useState("");
  const [copiedSnippet, setCopiedSnippet] = useState(false);
  const [connectCode, setConnectCode] = useState("");
  const [instanceName, setInstanceName] = useState("");
  const [connecting, setConnecting] = useState(false);

  // Mode C: Jupyter Proxy
  const [jupyterUrl, setJupyterUrl] = useState("");
  const [jupyterToken, setJupyterToken] = useState("");
  const [jupyterName, setJupyterName] = useState("Colab Jupyter 实例");
  const [jupyterStatus, setJupyterStatus] = useState<string | null>(null);
  const [bootstrapping, setBootstrapping] = useState(false);

  useEffect(() => {
    if (initialPresetId) setPresetId(initialPresetId);
    else if (presets.length > 0 && !presetId) setPresetId(presets[0].id);
  }, [initialPresetId, presets]);

  const loadMcpOverview = async () => {
    setLoadingMcp(true);
    setOverviewUnavailable(false);
    try {
      const ov = await api.getMcpOverview();
      setMcpOverview(ov);
    } catch {
      setMcpOverview(null);
      setOverviewUnavailable(true);
    } finally {
      setLoadingMcp(false);
    }
  };

  useEffect(() => {
    if (mode === "mcp") {
      void loadMcpOverview();
    }
  }, [mode]);

  const activeSpecs = (mcpOverview?.specs || [])
    .filter((s) => (s.key ? s.eligible === true : s.available !== false))
    .map((s) => s.key || s)
    .flatMap(({ variant, accelerator, shape }) =>
      variant === "VARIANT_GPU" && accelerator && shape ? [{ variant, accelerator, shape }] : [],
    )
    .sort(
      (a, b) =>
        Number(b.accelerator === "T4" && b.shape === "SHAPE_STANDARD") -
        Number(a.accelerator === "T4" && a.shape === "SHAPE_STANDARD"),
    );
  const chosenSpec = selectedSpec
    ? activeSpecs.find((spec) => specKey(spec) === selectedSpec)
    : activeSpecs[0];
  const specsError = mcpOverview?.errors?.specs;
  const runtimeError = mcpOverview?.errors?.runtimes;
  const runtimesKnown = Boolean(mcpOverview?.token.ok) && !runtimeError;

  const handleLaunchMcp = async () => {
    if (launchingMcp || loadingMcp || !chosenSpec || !mcpOverview?.token.ok || specsError) return;
    setLaunchingMcp(true);
    try {
      const res = await api.launchMcpRuntime({
        name: mcpName.trim() || undefined,
        variant: chosenSpec.variant,
        accelerator: chosenSpec.accelerator,
        shape: chosenSpec.shape,
        preset_id: presetId || null,
        drive_root: driveRoot,
        tunnel_provider: tunnelProvider,
      });
      await onConnected(res.instance.id);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setLaunchingMcp(false);
    }
  };

  const handleAttachRuntime = async (runtimeName: string) => {
    setAttachingRt(runtimeName);
    try {
      const res = await api.attachMcpRuntime(runtimeName, {
        preset_id: presetId || null,
        drive_root: driveRoot,
        tunnel_provider: tunnelProvider,
      });
      await onConnected(res.instance.id);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setAttachingRt(null);
    }
  };

  const confirmReleaseRuntime = async () => {
    if (!releaseTarget) return;
    const target = releaseTarget;
    setReleaseTarget(null);
    try {
      await api.deleteMcpRuntime(target);
      onToast(`已释放云端实例 ${target}`);
      await loadMcpOverview();
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const handlePreviewSnippet = async () => {
    try {
      const res = await api.generateNotebook({
        preset_id: presetId || null,
        mount_drive: mountDrive,
        drive_root: driveRoot,
        tunnel_provider: tunnelProvider,
        embed_tokens: embedTokens,
        auto_deploy_preset: autoDeploy,
      });
      setSnippet(res.single_cell_snippet);
      onToast("已生成 Colab 引导代码");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const handleDownloadIpynb = async () => {
    try {
      const resp = await fetch("/api/notebook/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          preset_id: presetId || null,
          mount_drive: mountDrive,
          drive_root: driveRoot,
          tunnel_provider: tunnelProvider,
          embed_tokens: embedTokens,
          auto_deploy_preset: autoDeploy,
        }),
      });
      if (!resp.ok) throw new Error(`下载失败 (${resp.status})`);
      const blob = await resp.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `ColabStudio_${(presetId || "custom").replace("preset-", "")}.ipynb`;
      a.click();
      onToast("Notebook (.ipynb) 已开始下载，上传到 Google Colab 运行即可");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const handleConnectCode = async () => {
    if (!connectCode.trim()) return;
    setConnecting(true);
    try {
      const inst = await api.connectByCode(
        connectCode.trim(),
        instanceName.trim() || undefined,
        presetId || null,
      );
      setConnectCode("");
      await onConnected(inst.id);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setConnecting(false);
    }
  };

  const handlePasteJsonQuickFill = (raw: string) => {
    try {
      const obj = JSON.parse(raw);
      if (obj.url) setJupyterUrl(obj.url);
      if (obj.token) setJupyterToken(obj.token);
      onToast("已解析 JSON 并填入 URL 与 Token");
    } catch {
      onToast("JSON 格式不正确", "err");
    }
  };

  return (
    <div className="space-y-6">
      {/* Mode Switcher */}
      <div className="flex flex-wrap gap-2.5">
        {[
          { id: "mcp" as const, icon: <Cloud className="h-4 w-4" />, label: "模式 A：Colab MCP 云端托管（一键建机 · 自动注入）" },
          { id: "notebook" as const, icon: <Rocket className="h-4 w-4" />, label: "模式 B：Notebook + 连接码（免 OAuth · 零风控）" },
          { id: "jupyter" as const, icon: <Server className="h-4 w-4" />, label: "模式 C：Jupyter Runtime Proxy 直连" },
        ].map((item) => (
          <button
            key={item.id}
            onClick={() => setMode(item.id)}
            className={`inline-flex items-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-semibold transition ${
              mode === item.id
                ? "border-[var(--brand)] bg-[var(--brand-soft)] text-[var(--brand)] shadow-xs"
                : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
            }`}
          >
            {item.icon}
            {item.label}
          </button>
        ))}
      </div>

      {mode === "mcp" && (
        <div className="grid gap-5 lg:grid-cols-12">
          <div className="cs-card space-y-4 p-6 lg:col-span-6">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h3 className="text-base font-bold text-[var(--text-primary)]">一键创建 Google Colab 实例</h3>
                <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                  通过官方 Colab MCP 分配算力并自动注入 Agent 隧道，后续高频遥测不消耗 MCP 频次。
                </p>
              </div>
              <button
                onClick={loadMcpOverview}
                disabled={loadingMcp}
                className="cs-btn-secondary shrink-0 px-3 py-1.5 text-xs"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingMcp ? "animate-spin" : ""}`} />
                {loadingMcp ? "刷新中…" : "刷新连接"}
              </button>
            </div>

            <div className="cs-panel space-y-2 p-3.5 text-sm">
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-secondary)]">OAuth 凭证状态</span>
                <span className={`font-mono text-xs font-bold ${mcpOverview?.token.ok ? "text-[var(--brand)]" : "text-[var(--danger)]"}`}>
                  {mcpOverview
                    ? mcpOverview.token.ok
                      ? "有效已就绪"
                      : mcpOverview.token.retryable
                        ? "暂无法验证"
                        : "需要授权"
                    : overviewUnavailable
                      ? "暂无法读取"
                      : "检测中…"}
                </span>
              </div>
              {mcpOverview?.subscription && (
                <div className="flex items-center justify-between">
                  <span className="text-[var(--text-secondary)]">订阅等级 / 配额</span>
                  <span className="font-mono text-xs font-semibold text-[var(--info)]">
                    {String(mcpOverview.subscription.tier || mcpOverview.subscription.subscriptionTier || "COLAB")}
                    {mcpOverview.subscription.paidComputeUnitsBalance != null &&
                      " · 余额 " + String(mcpOverview.subscription.paidComputeUnitsBalance) + " CU"}
                  </span>
                </div>
              )}
              <div role="status" className="space-y-1 text-xs">
                {overviewUnavailable && <p className="text-[var(--warn)]">工作台暂时无法读取 Colab 状态，请刷新连接。</p>}
                {mcpOverview?.token && !mcpOverview.token.ok && <p className="text-[var(--warn)]">{mcpOverview.token.error}</p>}
                {specsError && (
                  <p className="rounded-lg border border-[var(--warn-border)] bg-[var(--warn-soft)] p-2.5 text-[var(--warn)]">
                    {specsError}
                  </p>
                )}
              </div>
            </div>

            <div className="grid gap-3.5 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="cs-label" htmlFor="mcp-gpu-spec">GPU / 算力规格</label>
                {activeSpecs.length > 0 ? (
                  <select
                    id="mcp-gpu-spec"
                    value={chosenSpec ? specKey(chosenSpec) : ""}
                    onChange={(e) => setSelectedSpec(e.target.value)}
                    disabled={loadingMcp || launchingMcp}
                    className="cs-input w-full font-mono"
                  >
                    {!chosenSpec && <option value="" disabled>请重新选择 GPU 规格</option>}
                    {activeSpecs.map((s) => (
                      <option key={specKey(s)} value={specKey(s)}>
                        {s.accelerator || s.variant} · {s.shape || "STANDARD"} ({s.variant})
                      </option>
                    ))}
                  </select>
                ) : (
                  <div className="cs-panel px-3.5 py-2.5 font-mono text-xs text-[var(--text-secondary)]">
                    {loadingMcp
                      ? "正在读取可用 GPU 规格…"
                      : specsError || overviewUnavailable
                        ? "GPU 规格暂无法读取，请刷新连接。"
                        : !mcpOverview?.token.ok
                          ? "连接 Google Colab 后即可选择规格。"
                          : "当前账号暂无可申请的 GPU 规格。"}
                  </div>
                )}
              </div>

              <div>
                <label className="cs-label">绑定预设（可选）</label>
                <select value={presetId} onChange={(e) => setPresetId(e.target.value)} className="cs-input w-full">
                  <option value="">不绑定预设</option>
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="cs-label">实例别名（可选）</label>
                <input
                  value={mcpName}
                  onChange={(e) => setMcpName(e.target.value)}
                  placeholder="例如：MCP L4 主力机"
                  className="cs-input w-full"
                />
              </div>
            </div>

            <button
              onClick={handleLaunchMcp}
              disabled={launchingMcp || loadingMcp || !mcpOverview?.token.ok || !chosenSpec || Boolean(specsError)}
              className="cs-btn-primary w-full py-3"
            >
              <Rocket className="h-4 w-4" />
              {launchingMcp ? "正在创建云端 GPU 并自动注入 Agent（约 30-90 秒）…" : "一键创建云端 GPU 并自动接管"}
            </button>
          </div>

          <div className="cs-card space-y-3.5 p-6 lg:col-span-6">
            <h3 className="text-base font-bold text-[var(--text-primary)]">
              现有 Colab 实例{runtimesKnown ? `（${mcpOverview?.runtimes.length || 0}）` : ""}
            </h3>
            <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
              如果账号里已经有运行中的 Colab Runtime，可直接注入 ColabStudio Agent 接管，或在此释放省钱。
            </p>

            <div className="space-y-3">
              {(mcpOverview?.runtimes || []).length === 0 ? (
                <div className="cs-panel border-dashed py-14 text-center text-sm text-[var(--text-secondary)]">
                  {loadingMcp
                    ? "正在查询云端实例…"
                    : runtimeError ||
                      (runtimesKnown
                        ? "当前 Google 账号暂无运行中的 Colab 实例。"
                        : "连接 Google Colab 后即可查询实例。")}
                </div>
              ) : (
                (mcpOverview?.runtimes || []).map((rt) => (
                  <div key={rt.name} className="cs-panel flex flex-wrap items-center justify-between gap-2.5 p-3.5">
                    <div className="min-w-0">
                      <div className="truncate font-mono text-sm font-bold text-[var(--text-primary)]">{rt.name}</div>
                      <div className="mt-1.5 flex items-center gap-2 font-mono text-xs text-[var(--text-secondary)]">
                        <span className="cs-badge cs-badge-brand">
                          {rt.runtimeSpec?.accelerator || rt.runtimeSpec?.variant || "GPU"}
                        </span>
                        <span>{rt.state || "ACTIVE"}</span>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => handleAttachRuntime(rt.name)}
                        disabled={attachingRt === rt.name}
                        className="cs-btn-info px-3.5 py-2 text-xs"
                      >
                        <Plug className="h-3.5 w-3.5" />
                        {attachingRt === rt.name ? "注入中…" : "注入接管"}
                      </button>
                      <button
                        onClick={() => setReleaseTarget(rt.name)}
                        title="释放云端实例"
                        aria-label="释放云端实例"
                        className="cs-btn-danger p-2"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {mode === "notebook" && (
        <div className="grid gap-5 lg:grid-cols-12">
          <div className="cs-card space-y-4 p-6 lg:col-span-7">
            <div>
              <h3 className="text-base font-bold text-[var(--text-primary)]">1. 生成自包含 Colab 启动器</h3>
              <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                生成的 `.ipynb` 已内嵌压缩版 Agent，不依赖外部 GitHub 仓库。上传到 Colab 选择 GPU 运行后，将输出连接码。
              </p>
            </div>

            <div className="grid gap-3.5 sm:grid-cols-2">
              <div>
                <label className="cs-label">绑定预设</label>
                <select value={presetId} onChange={(e) => setPresetId(e.target.value)} className="cs-input w-full">
                  <option value="">不绑定预设（空工作台）</option>
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="cs-label">隧道引擎</label>
                <select
                  value={tunnelProvider}
                  onChange={(e) => setTunnelProvider(e.target.value as "cloudflared" | "ngrok")}
                  className="cs-input w-full"
                >
                  <option value="cloudflared">Cloudflared（免注册 · 推荐）</option>
                  <option value="ngrok">Ngrok（需配置 Token）</option>
                </select>
              </div>
              <div className="sm:col-span-2">
                <label className="cs-label">Google Drive 持久化根目录</label>
                <input value={driveRoot} onChange={(e) => setDriveRoot(e.target.value)} className="cs-input w-full font-mono" />
              </div>
            </div>

            <div className="flex flex-wrap gap-5 pt-1 text-sm font-medium text-[var(--text-secondary)]">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={mountDrive} onChange={(e) => setMountDrive(e.target.checked)} className="h-4 w-4 accent-[var(--brand)]" />
                自动挂载 Google Drive
              </label>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={autoDeploy} onChange={(e) => setAutoDeploy(e.target.checked)} className="h-4 w-4 accent-[var(--brand)]" />
                Colab 端自动下发预设
              </label>
              <label className="flex items-center gap-2" title="默认优先读取 Colab Secrets (userdata)，避免密钥明文写入 ipynb">
                <input type="checkbox" checked={embedTokens} onChange={(e) => setEmbedTokens(e.target.checked)} className="h-4 w-4 accent-[var(--warn)]" />
                <span className="inline-flex items-center gap-1.5">
                  <ShieldCheck className="h-4 w-4 text-[var(--brand)]" />
                  内嵌本地密钥（不建议分享 ipynb）
                </span>
              </label>
            </div>

            <div className="flex flex-wrap gap-2.5 pt-2">
              <button onClick={handleDownloadIpynb} className="cs-btn-primary">
                <Download className="h-4 w-4" />
                下载 .ipynb 启动笔记本
              </button>
              <button onClick={handlePreviewSnippet} className="cs-btn-secondary px-4 py-2.5">
                <Code2 className="h-4 w-4" />
                生成单 Cell 粘贴代码
              </button>
            </div>

            {snippet && (
              <div className="cs-panel p-3.5">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-medium text-[var(--text-secondary)]">复制到 Colab Notebook 的单个 Cell 中运行：</span>
                  <button
                    onClick={() => {
                      navigator.clipboard.writeText(snippet);
                      setCopiedSnippet(true);
                      setTimeout(() => setCopiedSnippet(false), 1500);
                    }}
                    className="cs-btn-secondary px-2.5 py-1 text-xs"
                  >
                    {copiedSnippet ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
                    复制全部
                  </button>
                </div>
                <pre className="max-h-52 overflow-auto font-mono text-xs leading-6 text-[var(--text-primary)]">{snippet}</pre>
              </div>
            )}
          </div>

          <div className="cs-card space-y-4 p-6 lg:col-span-5">
            <div>
              <h3 className="text-base font-bold text-[var(--text-primary)]">2. 粘贴连接码接管实例</h3>
              <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                在 Colab 运行完毕后，复制终端打印的 <code className="font-semibold text-[var(--brand)]">COLABSTUDIO://...</code> 连接码粘贴到下方。
              </p>
            </div>

            <div>
              <label className="cs-label">实例别名（可选，默认自动识别 GPU 型号）</label>
              <input value={instanceName} onChange={(e) => setInstanceName(e.target.value)} placeholder="例如：主号 T4 出图机" className="cs-input w-full" />
            </div>

            <div>
              <label className="cs-label">连接码或 JSON</label>
              <textarea
                rows={4}
                value={connectCode}
                onChange={(e) => setConnectCode(e.target.value)}
                placeholder="COLABSTUDIO://eyJ2IjoxLCJhZ2VudF91cmwiOi..."
                className="cs-input w-full font-mono text-xs text-[var(--brand)]"
              />
            </div>

            <button onClick={handleConnectCode} disabled={connecting || !connectCode.trim()} className="cs-btn-info w-full py-3">
              <Plug className="h-4 w-4" />
              {connecting ? "正在验证隧道与硬件…" : "验证并接管 Colab"}
            </button>
          </div>
        </div>
      )}

      {mode === "jupyter" && (
        <div className="cs-card p-6">
          <div className="max-w-2xl space-y-4">
            <div>
              <h3 className="text-base font-bold text-[var(--text-primary)]">Jupyter Runtime Proxy 直连与一键注入</h3>
              <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                如果已获取到 <code className="font-semibold text-[var(--info)]">url</code> 与{" "}
                <code className="font-semibold text-[var(--info)]">X-Colab-Runtime-Proxy-Token</code>，可直接注入并拉起 ColabStudio Agent。
              </p>
            </div>

            <div>
              <label className="cs-label">快速粘贴 ConnectionInfo JSON（可选）</label>
              <input
                onChange={(e) => {
                  if (e.target.value.trim().startsWith("{")) handlePasteJsonQuickFill(e.target.value);
                }}
                placeholder='{"url": "https://xxx-colab.googleusercontent.com", "token": "..."}'
                className="cs-input w-full font-mono text-xs"
              />
            </div>

            <div className="grid gap-3.5 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="cs-label">Runtime Proxy URL</label>
                <input value={jupyterUrl} onChange={(e) => setJupyterUrl(e.target.value)} placeholder="https://8080-m-s-xxxx.us-central1-a.prod.colab.dev" className="cs-input w-full font-mono" />
              </div>
              <div>
                <label className="cs-label">Proxy Token</label>
                <input type="password" value={jupyterToken} onChange={(e) => setJupyterToken(e.target.value)} placeholder="X-Colab-Runtime-Proxy-Token" className="cs-input w-full font-mono" />
              </div>
              <div>
                <label className="cs-label">实例名称</label>
                <input value={jupyterName} onChange={(e) => setJupyterName(e.target.value)} className="cs-input w-full" />
              </div>
            </div>

            {jupyterStatus && (
              <div className="rounded-xl border border-[var(--brand-border)] bg-[var(--brand-soft)] px-3.5 py-2.5 font-mono text-xs font-semibold text-[var(--brand)]">
                {jupyterStatus}
              </div>
            )}

            <div className="flex flex-wrap gap-2.5">
              <button
                onClick={async () => {
                  try {
                    const res = await api.testJupyter(jupyterUrl, jupyterToken);
                    setJupyterStatus(`连接成功！Sessions: ${res.sessions_count}, Kernels: ${res.kernels_count}`);
                    onToast("Jupyter Proxy 验证通过");
                  } catch (err) {
                    setJupyterStatus(null);
                    onToast(err instanceof Error ? err.message : String(err), "err");
                  }
                }}
                disabled={!jupyterUrl.trim()}
                className="cs-btn-secondary px-4 py-2.5"
              >
                测试 Jupyter 连接
              </button>
              <button
                onClick={async () => {
                  setBootstrapping(true);
                  try {
                    const res = await api.bootstrapJupyter({
                      name: jupyterName,
                      jupyter_url: jupyterUrl,
                      jupyter_token: jupyterToken,
                      preset_id: presetId || null,
                      drive_root: driveRoot,
                      mount_drive: mountDrive,
                      tunnel_provider: tunnelProvider,
                    });
                    await onConnected(res.instance.id);
                  } catch (err) {
                    onToast(err instanceof Error ? err.message : String(err), "err");
                  } finally {
                    setBootstrapping(false);
                  }
                }}
                disabled={bootstrapping || !jupyterUrl.trim()}
                className="cs-btn-info px-4 py-2.5"
              >
                <Rocket className="h-4 w-4" />
                {bootstrapping ? "正在上传并拉起 Agent…" : "一键注入并启动 Agent"}
              </button>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(releaseTarget)}
        title={`释放云端实例「${releaseTarget || ""}」？`}
        description="将立即销毁该 Google Colab 运行时并停止计费，临时盘中未同步到 Drive 的文件会丢失。"
        confirmLabel="确认释放"
        tone="danger"
        onConfirm={() => void confirmReleaseRuntime()}
        onCancel={() => setReleaseTarget(null)}
      />
    </div>
  );
};
