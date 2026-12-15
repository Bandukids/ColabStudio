import { randomBytes, createHash } from "node:crypto";
import { fail, lite, target, wrangler } from "./wrangler.mjs";

const args = process.argv.slice(2);
const remote = args.includes("--remote");
if (remote && lite) fail("轻量版请通过云端控制台管理应用。");
const [action, app, daily = "10", active = "1", ...extra] = args.filter((x) => x !== "--remote");
if (
  !["create", "rotate", "disable", "quota", "usage"].includes(action) ||
  !/^[a-z][a-z0-9_-]{0,47}$/.test(app ?? "") ||
  extra.length ||
  !/^[1-9][0-9]{0,4}$/.test(daily) ||
  Number(daily) > 10000 ||
  !/^[1-9][0-9]?$/.test(active) ||
  Number(active) > 20 ||
  (action === "quota" && args.filter((x) => x !== "--remote").length !== 4)
) {
  fail(
    "用法 npm run key -- create|rotate|disable|quota|usage <应用名> [每日上限] [并发上限] [--remote]",
  );
}
const db = target(remote);
const issue = action === "create" || action === "rotate";
const secret = issue ? "cs_live_" + randomBytes(32).toString("hex") : "";
const hash = createHash("sha256").update(secret).digest("hex");
// Only validated identifiers, integers and the SHA-256 digest reach Wrangler.
const sql = {
  create: `INSERT INTO apps(id,key_hash,daily_limit,active_limit) VALUES('${app}','${hash}',${daily},${active}) RETURNING id`,
  rotate: `UPDATE apps SET key_hash='${hash}',enabled=1 WHERE id='${app}' RETURNING id`,
  disable: `UPDATE apps SET enabled=0 WHERE id='${app}' RETURNING id`,
  quota: `UPDATE apps SET daily_limit=${daily}, active_limit=${active} WHERE id='${app}' RETURNING id`,
  usage: `SELECT a.id,a.enabled,a.daily_limit,a.active_limit,COUNT(j.id) AS today,
    COUNT(CASE WHEN j.state='done' THEN 1 END) AS completed,
    COUNT(CASE WHEN j.state='uncertain' THEN 1 END) AS uncertain
    FROM apps a LEFT JOIN jobs j ON a.id=j.app_id AND j.created_at>=unixepoch('now','start of day')
    WHERE a.id='${app}' GROUP BY a.id`,
}[action];
const response = wrangler(["d1", "execute", "DB", ...db, "--command", sql, "--json"], true);
const row = JSON.parse(response)[0]?.results?.[0];
if (!row) fail("找不到应用。");
console.log(remote ? "线上 D1" : "本地 D1", action, app);
if (action === "usage") console.table([row]);
if (issue) {
  console.log("请保存到调用方的服务端密钥管理中，仅显示一次。");
  console.log(secret);
}
