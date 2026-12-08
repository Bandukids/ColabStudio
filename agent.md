# ColabStudio 开发代理指南

ColabStudio 是一个由 Google Colab 静默托管 GPU 的本地 **ComfyUI 工作台与三层对外 API 网关**。

## 核心代码地图

| 模块 | 入口文件 |
| --- | --- |
| 主壳与三视图 | [App.tsx](frontend/src/App.tsx)、[WorkflowsPage.tsx](frontend/src/pages/WorkflowsPage.tsx)、[ComfyWorkspace.tsx](frontend/src/pages/ComfyWorkspace.tsx)、[Gallery.tsx](frontend/src/pages/Gallery.tsx) |
| API 网关与任务 UI | [ApiKeysModal.tsx](frontend/src/components/ApiKeysModal.tsx)、[WorkflowApiModal.tsx](frontend/src/components/WorkflowApiModal.tsx)、[ApiJobsPanel.tsx](frontend/src/components/ApiJobsPanel.tsx)、[SaveWorkflowModal.tsx](frontend/src/components/SaveWorkflowModal.tsx) |
| 前端 API 与工具 | [hub/api.ts](frontend/src/hub/api.ts)、[hub/helpers.ts](frontend/src/hub/helpers.ts)、[api/client.ts](frontend/src/api/client.ts) |
| FastAPI 主入口与库表 | [main.py](backend/app/main.py)、[config.py](backend/app/config.py)、[db.py](backend/app/db.py) |
| 对外 API 与公网隔离 | [gateway_v1.py](backend/app/routers/gateway_v1.py)、[workflows.py](backend/app/routers/workflows.py)、[api_gateway.py](backend/app/services/api_gateway.py)、[public_tunnel.py](backend/app/services/public_tunnel.py) |
| 原生 ComfyUI 反代与托管 | [comfy_proxy.py](backend/app/services/comfy_proxy.py)、[lifecycle.py](backend/app/services/lifecycle.py)、[workflow_inspector.py](backend/app/services/workflow_inspector.py)、[gallery_store.py](backend/app/services/gallery_store.py) |
| Drive OAuth 与快照缓存 | [drive_oauth.py](backend/app/services/drive_oauth.py)、[drive_cache.py](backend/app/services/drive_cache.py)、[routers/drive.py](backend/app/routers/drive.py) |
| Colab MCP、Agent 与看门狗 | [colab_client.py](colab_mcp/colab_client.py)、[colab_agent.py](backend/agent/colab_agent.py)、[watchdog.py](watchdog/watchdog.py) |
| 桌面托盘与打包 | [launcher.py](desktop/launcher.py)、[cli_entry.py](desktop/cli_entry.py)、[colabstudio.spec](desktop/colabstudio.spec)、[build_exe.ps1](build_exe.ps1) |

## 开发约定

- **端口安全隔离**：`:8788` 独立网关只允许挂载 `/v1/*` 与 `/healthz`，绝不暴露 `/api/*`、SPA 页面或原生 `:8188`；公网隧道严格指向 `http://127.0.0.1:<gateway_port>`。
- **零 `python-multipart` 依赖**：所有文件上传路由统一复用 `gallery_store.parse_multipart_or_raw()`，不要引入 FastAPI `UploadFile` / `File` / `Form`。
- **凭据与脱敏**：`data/`（`client_secret.json`、`token.json`、`drive-token.json`、`colabstudio.db`）严禁提交、打印或发送到远端容器；远端快照仅下发短期 `access_token`。API Key 与 Webhook Secret 明文仅在创建/轮换时返回一次。
- **幂等与数据库升级**：`POST /v1/{workflows/*/run,comfy/run,images/generations}` 遵循 `Idempotency-Key` 唯一索引去重（同 Key 不同参数返回 `409`）；数据库变更使用幂等 `ALTER TABLE`，兼容已有 SQLite。
- **双主题样式**：前端样式统一使用 `var(--...)` 语义 CSS 变量，避免 Tailwind `dark:` 变体在深色系统下破坏浅色主题。
- **高级面板懒加载**：`Dashboard` / `Launcher` / `Presets` / `Downloads` / `LlamaPanel` / `Settings` 通过 `React.lazy` 按需加载，保持主包精简。

## 本地验证

```powershell
# 后端全量测试
.\.venv\Scripts\python.exe -m pytest backend/tests -v

# 前端测试、类型检查与构建
Push-Location frontend
npm test
npm run build
Pop-Location

# 打包 Windows 独立目录 exe
.\build_exe.ps1
```

测试须隔离 `COLABSTUDIO_DATA_DIR`、`COLABSTUDIO_DB_PATH` 与 `COLABSTUDIO_DISABLE_PROXY_SERVER=1`，禁止污染真实 `data/` 目录。
