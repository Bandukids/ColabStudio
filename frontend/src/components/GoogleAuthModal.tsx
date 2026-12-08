import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  Cloud,
  Cpu,
  ExternalLink,
  KeyRound,
  LogIn,
  RefreshCw,
  Upload,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { hubApi, type DriveState } from "../hub/api";
import type { DesktopInfo, McpOverview, OAuthLoginStatus } from "../types";

interface GoogleAuthModalProps {
  open: boolean;
  onClose: () => void;
  drive: DriveState;
  onDriveUpdated: (state: DriveState) => void;
  onToast?: (msg: string, type?: "ok" | "err") => void;
}

export const GoogleAuthModal: React.FC<GoogleAuthModalProps> = ({
  open,
  onClose,
  drive,
  onDriveUpdated,
  onToast,
}) => {
  const [desktopInfo, setDesktopInfo] = useState<DesktopInfo | null>(null);
  const [mcpOverview, setMcpOverview] = useState<McpOverview | null>(null);
  const [mcpChecking, setMcpChecking] = useState(false);
  const [oauthState, setOauthState] = useState<OAuthLoginStatus | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const refreshAll = async () => {
    setBusy(true);
    setMcpChecking(true);
    // Fire fast local endpoints independently so UI updates in <5ms instead of blocking on remote Google MCP.
    const localJob = Promise.all([
      api
        .getDesktopInfo()
        .then((info) => setDesktopInfo(info))
        .catch(() => {}),
      hubApi
        .driveStatus()
        .then((drv) => onDriveUpdated(drv))
        .catch(() => {}),
    ]);
    const remoteJob = api
      .getMcpOverview()
      .then((ov) => setMcpOverview(ov))
      .catch(() => {})
      .finally(() => setMcpChecking(false));
    await localJob;
    setBusy(false);
    await remoteJob;
  };

  useEffect(() => {
    if (open) {
      setNotice("");
      setError("");
      void refreshAll();
    }
  }, [open]);

  useEffect(() => {
    if (!open || !oauthState?.running) return;
    const timer = window.setInterval(async () => {
      try {
        const st = await api.getOAuthStatus();
        setOauthState(st);
        if (!st.running) {
          clearInterval(timer);
          await refreshAll();
          if (st.ok) {
            setNotice(st.message || "Colab 授权完成");
            onToast?.("Google Colab OAuth 授权成功");
          } else if (st.error) {
            setError(st.error);
          }
        }
      } catch {
        // ignore
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [open, oauthState?.running]);

  const uploadSecretText = async (text: string) => {
    setError("");
    setNotice("");
    try {
      const res = await api.uploadClientSecret(text);
      setNotice(`已导入 client_secret.json（项目：${res.project_id || "默认"}）`);
      onToast?.("已导入 Google OAuth 客户端凭据");
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleFile = (file?: File) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => void uploadSecretText(String(reader.result || ""));
    reader.readAsText(file);
  };

  const handleColabAuth = async () => {
    setError("");
    setNotice("");
    try {
      const res = await api.startOAuthLogin();
      setOauthState(res.status);
      setNotice("已打开浏览器进行 Google Colab 授权，请在浏览器中完成确认。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDriveAuth = async () => {
    setError("");
    setNotice("");
    try {
      const st = await hubApi.authorizeDrive();
      onDriveUpdated(st);
      setNotice("已打开浏览器进行 Google Drive 授权，完成后将自动同步状态。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  if (!open) return null;

  const hasSecret = Boolean(desktopInfo?.has_client_secret);
  const colabOk = mcpOverview ? Boolean(mcpOverview.token.ok) : Boolean(desktopInfo?.has_token);

  return (
    <div
      className="fixed inset-0 z-[75] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[3px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="google-auth-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-6 shadow-[var(--shadow-float)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]">
              <KeyRound className="h-5 w-5" />
            </div>
            <div>
              <h2 id="google-auth-title" className="text-lg font-bold text-[var(--text-primary)]">
                Google 账号连接向导
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                一站式完成 OAuth 凭据导入、Colab 云端算力授权与 Google Drive 画布云同步
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              onClick={refreshAll}
              disabled={busy || mcpChecking}
              className="cs-btn-secondary px-2.5 py-1.5 text-xs"
              title="刷新授权状态"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${busy || mcpChecking ? "animate-spin" : ""}`} />
              刷新
            </button>
            <button
              onClick={onClose}
              aria-label="关闭向导"
              className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {(error || notice || drive.error) && (
          <div
            className={`mt-4 rounded-xl border px-3.5 py-2.5 text-xs font-medium ${
              error || drive.error
                ? "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]"
                : "border-[var(--brand-border)] bg-[var(--brand-soft)] text-[var(--brand)]"
            }`}
          >
            {error || drive.error || notice}
          </div>
        )}

        {/* Step 1: Import client_secret.json */}
        <div className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-bold uppercase tracking-wider text-[var(--text-secondary)]">
              第 1 步 · 导入 Google 桌面 OAuth 客户端凭据 (client_secret.json)
            </span>
            <span className={`cs-badge ${hasSecret ? "cs-badge-brand" : "cs-badge-warn"}`}>
              {hasSecret ? "已就绪" : "待导入"}
            </span>
          </div>

          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              handleFile(e.dataTransfer.files?.[0]);
            }}
            className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-5 py-5 text-center transition ${
              dragActive
                ? "border-[var(--brand)] bg-[var(--brand-soft)]"
                : "border-[var(--border-strong)] bg-[var(--bg-surface)] hover:border-[var(--brand-border)]"
            }`}
          >
            <Upload className="h-5 w-5 text-[var(--brand)]" />
            <span className="mt-2 text-sm font-semibold text-[var(--text-primary)]">
              {hasSecret ? "已保存 client_secret.json（点击或拖入新文件覆盖）" : "拖入或点击选择 client_secret.json"}
            </span>
            <span className="mt-1 text-xs text-[var(--text-muted)]">
              仅保存在本机 data/ 目录，不会上传到任何第三方服务器
            </span>
            <input
              type="file"
              accept=".json"
              className="hidden"
              onChange={(e) => {
                handleFile(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </label>

          <div className="mt-2 flex flex-wrap gap-3 text-xs text-[var(--text-muted)]">
            <a
              href="https://console.cloud.google.com/apis/library/drive.googleapis.com"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 font-medium text-[var(--info)] hover:underline"
            >
              启用 Google Drive API <ExternalLink className="h-3 w-3" />
            </a>
            <a
              href="https://console.cloud.google.com/apis/credentials"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 font-medium text-[var(--info)] hover:underline"
            >
              Google Cloud OAuth 凭据控制台 <ExternalLink className="h-3 w-3" />
            </a>
          </div>
        </div>

        {/* Step 2: Side-by-side Colab & Drive OAuth */}
        <div className="mt-5">
          <div className="mb-2 text-xs font-bold uppercase tracking-wider text-[var(--text-secondary)]">
            第 2 步 · 分别授权云端算力与云端项目库
          </div>
          <div className="grid gap-3.5 sm:grid-cols-2">
            <div className="cs-panel flex flex-col justify-between gap-3 p-4">
              <div>
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-sm font-bold text-[var(--text-primary)]">
                    <Cpu className="h-4 w-4 text-[var(--brand)]" />
                    Google Colab 算力
                  </span>
                  {colabOk ? (
                    <span className="cs-badge cs-badge-brand">
                      <CheckCircle2 className="h-3 w-3" /> {mcpChecking && !mcpOverview ? "校验中…" : "已连接"}
                    </span>
                  ) : mcpChecking ? (
                    <span className="cs-badge">检测中…</span>
                  ) : (
                    <span className="cs-badge">未授权</span>
                  )}
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                  用于通过 Colab MCP 一键创建/释放 GPU 实例与运行空闲看门狗。
                </p>
              </div>
              <button
                onClick={handleColabAuth}
                disabled={!hasSecret || Boolean(oauthState?.running)}
                className="cs-btn-primary w-full py-2 text-xs"
              >
                <LogIn className="h-3.5 w-3.5" />
                {oauthState?.running
                  ? "等待浏览器确认…"
                  : colabOk
                    ? "重新授权 Colab"
                    : "授权 Google Colab"}
              </button>
            </div>

            <div className="cs-panel flex flex-col justify-between gap-3 p-4">
              <div>
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-sm font-bold text-[var(--text-primary)]">
                    <Cloud className="h-4 w-4 text-[var(--info)]" />
                    Google Drive 画布同步
                  </span>
                  {drive.connected ? (
                    <span className="cs-badge cs-badge-brand">
                      <CheckCircle2 className="h-3 w-3" /> 已连接
                    </span>
                  ) : (
                    <span className="cs-badge">未授权</span>
                  )}
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                  用于跨电脑同步画布与成品素材，打开历史项目无需开机占用 GPU。
                </p>
              </div>
              <button
                onClick={handleDriveAuth}
                disabled={!hasSecret}
                className="cs-btn-info w-full py-2 text-xs"
              >
                <Cloud className="h-3.5 w-3.5" />
                {drive.authorizing
                  ? "等待浏览器确认…"
                  : drive.connected
                    ? "重新授权 Drive"
                    : "授权 Google Drive"}
              </button>
            </div>
          </div>
        </div>

        <div className="mt-5 flex justify-end border-t border-[var(--border-subtle)] pt-4">
          <button onClick={onClose} className="cs-btn-secondary px-4 py-2 text-sm">
            完成并返回
          </button>
        </div>
      </div>
    </div>
  );
};
