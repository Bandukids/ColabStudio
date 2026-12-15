import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const lite = process.env.STUDIO_PROFILE === "lite";
export const production = lite ? "wrangler.lite.jsonc" : "wrangler.production.json";

export function fail(message) {
  console.error(message);
  process.exit(1);
}

export function target(remote) {
  if (!remote) return ["--local"];
  if (lite) return ["--remote", "--config", production];
  if (!existsSync(production)) fail("尚未配置线上资源，请先运行 npm run provision。");
  const config = JSON.parse(readFileSync(production, "utf8"));
  const id = config.d1_databases?.[0]?.database_id;
  if (!/^[a-f0-9-]{36}$/i.test(id ?? "") || !/[1-9a-f]/i.test(id)) fail("线上 D1 database_id 无效。");
  return ["--remote", "--config", production];
}

export function wrangler(args, capture = false, input) {
  const bin = fileURLToPath(new URL("../node_modules/wrangler/bin/wrangler.js", import.meta.url));
  const result = spawnSync(process.execPath, [bin, ...args], {
    shell: false,
    input,
    stdio: input ? ["pipe", "inherit", "inherit"] : capture ? ["ignore", "pipe", "inherit"] : "inherit",
    encoding: "utf8",
    env: { ...process.env, WRANGLER_HIDE_BANNER: "true", WRANGLER_SEND_METRICS: "false" },
  });
  if (result.error || result.status !== 0) fail("Wrangler 操作失败，请检查上方提示。");
  return result.stdout;
}
