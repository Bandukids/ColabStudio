# ColabStudio

把 **Google Colab GPU** 藏在后台静默运行，在本地提供 **原生 ComfyUI 工作台**、**离线作品库** 与 **安全隔离的三层对外 API 网关（含一键公网 HTTPS 隧道 & OpenAI Images 兼容接口）**。

需要在个人电脑关机时继续接收网站任务，可使用独立的 [ColabStudio Cloud 控制台和发布中心](cloud/README.md)。轻量版使用 Cloudflare Workers、Workflows 和 SQLite Durable Objects，图片保留 24 小时。在 Windows 上双击 [Start-Preview.cmd](cloud/Start-Preview.cmd) 启动本地预演，无需登录 Cloudflare 或启动 GPU。控制台支持只读导入 AIVideo 账号、按应用限制 RunningHub 付费接力，以及在允许此用途的环境中通过常驻网关按需唤醒 Colab。原有 RunPod 路径保留。

## 核心特性

- **极简三视图桌面壳**（Light `Atelier Paper` / Dark `Obsidian Atelier` 双主题，支持 Windows `pywebview` 独立托盘 `.exe`）
  - **工作流 & API**：导入/导出标准 ComfyUI `workflow.json`、`api.json` 与含工作流元数据的 `.png`；一键体检缺失节点与模型；管理 API Key、公网隧道与实时任务队列。
  - **原生 ComfyUI**：通过独立根路径反代 `http://127.0.0.1:8188`（HTTP + WebSocket Keep-Alive 池 + Gzip + 96 MB 静态资源 LRU 缓存）直接加载官方 ComfyUI，跨标签页保活不丢未保存节点。
  - **离线作品库**：原生 ComfyUI 与 `/v1` API 产出自动落盘到 `data/gallery/`，Colab 关机后仍可离线浏览、收藏、A/B 卷帘对比、一键复现工作流。
- **静默 Colab 托管与加速**
  - **三模接入**：Colab MCP 自动建机（`SHAPE_STANDARD` ↔ `SHAPE_HIGHMEM` 自动回退）、自包含 `.ipynb` `COLABSTUDIO://` 连接码反连、Jupyter Runtime Proxy 直连。
  - **Drive 环境快照**：按 `py/torch/cuda` 指纹制作/恢复 `tar.zst` 环境快照，仅向远端下发短期 `access_token`（永不上传 `refresh_token` 或 `client_secret`）。
  - **空闲自动关机看门狗 (`watchdog/`)**：轮询远端队列/下载/GPU 占用，空闲超时自动调用 `delete_runtime` 释放算力，带 `429` 退避重试。
  - **高级运维抽屉**：按需懒加载实例监控、预设包、HF 仓库浏览、llama.cpp GGUF 推理与系统设置。

## 三层对外 API 网关

| 层级 | 默认地址 | 主要端点 | 说明 |
| :--- | :--- | :--- | :--- |
| **L1 原生 ComfyUI** | `http://127.0.0.1:8188` | `POST /prompt`、`/api/prompt`、`/ws`、`/*` | 支持 **懒唤醒**（`comfy_auto_wake`），Krita AI / PS / n8n / 现有 ComfyUI 脚本零改动直连 |
| **L2 Workflow-as-API** | `http://127.0.0.1:8788/v1` | `POST /v1/workflows/{id_or_slug}/run`、`POST /v1/comfy/run`、`GET /v1/jobs`、`GET /v1/jobs/{id}/events` (SSE)、`POST /v1/jobs/{id}/{cancel,retry}`、`GET /v1/files/{id}`、`GET/POST /v1/runner/{status,wake,release}` | 支持 `node_id.field` 与简写覆盖（`prompt`/`seed`/`steps`/`width`/`height`/`image`），支持 base64 / URL / `gallery:<id>` 传图、同步/异步与 Webhook 回调 |
| **L3 OpenAI Images 兼容** | `http://127.0.0.1:8788/v1` | `GET /v1/models`、`POST /v1/images/generations` | 直连 Cherry Studio / Chatbox / OpenWebUI / LangChain / OpenAI SDK；内置 `sdxl-txt2img`、`flux-schnell`、`sdxl-img2img`、`svd-img2vid`，兼容 `dall-e-3` / `gpt-image-1` 别名回落 |

## 公网安全与稳定性机制

- **独立端口硬隔离**：`:8788`（可选 `0.0.0.0` 局域网开关）仅挂载 `/v1/*`、`/healthz`、`/v1/docs`，**绝不暴露** `/api/*` 管理台、SPA 页面或原生 `:8188`。
- **一键公网 HTTPS 隧道**：支持免注册 `cloudflared`（缺失时自动下载到 `data/bin/`，带 429 重试）、**Cloudflare Zero Trust 固定域名**（`TUNNEL_TOKEN` 经环境变量传入 + 自定义公网域名映射 + 开机自启）、以及 `ngrok`。
- **鉴权与限流**：Bearer API Key 仅创建时显示一次，库内存 `SHA-256` 哈希 + `hmac.compare_digest` 校验，按 Key 滑动窗口 RPM 限流（`429` + `Retry-After`）。
- **短期签名文件直链**：`/v1/files/{id}` 支持 Bearer Key 或 **1 小时 HMAC-SHA256 签名 URL**（`?exp=&sig=`），兼容无法带认证头的 `<img src>` 客户端。
- **SSRF 防护**：参考图 URL 与 Webhook 回调均经 DNS 解析与 `ipaddress` 校验，拦截回环、私网、链路本地与保留地址。
- **Webhook 签名与退避重试**：附带 Stripe 风格 `X-ColabStudio-Signature: t=<unix>,v1=<hmac_sha256(t.body)>` 头；遇网络异常 / `408` / `429` / `5xx` 按 `0s / 2s / 6s` 重试 3 次，永久 `4xx` 立即停止并落库失败原因。
- **抗 Cloudflare `524` 超时降级**：检测到 Cloudflare 代理头时，同步等待上限自动钳制为 `80s`，超时优雅返回 **HTTP `202`** + `poll_url` / `events_url` + `Retry-After`（`/v1/images/generations` 可传 `async_fallback: false` 恢复 `504`）。
- **请求级幂等去重**：支持 `Idempotency-Key` / `X-Idempotency-Key`（24h TTL）；同 Key 同参数直接复用原 `job_id` 并返回 `Idempotency-Replayed: true`，同 Key 不同参数返回 `409 Conflict`。

## 快速开始

### 环境要求
- Python `>= 3.11`（推荐 [uv](https://docs.astral.sh/uv/)）
- Node.js `>= 20`（用于构建前端）
- Google 桌面 OAuth 客户端 JSON（仅模式 A / Drive 快照需要，在 Google Cloud Console 启用 Colab API 与 Google Drive API，放入 `data/client_secret.json` 或在界面内导入）

### 启动（开发 / 源码模式）

```powershell
# Windows (PowerShell)
.\start.ps1
```

```bash
# Linux / macOS
chmod +x start.sh && ./start.sh
```

启动后访问：**http://127.0.0.1:8765**（原生 ComfyUI 反代默认 `:8188`，隔离 API 网关默认 `:8788`）。

### 打包 Windows 独立桌面版（`.exe`）

```powershell
.\build_exe.ps1
```

产物输出到 `dist/ColabStudio/`（`ColabStudio.exe` 托盘 GUI 与 `ColabStudioCLI.exe` CLI/MCP 入口）。**分发时切勿包含本地 `data/` 目录。**

## API 调用示例

### L2 异步提交（推荐公网使用）

```bash
curl -X POST "https://<your-domain>/v1/workflows/sdxl-txt2img/run" \
  -H "Authorization: Bearer cs_live_YOUR_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: req-001" \
  -d '{
    "wait": false,
    "auto_wake": true,
    "overrides": {
      "prompt": "editorial sunlit Tokyo paper studio, 35mm film",
      "steps": 22,
      "seed": -1
    }
  }'
```

### L3 OpenAI Python SDK

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8788/v1", api_key="cs_live_YOUR_API_KEY")
res = client.images.generate(
    model="sdxl-txt2img",
    prompt="misty coastal highway at sunrise, Kodak Portra 400",
    size="1024x576",
)
print(res.data[0].url)  # 1h HMAC 签名直链
```

### Webhook 接收端验签（Python）

```python
import hashlib
import hmac
import time


def verify_webhook(secret: str, sig_header: str, raw_body: bytes, tolerance: int = 300) -> bool:
    parts = dict(seg.split("=", 1) for seg in sig_header.split(",") if "=" in seg)
    ts, v1 = int(parts["t"]), parts["v1"]
    if abs(int(time.time()) - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)
```

## 目录结构

```text
ColabStudio/
├── backend/
│   ├── agent/colab_agent.py      # 注入 Colab 容器的零依赖远端 Agent
│   ├── app/
│   │   ├── main.py               # FastAPI 入口 (:8765) 与生命周期
│   │   ├── config.py / db.py     # 配置项与 SQLite 兼容升级
│   │   ├── routers/              # /api/* 管理路由 + /v1/* 对外 API 网关
│   │   └── services/             # 反代、生命周期、网关鉴权、公网隧道、Drive 快照
│   └── tests/                    # Pytest 单元与端到端回归测试
├── colab_mcp/                    # Colab MCP OAuth2 授权与 Stdio↔HTTP 代理
├── desktop/                      # pywebview 托盘启动器与 PyInstaller spec
├── frontend/                     # React 19 + Vite + Tailwind v4 三视图前端
├── watchdog/                     # 空闲自动释放 GPU 看门狗
├── start.ps1 / start.sh          # 一键源码启动脚本
└── build_exe.ps1                 # Windows 绿色桌面版打包脚本
```

## 本地验证

```powershell
# 后端测试
.\.venv\Scripts\python.exe -m pytest backend/tests -v

# 前端测试与构建
Push-Location frontend
npm test
npm run build
Pop-Location
```

## Antigravity / MCP Proxy（可选）

`colab_mcp/colab_mcp_proxy.py` 可单独作为 Colab MCP 的 Stdio ↔ Streamable HTTP OAuth2 代理使用：

```powershell
uv sync
uv run python colab_mcp/auth.py
```

```json
"colab": {
  "command": "<repo>/.venv/Scripts/python.exe",
  "args": ["<repo>/colab_mcp/colab_mcp_proxy.py"],
  "env": { "PYTHONUTF8": "1" }
}
```
