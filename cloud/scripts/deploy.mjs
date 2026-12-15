import { fail, lite, production, target, wrangler } from "./wrangler.mjs";
import { readFileSync, writeFileSync } from "node:fs";

if (lite) fail("轻量版请使用 npm run deploy:lite。");
const remote = target(true);
const config = JSON.parse(readFileSync(production, "utf8"));
if (!config.assets) {
  config.assets = { directory: "./public" };
  writeFileSync(production, JSON.stringify(config, null, 2) + "\n");
}
if (config.assets.directory !== "./public") throw new Error("检查静态资源目录，仅允许 ./public");
wrangler(["deploy", "--config", production, "--dry-run"]);
wrangler(["d1", "migrations", "apply", "DB", ...remote]);
wrangler(["deploy", "--config", production]);
