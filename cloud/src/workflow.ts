import { WorkflowEntrypoint, type WorkflowEvent, type WorkflowStep } from "cloudflare:workers";
import { configured, now, type Env, type Job } from "./model";
import { poll, submit } from "./runpod";
import { hybridPoll, hybridSubmit } from "./runninghub";
import { bridgeConfigured } from "./compute";
import { dispatch } from "./jobs";

export class GenerateImage extends WorkflowEntrypoint<Env, { jobId: string }> {
  async run(event: WorkflowEvent<{ jobId: string }>, step: WorkflowStep) {
    return generate(this.env, event, step);
  }
}
export async function generate(env: Env, event: WorkflowEvent<{ jobId: string }>, step: WorkflowStep) {
  const id = event.payload.jobId;
  const finish = (
    state: "uncertain" | "failed" | "done",
    error: string | null,
    size?: number,
    ms?: number | null,
  ) =>
    step.do("finish-" + state, async () => {
      const row = await env.DB.prepare(
        `UPDATE jobs SET state=?,error_code=?,output_size=?,updated_at=?,
          params=json_set(json_remove(params,'$.prompt'),'$.execution_ms',?)
          WHERE id=? AND state IN ('submitting','running') RETURNING app_id`,
      )
        .bind(state, error, size ?? null, now(), ms ?? null, id)
        .first<{ app_id: string }>();
      if (row) await dispatch(env, row.app_id);
    });

  try {
    const providerId = await step.do(
      "dispatch-once",
      {
        retries: { limit: 0, delay: "1 second" },
        timeout: "1 minute",
      },
      async () => {
        // Both Workflow replay and concurrent dispatchers must claim the row.
        // A lost acknowledgment from /run may already have consumed GPU time.
        const job = await env.DB.prepare(
          `UPDATE jobs SET state='submitting',updated_at=?
          WHERE id=? AND state='queued' RETURNING *`,
        )
          .bind(now(), id)
          .first<Job>();
        if (!job) {
          const current = await env.DB.prepare("SELECT * FROM jobs WHERE id=?").bind(id).first<Job>();
          return current?.state === "running" ? current.provider_id : undefined;
        }
        const active = await env.DB.prepare("SELECT 1 FROM apps WHERE id=? AND enabled=1")
          .bind(job.app_id)
          .first();
        const params = JSON.parse(job.params);
        const hybrid = !!params.hybrid;
        if (!active || !(hybrid ? params.direct || bridgeConfigured(env) : configured(env))) return null;
        const remote = hybrid ? await hybridSubmit(env, job) : await submit(env, job);
        if (remote) {
          const provider = remote.startsWith("bridge:") ? "colab" : hybrid ? "runninghub" : "runpod";
          await env.DB.prepare(
            `UPDATE jobs SET state='running',provider_id=?,updated_at=?,params=json_set(params,'$.route',?)
            WHERE id=? AND state='submitting'`,
          )
            .bind(remote, now(), provider, id)
            .run();
          if (provider === "colab") {
            await env.DB.prepare(
              `UPDATE jobs SET state='failed',error_code='hybrid_disabled',params=json_remove(params,'$.prompt')
              WHERE id=? AND provider_id='bridge:waiting' AND EXISTS(SELECT 1 FROM compute WHERE enabled<>1)`,
            )
              .bind(id)
              .run();
            await dispatch(env, job.app_id);
          }
        }
        return remote;
      },
    );
    if (providerId === undefined) return;
    if (!providerId) return await finish("failed", "submission_rejected");
    if (providerId.startsWith("bridge:")) return;

    // Fast first checks, then one per minute. The provider expires jobs
    // after 30 minutes. Only status reads and deterministic writes retry.
    for (let attempt = 0; attempt < 34; attempt++) {
      if (attempt > 0) {
        const seconds = [0, 5, 10, 20, 30][attempt] ?? 60;
        await step.sleep("wait-" + attempt, seconds * 1000);
      }
      const result = await step.do(
        "status-" + attempt,
        {
          retries: { limit: 3, delay: "5 seconds", backoff: "exponential" },
          timeout: "1 minute",
        },
        () =>
          providerId.startsWith("rh:") ? hybridPoll(env, id, providerId) : poll(env, id, providerId),
      );
      if (result.state === "done") return await finish("done", null, result.size, result.ms);
      if (result.state === "failed") return await finish("failed", result.code);
    }
  } catch {
    // Never surface credentials, prompts, or upstream response bodies.
    console.warn("Unable to confirm provider result", id);
  }
  await finish("uncertain", "check_provider");
}
