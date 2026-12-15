import { builtin } from "./input";
import { canRoute, policy } from "./compute";
import { configured, type Env } from "./model";
import type { Definition } from "../shared/definition";

type Row = {
  slug: string;
  name: string;
  version: number;
  enabled: number;
  definition: string | null;
  note: string;
  created_at: number;
};
const decode = (row: { definition: string | null }): Definition =>
  row.definition ? JSON.parse(row.definition) : builtin;
export function missing(env: Env, definition: Definition) {
  const available = new Set([
    ...builtin.models,
    ...(env.EXTRA_MODELS ?? "").split(",").map((x) => x.trim()),
  ]);
  return definition.models.filter((model) => !available.has(model));
}
const current = "SELECT r.*,c.enabled FROM catalog c JOIN releases r USING(slug,version)";

export async function activeRelease(env: Env, slug: string) {
  const row = await env.DB.prepare(current + " WHERE c.slug=?")
    .bind(slug)
    .first<Row>();
  return row && { ...row, definition: decode(row) };
}

export async function pinnedRelease(env: Env, slug: string, version: number) {
  const row = await env.DB.prepare("SELECT definition FROM releases WHERE slug=? AND version=?")
    .bind(slug, version)
    .first<Row>();
  if (!row) return null;
  const definition = decode(row);
  return missing(env, definition).length ? null : definition;
}

export async function catalog(env: Env, admin = false, appId?: string) {
  const p = await policy(env);
  const hybrid =
    canRoute(env, p) && (admin || p.enabled !== 2 || p.audience === "*" || p.audience === appId);
  const { results } = await env.DB.prepare(
    current + (admin ? "" : " WHERE c.enabled=1") + " ORDER BY r.created_at DESC,r.slug",
  ).all<Row>();
  return results.map((row) => {
    const d = decode(row);
    const unavailable = missing(env, d);
    return {
      id: row.slug,
      slug: row.slug,
      name: row.name,
      version: row.version,
      category: "文生图",
      runnable:
        !!row.enabled &&
        (p.enabled && row.slug === "z-image-turbo" && row.version === 1 ? hybrid : configured(env)) &&
        !unavailable.length,
      defaults: d.defaults,
      override_fields: ["prompt", "width", "height", "steps", "seed"],
      ...(admin
        ? {
            enabled: !!row.enabled,
            note: row.note,
            models: d.models,
            missing: unavailable,
            created_at: row.created_at,
          }
        : {}),
    };
  });
}

export async function history(env: Env, slug: string) {
  const { results } = await env.DB.prepare("SELECT * FROM releases WHERE slug=? ORDER BY version DESC")
    .bind(slug)
    .all<Row>();
  return results.map(({ definition, ...rest }) => {
    const d = decode({ definition });
    return {
      ...rest,
      defaults: d.defaults,
      models: d.models,
      missing: missing(env, d),
      node_count: Object.keys(d.graph).length,
    };
  });
}
