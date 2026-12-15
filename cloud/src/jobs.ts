import { configured, digest, now, type Env, type Job } from "./model";
import { InvalidInput, parseRequest } from "./input";
import { activeRelease, missing } from "./registry";
import { canRoute, policy } from "./compute";

export async function reserve(env: Env, appId: string, key: string, slug: string, body: unknown) {
  const ts = now();
  const live = await activeRelease(env, slug);
  if (!live) return { error: "未找到工作流", status: 404 } as const;
  let input;
  try {
    input = parseRequest(body, live.definition.defaults);
  } catch (e) {
    return { error: e instanceof InvalidInput ? e.message : "参数错误", status: 422 } as const;
  }
  // Omitted settings stay omitted in the fingerprint across new releases.
  const supplied = (body as { overrides: Record<string, unknown> }).overrides;
  const signature = (version: number) =>
    digest(
      JSON.stringify(
        slug === "z-image-turbo" && version === 1
          ? parseRequest(body)
          : Object.fromEntries(Object.entries(input).filter(([k]) => Object.hasOwn(supplied, k))),
      ),
    );
  const existing = await env.DB.prepare(
    "SELECT * FROM jobs WHERE app_id=? AND workflow=? AND idempotency_key=? AND created_at>?",
  )
    .bind(appId, slug, key, ts - 86400)
    .first<Job>();
  if (existing) {
    const original = JSON.parse(existing.params).version ?? 1;
    if (existing.request_hash !== (await signature(original)))
      return { error: "此 Idempotency-Key 已用于不同参数", status: 409 } as const;
    return { job: existing, created: false };
  }
  if (!live.enabled) return { error: "工作流已下线", status: 404 } as const;
  const routing = slug === "z-image-turbo" && live.version === 1 ? await policy(env) : null;
  if (routing?.enabled === 2 && !["*", appId].includes(routing.audience))
    return { error: "应用未获直连计费授权", status: 403 } as const;
  if (
    (routing?.enabled ? !canRoute(env, routing) : !configured(env)) ||
    missing(env, live.definition).length
  )
    return { error: "provider_not_configured", status: 503 } as const;
  const id = "job-" + crypto.randomUUID();
  const hash = await signature(live.version);
  const params = {
    ...input,
    version: live.version,
    ...(routing?.enabled ? { hybrid: routing.revision, direct: routing.enabled === 2 } : {}),
    seed: input.seed === -1 ? crypto.getRandomValues(new Uint32Array(1))[0] : input.seed,
  };

  // A single D1 write serializes concurrent quota checks. Expired keys are
  // detached, never deleting old results or reusing a Workflow instance ID.
  const [, insert, lookup] = await env.DB.batch<Job>([
    env.DB.prepare(
      `UPDATE jobs SET idempotency_key='expired#' || id
      WHERE app_id=? AND workflow=? AND idempotency_key=? AND created_at<=?`,
    ).bind(appId, slug, key, ts - 86400),
    env.DB.prepare(
      `INSERT INTO jobs
        (id, app_id, workflow, idempotency_key, request_hash, params, state, created_at, updated_at)
      SELECT ?, id, ?, ?, ?, ?, 'queued', ?, ? FROM apps AS a
      WHERE a.id=? AND a.enabled=1
        AND (SELECT COUNT(*) FROM jobs WHERE app_id=a.id AND created_at>=?) < daily_limit
      ON CONFLICT(app_id,workflow,idempotency_key) DO NOTHING`,
    ).bind(id, slug, key, hash, JSON.stringify(params), ts, ts, appId, ts - (ts % 86400)),
    env.DB.prepare("SELECT * FROM jobs WHERE app_id=? AND workflow=? AND idempotency_key=?").bind(
      appId,
      slug,
      key,
    ),
  ]);
  const job = lookup.results[0];
  if (!job) return { error: "应用今日任务数已达上限", status: 429 } as const;
  if (job.request_hash !== hash)
    return { error: "此 Idempotency-Key 已用于不同参数", status: 409 } as const;
  return { job, created: insert.meta.changes === 1 };
}

export async function dispatch(env: Env, appId: string) {
  // Reserve the first N slots in FIFO order, including workers that have
  // already started. Concurrent dispatchers see the same instance IDs.
  try {
    const { results } = await env.DB.prepare(
      `SELECT id FROM (
      SELECT id,state FROM jobs WHERE app_id=? AND state IN ('queued','submitting','running')
      ORDER BY state='queued',rowid LIMIT (SELECT active_limit FROM apps WHERE id=?)
    ) WHERE state='queued'`,
    )
      .bind(appId, appId)
      .all<{ id: string }>();
    if (results.length) {
      const instances = results.map(({ id }) => ({ id, params: { jobId: id } }));
      await env.GENERATE.createBatch({ instances });
    }
  } catch {
    console.warn("Queued for scheduled dispatch", appId);
  }
}

export async function recover(env: Env) {
  // Repair a crash between the D1 commit and the Workflow creation. Never
  // submit a second GPU request for a job already handed to the provider.
  const ts = now();
  await env.DB.prepare(
    `UPDATE jobs SET
    state=CASE WHEN state='queued' OR provider_id='bridge:waiting' THEN 'failed' ELSE 'uncertain' END,
    error_code=CASE WHEN state='queued' OR provider_id='bridge:waiting' THEN 'dispatch_timeout' ELSE 'check_provider' END,
    params=json_remove(params,'$.prompt'),
    updated_at=? WHERE (state IN ('submitting','running') AND updated_at<?)
      OR (state='queued' AND updated_at<?)`,
  )
    .bind(ts, ts - 3600, ts - 21600)
    .run();
  const { results } = await env.DB.prepare(
    "SELECT DISTINCT app_id FROM jobs WHERE state='queued' AND updated_at<? ORDER BY updated_at LIMIT 15",
  )
    .bind(ts - 60)
    .all<{ app_id: string }>();
  for (const { app_id } of results) await dispatch(env, app_id);
}
