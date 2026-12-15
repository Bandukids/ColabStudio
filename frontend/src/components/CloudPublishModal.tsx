import { useState, useEffect, useRef } from "react";
import { CloudUpload, CheckCircle, ExternalLink, X } from "lucide-react";
import { hubApi, type WorkflowRecord } from "../hub/api";
import { inspect, validSlug, type Definition } from "../../../cloud/shared/definition";
import { controller, server, type Version } from "../../../cloud/shared/publisher";

type Props = { workflows: WorkflowRecord[]; initial: WorkflowRecord; onClose: () => void };
const preview = "http://127.0.0.1:8799";
const field =
  "cs-field w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--field)] px-3 py-2 text-sm text-[var(--text-primary)]";
const button = "cs-btn-secondary px-3 py-2 text-xs";
const message = (e: unknown) =>
  e instanceof Error && !e.message.includes("fetch")
    ? e.message
    : "连接失败，请检查服务地址。预演需先在 cloud 目录运行 npm run preview。";

export default function CloudPublishModal({ workflows, initial, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [id, select] = useState(initial.id);
  const [name, setName] = useState(initial.name);
  const [slug, setSlug] = useState(initial.slug);
  const [target, setTarget] = useState(() => localStorage.getItem("studio.cloud.origin") || preview);
  const [token, setToken] = useState("");
  const [note, setNote] = useState("");
  const [source, setSource] = useState<Definition>();
  const [blocking, block] = useState("");
  const [err, warn] = useState("");
  const [busy, lock] = useState(false);
  const [review, setReview] = useState<{ previous?: Version; missing: string[] }>();
  const [released, success] = useState<number>();
  const [copied, copy] = useState(false);
  let base = "";
  try {
    base = server(target);
  } catch {
    /* Validated on connect. */
  }
  const local = base === preview;
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  useEffect(() => {
    let live = true;
    setSource(undefined);
    block("");
    hubApi
      .getWorkflow(id)
      .then((w) => {
        if (live) setSource(inspect(w.prompt));
      })
      .catch((e) => {
        if (live) block(message(e));
      });
    return () => {
      live = false;
    };
  }, [id]);
  function reset() {
    setReview(undefined);
    warn("");
    success(undefined);
    copy(false);
  }
  async function connect() {
    if (!source) return;
    lock(true);
    warn("");
    try {
      if (!validSlug(slug) || !name.trim())
        throw new Error("请填写名称，标识以小写字母开头，支持小写字母、数字和短横线");
      const api = controller(target, local ? "" : token);
      const { versions } = await api.history(slug);
      const { missing } = await api.json<{ missing: string[] }>("/validate", { graph: source.graph });
      localStorage.setItem("studio.cloud.origin", api.base);
      setReview({ previous: versions[0], missing });
    } catch (e) {
      warn(message(e));
    } finally {
      lock(false);
    }
  }
  async function publish() {
    if (!source || !review) return;
    lock(true);
    warn("");
    try {
      const result = await controller(target, local ? "" : token).publish(
        slug,
        name,
        note,
        source.graph,
        source.defaults,
        review.previous?.version ?? 0,
      );
      success(result.version);
      setToken("");
    } catch (e) {
      setReview(undefined);
      warn(message(e));
    } finally {
      lock(false);
    }
  }
  const url = base + "/v1/workflows/" + slug + "/run";
  return (
    <dialog
      ref={ref}
      className="cs-dialog m-auto max-h-[90vh] w-[min(580px,94vw)] overflow-y-auto rounded-3xl p-6 text-[var(--text-primary)] backdrop:bg-[var(--scrim)]"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="mb-4 flex items-center justify-between">
        <h2 className="flex items-center gap-2 text-lg font-bold">
          <CloudUpload className="text-[var(--brand)]" />
          云端发布
        </h2>
        <button aria-label="关闭" className={button} disabled={busy} onClick={onClose}>
          <X size={16} />
        </button>
      </div>
      {released ? (
        <div className="space-y-4">
          <div className="flex items-center gap-2 font-bold">
            <CheckCircle size={18} />
            {name} · v{released} 已发布{local ? "到本地预演" : ""}
          </div>
          <code className="block select-text break-all rounded-xl bg-[var(--bg-well)] p-3 text-xs">
            POST {url}
          </code>
          <button
            className={button}
            onClick={() =>
              navigator.clipboard
                .writeText(url)
                .then(() => copy(true))
                .catch(() => warn("请手动复制地址"))
            }
          >
            {copied ? "已复制" : "复制调用地址"}
          </button>
          <p className="text-xs text-[var(--text-secondary)]">
            在控制台创建应用密钥，或选择「试运行」验证此版本。{local && "预演不会启动真实 GPU。"}
          </p>
        </div>
      ) : (
        <fieldset disabled={busy} className="grid gap-3 text-xs text-[var(--text-secondary)]">
          <label>
            本地工作流
            <select
              className={field}
              value={id}
              onChange={(e) => {
                const w = workflows.find((x) => x.id === e.target.value)!;
                select(w.id);
                setSource(undefined);
                setSlug(w.slug);
                setName(w.name);
                setNote("");
                reset();
              }}
            >
              {workflows.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
          </label>
          {blocking ? (
            <p className="rounded-xl bg-[var(--warn-soft)] p-3 text-[var(--warn)]">
              {blocking}。目前支持单图文生图 API 工作流。
            </p>
          ) : source ? (
            <div className="rounded-xl bg-[var(--bg-well)] p-3 leading-5">
              <b>
                {Object.keys(source.graph).length} 个节点 · {source.defaults.width} ×{" "}
                {source.defaults.height} · {source.defaults.steps} 步
              </b>
              {source.models.map((m) => (
                <div key={m} className="break-all">
                  {m}
                </div>
              ))}
              仅发送清理后的 API 节点。示例文本、种子、保存路径和本地凭据不上传。
            </div>
          ) : (
            "正在检查工作流…"
          )}
          <div className="grid grid-cols-2 gap-3">
            <label>
              名称
              <input
                className={field}
                maxLength={80}
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  reset();
                }}
              />
            </label>
            <label>
              调用标识
              <input
                className={field}
                maxLength={63}
                value={slug}
                onChange={(e) => {
                  setSlug(e.target.value);
                  reset();
                }}
              />
            </label>
          </div>
          <label>
            版本说明
            <input
              className={field}
              maxLength={200}
              value={note}
              placeholder="选填，便于之后回滚"
              onChange={(e) => {
                setNote(e.target.value);
                reset();
              }}
            />
          </label>
          <label>
            服务根地址
            <input
              className={field}
              value={target}
              onChange={(e) => {
                setTarget(e.target.value);
                setToken("");
                reset();
              }}
            />
          </label>
          {local ? (
            <p>当前为本机模拟环境。先在 cloud 目录运行 npm run preview。</p>
          ) : (
            <label>
              管理员密钥 · 仅本次使用
              <input
                type="password"
                autoComplete="off"
                className={field}
                value={token}
                onChange={(e) => {
                  setToken(e.target.value);
                  reset();
                }}
              />
            </label>
          )}
          {review && (
            <div className="rounded-xl bg-[var(--brand-soft)] p-3 text-[var(--brand)]">
              {review.missing.length
                ? "缺少模型 " + review.missing.join("、")
                : review.previous
                  ? `此标识已有 ${review.previous.name}，将发布 v${review.previous.version + 1} 并立即上线。`
                  : "将创建并上线 v1。"}
              <div className="mt-1 break-all">{url}</div>
            </div>
          )}
        </fieldset>
      )}
      {err && (
        <p className="mt-3 text-xs text-[var(--danger)]" role="alert">
          {err}
        </p>
      )}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
        {base && (
          <a className={button} href={base + "/console/"} target="_blank" rel="noopener noreferrer">
            <ExternalLink size={14} />
            管理控制台
          </a>
        )}
        {!released && (
          <button
            disabled={busy || !source || !!review?.missing.length || !base}
            onClick={review ? publish : connect}
            className="cs-btn-primary px-4 py-2 text-sm"
          >
            {busy ? "处理中…" : review ? "确认发布" : "检查发布目标"}
          </button>
        )}
      </div>
    </dialog>
  );
}
