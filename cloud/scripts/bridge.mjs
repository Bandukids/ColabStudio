import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";

export function connector({
  worker,
  token,
  localKey,
  port = "8788",
  transport = fetch,
  clock = Date.now,
}) {
  const origin = new URL(worker);
  if (
    origin.protocol !== "https:" ||
    origin.username ||
    origin.password ||
    origin.pathname !== "/" ||
    origin.search ||
    origin.hash ||
    !/^\d{1,5}$/.test(port) ||
    Number(port) > 65535 ||
    Number(port) < 1 ||
    !token ||
    token.length < 32 ||
    !localKey ||
    token === localKey
  )
    throw new Error("桥接配置错误");
  let lastWake = -Infinity;
  const base = "http://127.0.0.1:" + port;
  async function call(url, key, value, id) {
    const png = value instanceof Uint8Array;
    const res = await transport(url, {
      method: value === undefined ? "GET" : "POST",
      redirect: "error",
      signal: AbortSignal.timeout(25000),
      headers: {
        Authorization: "Bearer " + key,
        ...(id ? { "Idempotency-Key": id } : {}),
        ...(value !== undefined ? { "Content-Type": png ? "image/png" : "application/json" } : {}),
      },
      body: png ? value : JSON.stringify(value),
    });
    if (!res.ok) throw new Error("request_" + res.status);
    return res;
  }
  const local = async (path, value, id) =>
    (await call(base + "/v1/" + path, localKey, value, id)).json();
  const cloud = async (path, value) =>
    (await call(origin.origin + "/bridge/" + path, token, value)).json();
  let active;
  let lastError = 0;
  return async function tick() {
    const status = await local("runner/status");
    const state = status.busy ? "STARTING" : status.state;
    if (state === "ERROR" && !lastError) lastError = clock();
    if (state !== "ERROR") lastError = 0;
    const cold =
      state === "COLD" || (state === "ERROR" && !status.has_live_gpu && clock() - lastError >= 300000);
    const { wake, job } = await cloud("sync", {
      state: cold ? "COLD" : ["READY", "ERROR", "RELEASING"].includes(state) ? state : "STARTING",
      watchdog: status.watchdog_running === true,
    });
    if (!job) {
      active = undefined;
      if (wake && cold && !status.has_live_gpu && clock() - lastWake >= 300000) {
        lastWake = clock();
        await local("runner/wake", { warm_z_image: true });
        return 5000;
      }
      return state === "STARTING" ? 5000 : 15000;
    }
    if (!/^job-[\da-f-]{36}$/.test(job.id)) throw new Error("invalid_job");
    const finish = async (body) => {
      await cloud("result/" + job.id, body);
      active = undefined;
      return 1000;
    };
    if (active?.id !== job.id) {
      // No remote graph, callback URL or file URL is accepted. The local
      // gateway selects the installed built-in workflow and its own models.
      const { prompt, width, height, steps, seed } = job.overrides;
      if (
        typeof prompt !== "string" ||
        !prompt.trim() ||
        prompt.length > 2000 ||
        ![width, height].every((v) => Number.isInteger(v) && v >= 256 && v <= 1024 && v % 16 === 0) ||
        !Number.isInteger(steps) ||
        steps < 1 ||
        steps > 12 ||
        !Number.isInteger(seed) ||
        seed < 0 ||
        seed > 4294967295
      )
        return finish({ state: "failed" });
      const result = await local(
        "workflows/z-image-turbo/run",
        {
          overrides: { prompt, width, height, steps, seed },
          auto_wake: false,
          wait: false,
          sign_urls: false,
        },
        job.id,
      );
      if (!/^[a-zA-Z0-9_-]{1,100}$/.test(result.id)) return finish({ state: "uncertain" });
      active = { id: job.id, local: result.id };
    }
    const task = await local("jobs/" + active.local);
    if (["failed", "stopped"].includes(task.state)) return finish({ state: "failed" });
    if (task.state !== "done") return 4000;
    const media = task.outputs?.find(
      (o) => o.mime === "image/png" && /^[a-zA-Z0-9_-]{1,120}$/.test(o.id),
    );
    if (!media || media.bytes > 8388608) return finish({ state: "failed" });
    const file = await call(base + "/v1/files/" + media.id, localKey);
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (bytes.length > 8388608 || bytes.length < 45) return finish({ state: "failed" });
    return finish(bytes);
  };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const {
    STUDIO_WORKER_URL: worker,
    BRIDGE_TOKEN: token,
    STUDIO_GATEWAY_KEY: localKey,
    STUDIO_GATEWAY_PORT: port,
  } = process.env;
  if (!worker || !token || !localKey)
    throw new Error("请设置 STUDIO_WORKER_URL、BRIDGE_TOKEN、STUDIO_GATEWAY_KEY");
  const tick = connector({ worker, token, localKey, port });
  console.log("连接程序已启动。请保持本机网关运行，按 Ctrl+C 退出。");
  let offline = false;
  for (;;) {
    try {
      const delay = await tick();
      if (offline) console.log("连接已恢复");
      offline = false;
      await sleep(delay);
    } catch {
      if (!offline) console.warn("连接异常，请检查本机网关、密钥及 Worker。15 秒后重试。");
      offline = true;
      await sleep(15000);
    }
  }
}
