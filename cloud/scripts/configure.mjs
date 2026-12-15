import { production, target, wrangler, fail } from "./wrangler.mjs";

target(true);
if (!process.stdin.isTTY) fail("请在交互终端中运行，按提示输入密钥。");
for (const name of ["RUNPOD_ENDPOINT_ID", "RUNPOD_API_KEY"]) {
  console.log("请输入 " + name);
  wrangler(["secret", "put", name, "--config", production]);
}
