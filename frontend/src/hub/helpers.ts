import type { OverrideFieldInfo, RunnerStage, WorkflowRecord } from "./api";

export const WORKFLOW_CATEGORIES = [
  "全部",
  "文生图",
  "图生图",
  "图生视频",
  "修复放大",
  "我的工作流",
] as const;

export const WAKE_STEPS: { id: RunnerStage; label: string; hint: string }[] = [
  { id: "ALLOCATING", label: "申请云端 GPU", hint: "向 Colab 分配 T4 / L4 / A100（遇无库存自动回退）" },
  { id: "BOOTSTRAPPING", label: "初始化后台 Agent", hint: "建立加密隧道与空闲自动关机看门狗" },
  { id: "RESTORING_SNAPSHOT", label: "恢复 Drive 快照", hint: "匹配 py/torch/cuda 环境压缩包秒级恢复" },
  { id: "SYNCING_DEPS", label: "补齐 ComfyUI 与依赖", hint: "按需安装核心程序、节点与模型权重" },
  { id: "STARTING_COMFY", label: "启动 ComfyUI 引擎", hint: "挂载本地根路径反代 127.0.0.1:8188" },
  { id: "READY", label: "引擎就绪", hint: "原生 ComfyUI 与对外 /v1 API 均已可用" },
];

export function stageIndex(stage: RunnerStage): number {
  return WAKE_STEPS.findIndex((s) => s.id === stage);
}

export function slugify(raw: string, fallback = "workflow"): string {
  const cleaned = (raw || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "");
  return (cleaned || fallback).slice(0, 64);
}

export function formatFileSize(bytes: number | undefined | null): string {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatDuration(seconds: number | undefined | null): string {
  const s = Math.max(0, Math.floor(Number(seconds || 0)));
  if (!Number.isFinite(s) || s === 0) return "0m";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m`;
  return `${rem}s`;
}

export function formatDurationMs(ms: number | undefined | null): string {
  const n = Math.max(0, Number(ms || 0));
  if (!Number.isFinite(n) || n === 0) return "0.0s";
  if (n < 1000) return `${Math.round(n)}ms`;
  const sec = n / 1000;
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const rem = Math.floor(sec % 60);
  return `${m}m ${rem}s`;
}

export function formatRelativeTime(iso: string | undefined): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const diffSec = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (diffSec < 60) return "刚刚";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  const d = new Date(t);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function categoryCoverClass(category: string, id = ""): string {
  if (id.includes("flux")) return "hub-cover-flux";
  if (category === "图生视频" || id.includes("svd")) return "hub-cover-video";
  if (category === "图生图" || id.includes("img2img")) return "hub-cover-img2img";
  if (category === "修复放大") return "hub-cover-upscale";
  return "hub-cover-txt2img";
}

export function isWorkflowRunnable(wf: Pick<WorkflowRecord, "runnable" | "has_prompt">): boolean {
  return Boolean(wf.runnable || wf.has_prompt);
}

export function stageBadgeText(stage: RunnerStage): string {
  switch (stage) {
    case "COLD":
      return "离线待命";
    case "ALLOCATING":
      return "申请 GPU…";
    case "BOOTSTRAPPING":
      return "初始化 Agent…";
    case "RESTORING_SNAPSHOT":
      return "恢复快照…";
    case "SYNCING_DEPS":
      return "同步依赖…";
    case "STARTING_COMFY":
      return "启动 ComfyUI…";
    case "READY":
      return "引擎就绪";
    case "RELEASING":
      return "释放中…";
    case "ERROR":
      return "启动异常";
  }
}

export function buildSampleOverrides(fields: OverrideFieldInfo[]): Record<string, unknown> {
  const sample: Record<string, unknown> = {};
  const promptField = fields.find(
    (f) => f.class_type.includes("CLIPTextEncode") && f.field === "text" && !f.title.includes("负"),
  );
  if (promptField) sample[promptField.path] = String(promptField.default || "cinematic sunlit studio, 35mm film");
  const stepsField = fields.find((f) => f.field === "steps");
  if (stepsField) sample[stepsField.path] = stepsField.default;
  const seedField = fields.find((f) => f.field === "seed" || f.field === "noise_seed");
  if (seedField) sample[seedField.path] = -1;
  const wField = fields.find((f) => f.field === "width");
  const hField = fields.find((f) => f.field === "height");
  if (wField && hField) {
    sample[wField.path] = wField.default;
    sample[hField.path] = hField.default;
  }
  if (Object.keys(sample).length === 0) {
    for (const f of fields.slice(0, 3)) {
      if (f.type !== "image") sample[f.path] = f.default;
    }
  }
  return sample;
}

export function buildCurlSnippet(
  v1Base: string,
  slug: string,
  apiKey: string,
  overrides: Record<string, unknown>,
  asyncMode: boolean,
  hasImageInput: boolean,
): string {
  const base = v1Base.replace(/\/+$/, "");
  const payload: Record<string, unknown> = {
    overrides,
    auto_wake: true,
    wait: !asyncMode,
  };
  if (hasImageInput) {
    payload.images = { image: "https://example.com/input.png" };
  }
  if (!asyncMode) payload.timeout_sec = 80;
  const body = JSON.stringify(payload, null, 2);
  const keyStr = apiKey || "cs_live_YOUR_API_KEY";
  const main = `curl -X POST "${base}/workflows/${slug}/run" \\\n  -H "Authorization: Bearer ${keyStr}" \\\n  -H "Content-Type: application/json" \\\n  -H "Idempotency-Key: req-demo-001" \\\n  -d '${body}'`;
  if (!asyncMode) {
    return `${main}\n\n# 走 Cloudflare 公网时同步等待自动上限 80s，超时优雅返回 202 + poll_url（避免 524）`;
  }
  return `${main}\n\n# 轮询结果（推荐公网冷启动使用异步，亦支持 webhook_url + HMAC 签名回调）：\ncurl "${base}/jobs/<JOB_ID>" \\\n  -H "Authorization: Bearer ${keyStr}"`;
}

export function buildPythonSnippet(
  v1Base: string,
  slug: string,
  apiKey: string,
  overrides: Record<string, unknown>,
  hasImageInput: boolean,
): string {
  const base = v1Base.replace(/\/+$/, "");
  const keyStr = apiKey || "cs_live_YOUR_API_KEY";
  const imgLine = hasImageInput
    ? `        "images": {"image": "https://example.com/input.png"},  # 支持 data:image/png;base64,...\n`
    : "";
  return `import time, httpx

BASE = "${base}"
HEADERS = {"Authorization": "Bearer ${keyStr}"}

# 1. 提交异步任务（若 GPU 离线会自动静默唤醒 Colab）
job = httpx.post(
    f"{BASE}/workflows/${slug}/run",
    headers=HEADERS,
    json={
        "overrides": ${JSON.stringify(overrides, null, 8).replace(/\n/g, "\n        ")},
${imgLine}        "auto_wake": True,
        "wait": False,
    },
    timeout=30,
).json()

# 2. 轮询直到完成（也可订阅 GET /jobs/{id}/events SSE 流）
while job["state"] in ("waking", "queued", "running"):
    print(job["state"], f"{job['progress']}%", job["message"])
    time.sleep(2)
    job = httpx.get(f"{BASE}/jobs/{job['id']}", headers=HEADERS, timeout=15).json()

print("Outputs:", [o["url"] for o in job["outputs"]])`;
}

export function buildOpenAISnippet(v1Base: string, slug: string, apiKey: string): string {
  const base = v1Base.replace(/\/+$/, "");
  const keyStr = apiKey || "cs_live_YOUR_API_KEY";
  return `from openai import OpenAI

# 同样可直接填入 Cherry Studio / Chatbox / OpenWebUI / Dify
client = OpenAI(
    base_url="${base}",
    api_key="${keyStr}",
)

res = client.images.generate(
    model="${slug}",
    prompt="editorial sunlit studio in Tokyo, 35mm film grain",
    size="1024x576",
    n=1,
    response_format="url",  # 或 "b64_json"
)
print(res.data[0].url)`;
}
