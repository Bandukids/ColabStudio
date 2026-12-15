# ColabStudio Cloud

给多个网站后端共用的异步文生图 API。0.3.0 新增「算力与账号」，保留控制台、发布中心和 RunPod。支持在允许相应用途的环境中使用 ColabStudio 网关按需唤醒算力，并在开关机期间由 RunningHub 接力。对话、视频、图生图和音频仍在本地工作台管理。

网站后端 → Worker 鉴权和校验 → SQLite 记录任务 → Workflows 分配算力 → 私有存储 → 原应用下载。

## 1. 在本地验证，不使用 GPU

需要 Node.js 22.19+，推荐 Node.js 24。在本目录运行以下命令，Windows PowerShell 若拦截 npm.ps1，可使用 npm.cmd 和 npx.cmd。

```powershell
npm ci
npm test
npm run check
npm run preview
```

Windows 用户可以直接双击 [Start-Preview.cmd](Start-Preview.cmd)。首次安装依赖需要网络。看到启动提示后打开 [本地控制台](http://127.0.0.1:8799/console/)。无需登录，示例应用名为 `studio-demo`，所有外发 GPU 请求由本机模拟，约 5 秒返回一张 1 像素 PNG 占位图。预演只监听本机，独立的临时数据库与文件会在服务退出时清空。请勿把真实密钥填入预演页面。

### 试用自动切换

打开「算力与账号」检查 AIVideo 渠道。预演只在内存中给 `studio-demo` 开启模拟接力。点击「前往试运行」，对内置 Z-Image Turbo v1 提交一单。冷启动阶段由模拟 RunningHub 出图。等约 12 秒，查看 Colab 已就绪，再提交一单。任务记录分别显示两个平台。空闲 90 秒后模拟释放。正式环境默认关闭接力，不会带入预演策略或数据。

### 从本地工作台发布

1. 在最新的源码工作台打开「工作流 & API → 云端发布」，或者在工作流卡片的更多菜单中选择「发布到云端」。旧版独立 EXE 需要重新打包才能看到新入口。
2. 选择 Z-Image Turbo，填入名称、调用标识和版本说明。预演时保留默认服务地址。正式使用时输入自己的 HTTPS Worker 地址和管理员密钥。工作台只记忆地址，密钥在关闭弹窗后清除。
3. 点击「检查发布目标」。这一步向目标服务提交清理后的节点图以检查依赖，请先确认地址可信。检查通过后点击「确认发布」。使用新标识可创建独立接口，同标识会新增一个版本并上线。
4. 在控制台的「工作流发布」页试运行，或导入 ComfyUI API JSON 发布。可以在「版本与回滚」查看历史配置并切换版本。下线不影响已接收任务，排队任务仍使用原版本。预演记录不会自动迁移到线上。
5. 「应用与密钥」管理各网站的密钥和配额。「任务记录」可筛选、取消排队任务和下载结果。控制台试运行消耗所选应用的额度。线上试运行会调用真实 GPU。

### 独立开发环境

测试在 Miniflare 中运行实际 Worker、D1、Workflows 与 R2。发往 RunPod、RunningHub 和网关的请求都由本地模拟服务接收。故意模拟的上游错误会产生待核对警告。`npm run check` 执行类型检查和 Wrangler 试打包，不发布服务。

Windows 下如果 Miniflare 在 D1 初始化时报内部错误，检查路径长度。可在当前终端把 `$env:TEMP` 和 `$env:TMP` 指向一个已有、可写且路径较短的临时目录后重试。

要手工验证网关，可在本目录执行以下命令。应用密钥只在当前终端显示一次。

```powershell
npm run db:local
npm run key -- create local-site
npm run dev
```

默认本机地址为 `http://127.0.0.1:8787`。访问 `/healthz` 检查进程。此时无需 Google 授权。未配置 GPU 时可检查鉴权和工作流，提交会返回 503。开发时请勿把线上 RunPod 密钥写进本地 `.dev.vars`，一旦填写真实凭据，本地开发服务也能产生费用。

## 2. 上线 Cloudflare

### 2.1 轻量版 · 当前使用的配置

轻量版使用 Workers、Workflows 和一个 [SQLite Durable Object](https://developers.cloudflare.com/durable-objects/platform/limits/)，不需要开通 R2 或创建 D1。适合少量应用共用的异步任务。每张图片最多 8 MiB，保留 24 小时，之后下载返回 404，定时任务分批清理。网站应及时将结果转存到自己的存储。应用、版本和任务记录继续保留。高并发或长期留存建议另行规划 D1 和 R2。

在 `cloud` 目录下用 PowerShell 执行。首次登录后检查账户。首次部署前确认没有同名 Worker 和 Workflow，升级时请保留原来的 Worker 名、类名和迁移标签。

```powershell
npm ci
npx wrangler login
npx wrangler whoami
$env:STUDIO_PROFILE = "lite"
npm test
npm run deploy:lite
```

首次创建管理员密钥时运行 `npm run admin`。已有密钥可直接登录部署地址下的 `/console/`，再次运行会轮换密钥。若通过 Windows 加密交付且本机有 `admin.dpapi`，可双击 `Copy-Admin-Key.cmd` 将密钥复制到剪贴板，保存至密码管理器后输入 `SAVED` 删除交付副本。该文件不进入 Git 或发布包。日常升级只需 `npm run deploy:lite`。

每次新开终端管理轻量版凭据时先设置 `$env:STUDIO_PROFILE = "lite"`，再使用 `admin`、`accounts` 或 `configure` 命令。应用和配额通过控制台维护。轻量版直接复用 SQL 迁移，首次访问时在事务内执行。与下面的标准版分别保存数据。**不要直接在同一 Worker 上切换存储配置**，切换前另建目标并安排数据迁移。

部署后检查 `/healthz`，匿名访问 `/admin/overview` 和 `/v1/workflows` 应返回 401。管理员登录后可看到内置工作流。默认无算力凭据，提交会返回 503。按第 3 节选择适合的算力并完成试运行后再接入生产网站。

### 2.2 标准版 · D1 和 R2

需要有 Workers、Workflows、D1 和 R2 权限的 Cloudflare 账号。先在 Cloudflare 控制台开启 R2，确认账号里没有同名服务。默认 Worker 名为 `colabstudio-cloud`，D1 名为 `colabstudio`，私有桶名为 `colabstudio-results`，Workflow 名为 `colabstudio-generate`。如果有重名，在首次创建前修改 `wrangler.jsonc` 中的资源名，保留绑定名。

```powershell
npx wrangler login
npx wrangler whoami
npm run provision
npm run deploy
npm run admin
```

发布后用 Worker 根地址加 `/console/` 访问控制台。`npm run admin` 在 Cloudflare Secret 中设置独立的 `ADMIN_TOKEN`，只在本次操作显示一次。再次运行会使旧管理员密钥失效。登录后在「应用与密钥」中创建网站专用密钥。应用密钥无权访问 `/admin/*`。控制台静态文件公开，数据接口需要独立鉴权，不向桌面网关添加任何管理路由。建议只从可信的管理设备使用。

从 0.1.0 升级时保留原生产配置，运行 `npm ci`、`npm run deploy` 和 `npm run admin` 即可。部署脚本会添加静态资源目录并执行增量迁移。无需重新创建数据库或桶。可在 `wrangler.production.json` 的 `vars` 中增加 `"GPU_USD_PER_HOUR": "0.75"` 并再次部署。请将示例单价换成实际单价。概览估算只计算当天提交并已完成且有执行时长的任务，不含启动、空闲、失败、网络和存储费用。

- `provision` 只运行一次，创建 D1 和 R2 并生成被 Git 忽略的 `wrangler.production.json`。请保留这份配置。中断后若只创建了 D1，可用 `npx wrangler d1 list` 找到数据库 ID，再运行 `npm run provision -- <数据库UUID>`。如果生产配置已生成，直接在控制台确认或补建同名私有桶。
- `deploy` 先用生产配置试打包，然后运行远端迁移并发布 Worker、Workflow 和定时任务。后续升级仍用这个命令。部署会使用生产配置的名称与路由，调整它们前检查目标账号和已有服务。
- 从部署输出复制 `https://...workers.dev` 根地址。也可在 Worker 设置中的 Domains & Routes 绑定自定义域名。桶保持私有，无需 Tunnel。
- 每个网站分别创建应用，如 `site-a` 和 `site-b`。只有服务端保存应用密钥。不要把密钥放进客户端、Git、聊天消息或桌面版 `data/`。
- `/healthz` 只检测 HTTP 服务。`GET /v1/workflows` 的 `runnable` 仅表示已填写供应商配置。首次真实生成完成后才能确认 GPU 连通和模型兼容。

## 3. 选择算力

### 3.1 接入 AIVideo 账号

在 `cloud` 目录运行 `npm run accounts`。它只读扫描同级项目 `AIVideo-Allinone/data/pool.sqlite` 和允许的平台环境变量名。独立解压时设置 `$env:FRAMEPOOL_DATA = "D:\AI Software\AI Project\AIVideo-Allinone\data"`。不用移动原数据库或导出浏览器登录信息。

登录 Cloudflare 并完成首次部署后，按需执行以下操作。轻量版请先按第 2.1 节设置环境变量。升级已有 0.2.0 标准版部署只需保留生产配置、运行 `npm ci` 和 `npm run deploy`，不需要重新生成管理员密钥。

| 命令 | 用途 |
| --- | --- |
| `npm run accounts -- sync` | 把平台、模式、开关、每日次数与配置过的变量名同步给控制台。排除密钥值、用户名、任务、提示词和余额 |
| `npm run accounts -- put RUNNINGHUB_CN_KEY` | 仅将指定的本机密钥通过标准输入写入生产 Worker Secret。重复写入会轮换，先停用付费接力并等待在途任务结束 |
| `npm run accounts -- bridge` | 创建或轮换独立的 `BRIDGE_TOKEN`，仅显示一次。妥善保存到连接程序所在服务器 |

图像渠道可用变量名为 `RUNNINGHUB_CN_KEY`、`RUNNINGHUB_AI_KEY`、`LIBTV_ACCESS_KEY`、`XYQ_ACCESS_KEY`，支持 `_2` 等后缀。DeepSeek 官方密钥使用 `DEEPSEEK_API_KEY`。管理页显示「仅本机」「已配置」「已选用」。要删除密钥，先关闭对应渠道，再在 Worker 的 Secrets 设置中删除。不要将密钥粘贴到预演、Git、命令参数或聊天中。

导入的账号是一份快照，不共享额度或账本。AIVideo 的网页接力、MCP 登录和 CLI 授权不能充当模型 API Key。LibTV 和小云雀可以登记密钥，本版本仅实现 RunningHub 国内或海外的自动接单。请单独确认平台 API 权限和费用。

### 3.2 RunningHub 直连和 DeepSeek 提示词助手

配置密钥本身不会启用付费出图。在「算力与账号 → 平台密钥」点击「查报价」，使用固定示例查询 1024 × 1024 的 Seedream 5.5 预估价格，国内站和海外站分别校验。该操作不会提交图像生成任务。DeepSeek 的「验证账户」只查询可用余额状态。

RunningHub 账户或报价查询发生超时、网络中断或临时网关错误时，最多重试一次。鉴权失败和限流不会重试。仍无法核实余额或报价时，直连模式停止下单，接力模式继续等待 Colab。付费生成请求不会自动重发。

无需运行 Colab 时，先在「应用与密钥」创建网站专用应用，再选择「算力与账号 → 主算力 → RunningHub 直连」。选定一个站点和允许计费的应用，填写每日单数、单次预估上限和预留余额，确认允许付费换模型并保存。只处理 `z-image-turbo` v1 入口，实际模型为 Seedream 5.5。直连不会唤醒 Colab，报价、余额或在途任务检查不通过时不下单。平台账单以实际结算为准。若切换到按需唤醒模式，按下一节配置连接程序。

管理员可以在「算力与账号」单独使用提示词助手，也能在工作流试运行时点「用 DeepSeek 润色」。每次明确确认后才把当前文本发给 [DeepSeek 官方接口](https://api-docs.deepseek.com/zh-cn/)，使用 `deepseek-flash`，按用量计费。可复制建议、采用建议或保留原文。润色不会提交图片生成请求，也不会自动重试。网站的应用密钥不能调用该管理接口，普通出图不会调用 DeepSeek。

### 3.3 自动开关与接力

**适用边界**　[Google Colab 使用限制](https://research.google.com/colaboratory/faq.html#limitations-and-restrictions) 禁止托管运行时提供与 Colab 交互式计算无关的网络服务，免费运行时另有限制。请仅在获准的使用场景启用连接程序。长期对外生产服务请使用支持这一用途的服务器或 RunPod。个人电脑关机后，Cloudflare 仍能接收任务。若需要唤醒功能，网关和连接程序须在另一台常开的可信机器上运行，Google 授权须保持有效。

1. 在同一台机器运行更新后的 ColabStudio 网关和一个连接程序。用工作台创建专用 API 密钥，建议每分钟至少 60 次。确认已配置内置 Z-Image Turbo 和空闲看门狗。连接程序仅使用本机 `127.0.0.1:8788/v1` 并向 Worker 发起 HTTPS 出站请求，无需开放桌面端口或建立公网隧道。
2. 在服务器的服务管理器中设置 `STUDIO_WORKER_URL` 为自己的 HTTPS Worker 根地址，`BRIDGE_TOKEN` 为上一步生成的独立桥接密钥，`STUDIO_GATEWAY_KEY` 为桌面网关的专用密钥。可用 `STUDIO_GATEWAY_PORT` 修改端口。启动 `npm run bridge`，建议将它设为常驻进程，只运行一个副本。保留本机网关的数据库和密钥，以便断线后按同一云端任务 ID 恢复。
3. 打开「算力与账号」，将主算力改为「按需唤醒 Colab」。可先选「仅排队等待」测试桥接。观察到 READY 且看门狗运行后才会交付新任务。心跳过期时间 75 秒，唤醒请求间隔至少 5 分钟。看门狗沿用工作台配置，默认空闲 15 分钟后释放，预演的 90 秒只用于演示。
4. 如需接力，选择已配置的 RunningHub 模型 API 密钥，指定应用、每日单数、单次预估上限和余额预留，再确认允许更换模型并独立计费。国内按 CNY、海外按 USD。冷启动、关机、释放和连接离线期间均可能触发付费。只有内置 `z-image-turbo` 的 v1 参与，其他版本和工作流继续走 RunPod。请保持本地同名内置工作流不变。
5. 网站继续调用相同的 API。`provider` 和 `model` 表示实际执行渠道和模型。RunningHub [Seedream 5.5](https://rhtv.runninghub.cn/runninghub-api-doc-cn/api-535396528) 使用提示词和宽高，画风存在差异，忽略采样步数并返回 `seed: null`。请勿把要求固定种子或风格一致的应用纳入接力。已派发的任务不会迁移，关掉策略会停止仍在等待连接程序领取的任务。

**费用与故障**　按 [账户余额](https://www.runninghub.cn/runninghub-api-doc-cn/api-425748943) 和 [价格预估](https://pre.runninghub.cn/runninghub-api-doc-cn/api-454850620) 做预检。预估不保证最终账单封顶。每日限制以 UTC 计算所有接力预留，包含失败和结果不明的请求。每个密钥同时只允许一笔在途付费请求。超限、报价不明、余额不足或不在许可范围时等待 Colab，等待约一小时仍未领取则失败，可提前取消。若已提交但状态不明，在「任务记录」核实平台订单和扣款后点击「已核对，恢复接单」。原任务不会重发。

RunningHub 结果仅接收不超过 8 MiB 的 PNG。默认允许官方示例对象存储域名 `rh-images-1252422369.cos.ap-beijing.myqcloud.com`。若真实结果使用其他域名，核对来源后将确切主机名加入生产配置 `vars.RH_OUTPUT_HOSTS`，多个用逗号隔开。拒绝重定向，也不会向下载主机发送密钥。请先用一单验证地址与账单。

### 3.4 准备 RunPod 算力

使用 [RunPod Queue-based Serverless](https://docs.runpod.io/tutorials/serverless/comfyui)。通用预置端点可能缺少 Z-Image 的模型。这里提供了 [Dockerfile](runpod/Dockerfile)，基于 [worker-comfyui 5.11.0](https://github.com/runpod-workers/worker-comfyui/releases/tag/5.11.0)，会在构建时下载约 12 GB 的模型权重并校验 SHA-256。构建需要额外的磁盘空间和网络流量。

在可构建 Linux 镜像且已登录镜像仓库的机器上，用自己的私有仓库地址替换示例。仅使用 `runpod` 子目录作构建上下文。

```powershell
docker build --platform linux/amd64 -t registry.example.com/team/colabstudio-z:1 ./runpod
docker push registry.example.com/team/colabstudio-z:1
```

1. 在 RunPod 创建队列端点，选择这个镜像并配置仓库拉取授权。保留镜像默认启动命令。初次试跑建议 24 GB 显存、每个实例 1 张卡，Active workers 设为 0，Max workers 设为 1，Idle timeout 可从 10 秒开始。显存和用时以实测为准。
2. 使用默认的 Base64 输出。不要在 RunPod 端配置 S3 输出。首版接收 `output.images[0]` 中的 PNG，限制 8 MiB，拒绝外部 URL。大媒体工作流需要另做直传。
3. 在本地运行 `npm run configure`。按屏幕提示先输入 **Endpoint ID**，再输入 **RunPod API Key**，只填值。脚本使用 Wrangler Secret 写入线上 Worker。请使用权限最小且能操作该端点的专用密钥。
4. 在下方接入检查成功后，再用一单真实任务验证出图、队列等待、R2 下载和实际计费。启动 Worker、等待和加载模型均可能计费。参阅 [计费说明](https://docs.runpod.io/serverless/pricing) 与 [长期无请求时的端点缩减规则](https://docs.runpod.io/serverless/endpoints/endpoint-configurations)。请在供应商端同时设置消费提醒，低频端点要检查 Max workers 是否被调低。

三个文件的校验值来自 [扩散模型](https://huggingface.co/Comfy-Org/Z-Image-Turbo/blob/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors)、[文本编码器](https://huggingface.co/Comfy-Org/Z-Image-Turbo/blob/main/split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors) 和 [VAE](https://huggingface.co/Comfy-Org/Z-Image-Turbo/blob/main/split_files/vae/ae.safetensors)。校验失败时请核对上游版本。

## 4. 从网站后端接入

将 `COLABSTUDIO_ORIGIN` 设为 Worker 的 HTTPS 根地址，省略 `/v1`，将 `COLABSTUDIO_API_KEY` 设为该应用的密钥。可在 PowerShell 中临时输入，避免密钥出现在命令历史中。

```powershell
$env:COLABSTUDIO_ORIGIN = "https://colabstudio-cloud.example.workers.dev"
$env:COLABSTUDIO_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "应用密钥" -AsSecureString)).Password
npm run client
```

默认只列工作流，不唤醒 GPU。以下命令会真正下单，成功时下载当前目录下的 `job-*.png`，不覆盖同名文件。

```powershell
npm run client -- generate cover-001 "一艘小船停靠在清晨的蓝色湖畔"
```

如果终端断开，执行 `npm run client -- get <任务ID>` 继续查询下载。以下代码可放在支持 Fetch 的 JavaScript 服务端。`client.mjs` 没有第三方依赖，可以单独复制。业务数据库应保存当前用户与任务 ID 的关系，并在查询和下载时检查归属。

```js
import { createClient } from "./client.mjs"

const studio = createClient({
  origin: process.env.COLABSTUDIO_ORIGIN,
  apiKey: process.env.COLABSTUDIO_API_KEY,
})

// 同一笔业务重试时沿用请求编号。将 job.id 保存并立即返回给网站。
const job = await studio.submit("article-42-cover-v1", {
  prompt: "一艘小船停靠在清晨的蓝色湖畔",
  width: 1024, height: 576, steps: 8, seed: -1,
}, "z-image-turbo") // 第三个参数可以替换成自己的发布标识

// 在后续的进度查询请求中使用已保存的任务 ID。
const latest = await studio.job(job.id)
if (latest.state === "done") {
  const png = await studio.file(latest.outputs[0].id)
  // 交给业务后端响应或自有存储
}
```

| 方法及路径 | 约定 |
| --- | --- |
| `GET /healthz` | 唯一公开健康检查 |
| `GET /v1/workflows` | 已支持的工作流和配置状态 |
| `POST /v1/workflows/{slug}/run` | 要求 `Idempotency-Key`，返回 202、`id`、`version` 和相对路径 `poll_url` |
| `GET /v1/jobs` | 本应用最近 20 个任务 |
| `GET /v1/jobs/{id}` | 本应用单个任务，可间隔 5 秒查询 |
| `POST /v1/jobs/{id}/cancel` | 可取消排队中和等待 Colab 领取的任务，返回 `failed` 和 `cancelled` 错误码 |
| `GET /v1/files/{id}` | 凭原应用密钥下载 PNG，输出链接为相对路径 |

`/v1/*` 均要求 `Authorization: Bearer <应用密钥>`。提交时另传 `Content-Type: application/json` 和以下请求体。

```json
{"wait":false,"overrides":{"prompt":"一艘小船","width":1024,"height":576,"steps":8,"seed":-1}}
```

提示词长度 1–2000，宽高 256–1024 且为 16 的倍数，步数 1–12，种子 -1 表示随机，也可指定 0–4294967295。请求最大 16 KiB。24 小时内同应用同工作流相同幂等键、相同参数返回原任务，参数不同返回 409。超时重试时不要生成新的请求编号。每日任务额度用完返回 429。

## 5. 多应用管理和故障处理

```powershell
npm run key -- create site-b 30 2 --remote
npm run key -- usage site-b --remote
npm run key -- quota site-b 20 1 --remote
npm run key -- rotate site-b --remote
npm run key -- disable site-b --remote
```

省略 `--remote` 时只操作本地 D1。应用名使用小写字母开头，最多 48 位，可含数字、下划线和短横线。默认每日 10 单，同时派发 1 单。按 UTC 自然日统计已接收任务，取消和失败仍占用当日额度。轮换后旧密钥失效，新密钥继续访问同一应用的历史结果，已停用的应用也会重新启用。停用不会终止已发送至 GPU 的任务。额度按单数计算，无法保证固定金额。

- `queued` 表示任务已入 D1，超过并发数按应用排队。每 5 分钟检查漏派的任务。等待超过 6 小时标记 `dispatch_timeout`。
- `submitting` 表示正在向 GPU 平台下单。`running` 表示平台已接收，包含等待实例启动的时间。
- `done` 表示图片已写入 R2。结束后会从 D1 任务参数中清除提示词，保留种子、版本和可用的执行时长。RunPod 和生成的 PNG 元数据可能仍包含输入。请自行配置 R2 生命周期，过期后文件接口返回 404。D1 历史记录默认保留。
- `failed` 是明确失败。`uncertain` 表示提交或查询无法确认，先核对 RunPod 控制台中的任务、时间和账单，切勿直接用新编号重发。可以在 D1 控制台按任务 ID 查看 `provider_id`，提交响应丢失时该值可能为空。
- 只自动重试状态读取及确定路径的结果写入。Workflows 会逐渐延长轮询间隔，最长 60 秒。RunPod 设置单次执行超时 10 分钟、任务总寿命 30 分钟。对正在执行但无法确认状态的任务，定时维护会在约一小时后标记待核对。

低流量时可从 [Workers 价目表](https://developers.cloudflare.com/workers/platform/pricing/)、[Workflows 步数和 CPU 限制](https://developers.cloudflare.com/workflows/reference/pricing/) 和 [R2 存储价格](https://developers.cloudflare.com/r2/pricing/) 估算费用。实际 CPU、图片大小和请求频率可能超过免费额度。若遇 CPU 限制，先查看 Workers 日志和指标。

## 扩展工作流

发布中心按 [节点规则](shared/definition.ts) 校验单个 KSampler、空潜空间、正向文本、VAE 解码和单个 PNG 输出。批量数统一为 1，移除元数据、示例正负提示词、种子及输出路径。宽高、采样步数沿用发布默认值，调用方可覆盖。发布前请确认工作流不依赖被清理的文本。模型和节点兼容性仍须通过真实端点试运行验证。

若自建同一 RunPod 端点的扩展镜像，先安装模型与对应节点，再把额外的 safetensors 文件名以逗号分隔填入生产配置 `vars.EXTRA_MODELS` 并重新部署。这是管理员声明的清单，检查只核对清单，不会上传权重或主动访问 GPU。请勿替换已使用的内置 v1 节点图，改用发布中心新增版本。
