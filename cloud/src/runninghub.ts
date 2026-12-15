import { available, policy, rhKey, secret } from "./compute";
import { type Env, type Job, now, objectKey } from "./model";
import { validPng } from "./runpod";

const route = "seedream-v5.5/text-to-image";
const maxBytes = 8 * 1024 * 1024;
interface Reply {
  errorCode?: string;
  data?: { remainMoney?: string | number };
  currency?: string;
  estimatedPrice?: number;
  taskId?: string;
  status?: string;
  results?: Array<{ url: string }>;
}
async function api(env: Env, channel: string, path: string, body: unknown): Promise<Reply> {
  const key = secret(env, channel);
  if (!key || !rhKey.test(channel)) throw new Error("unconfigured");
  const origin = channel.startsWith("RUNNINGHUB_CN_")
    ? "https://www.runninghub.cn"
    : "https://www.runninghub.ai";
  const r = await fetch(origin + path, {
    method: "POST",
    redirect: "manual",
    signal: AbortSignal.timeout(12000),
    headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error("provider_error");
  return r.json<Reply>();
}

export async function runninghubStatus(env: Env, channel: string) {
  const wallet = await api(env, channel, "/uc/openapi/accountStatus", { apikey: secret(env, channel) });
  const balance = wallet.data?.remainMoney;
  if (wallet.errorCode || balance == null || !Number.isFinite(Number(balance)))
    throw new Error("account_unavailable");
  const currency = channel.startsWith("RUNNINGHUB_CN_") ? "CNY" : "USD";
  const price = await api(env, channel, "/openapi/v2/price-preview/" + route, {
    prompt: "Blue sky",
    width: 1024,
    height: 1024,
    outputFormat: "png",
  });
  const quote = price.estimatedPrice;
  if (
    price.errorCode ||
    price.currency !== currency ||
    typeof quote !== "number" ||
    !Number.isFinite(quote) ||
    quote < 0
  )
    throw new Error("quote_unavailable");
  return { available: Number(balance) >= quote, model: "seedream-5.5", currency, quote };
}

// Only the preflight stage may decide to wait for Colab. After reserving a
// paid slot a lost response must never trigger another generation request.
export async function hybridSubmit(env: Env, job: Job) {
  const params = JSON.parse(job.params);
  const p = await policy(env);
  const direct = params.direct === true;
  const wait = direct ? null : "bridge:waiting";
  if (p.enabled !== (direct ? 2 : 1)) return null;
  if (!direct && available(p)) return wait;
  if (!direct)
    await env.DB.prepare("UPDATE compute SET wake_until=? WHERE id=1 AND revision=? AND enabled=1")
      .bind(now() + 120, p.revision)
      .run();
  const channel = p.channel;
  if (
    params.hybrid !== p.revision ||
    !rhKey.test(channel) ||
    !secret(env, channel) ||
    !["*", job.app_id].includes(p.audience)
  )
    return wait;
  const today = now();
  const blocked = await env.DB.prepare(
    `SELECT 1 WHERE
 (SELECT COUNT(*) FROM paid_dispatch WHERE created_at>=?)>=?
 OR EXISTS(SELECT 1 FROM paid_dispatch d JOIN jobs j ON j.id=d.job_id
 WHERE d.channel=? AND j.state IN ('submitting','running','uncertain') AND j.error_code IS NOT 'provider_reviewed')`,
  )
    .bind(today - (today % 86400), p.daily, channel)
    .first();
  if (blocked) return wait;
  const currency = channel.startsWith("RUNNINGHUB_CN_") ? "CNY" : "USD";
  const payload = {
    prompt: params.prompt,
    width: params.width,
    height: params.height,
    outputFormat: "png",
  };
  let estimate: number;
  try {
    const wallet = await api(env, channel, "/uc/openapi/accountStatus", {
      apikey: secret(env, channel),
    });
    const raw = wallet.data?.remainMoney;
    if (
      wallet.errorCode ||
      (typeof raw !== "number" && !(typeof raw === "string" && /^\d+(\.\d+)?$/.test(raw)))
    )
      return wait;
    const balance = Number(raw);
    const quote = await api(env, channel, "/openapi/v2/price-preview/" + route, payload);
    estimate = quote.estimatedPrice!;
    if (
      quote.errorCode ||
      quote.currency !== currency ||
      !Number.isFinite(estimate) ||
      estimate < 0 ||
      estimate > p.max_price ||
      !Number.isFinite(balance) ||
      balance < estimate + p.reserve
    )
      return wait;
  } catch {
    return wait;
  }
  const ts = now();
  // Serialize across applications, recheck the heartbeat, policy revision,
  // quota and pending wallet reservations just before the POST.
  const reserved = await env.DB.prepare(
    `INSERT INTO paid_dispatch(job_id,channel,estimate,currency,created_at)
 SELECT ?,?,?,?,? FROM compute WHERE id=1 AND enabled=? AND revision=?
 AND (enabled=2 OR NOT (runner='READY' AND watchdog=1 AND seen>=?))
 AND EXISTS(SELECT 1 FROM apps WHERE id=? AND enabled=1)
 AND (SELECT COUNT(*) FROM paid_dispatch WHERE created_at>=?)<daily
 AND NOT EXISTS(SELECT 1 FROM paid_dispatch d JOIN jobs j ON j.id=d.job_id
 WHERE d.channel=? AND j.state IN ('submitting','running','uncertain') AND j.error_code IS NOT 'provider_reviewed') ON CONFLICT DO NOTHING`,
  )
    .bind(
      job.id,
      channel,
      estimate,
      currency,
      ts,
      p.enabled,
      p.revision,
      ts - 75,
      job.app_id,
      ts - (ts % 86400),
      channel,
    )
    .run();
  if (!reserved.meta.changes) return wait;
  await env.DB.prepare(
    "UPDATE jobs SET params=json_set(params,'$.route','runninghub') WHERE id=? AND state='submitting'",
  )
    .bind(job.id)
    .run();
  const result = await api(env, channel, "/openapi/v2/" + route, payload);
  if (
    !result.taskId ||
    typeof result.taskId !== "string" ||
    !/^[a-zA-Z0-9_-]{1,120}$/.test(result.taskId)
  )
    throw new Error("check_provider");
  return "rh:" + channel + ":" + result.taskId;
}

export async function hybridPoll(env: Env, id: string, remote: string) {
  const [, channel, taskId] = remote.split(":");
  const result = await api(env, channel, "/openapi/v2/query", { taskId });
  if (result.taskId && result.taskId !== taskId) throw new Error("mismatch");
  if (["FAILED", "FAIL", "CANCELED", "CANCELLED"].includes(result.status ?? ""))
    return { state: "failed", code: "provider_failed" } as const;
  if (result.status !== "SUCCESS") return { state: "running" } as const;
  const bad = { state: "failed", code: "invalid_runninghub_output" } as const;
  const url = result.results?.[0]?.url;
  if (!url) return bad;
  const target = new URL(url);
  const hosts = [
    "rh-images-1252422369.cos.ap-beijing.myqcloud.com",
    ...(env.RH_OUTPUT_HOSTS ?? "").split(",").map((v) => v.trim()),
  ];
  if (
    target.protocol !== "https:" ||
    target.port ||
    target.username ||
    target.password ||
    !hosts.includes(target.hostname)
  )
    return bad;
  // Never forward provider authorization to an object store.
  const r = await fetch(target.toString(), { redirect: "manual", signal: AbortSignal.timeout(20000) });
  if (!r.ok || !r.body) throw new Error("download");
  if (Number(r.headers.get("content-length")) > maxBytes) return bad;
  const reader = r.body.getReader();
  let n = 0;
  const chunks: Uint8Array[] = [];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > maxBytes) {
      await reader.cancel();
      return bad;
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(n);
  let offset = 0;
  for (const part of chunks) {
    bytes.set(part, offset);
    offset += part.byteLength;
  }
  if (!validPng(bytes)) return bad;
  await env.RESULTS.put(objectKey(id), bytes, { httpMetadata: { contentType: "image/png" } });
  return { state: "done", size: n, ms: null } as const;
}
