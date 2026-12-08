import React, { useEffect, useState } from "react";
import {
  Bot,
  Check,
  Copy,
  FolderOpen,
  KeyRound,
  LogIn,
  Play,
  RefreshCw,
  Save,
  ShieldCheck,
  Square,
  Terminal,
  Trash2,
  Upload,
} from "lucide-react";
import { api } from "../api/client";
import { hubApi, type DriveState } from "../hub/api";
import type {
  ColabInstance,
  DesktopInfo,
  McpOverview,
  OAuthLoginStatus,
  SettingItem,
  WatchdogStatus,
} from "../types";
import { GoogleAuthModal } from "./GoogleAuthModal";

interface SettingsProps {
  activeInstance: ColabInstance | null;
  onWatchdogUpdated: () => Promise<void>;
  onSettingsSaved?: () => Promise<void>;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const Settings: React.FC<SettingsProps> = ({
  activeInstance,
  onWatchdogUpdated,
  onSettingsSaved,
  onToast,
}) => {
  const [items, setItems] = useState<Record<string, SettingItem>>({});
  const [driveRoot, setDriveRoot] = useState("");
  const [defaultArgs, setDefaultArgs] = useState("");
  const [hfEndpoint, setHfEndpoint] = useState("https://huggingface.co");
  const [defaultIdleMinutes, setDefaultIdleMinutes] = useState("15");
  const [hfToken, setHfToken] = useState("");
  const [civitaiKey, setCivitaiKey] = useState("");
  const [ngrokToken, setNgrokToken] = useState("");

  // External Story LLM config
  const [storyProvider, setStoryProvider] = useState<"colab_llama" | "openai_compat" | "ollama">("colab_llama");
  const [storyBaseUrl, setStoryBaseUrl] = useState("");
  const [storyModel, setStoryModel] = useState("");
  const [storyApiKey, setStoryApiKey] = useState("");

  const [saving, setSaving] = useState(false);

  // OAuth / MCP / Desktop
  const [mcpOverview, setMcpOverview] = useState<McpOverview | null>(null);
  const [desktopInfo, setDesktopInfo] = useState<DesktopInfo | null>(null);
  const [oauthState, setOauthState] = useState<OAuthLoginStatus | null>(null);
  const [driveState, setDriveState] = useState<DriveState>({ connected: false, authorizing: false, error: "" });
  const [authWizardOpen, setAuthWizardOpen] = useState(false);
  const [copiedMcp, setCopiedMcp] = useState(false);

  // Watchdog
  const [wdStatus, setWdStatus] = useState<WatchdogStatus | null>(null);
  const [wdLogs, setWdLogs] = useState("");
  const [wdMode, setWdMode] = useState<"agent" | "comfyui" | "llamacpp">("agent");
  const [wdRuntime, setWdRuntime] = useState("");
  const [wdTargetUrl, setWdTargetUrl] = useState("");
  const [wdIdleMinutes, setWdIdleMinutes] = useState(15);
  const [wdPollSeconds, setWdPollSeconds] = useState(30);
  const [wdBusy, setWdBusy] = useState(false);

  const load = async () => {
    try {
      const res = await api.getSettings();
      setItems(res.items);
      setDriveRoot(res.items.drive_root?.value || "/content/drive/MyDrive/ColabStudio");
      setDefaultArgs(res.items.default_comfy_args?.value || "--fp8_e4m3fn-unet --preview-method auto");
      setHfEndpoint(res.items.hf_endpoint?.value || "https://huggingface.co");
      const idle = res.items.default_idle_minutes?.value || "15";
      setDefaultIdleMinutes(idle);
      setWdIdleMinutes(Number(idle) || 15);
      const prov = res.items.story_llm_provider?.value;
      if (prov === "openai_compat" || prov === "ollama" || prov === "colab_llama") {
        setStoryProvider(prov);
      }
      setStoryBaseUrl(res.items.story_llm_base_url?.value || "");
      setStoryModel(res.items.story_llm_model?.value || "");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const loadWatchdogAndMcp = async () => {
    try {
      const [wd, logs] = await Promise.all([api.getWatchdogStatus(), api.getWatchdogLogs(120)]);
      setWdStatus(wd);
      setWdLogs(logs.text);
    } catch {
      // ignore
    }
    try {
      setMcpOverview(await api.getMcpOverview());
    } catch {
      // ignore
    }
    try {
      setDesktopInfo(await api.getDesktopInfo());
    } catch {
      // ignore
    }
    try {
      setDriveState(await hubApi.driveStatus());
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    void load();
    void loadWatchdogAndMcp();
  }, []);

  useEffect(() => {
    if (!oauthState?.running) return;
    const timer = window.setInterval(async () => {
      try {
        const st = await api.getOAuthStatus();
        setOauthState(st);
        if (!st.running) {
          clearInterval(timer);
          await loadWatchdogAndMcp();
          if (st.ok) onToast(st.message || "Google OAuth 授权成功！");
          else if (st.error) onToast(st.error, "err");
        }
      } catch {
        // ignore
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [oauthState?.running]);

  const handleImportClientSecret = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const res = await api.uploadClientSecret(String(reader.result || ""));
        await loadWatchdogAndMcp();
        onToast(`已导入 client_secret.json (Project: ${res.project_id || "未指定"})`);
      } catch (err) {
        onToast(err instanceof Error ? err.message : String(err), "err");
      }
    };
    reader.readAsText(file);
    e.target.value = "";
  };

  const handleStartOAuth = async () => {
    try {
      const res = await api.startOAuthLogin();
      setOauthState(res.status);
      onToast("已拉起 Google 浏览器登录窗口，请在浏览器中完成授权");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  useEffect(() => {
    if (!wdRuntime && activeInstance?.runtime_name) {
      setWdRuntime(activeInstance.runtime_name);
    }
    if (activeInstance) {
      const agentUrl = activeInstance.agent_url;
      const comfyUrl = activeInstance.last_metrics?.comfyui?.public_url || activeInstance.comfy_url;
      const llamaUrl = activeInstance.last_metrics?.llamacpp?.public_url || activeInstance.llama_url;
      if (wdMode === "agent" && agentUrl) setWdTargetUrl(agentUrl);
      else if (wdMode === "llamacpp" && llamaUrl) setWdTargetUrl(llamaUrl);
      else if (wdMode === "comfyui" && comfyUrl) setWdTargetUrl(comfyUrl);
    }
  }, [activeInstance?.id, wdMode]);

  const handleSave = async () => {
    setSaving(true);
    try {
      const payload: Record<string, string> = {
        drive_root: driveRoot,
        default_comfy_args: defaultArgs,
        hf_endpoint: hfEndpoint.trim() || "https://huggingface.co",
        default_idle_minutes: defaultIdleMinutes.trim() || "15",
        story_llm_provider: storyProvider,
        story_llm_base_url: storyBaseUrl.trim(),
        story_llm_model: storyModel.trim(),
      };
      if (hfToken.trim()) payload.hf_token = hfToken.trim();
      if (civitaiKey.trim()) payload.civitai_api_key = civitaiKey.trim();
      if (ngrokToken.trim()) payload.ngrok_token = ngrokToken.trim();
      if (storyApiKey.trim()) payload.story_llm_api_key = storyApiKey.trim();

      const res = await api.updateSettings(payload);
      setItems(res.items);
      setHfToken("");
      setCivitaiKey("");
      setNgrokToken("");
      setStoryApiKey("");
      await onSettingsSaved?.();
      onToast("全部配置与密钥已保存");
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    } finally {
      setSaving(false);
    }
  };

  const handleClearSecret = async (key: string) => {
    try {
      const res = await api.updateSettings({}, [key]);
      setItems(res.items);
      onToast(`已清空 ${key}`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  return (
    <div className="grid gap-5 lg:grid-cols-12">
      {/* Left Column */}
      <div className="space-y-5 lg:col-span-6">
        <section className="cs-card space-y-4 p-6">
          <div className="flex items-center gap-2.5">
            <span className="h-5 w-1 rounded-full bg-[var(--brand)]" />
            <KeyRound className="h-5 w-5 text-[var(--brand)]" />
            <h2 className="text-base font-bold text-[var(--text-primary)]">密钥保险箱（仅本地 SQLite 保存）</h2>
          </div>

          {[
            { key: "hf_token", label: "HuggingFace Access Token (Flux.1 Dev 等受限模型必填)", val: hfToken, setVal: setHfToken, ph: "hf_xxxxxxxxxxxx" },
            { key: "civitai_api_key", label: "Civitai API Key", val: civitaiKey, setVal: setCivitaiKey, ph: "粘贴 Civitai API Key" },
            { key: "ngrok_token", label: "Ngrok Authtoken（可选）", val: ngrokToken, setVal: setNgrokToken, ph: "2xxxxxxxxxxxx" },
          ].map((f) => {
            const info = items[f.key];
            return (
              <div key={f.key}>
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <span className="font-semibold text-[var(--text-secondary)]">{f.label}</span>
                  <div className="flex items-center gap-2">
                    <span className={`font-mono font-semibold ${info?.is_set ? "text-[var(--brand)]" : "text-[var(--text-muted)]"}`}>
                      {info?.is_set ? `已配置 (${info.value})` : "未配置"}
                    </span>
                    {info?.is_set && (
                      <button
                        onClick={() => handleClearSecret(f.key)}
                        className="rounded p-1 text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                        title="清空密钥"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
                <input
                  type="password"
                  value={f.val}
                  onChange={(e) => f.setVal(e.target.value)}
                  placeholder={info?.is_set ? "留空保持原密钥不变，输入新值则覆盖" : f.ph}
                  className="cs-input w-full font-mono text-xs"
                />
              </div>
            );
          })}
        </section>

        {/* Storyboard External / Local LLM Card */}
        <section className="cs-card space-y-4 p-6">
          <div className="flex items-center gap-2.5">
            <span className="h-5 w-1 rounded-full bg-[var(--info)]" />
            <Bot className="h-5 w-5 text-[var(--info)]" />
            <h2 className="text-base font-bold text-[var(--text-primary)]">分镜脚本 LLM 配置（免占 Colab 显存）</h2>
          </div>
          <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
            画布「分镜脚本」节点可选用 OpenAI / Gemini 兼容 API 或本机 Ollama，让 T4 显存 100% 专注出图与视频。
          </p>
          <div>
            <label className="cs-label">分镜推理提供方</label>
            <select
              value={storyProvider}
              onChange={(e) => {
                const v = e.target.value as "colab_llama" | "openai_compat" | "ollama";
                setStoryProvider(v);
                if (v === "ollama" && !storyBaseUrl) {
                  setStoryBaseUrl("http://127.0.0.1:11434/v1");
                  if (!storyModel) setStoryModel("qwen2.5:7b");
                }
              }}
              className="cs-input w-full"
            >
              <option value="colab_llama">Colab llama.cpp（纯离线云端部署）</option>
              <option value="ollama">本地 Ollama（零费用、不占云卡）</option>
              <option value="openai_compat">外部 OpenAI / Gemini 兼容 API</option>
            </select>
          </div>
          {storyProvider !== "colab_llama" && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="cs-label">API Base URL</label>
                <input
                  value={storyBaseUrl}
                  onChange={(e) => setStoryBaseUrl(e.target.value)}
                  placeholder="https://api.openai.com/v1 或 http://127.0.0.1:11434/v1"
                  className="cs-input w-full font-mono text-xs"
                />
              </div>
              <div>
                <label className="cs-label">模型名称</label>
                <input
                  value={storyModel}
                  onChange={(e) => setStoryModel(e.target.value)}
                  placeholder="gemini-2.5-flash / gpt-4o-mini"
                  className="cs-input w-full font-mono text-xs"
                />
              </div>
              <div>
                <label className="cs-label">
                  API Key ({items.story_llm_api_key?.is_set ? "已配置" : "可选"})
                </label>
                <input
                  type="password"
                  value={storyApiKey}
                  onChange={(e) => setStoryApiKey(e.target.value)}
                  placeholder={items.story_llm_api_key?.is_set ? "留空保持原密钥" : "sk-..."}
                  className="cs-input w-full font-mono text-xs"
                />
              </div>
            </div>
          )}
        </section>

        <section className="cs-card space-y-4 p-6">
          <h2 className="text-base font-bold text-[var(--text-primary)]">Drive、镜像源与默认参数</h2>
          <div>
            <label className="cs-label">Google Drive 模型仓库根目录</label>
            <input value={driveRoot} onChange={(e) => setDriveRoot(e.target.value)} className="cs-input w-full font-mono text-xs" />
          </div>
          <div>
            <label className="cs-label">HuggingFace Endpoint（镜像站可改 https://hf-mirror.com）</label>
            <input value={hfEndpoint} onChange={(e) => setHfEndpoint(e.target.value)} className="cs-input w-full font-mono text-xs" />
          </div>
          <div className="grid gap-3.5 sm:grid-cols-2">
            <div>
              <label className="cs-label">默认 ComfyUI 启动参数</label>
              <input value={defaultArgs} onChange={(e) => setDefaultArgs(e.target.value)} className="cs-input w-full font-mono text-xs" />
            </div>
            <div>
              <label className="cs-label">默认看门狗空闲分钟数</label>
              <input type="number" value={defaultIdleMinutes} onChange={(e) => setDefaultIdleMinutes(e.target.value)} className="cs-input w-full font-mono" />
            </div>
          </div>
          <button onClick={handleSave} disabled={saving} className="cs-btn-primary px-5 py-2.5">
            <Save className="h-4 w-4" />
            {saving ? "保存中…" : "保存全部设置"}
          </button>
        </section>

        {desktopInfo && (
          <section className="cs-card space-y-3.5 p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Terminal className="h-5 w-5 text-[var(--info)]" />
                <h2 className="text-base font-bold text-[var(--text-primary)]">桌面便携版与 MCP Proxy 集成</h2>
              </div>
              <button
                onClick={async () => {
                  try {
                    const res = await api.openDataDir();
                    onToast(`已打开数据目录: ${res.path}`);
                  } catch (err) {
                    onToast(err instanceof Error ? err.message : String(err), "err");
                  }
                }}
                className="cs-btn-secondary px-3 py-1.5 text-xs"
              >
                <FolderOpen className="h-3.5 w-3.5 text-[var(--brand)]" />
                打开 data/ 目录
              </button>
            </div>

            <div className="cs-panel space-y-1.5 p-3.5 text-xs">
              <div className="flex justify-between gap-3">
                <span className="text-[var(--text-secondary)]">运行模式</span>
                <span className="font-mono font-semibold text-[var(--brand)]">
                  {desktopInfo.frozen ? "Windows 独立桌面版 (EXE)" : "开发源码模式"}
                </span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-[var(--text-secondary)]">数据目录</span>
                <span className="truncate font-mono text-[var(--text-primary)]" title={desktopInfo.data_dir}>
                  {desktopInfo.data_dir}
                </span>
              </div>
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-xs font-semibold text-[var(--text-secondary)]">
                  Antigravity / Cursor / Claude Desktop `mcp_config.json`
                </span>
                <button
                  onClick={() => {
                    navigator.clipboard.writeText(desktopInfo.mcp_config_snippet);
                    setCopiedMcp(true);
                    setTimeout(() => setCopiedMcp(false), 1500);
                    onToast("已复制 MCP 配置 JSON");
                  }}
                  className="cs-btn-secondary px-2.5 py-1 text-xs"
                >
                  {copiedMcp ? <Check className="h-3.5 w-3.5 text-[var(--brand)]" /> : <Copy className="h-3.5 w-3.5" />}
                  一键复制
                </button>
              </div>
              <pre className="cs-panel max-h-44 overflow-auto p-3 font-mono text-xs leading-relaxed text-[var(--brand)]">
                {desktopInfo.mcp_config_snippet}
              </pre>
            </div>
          </section>
        )}
      </div>

      {/* Right Column */}
      <div className="space-y-5 lg:col-span-6">
        <section className="cs-card space-y-3.5 p-6">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-[var(--text-primary)]">Google Colab & Drive OAuth2 授权</h2>
            <button onClick={loadWatchdogAndMcp} className="cs-btn-secondary px-3 py-1.5 text-xs">
              <RefreshCw className="h-3.5 w-3.5" />
              刷新
            </button>
          </div>
          <div className="cs-panel space-y-2 p-3.5 text-xs">
            <div className="flex justify-between">
              <span className="text-[var(--text-secondary)]">client_secret.json</span>
              <span className={`font-mono font-bold ${desktopInfo?.has_client_secret ? "text-[var(--brand)]" : "text-[var(--warn)]"}`}>
                {desktopInfo?.has_client_secret ? "已导入" : "未导入"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-[var(--text-secondary)]">Colab OAuth Token</span>
              <span className={`font-mono font-bold ${mcpOverview?.token.ok ? "text-[var(--brand)]" : "text-[var(--danger)]"}`}>
                {mcpOverview ? (mcpOverview.token.ok ? "有效 (data/token.json)" : "未就绪 / 已过期") : "检测中…"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-[var(--text-secondary)]">Drive OAuth Token</span>
              <span className={`font-mono font-bold ${driveState.connected ? "text-[var(--brand)]" : "text-[var(--text-muted)]"}`}>
                {driveState.connected ? "已连接 (data/drive-token.json)" : "未连接"}
              </span>
            </div>
            {mcpOverview?.token.quota_project && (
              <div className="flex justify-between">
                <span className="text-[var(--text-secondary)]">Quota Project</span>
                <span className="font-mono font-semibold text-[var(--text-primary)]">{mcpOverview.token.quota_project}</span>
              </div>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            <button onClick={() => setAuthWizardOpen(true)} className="cs-btn-primary text-xs">
              <KeyRound className="h-3.5 w-3.5" />
              打开一站式 Google 授权向导
            </button>
            <label className="cs-btn-secondary cursor-pointer px-3 py-2 text-xs">
              <Upload className="h-3.5 w-3.5 text-[var(--info)]" />
              导入 client_secret.json
              <input type="file" accept=".json" onChange={handleImportClientSecret} className="hidden" />
            </label>
            <button
              onClick={handleStartOAuth}
              disabled={Boolean(oauthState?.running) || !desktopInfo?.has_client_secret}
              className="cs-btn-info text-xs"
            >
              <LogIn className="h-3.5 w-3.5" />
              {oauthState?.running ? "等待浏览器完成授权…" : "授权 Colab"}
            </button>
          </div>

          {oauthState && (oauthState.message || oauthState.error) && (
            <div
              className={`rounded-xl border px-3.5 py-2.5 text-xs font-medium ${
                oauthState.ok === false
                  ? "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]"
                  : oauthState.ok === true
                    ? "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
                    : "border-[var(--info-border)] bg-[var(--info-soft)] text-[var(--info)]"
              }`}
            >
              {oauthState.error ? `${oauthState.message}: ${oauthState.error}` : oauthState.message}
            </div>
          )}
        </section>

        <section className="cs-card space-y-4 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <ShieldCheck className="h-5 w-5 text-[var(--warn)]" />
              <h2 className="text-base font-bold text-[var(--text-primary)]">空闲自动关机看门狗 (Watchdog)</h2>
            </div>
            <span className={`cs-badge font-mono ${wdStatus?.running ? "cs-badge-brand" : ""}`}>
              {wdStatus?.running ? `运行中 PID ${wdStatus.pid}` : "未运行"}
            </span>
          </div>

          <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
            推荐选用「统一 Agent 全栈监控」，同时观测 ComfyUI、llama.cpp、下载队列、节点同步与 GPU 利用率，防双引擎互杀、防下模型误杀，并在隧道失联超宽限后仍可靠释放计费实例。
          </p>

          <div className="grid gap-3.5 sm:grid-cols-2">
            <div>
              <label className="cs-label">监控模式</label>
              <select
                value={wdMode}
                onChange={(e) => setWdMode(e.target.value as "agent" | "comfyui" | "llamacpp")}
                className="cs-input w-full"
              >
                <option value="agent">统一 Agent 全栈监控（推荐 · 防误杀）</option>
                <option value="comfyui">仅 ComfyUI 队列监控</option>
                <option value="llamacpp">仅 llama.cpp 推理监控</option>
              </select>
            </div>
            <div>
              <label className="cs-label">目标 Colab Runtime</label>
              <input
                value={wdRuntime}
                onChange={(e) => setWdRuntime(e.target.value)}
                list="mcp-runtimes-list"
                placeholder="runtimes/r-xxxxxx"
                className="cs-input w-full font-mono text-xs"
              />
              <datalist id="mcp-runtimes-list">
                {(mcpOverview?.runtimes || []).map((rt) => (
                  <option key={rt.name} value={rt.name} />
                ))}
              </datalist>
            </div>
            <div className="sm:col-span-2">
              <label className="cs-label">目标服务公网地址</label>
              <input
                value={wdTargetUrl}
                onChange={(e) => setWdTargetUrl(e.target.value)}
                placeholder="https://xxxx.trycloudflare.com"
                className="cs-input w-full font-mono text-xs"
              />
            </div>
            <div>
              <label className="cs-label">空闲阈值 (分钟)</label>
              <input
                type="number"
                value={wdIdleMinutes}
                onChange={(e) => setWdIdleMinutes(Number(e.target.value) || 15)}
                className="cs-input w-full font-mono"
              />
            </div>
            <div>
              <label className="cs-label">轮询周期 (秒)</label>
              <input
                type="number"
                value={wdPollSeconds}
                onChange={(e) => setWdPollSeconds(Number(e.target.value) || 30)}
                className="cs-input w-full font-mono"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-2.5">
            <button
              onClick={async () => {
                setWdBusy(true);
                try {
                  const st = await api.startWatchdog({
                    mode: wdMode,
                    runtime: wdRuntime.trim(),
                    target_url: wdTargetUrl.trim(),
                    instance_id: activeInstance?.id,
                    idle_minutes: wdIdleMinutes,
                    poll_seconds: wdPollSeconds,
                  });
                  setWdStatus(st);
                  await onWatchdogUpdated();
                  await loadWatchdogAndMcp();
                  onToast("Watchdog 已启动");
                } catch (err) {
                  onToast(err instanceof Error ? err.message : String(err), "err");
                } finally {
                  setWdBusy(false);
                }
              }}
              disabled={wdBusy || !wdRuntime.trim() || !wdTargetUrl.trim()}
              className="cs-btn-primary text-xs"
            >
              <Play className="h-3.5 w-3.5" />
              启动 Watchdog
            </button>
            <button
              onClick={async () => {
                setWdBusy(true);
                try {
                  const res = await api.stopWatchdog();
                  setWdStatus(res.status);
                  await onWatchdogUpdated();
                  await loadWatchdogAndMcp();
                  onToast("Watchdog 已停止");
                } catch (err) {
                  onToast(err instanceof Error ? err.message : String(err), "err");
                } finally {
                  setWdBusy(false);
                }
              }}
              disabled={wdBusy || !wdStatus?.running}
              className="cs-btn-danger px-4 py-2 text-xs"
            >
              <Square className="h-3.5 w-3.5" />
              停止 Watchdog
            </button>
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-[var(--text-secondary)]">
              <span>Watchdog 日志 (data/watchdog.log)</span>
              <button onClick={loadWatchdogAndMcp} className="font-semibold text-[var(--brand)] hover:underline">
                刷新日志
              </button>
            </div>
            <pre className="cs-panel max-h-48 overflow-auto p-3.5 font-mono text-xs leading-relaxed text-[var(--text-primary)]">
              {wdLogs || "(暂无日志)"}
            </pre>
          </div>
        </section>
      </div>

      <GoogleAuthModal
        open={authWizardOpen}
        onClose={() => {
          setAuthWizardOpen(false);
          void loadWatchdogAndMcp();
        }}
        drive={driveState}
        onDriveUpdated={setDriveState}
        onToast={onToast}
      />
    </div>
  );
};
