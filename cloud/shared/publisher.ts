import { inspect, validSlug, type Defaults } from "./definition";

export type Version = {
  version: number;
  name: string;
  note: string;
  created_at: number;
  defaults: Defaults;
  models: string[];
  missing: string[];
  node_count: number;
};
export type Listing = Omit<Version, "node_count"> & {
  slug: string;
  enabled: boolean;
  runnable: boolean;
};

export function server(value: string) {
  const url = new URL(value.trim());
  if (
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    !["/", "/console", "/console/"].includes(url.pathname) ||
    (url.protocol !== "https:" &&
      !(url.protocol === "http:" && ["127.0.0.1", "localhost"].includes(url.hostname)))
  )
    throw new Error("请输入 HTTPS 服务根地址或本机预演地址");
  return url.origin;
}
export function controller(origin: string, token: string) {
  const base = server(origin);
  const key = token.trim() || (base === "http://127.0.0.1:8799" ? "local-preview" : "");
  async function request(path: string, body?: unknown, requestId?: string) {
    if (!key) throw new Error("请填写管理员密钥");
    const res = await fetch(base + "/admin" + path, {
      method: body === undefined ? "GET" : "POST",
      headers: {
        Authorization: "Bearer " + key,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(requestId ? { "Idempotency-Key": requestId } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(path.startsWith("/compute/check/") ? 45000 : 20000),
    });
    if (!res.ok)
      throw new Error((await res.json().catch(() => null))?.error ?? "请求失败 HTTP " + res.status);
    return res;
  }
  async function json<T>(path: string, body?: unknown, requestId?: string): Promise<T> {
    return (await request(path, body, requestId)).json();
  }
  return {
    base,
    request,
    json,
    history: (slug: string) => json<{ versions: Version[] }>("/workflows/" + slug),
    publish: (
      slug: string,
      name: string,
      note: string,
      raw: unknown,
      defaults: Defaults,
      latest: number,
    ) => {
      if (!validSlug(slug)) throw new Error("标识以小写字母开头，可含小写字母、数字和短横线");
      const { graph } = inspect(raw, defaults);
      return json<{ slug: string; version: number }>("/workflows/" + slug + "/publish", {
        name,
        note,
        graph,
        defaults,
        latest,
      });
    },
  };
}
