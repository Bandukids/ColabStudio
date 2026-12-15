export const slug = "z-image-turbo";
export interface Rows<T> {
  results: T[];
  meta: { changes: number };
}
export interface Statement {
  bind(...values: SqlStorageValue[]): Statement;
  first<T = Record<string, unknown>>(column?: string): Promise<T | null>;
  all<T = Record<string, unknown>>(): Promise<Rows<T>>;
  run(): Promise<Rows<unknown>>;
}
export interface Database {
  prepare(sql: string): Statement;
  batch<T = unknown>(statements: Statement[]): Promise<Rows<T>[]>;
}
export interface Env {
  DB: Database;
  RESULTS: {
    get(key: string): Promise<{ body: ReadableStream | ArrayBuffer; size: number } | null>;
    put(
      key: string,
      bytes: Uint8Array,
      options: { httpMetadata: { contentType: string } },
    ): Promise<unknown>;
  };
  GENERATE: Workflow<{ jobId: string }>;
  RUNPOD_API_KEY?: string;
  DEEPSEEK_API_KEY?: string;
  RUNPOD_ENDPOINT_ID?: string;
  ADMIN_TOKEN?: string;
  BRIDGE_TOKEN?: string;
  FRAMEPOOL_INVENTORY?: string;
  RH_OUTPUT_HOSTS?: string;
  EXTRA_MODELS?: string;
  GPU_USD_PER_HOUR?: string;
}

export type Job = {
  id: string;
  app_id: string;
  params: string;
  workflow: string;
  request_hash: string;
  state: "queued" | "submitting" | "running" | "done" | "failed" | "uncertain";
  provider_id: string | null;
  error_code: string | null;
  output_size: number | null;
  created_at: number;
  updated_at: number;
};

export const objectKey = (id: string) => "jobs/" + id + ".png";
export const now = () => Math.floor(Date.now() / 1000);
export const configured = (env: Env) =>
  !!env.RUNPOD_API_KEY?.trim() && /^[a-zA-Z0-9_-]{1,80}$/.test(env.RUNPOD_ENDPOINT_ID ?? "");

export async function digest(text: string) {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(hash), (x) => x.toString(16).padStart(2, "0")).join("");
}

export function publicJob(job: Job) {
  const url = "/v1/jobs/" + job.id;
  const params = JSON.parse(job.params);
  return {
    id: job.id,
    workflow_id: job.workflow,
    version: JSON.parse(job.params).version ?? 1,
    state: job.state,
    error: job.error_code,
    seed: params.route === "runninghub" ? null : params.seed,
    provider: params.route ?? (params.hybrid ? "pending" : "runpod"),
    model:
      params.route === "runninghub"
        ? "seedream-5.5"
        : params.hybrid && !params.route
          ? null
          : job.workflow,
    created_at: new Date(job.created_at * 1000).toISOString(),
    updated_at: new Date(job.updated_at * 1000).toISOString(),
    poll_url: url,
    outputs:
      job.state === "done"
        ? [
            {
              id: job.id,
              kind: "image",
              mime: "image/png",
              bytes: job.output_size,
              url: "/v1/files/" + job.id,
            },
          ]
        : [],
  };
}
