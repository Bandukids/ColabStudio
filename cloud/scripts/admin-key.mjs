import { randomBytes } from "node:crypto";
import { production, target, wrangler } from "./wrangler.mjs";

target(true);
const token = "cs_admin_" + randomBytes(32).toString("hex");
wrangler(["secret", "put", "ADMIN_TOKEN", "--config", production], false, token);
console.log("管理员密钥仅显示一次。请保存到密码管理器，旧管理密钥已失效。");
console.log(token);
