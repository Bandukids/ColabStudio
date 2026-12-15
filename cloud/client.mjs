// Node.js / server-side JavaScript. Never ship the application key to a browser.
export function createClient({ origin, apiKey, request = fetch }) {
  const base = new URL(origin);
  if (
    base.protocol !== "https:" &&
    !(base.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(base.hostname))
  )
    throw new Error("仅允许 HTTPS 或本机 HTTP");
  if (base.pathname !== "/" || base.username || base.password || base.search || base.hash)
    throw new Error("请传服务根地址，省略 /v1、查询参数和凭据");
  if (!apiKey) throw new Error("缺少应用密钥");
  async function send(path, options) {
    const res = await request(base.origin + path, {
      method: options ? "POST" : "GET",
      headers: {
        Authorization: "Bearer " + apiKey,
        ...(options && { "Content-Type": "application/json", "Idempotency-Key": options.key }),
      },
      body: options && JSON.stringify({ wait: false, overrides: options.overrides }),
      redirect: "manual",
      signal: AbortSignal.timeout(30000),
    });
    if (!res.ok) {
      const detail = (await res.json().catch(() => null))?.error;
      throw Object.assign(new Error(detail ?? "请求失败 HTTP " + res.status), { status: res.status });
    }
    return res;
  }
  return {
    workflows: async () => (await send("/v1/workflows")).json(),
    submit: async (key, overrides, slug = "z-image-turbo") => {
      if (!key) throw new Error("提交任务需要一个稳定的业务请求编号");
      return (
        await send("/v1/workflows/" + encodeURIComponent(slug) + "/run", { key, overrides })
      ).json();
    },
    job: async (id) => (await send("/v1/jobs/" + encodeURIComponent(id))).json(),
    file: async (id) => (await send("/v1/files/" + encodeURIComponent(id))).arrayBuffer(),
  };
}
