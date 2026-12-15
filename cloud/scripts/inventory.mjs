import { existsSync } from "node:fs";
import { resolve, join } from "node:path";
import { fileURLToPath } from "node:url";
export const supported =
  /^(?:DEEPSEEK_API_KEY|(?:RUNNINGHUB_(?:CN|AI)_KEY|LIBTV_ACCESS_KEY|XYQ_ACCESS_KEY)(?:_[A-Z0-9_]{1,24})?)$/;

export async function inventory() {
  const dir =
    process.env.FRAMEPOOL_DATA ||
    resolve(fileURLToPath(new URL("../../../", import.meta.url)), "AIVideo-Allinone", "data");
  const file = join(dir, "pool.sqlite");
  const slots = Object.keys(process.env).filter((k) => supported.test(k) && process.env[k]?.trim());
  const accounts = [];
  let linked = false;
  if (existsSync(file)) {
    const { DatabaseSync } = await import("node:sqlite");
    const db = new DatabaseSync(file, { readOnly: true });
    try {
      for (const { config } of db.prepare("SELECT config FROM accounts LIMIT 100").all()) {
        const a = JSON.parse(config);
        if (
          !["dreamina", "xyq", "libtv", "rh-cn", "rh-ai", "updream"].includes(a.provider) ||
          !["web", "cli", "agent", "api"].includes(a.mode)
        )
          continue;
        const slot = supported.test(a.key_env) ? a.key_env : "";
        accounts.push({
          provider: a.provider,
          mode: a.mode,
          enabled: !!a.enabled,
          slot,
          cap: Number.isSafeInteger(a.cap) ? a.cap : null,
        });
      }
      linked = true;
    } finally {
      db.close();
    }
  }
  return { linked, accounts, slots };
}
