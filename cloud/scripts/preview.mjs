import { createServer } from "node:http";
import { randomBytes, createHash } from "node:crypto";
import { readFileSync, mkdirSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { tmpdir } from "node:os";
import { build } from "esbuild";
import { Miniflare, convertV4MiniflareOptions, Response } from "miniflare";
import { inventory } from "./inventory.mjs";

if (process.platform === "win32" && tmpdir().length > resolve(".wrangler/tmp").length) {
  process.env.TMP = process.env.TEMP = resolve(".wrangler/tmp");
  mkdirSync(process.env.TEMP, { recursive: true });
}
const port = Number(process.env.COLABSTUDIO_PREVIEW_PORT || 8799);
const base = "http://127.0.0.1:" + port;
const token = randomBytes(32).toString("hex");
const bridgeToken = randomBytes(32).toString("hex");
const pixel =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
const snapshot = await inventory().catch(() => ({ linked: false, accounts: [], slots: [] }));
const config = JSON.parse(readFileSync("wrangler.jsonc", "utf8"));
const bundle = await build({
  entryPoints: [config.main],
  bundle: true,
  format: "esm",
  external: ["cloudflare:*"],
  write: false,
});
const wf = config.workflows[0];
const polls = new Set();
const mf = new Miniflare(
  convertV4MiniflareOptions({
    name: config.name,
    host: "127.0.0.1",
    cf: false,
    modules: true,
    script: bundle.outputFiles[0].text,
    compatibilityDate: config.compatibility_date,
    d1Databases: ["DB"],
    r2Buckets: ["RESULTS"],
    workflows: { [wf.binding]: { name: wf.name, className: wf.class_name } },
    workflowExports: { [wf.class_name]: { name: wf.name } },
    bindings: {
      ADMIN_TOKEN: token,
      DEEPSEEK_API_KEY: "offline-demo",
      BRIDGE_TOKEN: bridgeToken,
      FRAMEPOOL_INVENTORY: JSON.stringify(snapshot),
      RUNNINGHUB_CN_KEY_DEMO: "mock",
      RUNPOD_ENDPOINT_ID: "simulated",
      RUNPOD_API_KEY: "offline",
      GPU_USD_PER_HOUR: "0.75",
    },
    async outboundService(req) {
      const path = new URL(req.url).pathname;
      if (path === "/user/balance") return Response.json({ is_available: true });
      if (path === "/chat/completions") {
        const body = await req.json();
        return Response.json({
          choices: [
            {
              finish_reason: "stop",
              message: {
                content:
                  body.messages[1].content.slice(0, 1900) +
                  "，自然侧光，层次分明，保留主体的细节与质感。",
              },
            },
          ],
        });
      }
      if (path === "/uc/openapi/accountStatus") return Response.json({ data: { remainMoney: "10" } });
      if (path.startsWith("/openapi/v2/price-preview/"))
        return Response.json({ currency: "CNY", estimatedPrice: 0.08 });
      if (path === "/openapi/v2/seedream-v5.5/text-to-image")
        return Response.json({ taskId: crypto.randomUUID() });
      if (path === "/openapi/v2/query") {
        const { taskId } = await req.json();
        if (!polls.has(taskId)) {
          polls.add(taskId);
          return Response.json({ status: "RUNNING" });
        }
        polls.delete(taskId);
        return Response.json({
          taskId,
          status: "SUCCESS",
          results: [{ url: "https://rh-images-1252422369.cos.ap-beijing.myqcloud.com/preview.png" }],
        });
      }
      if (path === "/preview.png") return new Response(Buffer.from(pixel, "base64"));
      const id = path.split("/").at(-1);
      if (path === "/v2/simulated/health")
        return Response.json({ workers: { ready: 0, running: polls.size }, jobs: { inQueue: 0 } });
      if (path === "/v2/simulated/run") return Response.json({ id: crypto.randomUUID() });
      if (!path.startsWith("/v2/simulated/status/")) return new Response(null, { status: 403 });
      if (!polls.has(id)) {
        polls.add(id);
        return Response.json({ id, status: "IN_PROGRESS" });
      }
      polls.delete(id);
      const data = pixel;
      return Response.json({
        id,
        status: "COMPLETED",
        executionTime: 5000,
        output: { images: [{ data, type: "base64" }] },
      });
    },
  }),
);
const db = await mf.getD1Database("DB");
for (const file of readdirSync("migrations")
  .filter((f) => f.endsWith(".sql"))
  .sort()) {
  const sql = readFileSync("migrations/" + file, "utf8");
  for (const stmt of sql.split(";").filter((s) => s.trim())) await db.prepare(stmt).run();
}
await db
  .prepare("INSERT INTO apps(id,key_hash,daily_limit,active_limit) VALUES ('studio-demo',?,30,1)")
  .bind(createHash("sha256").update(randomBytes(32)).digest("hex"))
  .run();
// Give the isolated demo a working route without enabling paid service in
// the D1 migration. The only available provider credentials are stubs.
await db
  .prepare(
    "UPDATE compute SET enabled=1,revision=1,channel='RUNNINGHUB_CN_KEY_DEMO',audience='studio-demo',max_price=0.2,daily=3 WHERE id=1",
  )
  .run();
// Simulate an outbound bridge and watchdog through the real authenticated
// endpoints. Never connect to the desktop gateway during a preview.
let state = "COLD",
  changed = Date.now(),
  working = false;
async function simulate() {
  if (working) return;
  working = true;
  try {
    const age = Date.now() - changed;
    if (state === "STARTING" && age >= 12000) {
      state = "READY";
      changed = Date.now();
    }
    if (state === "READY" && age >= 90000) {
      state = "RELEASING";
      changed = Date.now();
    }
    if (state === "RELEASING" && age >= 4000) {
      state = "COLD";
      changed = Date.now();
    }
    const send = (path, body, type = "application/json") =>
      mf.dispatchFetch(base + "/bridge/" + path, {
        method: "POST",
        headers: { authorization: "Bearer " + bridgeToken, "content-type": type },
        body,
      });
    const r = await send("sync", JSON.stringify({ state, watchdog: state === "READY" }));
    if (!r.ok) return;
    const { wake, job } = await r.json();
    if (wake && state === "COLD") {
      state = "STARTING";
      changed = Date.now();
    }
    if (job) {
      changed = Date.now();
      await send("result/" + job.id, Buffer.from(pixel, "base64"), "image/png");
    }
  } finally {
    working = false;
  }
}
await simulate();
const timer = setInterval(() => simulate().catch(() => {}), 2000);
const assets = new Map([
  ["/console/", "index.html"],
  ["/console/main.js", "main.js"],
  ["/console/main.css", "main.css"],
]);
const server = createServer(async (req, res) => {
  try {
    const path = new URL(req.url, base).pathname;
    res.setHeader("Cache-Control", "no-store");
    res.setHeader("X-Frame-Options", "DENY");
    if (
      req.headers.host !== "127.0.0.1:" + port ||
      (req.headers.origin && !/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(req.headers.origin))
    ) {
      res.writeHead(403).end();
      return;
    }
    if (path === "/" || path === "/console") {
      res.writeHead(302, { Location: "/console/" }).end();
      return;
    }
    if (assets.has(path)) {
      const file = assets.get(path);
      const body = readFileSync("public/console/" + file, "utf8");
      res.setHeader(
        "Content-Type",
        { "index.html": "text/html", "main.css": "text/css", "main.js": "text/javascript" }[file] +
          "; charset=utf-8",
      );
      res.end(
        file === "index.html"
          ? body.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-preview="true">')
          : body,
      );
      return;
    }
    const chunks = [];
    let len = 0;
    for await (const chunk of req) {
      if ((len += chunk.length) > 65536) {
        res.writeHead(413).end();
        return;
      }
      chunks.push(chunk);
    }
    const headers = new Headers();
    for (const name of [
      "authorization",
      "content-type",
      "idempotency-key",
      "origin",
      "access-control-request-method",
      "access-control-request-headers",
    ]) {
      if (req.headers[name]) headers.set(name, req.headers[name]);
    }
    if (headers.get("authorization") === "Bearer local-preview")
      headers.set("authorization", "Bearer " + token);
    const r = await mf.dispatchFetch(base + req.url, {
      method: req.method,
      headers,
      body: len ? Buffer.concat(chunks) : undefined,
    });
    const bytes = Buffer.from(await r.arrayBuffer());
    for (const k of [
      "content-type",
      "access-control-allow-origin",
      "access-control-allow-methods",
      "access-control-allow-headers",
      "idempotency-replayed",
    ]) {
      if (r.headers.has(k)) res.setHeader(k, r.headers.get(k));
    }
    res.writeHead(r.status);
    res.end(bytes);
  } catch {
    res.writeHead(500).end();
  }
});
server.listen(port, "127.0.0.1", () =>
  console.log("本地预演 · 模拟 GPU · 退出时清空数据", base + "/console/"),
);
const stop = async () => {
  clearInterval(timer);
  server.close();
  await mf.dispose();
  process.exit(0);
};
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
