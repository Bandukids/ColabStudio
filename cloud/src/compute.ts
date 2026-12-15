import { now, type Env } from "./model";

export type Policy = {
  enabled: number;
  revision: number;
  channel: string;
  audience: string;
  max_price: number;
  reserve: number;
  daily: number;
  runner: string;
  seen: number;
  wake_until: number;
  watchdog: number;
};
export const rhKey = /^RUNNINGHUB_(CN|AI)_KEY(?:_[A-Z0-9_]{1,24})?$/;
export const isSource =
  /^(?:DEEPSEEK_API_KEY|(?:RUNNINGHUB_(?:CN|AI)_KEY|LIBTV_ACCESS_KEY|XYQ_ACCESS_KEY)(?:_[A-Z0-9_]{1,24})?)$/;
export const bridgeConfigured = (env: Env) =>
  !!env.BRIDGE_TOKEN &&
  env.BRIDGE_TOKEN.length >= 32 &&
  env.BRIDGE_TOKEN !== env.ADMIN_TOKEN &&
  !env.BRIDGE_TOKEN.startsWith("cs_live_");
export function secret(env: Env, name: string) {
  if (!isSource.test(name)) return "";
  const v = (env as unknown as Record<string, unknown>)[name];
  return typeof v === "string" ? v.trim() : "";
}
export function policy(env: Env) {
  return env.DB.prepare("SELECT * FROM compute WHERE id=1")
    .first<Policy>()
    .then((v) => v!);
}
// 0 = default RunPod, 1 = bridge with optional fallback, 2 = direct RunningHub.
export function canRoute(env: Env, p: Policy) {
  return p.enabled === 2
    ? rhKey.test(p.channel) && !!secret(env, p.channel)
    : p.enabled === 1 && bridgeConfigured(env);
}
export const available = (p: Policy) => p.seen >= now() - 75 && p.runner === "READY" && !!p.watchdog;
export async function overview(env: Env) {
  const p = await policy(env);
  const ts = now();
  const stats = await env.DB.prepare("SELECT COUNT(*) used FROM paid_dispatch WHERE created_at>=?")
    .bind(ts - (ts % 86400))
    .first<{ used: number }>();
  const keys = [
    ...new Set([
      "RUNNINGHUB_CN_KEY",
      "RUNNINGHUB_AI_KEY",
      "DEEPSEEK_API_KEY",
      "LIBTV_ACCESS_KEY",
      "XYQ_ACCESS_KEY",
      ...Object.keys(env).filter((k) => isSource.test(k)),
    ]),
  ].map((name) => ({ name, configured: !!secret(env, name) }));
  let inventory = { linked: false, slots: [] as string[], accounts: [] as unknown[] };
  try {
    const input = JSON.parse(env.FRAMEPOOL_INVENTORY ?? "{}");
    if (Array.isArray(input.accounts) && Array.isArray(input.slots)) {
      const accounts = input.accounts.slice(0, 100).flatMap((a: Record<string, unknown>) =>
        typeof a.provider === "string" &&
        ["dreamina", "xyq", "libtv", "rh-cn", "rh-ai", "updream"].includes(a.provider) &&
        typeof a.mode === "string" &&
        ["cli", "web", "api", "agent"].includes(a.mode)
          ? [
              {
                provider: a.provider,
                mode: a.mode,
                enabled: !!a.enabled,
                cap: Number.isSafeInteger(a.cap) ? a.cap : null,
                slot: typeof a.slot === "string" && isSource.test(a.slot) ? a.slot : "",
              },
            ]
          : [],
      );
      inventory = {
        linked: !!input.linked,
        accounts,
        slots: input.slots.filter((s: unknown) => typeof s === "string" && isSource.test(s)),
      };
    }
  } catch {}
  for (const name of inventory.slots)
    if (!keys.some((k) => k.name === name)) keys.push({ name, configured: false });
  return {
    ...p,
    runner: p.seen >= now() - 75 ? p.runner : "offline",
    bridge: bridgeConfigured(env),
    used: stats!.used,
    keys,
    inventory,
  };
}
export async function setPolicy(env: Env, v: Partial<Policy> & { consent?: boolean }) {
  if (
    !v ||
    ![0, 1, 2].includes(v.enabled!) ||
    !Number.isSafeInteger(v.revision) ||
    typeof v.channel !== "string"
  )
    return "配置格式错误";
  if (v.enabled === 1 && !bridgeConfigured(env)) return "请先配置独立的 BRIDGE_TOKEN";
  if (v.enabled === 2 && !v.channel) return "请先选择 RunningHub 站点";
  const paid = v.enabled && !!v.channel;
  if (paid) {
    if (!rhKey.test(v.channel!) || !secret(env, v.channel!) || v.consent !== true)
      return "须选择已配置的 RunningHub 密钥，并确认独立计费与模型变化";
    if (
      typeof v.audience !== "string" ||
      !(
        v.audience === "*" ||
        (await env.DB.prepare("SELECT 1 FROM apps WHERE id=? AND enabled=1").bind(v.audience).first())
      )
    )
      return "请选择允许付费的应用";
    if (
      !Number.isSafeInteger(v.daily) ||
      v.daily! < 1 ||
      v.daily! > 10000 ||
      !Number.isFinite(v.max_price) ||
      v.max_price! <= 0 ||
      v.max_price! > 10000 ||
      !Number.isFinite(v.reserve) ||
      v.reserve! < 0 ||
      v.reserve! > 1e9
    )
      return "请检查每日单数、单次上限和余额预留";
  }
  const r = await env.DB.prepare(
    `UPDATE compute SET enabled=?,channel=?,audience=?,max_price=?,reserve=?,daily=?,revision=revision+1,wake_until=0 WHERE id=1 AND revision=?`,
  )
    .bind(
      v.enabled!,
      paid ? v.channel! : "",
      paid ? v.audience! : "",
      paid ? v.max_price! : 0,
      paid ? v.reserve! : 0,
      paid ? v.daily! : 0,
      v.revision!,
    )
    .run();
  if (r.meta.changes && v.enabled !== 1) {
    await env.DB.prepare(
      `UPDATE jobs SET state='failed',error_code='hybrid_disabled',updated_at=?,params=json_remove(params,'$.prompt')
   WHERE provider_id='bridge:waiting' AND state='running' AND EXISTS(SELECT 1 FROM compute WHERE enabled<>1)`,
    )
      .bind(now())
      .run();
  }
  return r.meta.changes ? null : "策略已变更，请刷新再试";
}
