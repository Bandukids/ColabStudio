import { readFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { randomBytes } from "node:crypto";
import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { build } from "esbuild";
import { Miniflare, convertV4MiniflareOptions, Response } from "miniflare";
if (process.platform === "win32" && tmpdir().length > resolve(".wrangler/tmp").length) {
  process.env.TMP = process.env.TEMP = resolve(".wrangler/tmp");
  mkdirSync(process.env.TEMP, { recursive: true });
}
const config = JSON.parse(readFileSync("wrangler.lite.jsonc", "utf8"));
const pixel = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
);

test("lite Worker runs SQLite migrations, deduplicates paid work, isolates and expires private chunks", async () => {
  const bundle = await build({
    entryPoints: [config.main],
    write: false,
    format: "esm",
    bundle: true,
    loader: { ".sql": "text" },
    external: ["cloudflare:*"],
  });
  const admin = randomBytes(32).toString("hex");
  let calls = 0;
  const wf = config.workflows[0];
  const file = Buffer.concat([pixel, randomBytes(620000)]);
  const runtime = new Miniflare(
    convertV4MiniflareOptions({
      modules: true,
      cf: false,
      host: "127.0.0.1",
      name: config.name,
      script: bundle.outputFiles[0].text,
      compatibilityDate: config.compatibility_date,
      durableObjects: { STUDIO: { className: "StudioStore", useSQLite: true } },
      workflows: { GENERATE: { name: wf.name, className: wf.class_name } },
      workflowExports: { [wf.class_name]: { name: wf.name } },
      bindings: { ADMIN_TOKEN: admin, RUNPOD_ENDPOINT_ID: "mock", RUNPOD_API_KEY: "mock" },
      async outboundService(req) {
        const path = new URL(req.url).pathname;
        if (path.endsWith("/run")) {
          calls++;
          return Response.json({ id: "remote" });
        }
        return Response.json({
          id: "remote",
          status: "COMPLETED",
          output: { images: [{ type: "base64", data: file.toString("base64") }] },
        });
      },
    }),
  );
  const call = (path, key, body) =>
    runtime.dispatchFetch("https://test.local" + path, {
      method: body ? "POST" : "GET",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + key,
        "Idempotency-Key": "lite-test",
      },
      body: JSON.stringify(body),
    });
  try {
    assert.equal((await call("/admin/overview", "wrong")).status, 401);
    const summary = await call("/admin/overview", admin);
    assert.equal(summary.status, 200);
    assert.equal((await summary.json()).workflows[0].slug, "z-image-turbo");
    const issue = async (id) =>
      (await (await call("/admin/apps/" + id + "/create", admin, { daily: 1, active: 1 })).json()).key;
    const a = await issue("alpha"),
      b = await issue("beta");
    assert.ok(a && b);
    const submit = () => call("/v1/workflows/z-image-turbo/run", a, { overrides: { prompt: "sample" } });
    const pair = await Promise.all([submit(), submit()]);
    const [first, next] = await Promise.all(pair.map((r) => r.json()));
    assert.ok(first.id);
    assert.equal(first.id, next.id);
    assert.equal(pair.filter((r) => r.headers.has("Idempotency-Replayed")).length, 1);
    let job = first;
    for (let i = 0; i < 60 && !["failed", "done", "uncertain"].includes(job.state); i++) {
      await sleep(120);
      job = await (await call(first.poll_url, a)).json();
    }
    assert.equal(job.state, "done");
    assert.equal(calls, 1);
    const path = job.outputs[0].url;
    assert.equal((await call(path, b)).status, 404);
    assert.deepEqual(Buffer.from(await (await call(path, a)).arrayBuffer()), file);
    const ns = await runtime.getDurableObjectNamespace("STUDIO");
    const store = ns.get(ns.idFromName("studio-v1"));
    await store.execute([{ sql: "UPDATE image_chunks SET expires=0", values: [] }]);
    assert.equal((await call(path, a)).status, 404);
    await (await runtime.getWorker()).scheduled({ cron: config.triggers.crons[0] });
    assert.equal(
      (await store.execute([{ sql: "SELECT COUNT(*) AS n FROM image_chunks", values: [] }]))[0]
        .results[0].n,
      0,
    );
  } finally {
    await runtime.dispose();
  }
});
