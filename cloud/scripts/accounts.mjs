import { production, target, wrangler, fail } from "./wrangler.mjs";
import { inventory, supported } from "./inventory.mjs";
const [command = "list", name] = process.argv.slice(2);
if (command === "list" || command === "sync") {
  const summary = await inventory();
  if (command === "list") {
    console.log(
      summary.linked ? "已读取 AIVideo 账号配置" : "未找到 pool.sqlite，可设置 FRAMEPOOL_DATA。",
    );
    console.table(summary.accounts);
    console.log("本机已配置的密钥名称", summary.slots);
  } else {
    if (!summary.linked) fail("未找到账号库，已取消同步。");
    target(true);
    wrangler(
      ["secret", "put", "FRAMEPOOL_INVENTORY", "--config", production],
      false,
      JSON.stringify(summary),
    );
  }
} else if (command === "put" && supported.test(name ?? "")) {
  const value = process.env[name]?.trim();
  if (!value) fail("未找到此环境变量，已取消。");
  target(true);
  wrangler(["secret", "put", name, "--config", production], false, value);
} else if (command === "bridge") {
  target(true);
  const { randomBytes } = await import("node:crypto");
  const value = "cs_bridge_" + randomBytes(32).toString("hex");
  wrangler(["secret", "put", "BRIDGE_TOKEN", "--config", production], false, value);
  console.log("请将桥接密钥保存在服务端的 BRIDGE_TOKEN。仅显示一次，旧桥接密钥已失效。");
  console.log(value);
} else fail("命令支持 list、sync、put <平台环境变量名>、bridge。");
