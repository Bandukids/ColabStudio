import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";
import { digest, now, objectKey, type Env, type Job } from "./model";
import { bridgeConfigured, policy } from "./compute";
import { dispatch } from "./jobs";
import { validPng } from "./runpod";

export const bridge = new Hono<{ Bindings: Env }>();
bridge.use("*", async (c, next) => {
  c.header("Cache-Control", "no-store");
  const enc = new TextEncoder();
  if (
    !bridgeConfigured(c.env) ||
    !crypto.subtle.timingSafeEqual(
      enc.encode(await digest("Bearer " + c.env.BRIDGE_TOKEN)),
      enc.encode(await digest(c.req.header("authorization") ?? "")),
    )
  )
    return c.json({ error: "unauthorized" }, 401);
  await next();
});

// One dedicated bridge per Worker. Deliver a claimed job again until its
// result is acknowledged. The local gateway deduplicates by the cloud job ID.
bridge.post("/sync", bodyLimit({ maxSize: 1024 }), async (c) => {
  const v = await c.req.json();
  if (
    !v ||
    !["READY", "COLD", "STARTING", "RELEASING", "ERROR"].includes(v.state) ||
    typeof v.watchdog !== "boolean"
  )
    return c.json({ error: "invalid_state" }, 422);
  const env = c.env;
  await env.DB.prepare("UPDATE compute SET runner=?,seen=?,watchdog=? WHERE id=1")
    .bind(v.state, now(), Number(v.watchdog))
    .run();
  const p = await policy(env);
  if (v.state === "READY" && v.watchdog && p.wake_until)
    await env.DB.prepare("UPDATE compute SET wake_until=0 WHERE id=1").run();
  let job = await env.DB.prepare(
    "SELECT * FROM jobs WHERE provider_id='bridge:claimed' AND state='running' LIMIT 1",
  ).first<Job>();
  if (!job && p.enabled !== 1) return c.json({ wake: false, job: null });
  if (!job && p.enabled === 1 && v.state === "READY" && v.watchdog) {
    job = await env.DB.prepare(
      `UPDATE jobs SET provider_id='bridge:claimed',updated_at=?
  WHERE id=(SELECT j.id FROM jobs j JOIN apps a ON a.id=j.app_id
  WHERE j.state='running' AND j.provider_id='bridge:waiting' AND a.enabled=1 ORDER BY j.created_at,j.rowid LIMIT 1)
  AND NOT EXISTS(SELECT 1 FROM jobs WHERE provider_id='bridge:claimed' AND state='running')
  AND EXISTS(SELECT 1 FROM compute WHERE enabled=1) RETURNING *`,
    )
      .bind(now())
      .first<Job>();
  }
  if (job) {
    const { prompt, width, height, seed, steps } = JSON.parse(job.params);
    return c.json({
      wake: false,
      job: { id: job.id, overrides: { prompt, width, height, seed, steps } },
    });
  }
  const waiting = await env.DB.prepare(
    "SELECT 1 FROM jobs j JOIN apps a ON a.id=j.app_id WHERE provider_id='bridge:waiting' AND state='running' AND a.enabled=1 LIMIT 1",
  ).first();
  return c.json({
    wake: !!p.enabled && v.state === "COLD" && (p.wake_until > now() || !!waiting),
    job: null,
  });
});
bridge.post("/result/:id", bodyLimit({ maxSize: 8 * 1024 * 1024 }), async (c) => {
  const id = c.req.param("id");
  const row = await c.env.DB.prepare(
    "SELECT state,app_id FROM jobs WHERE id=? AND provider_id='bridge:claimed'",
  )
    .bind(id)
    .first<Job>();
  if (!row) return c.json({ error: "unknown_job" }, 404);
  if (row.state !== "running") return c.json({ ok: true });
  const type = c.req.header("Content-Type");
  let state = "done",
    code: string | null = null,
    size: number | null = null;
  if (type === "image/png") {
    const bytes = new Uint8Array(await c.req.arrayBuffer());
    if (!validPng(bytes)) return c.json({ error: "invalid_png" }, 422);
    size = bytes.byteLength;
    await c.env.RESULTS.put(objectKey(id), bytes, { httpMetadata: { contentType: "image/png" } });
  } else if (type === "application/json") {
    const result = await c.req.json();
    if (!["failed", "uncertain"].includes(result?.state))
      return c.json({ error: "invalid_result" }, 422);
    state = result.state;
    code = state === "failed" ? "colab_failed" : "check_colab";
  } else return c.json({ error: "invalid_result" }, 422);
  await c.env.DB.prepare(
    `UPDATE jobs SET state=?,error_code=?,output_size=?,updated_at=?,params=json_remove(params,'$.prompt')
 WHERE id=? AND provider_id='bridge:claimed' AND state='running'`,
  )
    .bind(state, code, size, now(), id)
    .run();
  await dispatch(c.env, row.app_id);
  return c.json({ ok: true });
});
