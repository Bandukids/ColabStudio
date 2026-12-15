import { mkdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { createHash, randomBytes } from "node:crypto";
import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { build } from "esbuild";
import { convertV4MiniflareOptions, Miniflare, Response } from "miniflare";
import { createClient } from "../client.mjs";
import { connector } from "../scripts/bridge.mjs";

// SQLite's temporary DB paths can exceed MAX_PATH on Windows.
if (process.platform === "win32") {
  const local = resolve(".wrangler/tmp");
  if (local.length < tmpdir().length) {
    mkdirSync(local, { recursive: true });
    process.env.TMP = process.env.TEMP = local;
  }
}
const cfg = JSON.parse(readFileSync("wrangler.jsonc", "utf8"));
const png =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
const route = "/v1/workflows/z-image-turbo/run";
const calls = [];
const reads = new Map();
const token = () => "cs_live_" + randomBytes(32).toString("hex");
const a = token(),
  b = token();
const adminKey = randomBytes(32).toString("hex");
const bridgeKey = randomBytes(32).toString("hex");
const paidCalls = [];
let price = 0.08;
let unavailablePath = "";
let upstreamErrors = [];
const refinements = [];
let mf, db;

async function runpod(request) {
  const { origin, pathname } = new URL(request.url);
  if (origin === "https://api.deepseek.com") {
    assert.equal(request.headers.get("Authorization"), "Bearer private-ds-key");
    if (pathname === "/user/balance") return Response.json({ is_available: true });
    assert.equal(pathname, "/chat/completions");
    const body = await request.json();
    refinements.push(body);
    if (body.messages[1].content === "lost") return new Response("private-ds-key", { status: 502 });
    return Response.json({
      choices: [{ message: { content: "refined prompt" }, finish_reason: "stop" }],
    });
  }
  if (origin === "https://rh-images-1252422369.cos.ap-beijing.myqcloud.com") {
    assert.equal(request.headers.has("Authorization"), false);
    return new Response(Buffer.from(png, "base64"));
  }
  if (origin === "https://www.runninghub.cn") {
    assert.equal(request.headers.get("Authorization"), "Bearer private-rh-key");
    const payload = await request.json();
    if (pathname === unavailablePath && upstreamErrors.length)
      return new Response("private-rh-key", { status: upstreamErrors.shift() });
    if (pathname === "/uc/openapi/accountStatus")
      return Response.json({ data: { remainMoney: "3.85" } });
    if (pathname === "/openapi/v2/price-preview/seedream-v5.5/text-to-image")
      return Response.json({ currency: "CNY", estimatedPrice: price });
    if (pathname === "/openapi/v2/seedream-v5.5/text-to-image") {
      paidCalls.push(payload);
      if (payload.prompt === "unknown rh") return new Response("hidden", { status: 502 });
      return Response.json({ taskId: "paid-job" });
    }
    assert.equal(pathname, "/openapi/v2/query");
    assert.equal(payload.taskId, "paid-job");
    return Response.json({
      status: "SUCCESS",
      taskId: "paid-job",
      results: [
        {
          url: "https://rh-images-1252422369.cos.ap-beijing.myqcloud.com/output/image.png",
        },
      ],
    });
  }
  assert.equal(origin, "https://api.runpod.ai");
  assert.equal(request.headers.get("Authorization"), "Bearer test-secret");
  if (pathname === "/v2/test-endpoint/run") {
    assert.equal(request.method, "POST");
    const data = await request.json();
    calls.push(data);
    const prompt = data.input.workflow["57:27"].inputs.text;
    if (prompt === "lost") return new Response("sensitive response", { status: 502 });
    if (prompt === "reject") return new Response("sensitive response", { status: 401 });
    return Response.json({ id: "pod-" + calls.length, status: "IN_QUEUE" });
  }
  assert.equal(request.method, "GET");
  const id = pathname.split("/").at(-1);
  assert.equal(pathname, "/v2/test-endpoint/status/" + id);
  const prompt = calls[Number(id.slice(4)) - 1].input.workflow["57:27"].inputs.text;
  reads.set(id, (reads.get(id) ?? 0) + 1);
  if (prompt === "slow" && reads.get(id) === 1) return Response.json({ id, status: "IN_PROGRESS" });
  if (prompt === "failed")
    return Response.json({
      id,
      status: "FAILED",
      error: "private upstream error",
    });
  const image =
    prompt === "bad"
      ? { type: "s3_url", data: "https://invalid.example" }
      : { type: "base64", data: png };
  return Response.json({
    id,
    status: "COMPLETED",
    output: { images: [image] },
  });
}

async function workspace(bindings) {
  const bundle = await build({
    entryPoints: [cfg.main],
    bundle: true,
    platform: "browser",
    format: "esm",
    external: ["cloudflare:*"],
    write: false,
  });
  const wf = cfg.workflows[0];
  return new Miniflare(
    convertV4MiniflareOptions({
      name: cfg.name,
      modules: true,
      script: bundle.outputFiles[0].text,
      compatibilityDate: cfg.compatibility_date,
      cf: false,
      host: "127.0.0.1",
      logRequests: false,
      d1Databases: ["DB"],
      r2Buckets: ["RESULTS"],
      workflows: { [wf.binding]: { name: wf.name, className: wf.class_name } },
      workflowExports: { [wf.class_name]: { name: wf.name } },
      bindings,
      outboundService: runpod,
    }),
  );
}

async function initialize(runtime) {
  const db = await runtime.getD1Database("DB");
  const sql = ["0001_jobs", "0002_console", "0003_hybrid"]
    .map((name) => readFileSync("migrations/" + name + ".sql", "utf8"))
    .join("\n");
  for (const part of sql.split(";").filter((s) => s.trim())) await db.prepare(part).run();
  for (const [name, secret] of [
    ["a", a],
    ["b", b],
  ]) {
    await db
      .prepare("INSERT INTO apps (id,key_hash,daily_limit,active_limit) VALUES (?,?,20,1)")
      .bind(name, createHash("sha256").update(secret).digest("hex"))
      .run();
  }
  return db;
}

before(async () => {
  mf = await workspace({
    ADMIN_TOKEN: adminKey,
    BRIDGE_TOKEN: bridgeKey,
    RUNNINGHUB_CN_KEY: "private-rh-key",
    DEEPSEEK_API_KEY: "private-ds-key",
    LIBTV_ACCESS_KEY: "private-libtv-key",
    RUNPOD_API_KEY: "test-secret",
    RUNPOD_ENDPOINT_ID: "test-endpoint",
  });
  db = await initialize(mf);
});
after(async () => mf?.dispose());

const get = (path, auth = a) =>
  mf.dispatchFetch("https://test.local" + path, {
    headers: auth ? { Authorization: "Bearer " + auth } : {},
  });
const submit = (key, prompt, auth = a, extra = {}) =>
  mf.dispatchFetch("https://test.local" + route, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + auth,
      ...(key ? { "Idempotency-Key": key } : {}),
    },
    body: JSON.stringify({ overrides: { prompt, ...extra }, wait: false }),
  });

async function terminal(id, auth = a) {
  let job;
  for (let i = 0; i < 120; i++) {
    const response = await get("/v1/jobs/" + id, auth);
    job = await response.json();
    if (["done", "failed", "uncertain"].includes(job.state)) return job;
    await sleep(100);
  }
  assert.fail("Job failed to reach a terminal state " + JSON.stringify(job));
}

test("public surface, authentication, input validation and request size", async () => {
  assert.equal((await get("/healthz", null)).status, 200);
  assert.equal((await get("/api/gateway/keys")).status, 404);
  assert.equal((await get("/v1/workflows", null)).status, 401);
  assert.equal((await get("/v1/workflows", token())).status, 401);
  assert.equal((await get("/v1/workflows")).status, 200);
  assert.equal((await submit("", "sky")).status, 422);
  assert.equal((await submit("test", "sky", a, { steps: 100 })).status, 422);
  assert.equal((await submit("test", "sky", a, { "57:28.unet_name": "x" })).status, 422);
  assert.equal((await submit("test", "x".repeat(20000))).status, 413);
  assert.equal(calls.length, 0);
});

test("fresh deployment refuses GPU work until both secrets are present", async () => {
  const fresh = await workspace({});
  try {
    const empty = await initialize(fresh);
    const result = await fresh.dispatchFetch("https://test.local" + route, {
      method: "POST",
      headers: {
        Authorization: "Bearer " + a,
        "Content-Type": "application/json",
        "Idempotency-Key": "cold",
      },
      body: JSON.stringify({ overrides: { prompt: "sky" } }),
    });
    assert.equal(result.status, 503);
    assert.equal((await result.json()).error, "provider_not_configured");
    assert.equal(await empty.prepare("SELECT COUNT(*) AS n FROM jobs").first("n"), 0);
    assert.equal(calls.length, 0);
  } finally {
    await fresh.dispose();
  }
});

test("two concurrent callers reserve one job, poll across sleep, isolate D1 and private R2", async () => {
  const results = await Promise.all([submit("same", "slow"), submit("same", "slow")]);
  const [first, replay] = await Promise.all(results.map((r) => r.json()));
  assert.deepEqual(
    results.map((r) => r.status),
    [202, 202],
    JSON.stringify(first),
  );
  assert.equal(first.id, replay.id);
  assert.equal(first.seed, replay.seed);
  assert.equal(results.filter((r) => r.headers.has("Idempotency-Replayed")).length, 1);
  assert.equal((await submit("same", "different")).status, 409);
  const waiting = await (await submit("waiting", "sky")).json();
  const cancelled = await (await submit("cancel", "cancel me")).json();
  const cancel = (auth) =>
    mf.dispatchFetch("https://test.local" + cancelled.poll_url + "/cancel", {
      method: "POST",
      headers: { Authorization: "Bearer " + auth },
    });
  assert.equal((await cancel(b)).status, 404);
  assert.equal((await cancel(a)).status, 200);
  assert.equal((await cancel(a)).status, 409);
  assert.equal((await terminal(cancelled.id)).error, "cancelled");
  assert.equal((await (await get(waiting.poll_url)).json()).state, "queued");
  assert.equal((await (await get("/v1/jobs", b)).json()).data.length, 0);
  assert.equal((await get(first.poll_url, b)).status, 404);
  const job = await terminal(first.id);
  assert.equal(job.state, "done", JSON.stringify(job));
  assert.equal((await terminal(waiting.id)).state, "done");
  assert.equal(calls.length, 2);
  assert.equal(calls[1].input.workflow["57:27"].inputs.text, "sky");
  assert.equal(reads.get("pod-1"), 2);
  assert.equal(calls[0].input.workflow["57:3"].inputs.seed, job.seed);
  assert.equal(calls[0].input.workflow["57:27"].inputs.text, "slow");
  const url = job.outputs[0].url;
  assert.equal((await get(url, b)).status, 404);
  assert.equal((await get(url, null)).status, 401);
  const media = await get(url);
  assert.equal(media.headers.get("Content-Type"), "image/png");
  assert.equal(Buffer.from(await media.arrayBuffer()).toString("base64"), png);
  const other = await (await submit("same", "second", b, { seed: 42 })).json();
  assert.notEqual(other.id, first.id);
  assert.equal((await terminal(other.id, b)).seed, 42);
});

test("provider result validation and unknown submission never retries a paid POST", async () => {
  for (const [prompt, state, code] of [
    ["lost", "uncertain", "check_provider"],
    ["reject", "failed", "submission_rejected"],
    ["failed", "failed", "provider_failed"],
    ["bad", "failed", "expected_base64_png"],
  ]) {
    const count = calls.length;
    const job = await (await submit(prompt, prompt)).json();
    const result = await terminal(job.id);
    assert.equal(result.state, state);
    assert.equal(result.error, code);
    assert.deepEqual(result.outputs, []);
    assert.equal((await get("/v1/files/" + job.id)).status, 404);
    assert.equal((await (await submit(prompt, prompt)).json()).id, job.id);
    assert.equal(calls.length, count + 1);
  }
});

test("daily budget, replay at quota and disabled credentials", async () => {
  await db.prepare("UPDATE apps SET daily_limit=1 WHERE id='b'").run();
  assert.equal((await submit("same", "second", b, { seed: 42 })).status, 202);
  assert.equal((await submit("new", "sky", b)).status, 429);
  await db.prepare("UPDATE apps SET enabled=0 WHERE id='b'").run();
  assert.equal((await get("/v1/workflows", b)).status, 401);
});

test("a server-side client can start, resume, and download; expired keys create a new job", async () => {
  const config = {
    origin: "https://test.local",
    apiKey: a,
    request: mf.dispatchFetch.bind(mf),
  };
  const api = createClient(config);
  assert.throws(() => createClient({ ...config, origin: "http://example.com" }));
  assert.equal((await api.workflows()).data[0].runnable, true);
  const one = await api.submit("client", { prompt: "sunset", width: 768 });
  await terminal(one.id);
  assert.equal((await api.job(one.id)).state, "done");
  assert.equal(Buffer.from(await api.file(one.id)).toString("base64"), png);
  await db.prepare("UPDATE jobs SET created_at=created_at-86401 WHERE id=?").bind(one.id).run();
  const two = await api.submit("client", { prompt: "forest" });
  assert.notEqual(one.id, two.id);
  assert.equal((await terminal(two.id)).state, "done");
  assert.equal((await api.job(one.id)).state, "done");
});

test("cron recovers interrupted dispatch and never resubmits an ambiguous paid request", async () => {
  const start = calls.length;
  for (const [id, state, age] of [
    ["orphan", "queued", 100],
    ["stalled", "submitting", 3700],
  ]) {
    await db
      .prepare(
        `INSERT INTO jobs(id, app_id, workflow, idempotency_key, request_hash, params, state, created_at, updated_at)
      VALUES (?, 'a','z-image-turbo',?,'test',?,?,unixepoch()-?,unixepoch()-?)`,
      )
      .bind(
        id,
        id,
        JSON.stringify({
          prompt: "recover",
          seed: 1,
          width: 512,
          height: 512,
          steps: 8,
        }),
        state,
        age,
        age,
      )
      .run();
  }
  const worker = await mf.getWorker();
  await worker.scheduled({ cron: cfg.triggers.crons[0] });
  assert.equal((await terminal("orphan")).state, "done");
  assert.equal((await terminal("stalled")).state, "uncertain");
  assert.equal(calls.length, start + 1);
});

const adminPost = (path, body, auth = adminKey) =>
  mf.dispatchFetch("https://test.local/admin/" + path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + auth,
    },
    body: JSON.stringify(body),
  });
const template = JSON.parse(readFileSync("src/z-image-turbo.json", "utf8"));
test("admin permissions, key creation, rotation, limits, disable and redaction", async () => {
  assert.equal((await get("/admin/overview", a)).status, 401);
  assert.equal((await get("/admin/overview", null)).status, 401);
  assert.equal((await get("/v1/jobs", adminKey)).status, 401);
  assert.equal((await adminPost("apps/a/rotate", {}, a)).status, 401);
  const path = "apps/cover-site/";
  const quota = { daily: 2, active: 1 };
  const issue = await (await adminPost(path + "create", quota)).json();
  assert.match(issue.key, /^cs_live_[0-9a-f]{64}$/);
  assert.equal((await adminPost(path + "create", quota)).status, 409);
  assert.equal((await adminPost(path + "quota", { ...quota, active: 21 })).status, 422);
  assert.equal((await adminPost(path + "quota", { ...quota, daily: 3 })).status, 200);
  const overview = await (await get("/admin/overview", adminKey)).json();
  assert.equal(overview.apps.find((x) => x.id === "cover-site").daily_limit, 3);
  assert.doesNotMatch(JSON.stringify(overview), /cs_live_|key_hash|test-secret|idempotency_key/);
  assert.equal((await get("/v1/jobs", issue.key)).status, 200);
  const next = await (await adminPost(path + "rotate", {})).json();
  assert.equal((await get("/v1/jobs", issue.key)).status, 401);
  assert.equal((await get("/v1/jobs", next.key)).status, 200);
  assert.equal((await adminPost(path + "disable", {})).status, 200);
  assert.equal((await get("/v1/jobs", next.key)).status, 401);
  assert.equal((await adminPost(path + "enable", {})).status, 200);
  assert.equal((await get("/v1/jobs", next.key)).status, 200);
});

test("only local desktop origins receive cross-origin management permission", async () => {
  for (const origin of ["http://127.0.0.1:8765", "http://localhost:5173", "https://example.org"]) {
    const r = await mf.dispatchFetch("https://test.local/admin/validate", {
      method: "OPTIONS",
      headers: {
        Origin: origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
      },
    });
    assert.equal(
      r.headers.get("access-control-allow-origin"),
      origin.startsWith("https") ? null : origin,
    );
  }
  assert.equal((await get("/admin/as/a/jobs", b)).status, 401);
  assert.equal((await get("/admin/as/a/jobs", adminKey)).status, 200);
});

test("publish validates dependency manifest, removes metadata and rejects unknown nodes", async () => {
  const body = {
    latest: 0,
    name: "文章封面",
    graph: structuredClone(template),
  };
  const publish = () => adminPost("workflows/cover/publish", body);
  body.graph["57:28"].inputs.unet_name = "missing.safetensors";
  assert.equal((await publish()).status, 422);
  body.graph = structuredClone(template);
  body.graph["99"] = { class_type: "OtherNode", inputs: {} };
  assert.equal((await publish()).status, 422);
  delete body.graph["99"];
  body.graph["57:27"].inputs.text = "SAMPLE_PRIVATE";
  body.graph["57:27"]._meta = { title: "SAMPLE_PRIVATE" };
  body.graph["9"].inputs.filename_prefix = "SAMPLE_PRIVATE";
  assert.equal((await publish()).status, 201);
  assert.equal((await publish()).status, 409);
  const stored = await db
    .prepare("SELECT definition FROM releases WHERE slug='cover'")
    .first("definition");
  assert.ok(stored && !stored.includes("SAMPLE_PRIVATE"));
  assert.equal((await adminPost("validate", body)).status, 200);
  const invalid = structuredClone(template);
  delete invalid["57:28"].inputs.unet_name;
  assert.equal((await adminPost("validate", { graph: invalid })).status, 422);
  assert.equal((await get("/v1/workflows")).status, 200);
});

test("queued requests keep their release and idempotency key across updates, offline and rollback", async () => {
  const route = "/v1/workflows/cover/run";
  const send = (key, prompt) =>
    mf.dispatchFetch("https://test.local" + route, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + a,
        "Idempotency-Key": key,
      },
      body: JSON.stringify({ overrides: { prompt } }),
    });
  const changes = (version, previous, enabled) =>
    adminPost("workflows/cover/activate", { version, previous, enabled });
  const slow = await (await send("first", "slow")).json();
  const old = await (await send("pin", "old version")).json();
  const r = await adminPost("workflows/cover/publish", {
    latest: 1,
    name: "新封面",
    graph: template,
    defaults: { width: 768, height: 512, steps: 4 },
  });
  assert.equal(r.status, 201);
  assert.equal((await (await send("pin", "old version")).json()).id, old.id);
  const next = await (await send("pin-2", "new version")).json();
  assert.equal(next.version, 2);
  assert.equal((await changes(2, 2, false)).status, 200);
  assert.equal((await send("offline", "test")).status, 404);
  assert.equal((await (await send("pin", "old version")).json()).id, old.id);
  assert.equal((await changes(1, 1, true)).status, 409);
  assert.equal((await changes(1, 2, true)).status, 200);
  assert.equal((await terminal(slow.id)).state, "done");
  assert.equal((await terminal(old.id)).version, 1);
  assert.equal((await terminal(next.id)).version, 2);
  const out = calls.slice(-2).map((x) => x.input.workflow["57:13"].inputs.width);
  assert.deepEqual(out, [1024, 768]);
  const displayed = await (await get("/admin/jobs?workflow=cover", adminKey)).json();
  assert.equal(displayed.data.length, 3);
  assert.doesNotMatch(JSON.stringify(displayed), /old version|new version|request_hash/);
  const restored = await (await send("after-revert", "reverted")).json();
  assert.equal(restored.version, 1);
  assert.equal((await terminal(restored.id)).state, "done");
});

const hybridConfig = {
  enabled: 1,
  channel: "RUNNINGHUB_CN_KEY",
  audience: "*",
  daily: 1,
  max_price: 0.2,
  reserve: 0.2,
  consent: true,
  revision: 0,
};
const bridgeRequest = (path, body, auth = bridgeKey) =>
  mf.dispatchFetch("https://test.local/bridge/" + path, {
    method: "POST",
    headers: {
      "Content-Type": Buffer.isBuffer(body) ? "image/png" : "application/json",
      Authorization: "Bearer " + auth,
    },
    body: Buffer.isBuffer(body) ? body : JSON.stringify(body),
  });
const sync = async (state, watchdog = true) =>
  (await bridgeRequest("sync", { state, watchdog })).json();
async function waitColab(job) {
  for (let n = 0; n < 60; n++) {
    const row = await db
      .prepare("SELECT provider_id,state FROM jobs WHERE id=?")
      .bind(job.id)
      .first();
    if (row.provider_id === "bridge:waiting") return;
    await sleep(100);
  }
  assert.fail("Colab did not receive the handoff");
}

test("hybrid authorization, account privacy and paid consent", async () => {
  await db.prepare("UPDATE apps SET enabled=1,daily_limit=50 WHERE id='b'").run();
  assert.equal((await bridgeRequest("sync", { state: "COLD", watchdog: false }, a)).status, 401);
  assert.equal((await get("/admin/overview", bridgeKey)).status, 401);
  const info = await (await get("/admin/overview", adminKey)).json();
  assert.doesNotMatch(JSON.stringify(info), /private-rh-key|private-libtv-key/);
  assert.ok(info.compute.keys.some((k) => k.name === "LIBTV_ACCESS_KEY" && k.configured));
  for (const body of [
    { consent: false },
    { max_price: 0 },
    { daily: 0 },
    { channel: "LIBTV_ACCESS_KEY" },
    { audience: "unconfigured" },
  ]) {
    assert.equal((await adminPost("compute", { ...hybridConfig, ...body })).status, 422);
  }
  assert.equal((await adminPost("compute", hybridConfig)).status, 200);
  assert.equal((await adminPost("compute", hybridConfig)).status, 422);
});

test("paid fallback on cold start, then Colab takes new work without duplicate billing", async () => {
  const before = calls.length;
  await sync("COLD", false);
  const cold = await (await submit("hybrid-cold", "sky", b)).json();
  assert.ok(cold.id);
  const done = await terminal(cold.id, b);
  assert.equal(done.state, "done");
  assert.equal(done.provider, "runninghub");
  assert.equal(done.seed, null);
  assert.equal(done.model, "seedream-5.5");
  assert.deepEqual(paidCalls, [{ prompt: "sky", width: 1024, height: 1024, outputFormat: "png" }]);
  assert.equal((await sync("COLD", false)).wake, true);
  assert.equal((await sync("STARTING", false)).job, null);
  const pending = await (await submit("hybrid-next", "soft clouds", b)).json();
  await waitColab(pending);
  assert.equal((await sync("READY", false)).job, null);
  const ready = await sync("READY");
  assert.equal(ready.job.id, pending.id);
  assert.equal(ready.job.overrides.prompt, "soft clouds");
  assert.equal((await sync("READY")).job.id, pending.id);
  assert.equal((await bridgeRequest("result/" + cold.id, Buffer.from(png, "base64"))).status, 404);
  assert.equal((await bridgeRequest("result/" + pending.id, Buffer.from("bad"))).status, 422);
  assert.equal(
    (await bridgeRequest("result/" + pending.id, Buffer.from(png, "base64"))).status,
    200,
  );
  assert.equal((await terminal(pending.id, b)).provider, "colab");
  assert.equal((await (await submit("hybrid-cold", "sky", b)).json()).id, cold.id);
  const warm = await (await submit("hybrid-warm", "warm", b)).json();
  await waitColab(warm);
  assert.equal((await sync("READY")).job.id, warm.id);
  await bridgeRequest("result/" + warm.id, { state: "failed" });
  assert.equal((await terminal(warm.id, b)).state, "failed");
  assert.equal(calls.length, before);
  assert.equal(paidCalls.length, 1);
});

test("quote and balance checks, cancellation, stale heartbeat and ambiguous paid POST", async () => {
  assert.equal(
    (await adminPost("compute", { ...hybridConfig, revision: 1, daily: 5 })).status,
    200,
  );
  await sync("RELEASING", false);
  price = 0.8;
  const rejected = await (await submit("too-expensive", "expensive", b)).json();
  await waitColab(rejected);
  const r = await mf.dispatchFetch("https://test.local/v1/jobs/" + rejected.id + "/cancel", {
    method: "POST",
    headers: { authorization: "Bearer " + b },
  });
  assert.equal(r.status, 200);
  price = 0.08;
  assert.equal(
    (
      await adminPost("compute", {
        ...hybridConfig,
        revision: 2,
        daily: 5,
        reserve: 4,
      })
    ).status,
    200,
  );
  const low = await (await submit("balance", "balance", b)).json();
  await waitColab(low);
  await sync("READY");
  await bridgeRequest("result/" + low.id, Buffer.from(png, "base64"));
  assert.equal(paidCalls.length, 1);
  assert.equal(
    (await adminPost("compute", { ...hybridConfig, revision: 3, daily: 5 })).status,
    200,
  );
  await db.prepare("UPDATE compute SET seen=1").run();
  const unknown = await (await submit("lost-rh", "unknown rh", b)).json();
  assert.equal((await terminal(unknown.id, b)).state, "uncertain");
  assert.equal((await (await submit("lost-rh", "unknown rh", b)).json()).id, unknown.id);
  assert.equal(paidCalls.length, 2);
  assert.equal((await sync("READY")).job, null);
  const listed = await (await get("/admin/jobs?app_id=b", adminKey)).json();
  assert.equal(listed.data.find((j) => j.id === unknown.id).estimate, 0.08);
  assert.equal((await adminPost("jobs/" + unknown.id + "/review", {}, b)).status, 401);
  assert.equal((await adminPost("jobs/" + unknown.id + "/review", {})).status, 200);
  assert.equal((await adminPost("jobs/" + unknown.id + "/review", {})).status, 409);
  assert.equal(paidCalls.length, 2);
});
test("DeepSeek refinement requires admin and consent, provider checks never generate or reveal keys", async () => {
  const path = "prompts/refine";
  const input = { prompt: "a cat", consent: true, model: "arbitrary" };
  const previous = paidCalls.length;
  assert.equal((await adminPost(path, input, a)).status, 401);
  assert.equal((await adminPost(path, { prompt: "sky" })).status, 422);
  assert.equal((await adminPost(path, { prompt: " ".repeat(5), consent: true })).status, 422);
  assert.equal((await adminPost(path, { prompt: "x".repeat(2001), consent: true })).status, 422);
  assert.equal((await adminPost("compute/check/ADMIN_TOKEN", {})).status, 422);
  assert.equal((await adminPost("compute/check/DEEPSEEK_API_KEY", {}, a)).status, 401);
  assert.equal(
    (await (await adminPost("compute/check/DEEPSEEK_API_KEY", {})).json()).available,
    true,
  );
  assert.equal(
    (await (await adminPost("compute/check/RUNNINGHUB_CN_KEY", {})).json()).currency,
    "CNY",
  );
  assert.equal(refinements.length, 0);
  const enhanced = await (await adminPost(path, input)).json();
  assert.equal(enhanced.prompt, "refined prompt");
  assert.equal(refinements[0].model, "deepseek-flash");
  assert.equal(refinements[0].messages[1].content, "a cat");
  const failed = await adminPost(path, { ...input, prompt: "lost" });
  assert.equal(failed.status, 502);
  assert.doesNotMatch(await failed.text(), /private-ds-key/);
  assert.doesNotMatch(await (await get("/admin/overview", adminKey)).text(), /private-ds-key/);
  assert.equal(refinements.length, 2);
  assert.equal(paidCalls.length, previous);
});

test("RunningHub checks distinguish account and price outages without echoing provider data", async () => {
  const previous = paidCalls.length;
  try {
    for (const [path, stage] of [
      ["/uc/openapi/accountStatus", "账户"],
      ["/openapi/v2/price-preview/seedream-v5.5/text-to-image", "报价"],
    ]) {
      unavailablePath = path;
      upstreamErrors = [503, 503, 503];
      const res = await adminPost("compute/check/RUNNINGHUB_CN_KEY", {});
      assert.equal(res.status, 502);
      assert.deepEqual(upstreamErrors, [503]);
      assert.deepEqual(await res.json(), {
        error: `RunningHub ${stage}查询失败（HTTP 503）`,
      });
    }
    assert.equal(paidCalls.length, previous);
  } finally {
    unavailablePath = "";
    upstreamErrors = [];
  }
});

test("transient read failures recover once, denied and throttled requests are never retried", async () => {
  const previous = paidCalls.length;
  try {
    unavailablePath = "/uc/openapi/accountStatus";
    upstreamErrors = [504];
    const check = () => adminPost("compute/check/RUNNINGHUB_CN_KEY", {});
    assert.equal((await (await check()).json()).currency, "CNY");
    assert.deepEqual(upstreamErrors, []);
    for (const code of [401, 403, 429]) {
      upstreamErrors = [code, 503];
      assert.equal((await check()).status, 502);
      assert.deepEqual(upstreamErrors, [503]);
    }
    assert.equal(paidCalls.length, previous);
  } finally {
    unavailablePath = "";
    upstreamErrors = [];
  }
});

test("direct RunningHub is opt-in, app scoped and budgeted even without Colab or RunPod", async () => {
  const clean = await workspace({
    ADMIN_TOKEN: adminKey,
    RUNNINGHUB_CN_KEY: "private-rh-key",
  });
  const previous = paidCalls.length;
  try {
    const local = await initialize(clean);
    const post = (path, key, body, id = "ping") =>
      clean.dispatchFetch("https://test.local" + path, {
        method: "POST",
        headers: {
          Authorization: "Bearer " + key,
          "Idempotency-Key": id,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      });
    const set = (v) =>
      post("/admin/compute", adminKey, {
        ...hybridConfig,
        enabled: 2,
        audience: "a",
        ...v,
      });
    const run = (key, id) => post(route, key, { overrides: { prompt: "sample" } }, id);
    assert.equal((await run(a, "disabled")).status, 503);
    assert.equal((await set({ consent: false })).status, 422);
    assert.equal((await set({ channel: "" })).status, 422);
    assert.equal((await set({})).status, 200);
    assert.equal((await run(b, "wrongapp")).status, 403);
    const wait = async (id) => {
      for (let i = 0; i < 60; i++) {
        const row = await local.prepare("SELECT * FROM jobs WHERE id=?").bind(id).first();
        if (["done", "failed", "uncertain"].includes(row.state)) return row;
        await sleep(100);
      }
      assert.fail("unexpected bridge queue");
    };
    const order = await (await run(a, "first")).json();
    assert.equal((await wait(order.id)).state, "done");
    assert.equal((await (await run(a, "first")).json()).id, order.id);
    const blocked = await (await run(a, "second")).json();
    assert.equal((await wait(blocked.id)).state, "failed");
    assert.equal(paidCalls.length, previous + 1);
    assert.equal(await local.prepare("SELECT wake_until FROM compute").first("wake_until"), 0);
  } finally {
    await clean.dispose();
  }
});

test("a Colab-only installation queues with no RunPod key and releases pending slots when disabled", async () => {
  const clean = await workspace({
    ADMIN_TOKEN: adminKey,
    BRIDGE_TOKEN: bridgeKey,
  });
  try {
    const local = await initialize(clean);
    const request = (path, key, body) =>
      clean.dispatchFetch("https://clean.local/" + path, {
        method: "POST",
        headers: {
          authorization: "Bearer " + key,
          "content-type": "application/json",
          "Idempotency-Key": "queued",
        },
        body: JSON.stringify(body),
      });
    assert.equal(
      (
        await request("admin/compute", adminKey, {
          enabled: 1,
          channel: "",
          revision: 0,
        })
      ).status,
      200,
    );
    const accepted = await request(route.slice(1), a, {
      overrides: { prompt: "offline" },
    });
    assert.equal(accepted.status, 202);
    const { id } = await accepted.json();
    for (let i = 0; i < 50; i++) {
      if (
        await local
          .prepare("SELECT 1 FROM jobs WHERE id=? AND provider_id='bridge:waiting'")
          .bind(id)
          .first()
      )
        break;
      await sleep(100);
    }
    const report = await (
      await request("bridge/sync", bridgeKey, {
        state: "COLD",
        watchdog: false,
      })
    ).json();
    assert.equal(report.wake, true);
    assert.equal(
      (
        await request("admin/compute", adminKey, {
          enabled: 0,
          channel: "",
          revision: 1,
        })
      ).status,
      200,
    );
    assert.equal(
      await local.prepare("SELECT error_code FROM jobs WHERE id=?").bind(id).first("error_code"),
      "hybrid_disabled",
    );
    assert.equal(await local.prepare("SELECT COUNT(*) AS n FROM paid_dispatch").first("n"), 0);
  } finally {
    await clean.dispose();
  }
});
test("connector uses loopback only, throttles wakes and never forwards cloud credentials", async () => {
  const id = "job-" + crypto.randomUUID();
  let state = "COLD",
    wakes = 0,
    sent = 0,
    uploads = 0;
  const tick = connector({
    worker: "https://test.local",
    token: bridgeKey,
    localKey: "desktop",
    transport: async (url, options) => {
      const { origin, pathname } = new URL(url);
      const body =
        options.body && !(options.body instanceof Uint8Array) ? JSON.parse(options.body) : null;
      if (origin === "https://test.local") {
        assert.equal(options.headers.Authorization, "Bearer " + bridgeKey);
        if (pathname === "/bridge/sync")
          return Response.json(
            state === "COLD"
              ? { wake: true }
              : {
                  job: {
                    id,
                    overrides: {
                      prompt: "x",
                      width: 1024,
                      height: 1024,
                      steps: 8,
                      seed: 1,
                    },
                  },
                },
          );
        assert.equal(pathname, "/bridge/result/" + id);
        uploads++;
        return Response.json({ ok: true });
      }
      assert.equal(origin, "http://127.0.0.1:8788");
      assert.equal(options.headers.Authorization, "Bearer desktop");
      if (pathname === "/v1/runner/status") return Response.json({ state, watchdog_running: true });
      if (pathname === "/v1/runner/wake") {
        wakes++;
        assert.equal(body.warm_z_image, true);
        return Response.json({});
      }
      if (pathname === "/v1/workflows/z-image-turbo/run") {
        sent++;
        assert.equal(options.headers["Idempotency-Key"], id);
        assert.equal(body.auto_wake, false);
        return Response.json({ id: "local-job" });
      }
      if (pathname === "/v1/jobs/local-job")
        return Response.json({
          state: "done",
          outputs: [
            {
              id: "png",
              mime: "image/png",
              url: "https://untrusted.example/file",
            },
          ],
        });
      assert.equal(pathname, "/v1/files/png");
      return new Response(Buffer.from(png, "base64"));
    },
  });
  await tick();
  await tick();
  state = "READY";
  await tick();
  assert.deepEqual([wakes, sent, uploads], [1, 1, 1]);
});
