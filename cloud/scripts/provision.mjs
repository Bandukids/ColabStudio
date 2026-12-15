import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { fail, production, wrangler } from "./wrangler.mjs";

// Save account-specific bindings separately. Never overwrite a working target.
if (existsSync(production)) fail("已存在生产配置。请用 npm run deploy 更新服务。");
const config = JSON.parse(readFileSync("wrangler.jsonc", "utf8"));
const db = config.d1_databases[0];
const bucket = config.r2_buckets[0].bucket_name;
let id = process.argv[2];
if (!id) {
  const result = wrangler(["d1", "create", db.database_name, "--update-config=false"], true);
  id = result.match(/\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b/i)?.[0];
}
if (!id || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id))
  fail("请通过 npx wrangler d1 list 查找 colabstudio，再执行 npm run provision -- <数据库 UUID>。");
db.database_id = id;
writeFileSync(production, JSON.stringify(config, null, 2) + "\n", { flag: "wx" });
console.log(
  `已生成 ${production}。若创建 R2 失败，请在 Cloudflare 中启用 R2 并确认存在私有桶 ${bucket}。`,
);
wrangler(["r2", "bucket", "create", bucket, "--update-config=false"]);
console.log("资源已就绪。请运行 npm run deploy 发布服务。");
