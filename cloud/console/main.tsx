import { useState, useEffect, useMemo, useRef, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  AppWindow,
  ArrowRight,
  Check,
  Cloud,
  Copy,
  Cpu,
  FileUp,
  History,
  KeyRound,
  Layers3,
  LayoutDashboard,
  LogOut,
  Play,
  Plus,
  RefreshCw,
  Settings2,
  Timer,
  Workflow,
  X,
  Sun,
  Moon,
  Download,
  ChevronRight,
  Sparkles,
} from "lucide-react";
import { controller, type Listing, type Version } from "../shared/publisher";
import { inspect, validSlug } from "../shared/definition";
import template from "../src/z-image-turbo.json";
import "./style.css";
import { Compute, type ComputeData } from "./Compute";

type Application = {
  id: string;
  daily_limit: number;
  active_limit: number;
  today: number;
  enabled: number;
  completed: number;
};
type Job = {
  provider: string;
  model: string;
  id: string;
  app_id: string;
  workflow_id: string;
  version: number;
  state: string;
  error: string | null;
  provider_id: string | null;
  channel: string | null;
  estimate: number | null;
  currency: string | null;
  execution_ms: number | null;
  created_at: string;
  seed: number | null;
};
type Day = { day: number; total: number; done: number; errors: number; execution_ms: number | null };
type Overview = {
  compute: ComputeData;
  day: number;
  daily: Day[];
  states: { state: string; count: number }[];
  apps: Application[];
  workflows: Listing[];
  rate: number | null;
  configured: boolean;
};
type Jobs = { data: Job[]; next: number | null };
type Check = { running: number | null; queued: number | null; ready: number | null };
const labels: Record<string, string> = {
  queued: "排队中",
  submitting: "提交中",
  running: "执行中",
  done: "已完成",
  failed: "未完成",
  uncertain: "待核对",
};
const preview = document.documentElement.dataset.preview === "true";
const pages = ["运行概览", "工作流发布", "应用与密钥", "任务记录", "算力与账号"];
const icons = [LayoutDashboard, Workflow, KeyRound, Layers3, Cpu];
const providers: Record<string, string> = {
  colab: "Colab",
  runpod: "RunPod",
  runninghub: "RunningHub",
  pending: "待分配",
};
const fmt = (ts: string | number) =>
  new Date(typeof ts === "number" ? ts * 1000 : ts).toLocaleString("zh-CN", { hour12: false });
const error = (e: unknown) =>
  e instanceof Error
    ? e.message.includes("fetch")
      ? "连接失败，请检查服务地址和网络"
      : e.message
    : "请求失败";
const slugPath = (slug: string) => "/v1/workflows/" + slug + "/run";
function Logo() {
  return (
    <div className="logo">
      <span>
        <Cloud size={23} />
      </span>
      ColabStudio<small>CLOUD</small>
    </div>
  );
}
function CopyButton({ text }: { text: string }) {
  const [status, set] = useState("");
  return (
    <button
      type="button"
      className="small"
      title="复制"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          set("已复制");
        } catch {
          set("请手动复制");
        }
        setTimeout(() => set(""), 1800);
      }}
    >
      {status ? <Check /> : <Copy />}
      {status || "复制"}
    </button>
  );
}
function Modal({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const el = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    el.current?.showModal();
  }, []);
  return (
    <dialog
      ref={el}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header>
        <h2>{title}</h2>
        <button className="icon" onClick={close} aria-label="关闭">
          <X />
        </button>
      </header>
      {children}
    </dialog>
  );
}
function Login() {
  const [key, set] = useState(preview ? "local-preview" : "");
  const [msg, warn] = useState("");
  if (key)
    return (
      <Dashboard
        token={key}
        logout={(s = "") => {
          set("");
          warn(s);
        }}
      />
    );
  return (
    <div className="login">
      <form
        className="panel"
        onSubmit={(e) => {
          e.preventDefault();
          set((new FormData(e.currentTarget).get("token") as string).trim());
        }}
      >
        <Logo />
        <h1>云端管理控制台</h1>
        <p>使用独立的管理员密钥登录。刷新或关闭页面后需要重新输入。</p>
        <label>
          管理员密钥
          <input name="token" type="password" autoComplete="off" placeholder="cs_admin_…" required />
        </label>
        {msg && <p className="error">{msg}</p>}
        <button className="primary">
          进入控制台 <ArrowRight />
        </button>
        <small>在 cloud 目录运行 npm run admin 生成或轮换密钥。</small>
      </form>
    </div>
  );
}
type Popup =
  | { kind: "publish" }
  | { kind: "app"; app?: Application }
  | { kind: "secret"; key: string }
  | { kind: "history" | "run"; wf: Listing }
  | { kind: "job"; job: Job }
  | { kind: "confirm"; message: string; path: string; body: unknown };

function Dashboard({ token, logout }: { token: string; logout: (message?: string) => void }) {
  const api = useMemo(() => controller(location.origin, token), [token]);
  const [page, go] = useState(0),
    [data, setData] = useState<Overview>(),
    [jobs, setJobs] = useState<Jobs>({ data: [], next: null });
  const [filter, filters] = useState({ app_id: "", state: "", workflow: "" }),
    [cursors, setCursors] = useState<number[]>([]);
  const [popup, setPopup] = useState<Popup>(),
    [versions, setVersions] = useState<Version[]>([]);
  const [health, setHealth] = useState<Check>(),
    [dark, theme] = useState(matchMedia("(prefers-color-scheme:dark)").matches);
  const [busy, lock] = useState(false),
    [err, warn] = useState(""),
    [toast, notify] = useState(""),
    [time, updated] = useState("");
  const [raw, graph] = useState<unknown>(template),
    [slug, setSlug] = useState(""),
    [name, setName] = useState("");
  const [defaults, sizes] = useState(inspect(template).defaults);
  const seq = useRef(0);
  const show = (p?: Popup) => {
    warn("");
    setPopup(p);
  };
  const jump = (n: number) => {
    go(n);
    show();
    filters({ app_id: "", state: "", workflow: "" });
    setCursors([]);
  };
  async function refresh() {
    const ticket = ++seq.current;
    const qs = new URLSearchParams({ ...filter, before: String(cursors.at(-1) ?? "") });
    try {
      const [v, j] = await Promise.all([api.json<Overview>("/overview"), api.json<Jobs>("/jobs?" + qs)]);
      if (ticket !== seq.current) return;
      setData(v);
      setJobs(j);
      updated(new Date().toLocaleTimeString("zh-CN", { hour12: false }));
    } catch (e) {
      if (!data) logout(error(e));
      else warn(error(e));
    }
  }
  useEffect(() => {
    void refresh();
    const id = setInterval(
      () => {
        if (!document.hidden && !popup) void refresh();
      },
      preview ? 3000 : 20000,
    );
    return () => clearInterval(id);
  }, [filter, cursors, !!popup]);
  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => notify(""), 3000);
    return () => clearTimeout(id);
  }, [toast]);
  async function action(fn: () => Promise<void>) {
    if (busy) return;
    lock(true);
    warn("");
    try {
      await fn();
    } catch (e) {
      warn(error(e));
    } finally {
      lock(false);
    }
  }
  async function mutate(path: string, body: unknown) {
    const r = await api.json<{ key?: string }>(path, body);
    show(r.key ? { kind: "secret", key: r.key } : undefined);
    notify("更改已保存");
    await refresh();
  }
  function confirm(message: string, path: string, body: unknown = {}) {
    show({ kind: "confirm", message, path, body });
  }
  async function see(wf: Listing) {
    const r = await api.history(wf.slug);
    setVersions(r.versions);
    show({ kind: "history", wf });
  }
  function publish() {
    graph(template);
    sizes(inspect(template).defaults);
    setSlug("");
    setName("");
    show({ kind: "publish" });
  }
  async function download(j: Job) {
    const res = await api.request("/as/" + j.app_id + "/files/" + j.id);
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = j.id + ".png";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  if (!data)
    return (
      <div className="login">
        <div className="panel">
          <Logo />
          <p>正在读取云端数据…</p>
        </div>
      </div>
    );
  const { workflows, apps } = data;
  const hasDeepSeek = data.compute.keys.some((k) => k.name === "DEEPSEEK_API_KEY" && k.configured);
  const enhance = async (prompt: string) =>
    (await api.json<{ prompt: string }>("/prompts/refine", { prompt, consent: true })).prompt;
  const state = (s: string) => data.states.find((i) => i.state === s)?.count ?? 0;
  const today = data.daily.find((i) => i.day === data.day);
  const active = state("submitting") + state("running");
  const sectionTitle = page === 0 ? "运行概览" : pages[page];
  const max = Math.max(...data.daily.map((d) => d.total), 1);
  const toolbar =
    page === 2 ? (
      <button className="primary" onClick={() => show({ kind: "app" })}>
        <Plus />
        新建应用
      </button>
    ) : page !== 3 && page !== 4 ? (
      <button className="primary" onClick={publish}>
        <FileUp />
        发布工作流
      </button>
    ) : null;
  const wf = popup && "wf" in popup ? popup.wf : undefined;
  const app = popup?.kind === "app" ? popup.app : undefined;
  const job = popup?.kind === "job" ? popup.job : undefined;
  return (
    <div className="layout" data-theme={dark ? "dark" : "light"}>
      <aside>
        <Logo />
        <nav>
          {pages.map((label, i) => {
            const Icon = icons[i];
            return (
              <button key={i} onClick={() => jump(i)} className={page === i ? "selected" : ""}>
                <Icon />
                {label}
                {i === 3 && !!state("queued") && <b>{state("queued")}</b>}
              </button>
            );
          })}
        </nav>
        <footer>
          <div className="env">
            <i className={preview ? "orange" : ""} />
            {preview ? "本地预演" : "云端服务"}
            <small>{location.host}</small>
          </div>
          {!preview && (
            <button onClick={() => logout()}>
              <LogOut />
              退出登录
            </button>
          )}
        </footer>
      </aside>
      <main>
        <header className="top">
          <div>
            <h1>{sectionTitle}</h1>
            <p>
              {preview ? "本地预演 · 模拟 GPU，关闭服务后清空数据" : "Cloudflare · " + location.host}
            </p>
          </div>
          <div className="tools">
            <small>{time} 更新</small>
            <button className="icon" title="刷新" onClick={() => action(refresh)}>
              <RefreshCw />
            </button>
            <button className="icon" title="切换主题" onClick={() => theme(!dark)}>
              {dark ? <Sun /> : <Moon />}
            </button>
            {toolbar}
          </div>
        </header>
        {!popup && err && (
          <p className="error" role="alert">
            {err}
          </p>
        )}
        {page === 4 && (
          <Compute
            key={data.compute.revision}
            runpod={data.configured}
            verify={(slot) => api.json("/compute/check/" + encodeURIComponent(slot), {})}
            assistant={
              hasDeepSeek ? (
                <section className="panel spans">
                  <h2>
                    <Sparkles />
                    DeepSeek 提示词助手
                  </h2>
                  <PromptEditor enhance={enhance} />
                </section>
              ) : null
            }
            data={data.compute}
            apps={apps.filter((a) => a.enabled).map((a) => a.id)}
            preview={preview}
            busy={busy}
            open={() => jump(1)}
            save={(body) => action(() => mutate("/compute", body))}
          />
        )}
        {page === 0 && (
          <div className="panel line hybrid-link">
            <div>
              <h2>
                <Cpu />
                算力与账号
              </h2>
              <small>
                {data.compute.enabled === 2
                  ? "Z-Image v1 · RunningHub 直连 · Seedream 5.5"
                  : data.compute.enabled
                    ? "Z-Image v1 · Colab 按需唤醒" +
                      (data.compute.channel ? " · 已允许付费接力" : " · 开机期间排队")
                    : "按需唤醒、付费接力与 AIVideo 账号管理"}
              </small>
            </div>
            <button onClick={() => jump(4)}>
              管理算力
              <ArrowRight />
            </button>
          </div>
        )}
        {page === 0 && (
          <>
            <div className="stats">
              {[
                [Activity, "今日提交", today?.total ?? 0, "UTC 自然日"],
                [Check, "今日完成", today?.done ?? 0, "今日提交中已完成"],
                [Timer, "排队等待", state("queued"), active + " 个任务已派发"],
                [
                  Workflow,
                  "在线工作流",
                  workflows.filter((w) => w.enabled).length,
                  apps.filter((a) => a.enabled).length + " 个启用的应用",
                ],
              ].map(([Icon, label, n, hint], i) => {
                const Sym = Icon as typeof Activity;
                return (
                  <div className="panel metric" key={i}>
                    <div>
                      <Sym />
                      {String(label)}
                    </div>
                    <strong>{String(n)}</strong>
                    <small>{String(hint)}</small>
                  </div>
                );
              })}
            </div>
            <section className="duo">
              <div className="panel">
                <header>
                  <h2>近七天任务</h2>
                  <small>按提交日期 · UTC</small>
                </header>
                <div className="bars">
                  {Array.from({ length: 7 }, (_, i) => {
                    const day = data.day - 6 + i;
                    const row = data.daily.find((r) => r.day === day);
                    return (
                      <div key={day} title={`完成 ${row?.done ?? 0} · 异常 ${row?.errors ?? 0}`}>
                        <b>{row?.total ?? 0}</b>
                        <div style={{ height: Math.max(3, ((row?.total ?? 0) * 94) / max) }} />
                        <small>
                          {i === 6
                            ? "今天"
                            : new Date(day * 86400000).toISOString().slice(5, 10).replace("-", "/")}
                        </small>
                      </div>
                    );
                  })}
                </div>
              </div>
              <div className="panel gpu">
                <header>
                  <h2>
                    <Cpu />
                    RunPod
                  </h2>
                  <span className="badge">
                    {preview ? "模拟" : data.configured ? "已配置" : "未配置"}
                  </span>
                </header>
                <p>
                  {health
                    ? `就绪 ${health.ready ?? "—"} · 运行 ${health.running ?? "—"} · 等待 ${health.queued ?? "—"}`
                    : "按需启动 · RunPod 端点"}
                </p>
                <div className="line">
                  <span>今日执行时间</span>
                  <b>
                    {today?.execution_ms != null ? (today.execution_ms / 1000).toFixed(1) + " s" : "—"}
                  </b>
                </div>
                <div className="line">
                  <span>执行费用估算</span>
                  <b>
                    {data.rate && today?.execution_ms != null
                      ? "$" + ((data.rate * today.execution_ms) / 3600000).toFixed(4)
                      : "—"}
                  </b>
                </div>
                <small>仅估算 RunPod 执行时间，不含其他平台、冷启动和空闲费用。</small>
                <button
                  disabled={busy || !data.configured}
                  onClick={() => action(async () => setHealth(await api.json<Check>("/health")))}
                >
                  <Activity />
                  检查端点
                </button>
              </div>
            </section>
          </>
        )}
        {(page === 0 || page === 3) && (
          <section className="panel list">
            <header>
              <h2>{page === 0 ? "最近任务" : "所有应用的任务"}</h2>
              {page === 0 ? (
                <button className="link" onClick={() => jump(3)}>
                  全部记录
                  <ArrowRight />
                </button>
              ) : (
                <small>待核对 {state("uncertain")}</small>
              )}
            </header>
            {page === 3 && (
              <div className="tools filters">
                {(["app_id", "workflow", "state"] as const).map((k, i) => (
                  <select
                    key={k}
                    value={filter[k]}
                    aria-label={k}
                    onChange={(e) => {
                      setCursors([]);
                      filters({ ...filter, [k]: e.target.value });
                    }}
                  >
                    <option value="">{["全部应用", "全部工作流", "全部状态"][i]}</option>
                    {(i === 0
                      ? apps.map((a) => a.id)
                      : i === 1
                        ? workflows.map((w) => w.slug)
                        : Object.keys(labels)
                    ).map((s) => (
                      <option key={s} value={s}>
                        {i === 2 ? labels[s] : s}
                      </option>
                    ))}
                  </select>
                ))}
              </div>
            )}
            {!jobs.data.length ? (
              <div className="empty">
                <Layers3 />
                <b>{page === 3 ? "没有匹配的任务" : "还没有任务"}</b>
                <p>在已发布的工作流中试运行，任务进度会显示在这里。</p>
                <button onClick={() => jump(1)}>
                  查看工作流
                  <ChevronRight />
                </button>
              </div>
            ) : (
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>工作流 / 版本</th>
                      <th>应用</th>
                      <th>状态</th>
                      <th>提交时间</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.data.slice(0, page === 0 ? 5 : 40).map((j) => (
                      <tr key={j.id}>
                        <td>
                          {j.workflow_id}{" "}
                          <small>
                            v{j.version} · {providers[j.provider]}
                            {j.state === "running" && j.provider_id === "bridge:waiting"
                              ? " 等待接单"
                              : ""}
                          </small>
                        </td>
                        <td>{j.app_id}</td>
                        <td>
                          <span className={"badge " + j.state}>
                            {j.error === "cancelled" ? "已取消" : labels[j.state]}
                          </span>
                        </td>
                        <td>{fmt(j.created_at)}</td>
                        <td>
                          <button className="link" onClick={() => show({ kind: "job", job: j })}>
                            详情
                            <ChevronRight />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {page === 3 && (
              <div className="tools">
                <button disabled={!cursors.length} onClick={() => setCursors(cursors.slice(0, -1))}>
                  上一页
                </button>
                <button disabled={!jobs.next} onClick={() => setCursors([...cursors, jobs.next!])}>
                  下一页
                </button>
              </div>
            )}
          </section>
        )}
        {page === 1 && (
          <>
            <div className="intro">
              从桌面工作台发布，或在这里导入 ComfyUI API JSON。版本切换只影响新任务。
            </div>
            {workflows.map((w) => (
              <section key={w.slug} className="panel flow">
                <header>
                  <div>
                    <h2>
                      <Workflow />
                      {w.name}
                      <small>v{w.version}</small>
                    </h2>
                    <p>{w.note || "无版本说明"}</p>
                  </div>
                  <span className={"badge " + (w.enabled ? "done" : "failed")}>
                    {w.enabled ? "已上线" : "已下线"}
                  </span>
                </header>
                <div className="endpoint">
                  <code>POST {slugPath(w.slug)}</code>
                  <CopyButton text={api.base + slugPath(w.slug)} />
                </div>
                <div className="line">
                  <small>
                    {w.defaults.width} × {w.defaults.height} · {w.defaults.steps} 步 · {w.models.length}{" "}
                    个模型 {w.missing.length ? "· 缺少模型" : ""}
                  </small>
                  <div className="tools">
                    <button onClick={() => action(() => see(w))}>
                      <History />
                      版本与回滚
                    </button>
                    <button
                      onClick={() =>
                        confirm(
                          w.enabled
                            ? "下线后将停止接收新任务，已排队的任务继续执行。"
                            : "确认恢复此工作流？",
                          "/workflows/" + w.slug + "/activate",
                          { version: w.version, previous: w.version, enabled: !w.enabled },
                        )
                      }
                    >
                      {w.enabled ? "下线" : "上线"}
                    </button>
                    <button
                      disabled={!w.runnable}
                      className="primary"
                      onClick={() => show({ kind: "run", wf: w })}
                    >
                      <Play />
                      试运行
                    </button>
                  </div>
                </div>
                {!w.runnable && !data.configured && (
                  <small>此版本需要配置 RunPod 或启用兼容的接单策略。</small>
                )}
              </section>
            ))}
          </>
        )}
        {page === 2 && (
          <section className="panel list">
            <header>
              <h2>应用列表</h2>
              <small>按 UTC 每日重置 · 密钥仅显示一次</small>
            </header>
            {!apps.length ? (
              <div className="empty">
                <AppWindow />
                <b>创建第一个应用</b>
                <button onClick={() => show({ kind: "app" })}>新建应用</button>
              </div>
            ) : (
              apps.map((a) => (
                <div key={a.id} className="app-row">
                  <div>
                    <h3>
                      {a.id}
                      <span className={"badge " + (a.enabled ? "done" : "failed")}>
                        {a.enabled ? "已启用" : "已停用"}
                      </span>
                    </h3>
                    <small>
                      今日完成 {a.completed} · 并发 {a.active_limit}
                    </small>
                  </div>
                  <div>
                    <small>
                      今日已用 {a.today} / {a.daily_limit}
                    </small>
                    <progress value={a.today} max={a.daily_limit} />
                  </div>
                  <div className="tools">
                    <button onClick={() => show({ kind: "app", app: a })}>
                      <Settings2 />
                      配额
                    </button>
                    <button
                      onClick={() =>
                        confirm("轮换后 " + a.id + " 的旧密钥将立即失效。", "/apps/" + a.id + "/rotate")
                      }
                    >
                      轮换密钥
                    </button>
                    <button
                      onClick={() =>
                        confirm(
                          a.enabled
                            ? "停用后该应用无法访问 API，已派发的 GPU 任务不会中断。"
                            : "确认重新启用 " + a.id + "？",
                          "/apps/" + a.id + (a.enabled ? "/disable" : "/enable"),
                        )
                      }
                    >
                      {a.enabled ? "停用" : "启用"}
                    </button>
                  </div>
                </div>
              ))
            )}
          </section>
        )}
      </main>
      {toast && (
        <div className="toast" role="status">
          <Check />
          {toast}
        </div>
      )}
      {popup && (
        <Modal
          close={() => {
            if (!busy) show();
          }}
          title={
            {
              publish: "发布工作流",
              history: "版本记录",
              run: "试运行工作流",
              app: app ? "修改配额" : "新建应用",
              secret: "请保存应用密钥",
              job: "任务详情",
              confirm: "确认操作",
            }[popup.kind]
          }
        >
          {popup.kind === "confirm" && (
            <>
              <p>{popup.message}</p>
              <button
                className="primary"
                disabled={busy}
                onClick={() => action(() => mutate(popup.path, popup.body))}
              >
                确认
              </button>
            </>
          )}
          {popup.kind === "secret" && (
            <>
              <p>密钥仅显示一次。请保存在网站后端的密钥管理器中。</p>
              <div className="endpoint secret">
                <code>{popup.key}</code>
                <CopyButton text={popup.key} />
              </div>
              <button onClick={() => show()}>已保存</button>
            </>
          )}
          {popup.kind === "app" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                void action(() =>
                  mutate("/apps/" + f.get("id") + (app ? "/quota" : "/create"), {
                    daily: Number(f.get("daily")),
                    active: Number(f.get("active")),
                  }),
                );
              }}
            >
              <label>
                应用标识
                <input
                  name="id"
                  required
                  readOnly={!!app}
                  pattern="[a-z][a-z0-9_\-]{0,47}"
                  placeholder="my-website"
                  defaultValue={app?.id}
                />
              </label>
              <div className="fields">
                <label>
                  每日任务数
                  <input
                    name="daily"
                    type="number"
                    required
                    min="1"
                    max="10000"
                    defaultValue={app?.daily_limit ?? 10}
                  />
                </label>
                <label>
                  并发上限
                  <input
                    name="active"
                    type="number"
                    min="1"
                    required
                    max="20"
                    defaultValue={app?.active_limit ?? 1}
                  />
                </label>
              </div>
              <button className="primary" disabled={busy}>
                {app ? "保存配额" : "创建并生成密钥"}
              </button>
            </form>
          )}
          {popup.kind === "publish" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                void action(async () => {
                  if (!validSlug(slug)) throw new Error("请输入合法标识");
                  const last = (await api.history(slug)).versions[0];
                  if (
                    last &&
                    !window.confirm("已存在 " + slug + "，确认发布 v" + (last.version + 1) + " 并上线？")
                  )
                    return;
                  await api.publish(
                    slug,
                    name,
                    String(f.get("note")),
                    raw,
                    defaults,
                    last?.version ?? 0,
                  );
                  jump(1);
                  notify("工作流已上线");
                  await refresh();
                });
              }}
            >
              <label>
                工作流来源 · 默认使用内置 Z-Image Turbo
                <input
                  type="file"
                  accept=".json"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (!file) return;
                    graph(null);
                    void action(async () => {
                      if (file.size > 1024 * 1024) throw new Error("JSON 不能超过 1 MiB");
                      const v = JSON.parse(await file.text());
                      const d = inspect(v.prompt ?? v);
                      graph(d.graph);
                      sizes(d.defaults);
                      setName(v.name ?? file.name.replace(/\.json$/, ""));
                    });
                  }}
                />
              </label>
              <div className="fields">
                <label>
                  名称
                  <input
                    required
                    value={name}
                    maxLength={80}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="文章封面"
                  />
                </label>
                <label>
                  调用标识
                  <input
                    required
                    value={slug}
                    onChange={(e) => setSlug(e.target.value)}
                    placeholder="article-cover"
                  />
                </label>
              </div>
              <div className="fields">
                {(["width", "height", "steps"] as const).map((k, i) => (
                  <label key={k}>
                    {["宽度", "高度", "步数"][i]}
                    <input
                      type="number"
                      required
                      value={defaults[k]}
                      onChange={(e) => sizes({ ...defaults, [k]: Number(e.target.value) })}
                    />
                  </label>
                ))}
              </div>
              <label>
                版本说明
                <input name="note" maxLength={200} />
              </label>
              <small>
                仅发布受支持的单图文生图节点。移除示例文本、种子和保存路径。请确认模型已包含在 RunPod
                镜像中。
              </small>
              <button disabled={busy || !raw} className="primary">
                确认发布
              </button>
            </form>
          )}
          {popup.kind === "history" &&
            wf &&
            versions.map((v) => (
              <section key={v.version} className="version">
                <header>
                  <h3>
                    v{v.version} · {v.name}
                  </h3>
                  {v.version === wf.version ? (
                    <span className="badge">当前版本</span>
                  ) : (
                    <button
                      onClick={() =>
                        confirm(
                          "确认将 " + wf.slug + " 切换至 v" + v.version + " 并上线？",
                          "/workflows/" + wf.slug + "/activate",
                          { version: v.version, previous: wf.version, enabled: true },
                        )
                      }
                    >
                      切换到此版本
                    </button>
                  )}
                </header>
                <p>{v.note || "无版本说明"}</p>
                <small>
                  {fmt(v.created_at)} · {v.node_count} 节点 · {v.defaults.width} × {v.defaults.height} ·{" "}
                  {v.defaults.steps} 步
                </small>
                <details>
                  <summary>所需模型</summary>
                  {v.models.map((m) => (
                    <small key={m}>{m}</small>
                  ))}
                </details>
              </section>
            ))}
          {popup.kind === "run" && wf && (
            <Run
              wf={wf}
              apps={
                data.compute.enabled === 2 &&
                wf.slug === "z-image-turbo" &&
                wf.version === 1 &&
                data.compute.audience !== "*"
                  ? apps.filter((a) => a.id === data.compute.audience)
                  : apps
              }
              enhance={hasDeepSeek ? enhance : undefined}
              direct={data.compute.enabled === 2 && wf.slug === "z-image-turbo" && wf.version === 1}
              busy={busy}
              run={(id, key, prompt) =>
                action(async () => {
                  await api.json(
                    "/as/" + id + "/workflows/" + wf.slug + "/run",
                    { overrides: { prompt } },
                    key,
                  );
                  jump(3);
                  notify("任务已提交");
                  await refresh();
                })
              }
            />
          )}
          {job && (
            <>
              <div className="endpoint">
                <code>{job.id}</code>
                <CopyButton text={job.id} />
              </div>
              <p>
                {job.app_id} · {job.workflow_id} v{job.version} · {labels[job.state]}
              </p>
              <p>
                提交于 {fmt(job.created_at)} · {providers[job.provider]} ·{" "}
                {job.seed === null ? "Seedream 5.5" : "种子 " + job.seed}
              </p>
              {job.provider_id && <small>调度记录 · {job.provider_id}</small>}
              {job.channel && (
                <small>
                  {job.channel} · 预估 {job.estimate} {job.currency}，以实际账单为准
                </small>
              )}
              {job.error && (
                <p className="error">
                  {job.error === "provider_reviewed" ? "已核对平台记录，未重新下单" : job.error}
                  {job.state === "uncertain" &&
                    job.error !== "provider_reviewed" &&
                    " · 请先核对平台记录，避免重复下单"}
                </p>
              )}
              {job.channel && job.state === "uncertain" && job.error === "check_provider" && (
                <button
                  onClick={() =>
                    confirm(
                      "已从 RunningHub 核实此任务和扣款情况？确认后恢复该渠道接收新订单，原任务不会重发。",
                      "/jobs/" + job.id + "/review",
                    )
                  }
                >
                  已核对，恢复接单
                </button>
              )}
              {job.state === "done" && (
                <button onClick={() => action(() => download(job))}>
                  <Download />
                  {preview ? "下载模拟占位图" : "下载结果"}
                </button>
              )}
              {(job.state === "queued" ||
                (job.state === "running" && job.provider_id === "bridge:waiting")) && (
                <button
                  onClick={() =>
                    confirm("取消这个排队任务？", "/as/" + job.app_id + "/jobs/" + job.id + "/cancel")
                  }
                >
                  取消任务
                </button>
              )}
            </>
          )}
          {err && (
            <p role="alert" className="error">
              {err}
            </p>
          )}
        </Modal>
      )}
    </div>
  );
}
type Enhance = (prompt: string) => Promise<string>;
function PromptEditor({
  enhance,
  busy = false,
  onPending,
}: {
  enhance?: Enhance;
  busy?: boolean;
  onPending?: (pending: boolean) => void;
}) {
  const [prompt, setPrompt] = useState("");
  const [suggestion, setSuggestion] = useState("");
  const [error, setError] = useState("");
  const [pending, pendingSet] = useState(false);
  const inFlight = useRef(false);
  async function optimize() {
    if (!enhance || inFlight.current || !prompt.trim()) return;
    if (
      !preview &&
      !window.confirm("将当前提示词发送给 DeepSeek 官方 Flash 模型润色，按用量计费。继续吗？")
    )
      return;
    inFlight.current = true;
    pendingSet(true);
    onPending?.(true);
    setError("");
    setSuggestion("");
    try {
      setSuggestion(await enhance(prompt.trim()));
    } catch (e) {
      setError(
        e instanceof Error && e.message.includes("润色")
          ? e.message
          : "未能确认润色结果，请先核对用量。系统没有自动重试。",
      );
    } finally {
      inFlight.current = false;
      pendingSet(false);
      onPending?.(false);
    }
  }
  return (
    <div className="prompt-editor">
      <label>
        提示词
        <textarea
          name="prompt"
          required
          readOnly={pending || busy}
          value={prompt}
          onChange={(e) => {
            setPrompt(e.target.value);
            setError("");
            setSuggestion("");
          }}
          maxLength={2000}
          placeholder="描述想要生成的画面"
        />
      </label>
      {enhance && (
        <div className="line">
          <button type="button" disabled={pending || busy || !prompt.trim()} onClick={optimize}>
            <Sparkles />
            {pending ? "润色中…" : preview ? "模拟润色" : "用 DeepSeek 润色"}
          </button>
          <small>{preview ? "本地模拟，不调用 DeepSeek" : "仅在确认后发送，按用量计费"}</small>
        </div>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {suggestion && (
        <div className="refinement">
          <b>建议版本</b>
          <p>{suggestion}</p>
          <div className="tools">
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => {
                setPrompt(suggestion);
                setSuggestion("");
              }}
            >
              采用建议
            </button>
            <button type="button" onClick={() => setSuggestion("")}>
              保留原文
            </button>
            <CopyButton text={suggestion} />
          </div>
        </div>
      )}
    </div>
  );
}
function Run({
  wf,
  apps,
  enhance,
  direct,
  busy,
  run,
}: {
  wf: Listing;
  apps: Application[];
  enhance?: Enhance;
  direct: boolean;
  busy: boolean;
  run: (app: string, key: string, prompt: string) => void;
}) {
  const [key] = useState(() => crypto.randomUUID());
  const [pending, setPending] = useState(false);
  const available = apps.filter((a) => a.enabled);
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        if (!pending && !busy) run(String(f.get("app")), key, String(f.get("prompt")));
      }}
    >
      <p>
        {wf.name} · v{wf.version} ·{" "}
        {preview
          ? "模拟执行，只返回占位图"
          : direct
            ? "直连 RunningHub · Seedream 5.5，将单独计费，不使用原工作流的种子和步数。"
            : "使用真实算力，若已开启付费接力可能转至 RunningHub 并单独计费"}
      </p>
      <label>
        使用应用额度
        <select name="app" required>
          {available.map((a) => (
            <option key={a.id}>{a.id}</option>
          ))}
        </select>
      </label>
      <PromptEditor enhance={enhance} busy={busy} onPending={setPending} />
      {!available.length && <small>请先创建或启用一个应用</small>}
      <button className="primary" disabled={pending || busy || !available.length}>
        {preview ? "提交模拟任务" : "确认使用 GPU"}
      </button>
    </form>
  );
}
createRoot(document.getElementById("root")!).render(<Login />);
