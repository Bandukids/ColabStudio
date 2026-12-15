import { Hono } from "hono";
import { cors } from "hono/cors";
import { bodyLimit } from "hono/body-limit";
import { configured, digest, now, publicJob, type Env, type Job } from "./model";
import { catalog, history, missing, pinnedRelease } from "./registry";
import { inspect, validSlug } from "../shared/definition";
import { dispatch } from "./jobs";
import { endpointHealth } from "./runpod";
import { overview, setPolicy, secret, rhKey } from "./compute";
import { deepseekStatus, refine } from "./deepseek";
import { RunningHubCheckError, runninghubStatus } from "./runninghub";

export const admin = new Hono<{
  Bindings: Env;
  Variables: { appId: string };
}>();
admin.use(
  "*",
  cors({
    origin: (origin) => (/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin) ? origin : null),
    allowMethods: ["GET", "POST", "OPTIONS"],
    allowHeaders: ["Content-Type", "Authorization", "Idempotency-Key"],
  }),
);
admin.use("*", async (c, next) => {
  c.header("Cache-Control", "private, no-store");
  const key = c.env.ADMIN_TOKEN;
  if (!key || key.length < 32 || key.startsWith("cs_live_"))
    return c.json({ error: "请先配置独立的管理员密钥 ADMIN_TOKEN" }, 503);
  const value = c.req.header("Authorization") ?? "";
  const bytes = new TextEncoder();
  if (
    !crypto.subtle.timingSafeEqual(
      bytes.encode(await digest("Bearer " + key)),
      bytes.encode(await digest(value)),
    )
  )
    return c.json({ error: "管理密钥无效" }, 401);
  await next();
});
admin.use(
  "*",
  bodyLimit({
    maxSize: 65536,
    onError: (c) => c.json({ error: "发布内容不能超过 64 KiB" }, 413),
  }),
);
admin.onError((err, c) =>
  err instanceof SyntaxError
    ? c.json({ error: "JSON 格式错误" }, 400)
    : c.json({ error: "管理操作失败，请检查数据库迁移和绑定" }, 503),
);

admin.post("/compute/check/:slot", async (c) => {
  const slot = c.req.param("slot");
  if ((slot !== "DEEPSEEK_API_KEY" && !rhKey.test(slot)) || !secret(c.env, slot))
    return c.json({ error: "密钥未配置或不支持验证" }, 422);
  try {
    const check =
      slot === "DEEPSEEK_API_KEY"
        ? await deepseekStatus(c.env)
        : await runninghubStatus(c.env, slot);
    return c.json(check);
  } catch (error) {
    if (error instanceof RunningHubCheckError) return c.json({ error: error.message }, 502);
    return c.json({ error: "暂时无法核实账户或报价，请检查站点和权限。" }, 502);
  }
});
admin.post("/prompts/refine", async (c) => {
  if (!c.env.DEEPSEEK_API_KEY?.trim()) return c.json({ error: "请先配置 DeepSeek 密钥" }, 503);
  const body = await c.req.json();
  const prompt = body?.prompt;
  if (
    body?.consent !== true ||
    typeof prompt !== "string" ||
    !prompt.trim() ||
    prompt.length > 2000
  )
    return c.json({ error: "请输入 1 至 2000 字符并确认发送至 DeepSeek" }, 422);
  try {
    return c.json(await refine(c.env, prompt.trim()));
  } catch {
    return c.json(
      {
        error: "未获得完整润色结果，原文已保留。请求可能已经计费，系统未重试。",
      },
      502,
    );
  }
});
admin.post("/compute", async (c) => {
  const error = await setPolicy(c.env, await c.req.json());
  return error ? c.json({ error }, 422) : c.json({ ok: true });
});
admin.get("/overview", async (c) => {
  const env = c.env;
  const day = Math.floor(now() / 86400) * 86400;
  const [apps, daily, states] = await env.DB.batch([
    env.DB.prepare(
      `SELECT a.id,a.enabled,a.daily_limit,a.active_limit,COUNT(j.id) today,
      COUNT(CASE WHEN j.state='done' THEN 1 END) completed
      FROM apps a LEFT JOIN jobs j ON j.app_id=a.id AND j.created_at>=? GROUP BY a.id ORDER BY a.id`,
    ).bind(day),
    env.DB.prepare(
      `SELECT created_at/86400 AS day,COUNT(*) total,
      COUNT(CASE WHEN state='done' THEN 1 END) done,
      COUNT(CASE WHEN state IN ('uncertain','failed') THEN 1 END) errors,
      SUM(json_extract(params,'$.execution_ms')) execution_ms
      FROM jobs WHERE created_at>=? GROUP BY 1 ORDER BY 1`,
    ).bind(day - 6 * 86400),
    env.DB.prepare(
      "SELECT state,COUNT(*) count FROM jobs WHERE state IN ('queued','submitting','running','uncertain') GROUP BY state",
    ),
  ]);
  const rate = Number(env.GPU_USD_PER_HOUR);
  return c.json({
    apps: apps.results,
    daily: daily.results,
    states: states.results,
    day: day / 86400,
    configured: configured(env),
    compute: await overview(env),
    rate: rate > 0 && Number.isFinite(rate) ? rate : null,
    workflows: await catalog(env, true),
  });
});
admin.get("/health", async (c) => {
  if (!configured(c.env)) return c.json({ error: "尚未配置 RunPod" }, 503);
  try {
    return c.json(await endpointHealth(c.env));
  } catch {
    return c.json({ error: "RunPod 状态查询失败，请检查端点和权限" }, 502);
  }
});
admin.get("/jobs", async (c) => {
  const args: (string | number)[] = [];
  const clauses = ["1=1"];
  for (const k of ["app_id", "workflow", "state"]) {
    const v = c.req.query(k);
    if (v) {
      clauses.push(k + "=?");
      args.push(v);
    }
  }
  const cursor = Number(c.req.query("before"));
  if (Number.isSafeInteger(cursor) && cursor > 0) {
    clauses.push("jobs.rowid<?");
    args.push(cursor);
  }
  const { results } = await c.env.DB.prepare(
    "SELECT jobs.rowid AS cursor,jobs.*,d.estimate,d.currency,d.channel FROM jobs LEFT JOIN paid_dispatch d ON d.job_id=jobs.id WHERE " +
      clauses.join(" AND ") +
      " ORDER BY jobs.rowid DESC LIMIT 41",
  )
    .bind(...args)
    .all<
      Job & {
        cursor: number;
        estimate: number | null;
        currency: string | null;
        channel: string | null;
      }
    >();
  return c.json({
    next: results.length > 40 ? results[39].cursor : null,
    data: results.slice(0, 40).map((j) => ({
      ...publicJob(j),
      app_id: j.app_id,
      provider_id: j.provider_id,
      estimate: j.estimate,
      currency: j.currency,
      channel: j.channel,
      execution_ms: JSON.parse(j.params).execution_ms ?? null,
    })),
  });
});
admin.post("/jobs/:id/review", async (c) => {
  const result = await c.env.DB.prepare(
    `UPDATE jobs SET error_code='provider_reviewed',updated_at=?
 WHERE id=? AND state='uncertain' AND error_code='check_provider' AND EXISTS(SELECT 1 FROM paid_dispatch WHERE job_id=jobs.id)`,
  )
    .bind(now(), c.req.param("id"))
    .run();
  return result.meta.changes
    ? c.json({ ok: true })
    : c.json({ error: "仅允许核对未确认的付费任务" }, 409);
});
admin.post("/apps/:app/:action", async (c) => {
  const { app, action } = c.req.param();
  if (!/^[a-z][a-z0-9_-]{0,47}$/.test(app))
    return c.json({ error: "应用名以小写字母开头，最多 48 位，可含数字、下划线和短横线" }, 422);
  const db = c.env.DB;
  let row;
  const token =
    "cs_live_" +
    Array.from(crypto.getRandomValues(new Uint8Array(32)), (x) =>
      x.toString(16).padStart(2, "0"),
    ).join("");
  if (action === "create" || action === "quota") {
    const { daily, active } = await c.req.json();
    if (
      !Number.isInteger(daily) ||
      daily < 1 ||
      daily > 10000 ||
      !Number.isInteger(active) ||
      active < 1 ||
      active > 20
    )
      return c.json({ error: "每日上限 1–10000，并发数 1–20" }, 422);
    if (action === "create") {
      row = await db
        .prepare(
          "INSERT INTO apps(id,key_hash,daily_limit,active_limit) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING RETURNING id",
        )
        .bind(app, await digest(token), daily, active)
        .first();
      if (!row) return c.json({ error: "应用名已存在" }, 409);
    } else {
      row = await db
        .prepare("UPDATE apps SET daily_limit=?,active_limit=? WHERE id=? RETURNING id")
        .bind(daily, active, app)
        .first();
      if (row) await dispatch(c.env, app);
    }
  } else if (action === "rotate") {
    row = await db
      .prepare("UPDATE apps SET key_hash=? WHERE id=? RETURNING id")
      .bind(await digest(token), app)
      .first();
  } else if (action === "disable" || action === "enable") {
    row = await db
      .prepare("UPDATE apps SET enabled=? WHERE id=? RETURNING id")
      .bind(action === "enable" ? 1 : 0, app)
      .first();
  }
  if (!row) return c.json({ error: "找不到应用或操作" }, 404);
  return c.json({
    id: app,
    ...(action === "create" || action === "rotate" ? { key: token } : {}),
  });
});
admin.get("/workflows/:slug", async (c) =>
  c.json({ versions: await history(c.env, c.req.param("slug")) }),
);
admin.post("/validate", async (c) => {
  const { graph } = await c.req.json();
  try {
    return c.json({ missing: missing(c.env, inspect(graph)) });
  } catch (e) {
    return c.json({ error: e instanceof Error ? e.message : "检查失败" }, 422);
  }
});
admin.post("/workflows/:slug/publish", async (c) => {
  const slug = c.req.param("slug");
  const { name, note = "", graph, defaults, latest } = await c.req.json();
  if (
    !validSlug(slug) ||
    typeof name !== "string" ||
    !name.trim() ||
    name.length > 80 ||
    typeof note !== "string" ||
    note.length > 200
  )
    return c.json({ error: "请检查发布名称、版本说明和调用标识" }, 422);
  let d;
  try {
    d = inspect(graph, defaults);
  } catch (e) {
    return c.json({ error: e instanceof Error ? e.message : "工作流格式无效" }, 422);
  }
  const absent = missing(c.env, d);
  if (absent.length) return c.json({ error: "当前镜像缺少模型 " + absent.join("、") }, 422);
  const db = c.env.DB;
  const current =
    (await db
      .prepare("SELECT MAX(version) v FROM releases WHERE slug=?")
      .bind(slug)
      .first<number>("v")) ?? 0;
  if (current !== latest) return c.json({ error: "版本已变化，请刷新并确认目标版本" }, 409);
  const version = current + 1;
  try {
    await db.batch([
      db
        .prepare("INSERT INTO releases(slug,version,name,note,definition) VALUES (?,?,?,?,?)")
        .bind(slug, version, name.trim(), note.trim(), JSON.stringify(d)),
      db
        .prepare(
          "INSERT INTO catalog(slug,version) VALUES(?,?) ON CONFLICT(slug) DO UPDATE SET version=excluded.version,enabled=1",
        )
        .bind(slug, version),
    ]);
  } catch (e) {
    if (String(e).includes("UNIQUE")) return c.json({ error: "已发布新版本，请刷新" }, 409);
    throw e;
  }
  return c.json({ slug, version }, 201);
});
admin.post("/workflows/:slug/activate", async (c) => {
  const slug = c.req.param("slug");
  const { version, enabled, previous } = await c.req.json();
  if (!Number.isInteger(version) || typeof enabled !== "boolean" || !Number.isInteger(previous))
    return c.json({ error: "版本号无效" }, 422);
  if (enabled && !(await pinnedRelease(c.env, slug, version)))
    return c.json({ error: "版本不存在或模型不可用" }, 422);
  const changed = await c.env.DB.prepare(
    `UPDATE catalog SET version=?,enabled=? WHERE slug=? AND version=?
    AND EXISTS(SELECT 1 FROM releases WHERE slug=? AND version=?) RETURNING slug`,
  )
    .bind(version, enabled ? 1 : 0, slug, previous, slug, version)
    .first();
  return changed
    ? c.json({ slug, version, enabled })
    : c.json({ error: "版本已变化，请刷新" }, 409);
});
