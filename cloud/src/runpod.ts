import { compile } from "./input";
import { pinnedRelease } from "./registry";
import { type Env, type Job, objectKey } from "./model";

const maxImage = 8 * 1024 * 1024;
const maxResponse = Math.ceil(maxImage / 3) * 4 + 65536;

type RunpodReply = {
  id?: string;
  status?: string;
  output?: { images?: Array<{ type: string; data: string }> };
};

async function reply(res: Response): Promise<RunpodReply> {
  // Avoid loading unbounded provider responses into the Worker isolate.
  if (!res.body || Number(res.headers.get("Content-Length")) > maxResponse)
    throw new Error("bad_provider_response");
  let size = 0;
  const limited = res.body.pipeThrough(
    new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        size += chunk.byteLength;
        if (size > maxResponse) throw new Error("bad_provider_response");
        controller.enqueue(chunk);
      },
    }),
  );
  return new Response(limited).json<RunpodReply>();
}

function request(env: Env, path: string, data?: unknown) {
  return fetch(`https://api.runpod.ai/v2/${env.RUNPOD_ENDPOINT_ID}/${path}`, {
    method: data ? "POST" : "GET",
    headers: { Authorization: "Bearer " + env.RUNPOD_API_KEY, "Content-Type": "application/json" },
    body: data ? JSON.stringify(data) : undefined,
    redirect: "manual",
    signal: AbortSignal.timeout(30000),
  });
}

export async function endpointHealth(env: Env) {
  const res = await request(env, "health");
  if (!res.ok) throw new Error("health");
  const h = await res.json<{ workers?: Record<string, number>; jobs?: Record<string, number> }>();
  const count = (n?: number) => (Number.isSafeInteger(n) ? n : null);
  return {
    ready: count(h.workers?.ready),
    running: count(h.workers?.running),
    queued: count(h.jobs?.inQueue),
  };
}

export async function submit(env: Env, job: Job) {
  const params = JSON.parse(job.params);
  const definition = await pinnedRelease(env, job.workflow, params.version ?? 1);
  if (!definition) return null;
  const res = await request(env, "run", {
    input: { workflow: compile(params, definition) },
    policy: { executionTimeout: 600000, ttl: 1800000 },
  });
  if ([400, 401, 403, 404, 422, 429].includes(res.status)) return null;
  if (!res.ok) throw new Error("submission_unknown");
  const { id } = await reply(res);
  if (!id || typeof id !== "string" || !/^[A-Za-z0-9_-]{1,160}$/.test(id))
    throw new Error("submission_unknown");
  return id;
}

export function validPng(bytes: Uint8Array) {
  const header = [137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82];
  return bytes.length <= maxImage && bytes.length >= 45 && header.every((n, i) => bytes[i] === n);
}

function decodePng(value: string): Uint8Array | null {
  const data = value.replace(/^data:image\/png;base64,/, "");
  if (data.length > Math.ceil(maxImage / 3) * 4) return null;
  try {
    // workerd supports native Base64 decoding ahead of TypeScript 5's libs.
    const native = (
      Uint8Array as Uint8ArrayConstructor & {
        fromBase64?: (value: string) => Uint8Array;
      }
    ).fromBase64;
    const bytes = native ? native(data) : Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
    if (!validPng(bytes)) return null;
    return bytes;
  } catch {
    return null;
  }
}

export async function poll(env: Env, id: string, providerId: string) {
  const res = await request(env, "status/" + providerId);
  if (!res.ok) throw new Error("status_unavailable");
  const body = await reply(res);
  if (body.id !== providerId) throw new Error("unexpected_job_id");
  switch (body.status) {
    case "IN_QUEUE":
    case "IN_PROGRESS":
      return { state: "running" } as const;
    case "FAILED":
    case "CANCELLED":
    case "TIMED_OUT":
      return { state: "failed", code: "provider_" + body.status.toLowerCase() } as const;
    case "COMPLETED": {
      const image = body.output?.images?.[0];
      const bytes = image?.type === "base64" && typeof image.data === "string" && decodePng(image.data);
      if (!bytes) return { state: "failed", code: "expected_base64_png" } as const;
      // Keep media out of the durable step output. Retries use the same key.
      await env.RESULTS.put(objectKey(id), bytes, { httpMetadata: { contentType: "image/png" } });
      const elapsed = (body as { executionTime?: number }).executionTime;
      return {
        state: "done",
        size: bytes.length,
        ms: Number.isSafeInteger(elapsed) && elapsed! >= 0 ? elapsed : null,
      } as const;
    }
    default:
      throw new Error("unknown_status");
  }
}
