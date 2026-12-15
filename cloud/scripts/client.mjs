import { writeFile } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { createClient } from "../client.mjs";

async function main() {
  const { COLABSTUDIO_ORIGIN: origin, COLABSTUDIO_API_KEY: apiKey } = process.env;
  if (!origin || !apiKey) throw new Error("请在服务端设置 COLABSTUDIO_ORIGIN 和 COLABSTUDIO_API_KEY");
  const api = createClient({ origin, apiKey });
  const [action = "check", id, ...prompt] = process.argv.slice(2);
  if (action === "check") {
    console.table(
      (await api.workflows()).data.map(({ slug, runnable }) => ({ slug, configured: runnable })),
    );
    return;
  }
  if (!id || (action !== "get" && (action !== "generate" || !prompt.length)))
    throw new Error("npm run client -- generate <请求编号> <提示词> 或 npm run client -- get <任务 ID>");
  let task = action === "get" ? await api.job(id) : await api.submit(id, { prompt: prompt.join(" ") });
  const deadline = Date.now() + 35 * 60000;
  let previous;
  while (true) {
    if (task.state !== previous) console.log(task.id, task.state);
    if (task.state === "done") {
      if (!/^job-[0-9a-f-]{36}$/.test(task.id)) throw new Error("无效的任务编号");
      const path = task.id + ".png";
      const bytes = await api.file(task.id);
      await writeFile(path, new Uint8Array(bytes), { flag: "wx" });
      console.log("已保存", path);
      return;
    }
    if (task.state === "uncertain") throw new Error("请先核对 RunPod 任务记录，避免重复付费。");
    if (task.state === "failed") throw new Error(task.error);
    if (Date.now() > deadline) throw new Error("查询已超时，稍后使用 get 和原任务 ID 继续查询。");
    previous = task.state;
    await sleep(5000);
    task = await api.job(task.id);
  }
}
main().catch((err) => {
  console.error(err.message);
  process.exitCode = 1;
});
