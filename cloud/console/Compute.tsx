import { useState } from "react";
import { Cloud, KeyRound, Network, ArrowRight, Server } from "lucide-react";

export type ComputeData = {
  enabled: number;
  revision: number;
  channel: string;
  audience: string;
  max_price: number;
  reserve: number;
  daily: number;
  used: number;
  runner: string;
  seen: number;
  watchdog: number;
  bridge: boolean;
  keys: Array<{ name: string; configured: boolean }>;
  inventory: {
    linked: boolean;
    slots: string[];
    accounts: Array<{
      provider: string;
      mode: string;
      enabled: boolean;
      slot: string;
      cap: number;
    }>;
  };
};
const names: Record<string, string> = {
  "rh-cn": "RunningHub 国内",
  "rh-ai": "RunningHub 海外",
  libtv: "LibTV",
  dreamina: "即梦",
  xyq: "小云雀",
  updream: "Updream",
};
const modes: Record<string, string> = {
  web: "网页接力",
  cli: "本机 CLI",
  agent: "会话 API",
  api: "模型 API",
};
const states: Record<string, string> = {
  READY: "已就绪",
  STARTING: "启动中",
  RELEASING: "释放中",
  COLD: "已关机",
  ERROR: "启动异常",
  offline: "连接离线",
};
export const channelName = (key: string) =>
  key === "DEEPSEEK_API_KEY"
    ? "DeepSeek 官方"
    : key.startsWith("RUNNINGHUB_CN_")
      ? "RunningHub 国内"
      : key.startsWith("RUNNINGHUB_AI_")
        ? "RunningHub 海外"
        : key.startsWith("LIBTV_")
          ? "LibTV"
          : "小云雀";
export function Compute({
  data: d,
  apps,
  preview,
  busy,
  save,
  verify,
  assistant,
  runpod,
  open,
}: {
  data: ComputeData;
  apps: string[];
  preview: boolean;
  busy: boolean;
  save: (body: unknown) => void;
  verify: (slot: string) => Promise<{
    available: boolean;
    model: string;
    currency?: string;
    quote?: number;
  }>;
  assistant: import("react").ReactNode;
  runpod: boolean;
  open: () => void;
}) {
  const [mode, toggle] = useState(d.enabled);
  const enabled = mode !== 0;
  const direct = mode === 2;
  const [checks, setChecks] = useState<Record<string, string>>({});
  const [checking, setChecking] = useState("");
  async function check(name: string) {
    setChecking(name);
    let text = "";
    try {
      const s = await verify(name);
      text = s.available
        ? s.quote != null
          ? `1024 × 1024 预估 ${s.quote} ${s.currency}`
          : "账户有可用余额"
        : "账户已连接，余额不足";
    } catch (error) {
      text =
        error instanceof Error && error.message.startsWith("RunningHub ")
          ? error.message
          : "未能确认账户或报价";
    } finally {
      setChecking("");
    }
    setChecks((v) => ({ ...v, [name]: text }));
  }
  const [key, choose] = useState(d.channel);
  const [consent, allow] = useState(false);
  const ready = d.runner === "READY" && !!d.watchdog;
  const paid = enabled && !!key;
  const inventory = d.inventory;
  const currency = key.startsWith("RUNNINGHUB_AI_") ? "USD" : "CNY";
  const channels = d.keys.filter((k) => k.configured && k.name.startsWith("RUNNINGHUB_"));
  return (
    <div className="compute">
      <section className="panel spans">
        <div className="line">
          <h2>
            <Network />
            自动切换
          </h2>
          <span className={"badge " + (d.enabled ? "done" : "")}>
            {d.enabled ? "已启用" : "未启用"}
          </span>
        </div>
        <div className="steps">
          <div>
            <small>当前接单策略</small>
            <strong>
              {!d.enabled
                ? runpod
                  ? "RunPod"
                  : "未配置"
                : d.enabled === 2
                  ? "RunningHub"
                  : ready
                    ? "Colab"
                    : d.channel
                      ? "RunningHub"
                      : "等待 Colab"}
            </strong>
          </div>
          <ArrowRight />
          <div>
            <small>Colab 实例</small>
            <strong>{states[d.runner] ?? "未知"}</strong>
          </div>
          <ArrowRight />
          <div>
            <small>空闲自动释放</small>
            <strong>
              {ready ? "看门狗运行中" : d.runner === "READY" ? "未检测到看门狗" : "待机"}
            </strong>
          </div>
          <div>
            <small>今日付费预留 · UTC</small>
            <strong>
              {d.used} / {d.daily || "—"}
            </strong>
          </div>
        </div>
        <div className="line">
          <small>
            {d.enabled === 2
              ? "直连模式下不会唤醒 Colab。"
              : preview
                ? "模拟开机约 12 秒，空闲 90 秒后自动关机。"
                : "由连接程序主动同步，超过 75 秒未收到状态即视为离线。"}
            {d.seen > 0 && "上次同步 " + new Date(d.seen * 1000).toLocaleTimeString("zh-CN")}
          </small>
          <button onClick={open}>
            前往试运行
            <ArrowRight />
          </button>
        </div>
      </section>
      <section className="panel">
        <h2>
          <Server />
          接单规则
        </h2>
        <p>
          仅适用于内置 Z-Image Turbo v1。其他工作流沿用 RunPod。
          {direct
            ? "直连使用 Seedream 5.5，不依赖 Colab 连接程序。"
            : "按需唤醒时，就绪后新任务转到 Colab，已提交任务在原平台完成。"}
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            save({
              enabled: mode,
              channel: paid ? key : "",
              audience: f.get("audience") || "",
              daily: Number(f.get("daily")),
              max_price: Number(f.get("max")),
              reserve: Number(f.get("reserve")),
              revision: d.revision,
              consent,
            });
          }}
        >
          <label>
            主算力
            <select
              value={mode}
              onChange={(e) => {
                toggle(Number(e.target.value));
                allow(false);
              }}
            >
              <option value="0">{runpod ? "沿用 RunPod" : "暂停接单 · RunPod 未配置"}</option>
              <option value="1">按需唤醒 Colab</option>
              <option value="2">RunningHub 直连</option>
            </select>
          </label>
          {mode !== 1 && d.enabled === 1 && (
            <p className="error">
              关闭接力会停止等待 Colab 的任务。已经提交给平台或被连接程序领取的任务将继续执行。
            </p>
          )}
          {enabled && (
            <>
              {!direct && !d.bridge && <p className="error">请先创建桥接密钥并启动连接程序。</p>}
              <label>
                {direct ? "计费站点" : "开关机与离线期间"}
                <select
                  value={key}
                  onChange={(e) => {
                    choose(e.target.value);
                    allow(false);
                  }}
                >
                  <option value="">{direct ? "请选择站点" : "仅排队等待"}</option>
                  {channels.map((k) => (
                    <option key={k.name} value={k.name}>
                      {channelName(k.name)} · {k.name.endsWith("_DEMO") ? "模拟" : k.name}
                    </option>
                  ))}
                  {key && !channels.some((k) => k.name === key) && (
                    <option value={key}>密钥已移除，请重新选择</option>
                  )}
                </select>
              </label>
              {!channels.length && <small>配置 RunningHub 模型 API 密钥后可开启付费接力。</small>}
              {paid && (
                <div className="paid-options" key={key}>
                  <label>
                    允许付费的应用
                    <select
                      required
                      name="audience"
                      defaultValue={d.audience || apps[0] || ""}
                      onChange={() => allow(false)}
                    >
                      <option disabled value="">
                        选择应用
                      </option>
                      {apps.map((a) => (
                        <option key={a}>{a}</option>
                      ))}
                      <option value="*">全部应用（含日后新建应用）</option>
                    </select>
                  </label>
                  <div className="fields">
                    <label>
                      每日单数
                      <input
                        name="daily"
                        type="number"
                        min="1"
                        max="10000"
                        defaultValue={d.daily || 3}
                        required
                      />
                    </label>
                    <label>
                      单次上限 · {currency}
                      <input
                        name="max"
                        type="number"
                        min="0.0001"
                        step="0.0001"
                        max="10000"
                        defaultValue={d.channel === key ? d.max_price : preview ? 0.2 : ""}
                        required
                      />
                    </label>
                    <label>
                      预留 · {currency}
                      <input
                        name="reserve"
                        type="number"
                        min="0"
                        step="0.0001"
                        defaultValue={d.reserve}
                        required
                      />
                    </label>
                  </div>
                  <small>
                    按平台预估价校验，最终费用以账单为准。报价不可用、余额不足、已有在途订单或达到上限时
                    {direct ? "拒绝下单。" : "等候 Colab。"}
                  </small>
                  <label className="ack">
                    <input
                      type="checkbox"
                      required
                      checked={consent}
                      onChange={(e) => allow(e.target.checked)}
                    />
                    <span>
                      允许将提示词发送至 {channelName(key)}，改用 Seedream 5.5
                      单独计费。画风会变化，不沿用种子与采样步数。
                      {preview && "本次仅模拟。"}
                    </span>
                  </label>
                </div>
              )}
            </>
          )}
          <button
            className="primary"
            disabled={busy || (mode === 1 && !d.bridge) || (direct && !key) || (paid && !consent)}
          >
            保存策略
          </button>
        </form>
      </section>
      <section className="panel">
        <h2>
          <KeyRound />
          平台密钥
        </h2>
        <p>只显示变量名和配置状态。密钥存放在 Worker Secrets，应用只能使用自己的调用密钥。</p>
        {d.keys.map((k) => (
          <div className="line keyrow" key={k.name}>
            <div>
              <b>
                {channelName(k.name)} {k.name.endsWith("_DEMO") ? "· 模拟" : ""}
              </b>
              <small>{k.name}</small>
              {checks[k.name] && <small role="status">{checks[k.name]}</small>}
            </div>
            <div className="tools">
              {k.configured &&
                (k.name === "DEEPSEEK_API_KEY" || k.name.startsWith("RUNNINGHUB_")) && (
                  <button className="small" disabled={!!checking} onClick={() => check(k.name)}>
                    {checking === k.name
                      ? "检查中…"
                      : k.name === "DEEPSEEK_API_KEY"
                        ? "验证账户"
                        : "查报价"}
                  </button>
                )}
              <span className={"badge " + (k.configured ? "done" : "")}>
                {k.configured
                  ? d.enabled && d.channel === k.name
                    ? "已选用"
                    : "已配置"
                  : inventory.slots.includes(k.name)
                    ? "仅本机"
                    : "未配置"}
              </span>
            </div>
          </div>
        ))}
        <small>查报价只发送固定示例，无需提交你的提示词。验证账户只查询余额状态。</small>
        <details>
          <summary>添加、轮换或停用密钥</summary>
          <p>
            在 cloud
            目录运行以下命令。将变量名换成对应账号，重复写入即可轮换。请先关闭付费接力并等已提交任务完成。
          </p>
          <p>
            轻量版请先运行 <code>$env:STUDIO_PROFILE = "lite"</code>
          </p>
          <code>npm run accounts -- put RUNNINGHUB_CN_KEY</code>
          <p>
            移除密钥可在 Cloudflare 的 Worker 设置中删除对应 Secret。LibTV
            和小云雀仅管理凭据，不参与自动接单。
          </p>
        </details>
      </section>
      {assistant}
      <section className="panel spans">
        <div className="line">
          <h2>
            <Cloud />
            AIVideo 账号
          </h2>
          <small>
            {inventory.linked ? "已读取 " + inventory.accounts.length + " 个渠道" : "尚未导入"}
          </small>
        </div>
        <p>账号列表只同步状态。网页授权与本机 CLI 无法直接作为云端密钥，两个项目分别统计用量。</p>
        <div className="channels">
          {inventory.accounts.map((a, i) => (
            <div key={i}>
              <b>{names[a.provider]}</b>
              <small>
                {modes[a.mode]} · {a.enabled ? "已启用" : "已停用"} · 每日 {a.cap ?? "—"} 单
              </small>
            </div>
          ))}
        </div>
        <small>
          {preview
            ? "本地预演启动时只读扫描账号配置，不上传密钥。"
            : "运行 npm run accounts -- sync 可刷新账号信息。"}{" "}
        </small>
      </section>
    </div>
  );
}
