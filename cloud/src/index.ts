import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";
import { digest, objectKey, publicJob, type Env, type Job } from "./model";
import { catalog } from "./registry";
import { admin } from "./admin";
import { bridge } from "./bridge";
import { dispatch, recover, reserve } from "./jobs";
export { GenerateImage } from "./workflow";

const api = new Hono<{ Bindings: Env; Variables: { appId: string } }>();
const routes = new Hono<{ Bindings: Env; Variables: { appId: string } }>();

api.onError((_error, c) => c.json({ error: "service_unavailable" }, 503));
api.get("/healthz", (c) => c.json({ status: "ok", service: "colabstudio-cloud" }));
api.use("/v1/*", async (c, next) => {
  c.header("Cache-Control", "private, no-store");
  const token = /^Bearer (cs_live_[0-9a-f]{64})$/i.exec(c.req.header("authorization") ?? "")?.[1];
  const app =
    token &&
    (await c.env.DB.prepare("SELECT id FROM apps WHERE key_hash=? AND enabled=1")
      .bind(await digest(token))
      .first<{ id: string }>());
  if (!app) {
    c.header("WWW-Authenticate", "Bearer");
    return c.json({ error: "unauthorized" }, 401);
  }
  c.set("appId", app.id);
  await next();
});

routes.get("/workflows", async (c) =>
  c.json({ object: "list", data: await catalog(c.env, false, c.get("appId")) }),
);

routes.post(
  "/workflows/:slug/run",
  bodyLimit({ maxSize: 16384, onError: (c) => c.json({ error: "body_too_large" }, 413) }),
  async (c) => {
    const key = c.req.header("Idempotency-Key")?.trim();
    if (!key || !/^[a-zA-Z0-9._:@/-]{1,128}$/.test(key))
      return c.json({ error: "须提供有效的 Idempotency-Key" }, 422);
    if (!/^application\/json(?:;|$)/i.test(c.req.header("Content-Type") ?? ""))
      return c.json({ error: "expected_json" }, 415);
    let input;
    try {
      input = await c.req.json();
    } catch {
      return c.json({ error: "无效的 JSON" }, 422);
    }
    const result = await reserve(c.env, c.get("appId"), key, c.req.param("slug"), input);
    if ("error" in result) return c.json({ error: result.error }, result.status);
    if (result.created) {
      await dispatch(c.env, c.get("appId"));
    } else {
      c.header("Idempotency-Replayed", "true");
    }
    c.header("Retry-After", "5");
    return c.json(publicJob(result.job), 202);
  },
);

routes.get("/jobs", async (c) => {
  const { results } = await c.env.DB.prepare(
    "SELECT * FROM jobs WHERE app_id=? ORDER BY created_at DESC,rowid DESC LIMIT 20",
  )
    .bind(c.get("appId"))
    .all<Job>();
  return c.json({ object: "list", data: results.map(publicJob) });
});

routes.get("/jobs/:id", async (c) => {
  const job = await c.env.DB.prepare("SELECT * FROM jobs WHERE id=? AND app_id=?")
    .bind(c.req.param("id"), c.get("appId"))
    .first<Job>();
  if (!job) return c.json({ error: "not_found" }, 404);
  return c.json(publicJob(job));
});

routes.post("/jobs/:id/cancel", async (c) => {
  const appId = c.get("appId");
  const job = await c.env.DB.prepare(
    `UPDATE jobs SET state='failed',error_code='cancelled',updated_at=unixepoch(),
    params=json_object('seed',json_extract(params,'$.seed'),'version',json_extract(params,'$.version'))
    WHERE id=? AND app_id=? AND (state='queued' OR (state='running' AND provider_id='bridge:waiting')) RETURNING *`,
  )
    .bind(c.req.param("id"), appId)
    .first<Job>();
  if (!job) {
    const owned = await c.env.DB.prepare("SELECT id FROM jobs WHERE id=? AND app_id=?")
      .bind(c.req.param("id"), appId)
      .first();
    return owned
      ? c.json({ error: "only_queued_jobs_can_be_cancelled" }, 409)
      : c.json({ error: "not_found" }, 404);
  }
  await dispatch(c.env, appId);
  return c.json(publicJob(job));
});

routes.get("/files/:id", async (c) => {
  const job = await c.env.DB.prepare("SELECT id FROM jobs WHERE id=? AND app_id=? AND state='done'")
    .bind(c.req.param("id"), c.get("appId"))
    .first<{ id: string }>();
  const file = job && (await c.env.RESULTS.get(objectKey(job.id)));
  if (!file) return c.json({ error: "not_found" }, 404);
  return c.body(file.body, 200, {
    "Content-Type": "image/png",
    "Content-Length": String(file.size),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
  });
});

api.route("/v1", routes);
api.route("/bridge", bridge);
admin.use("/as/:app/*", async (c, next) => {
  const app = c.req.param("app");
  const owner = await c.env.DB.prepare("SELECT enabled FROM apps WHERE id=?")
    .bind(app)
    .first<{ enabled: number }>();
  if (!owner) return c.json({ error: "应用不存在" }, 404);
  if (!owner.enabled && c.req.path.endsWith("/run")) return c.json({ error: "应用已停用" }, 403);
  c.set("appId", app);
  await next();
});
admin.route("/as/:app", routes);
api.route("/admin", admin);

export default {
  fetch: api.fetch,
  async scheduled(_event, env) {
    await recover(env);
  },
} satisfies ExportedHandler<Env>;
