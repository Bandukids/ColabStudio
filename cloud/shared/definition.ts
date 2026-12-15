type Node = { class_type: string; inputs: Record<string, unknown> };
type Graph = Record<string, Node>;
export type Defaults = { width: number; height: number; steps: number };
export type Definition = {
  graph: Graph;
  models: string[];
  defaults: Defaults;
  sampler: string;
  latent: string;
  positive: string;
  field: string;
};
export const validSlug = (s: string) => /^[a-z][a-z0-9-]{0,62}$/.test(s);
const rules: Record<string, string> = {
  SaveImage: "images filename_prefix",
  VAEDecode: "samples vae",
  KSampler: "model seed steps cfg sampler_name scheduler positive negative latent_image denoise",
  EmptyLatentImage: "width height batch_size",
  EmptySD3LatentImage: "width height batch_size",
  CheckpointLoaderSimple: "ckpt_name",
  UNETLoader: "unet_name weight_dtype",
  CLIPLoader: "clip_name type device",
  VAELoader: "vae_name",
  LoraLoader: "model clip lora_name strength_model strength_clip",
  ConditioningZeroOut: "conditioning",
  ModelSamplingAuraFlow: "model shift sampling",
  CLIPTextEncode: "clip text",
  PrimitiveStringMultiline: "value",
  TextEncodeQwenImage21: "clip prompt negative_prompt resolution",
  QwenImage21Cache: "model device dtype",
};
const fileFields = ["unet_name", "clip_name", "vae_name", "ckpt_name", "lora_name"];
const textFields = ["text", "value", "prompt", "negative_prompt"];
const safeNumber = (x: unknown) => typeof x === "number" && Number.isFinite(x) && Math.abs(x) <= 10000;
const fail = (msg: string): never => {
  throw new Error(msg);
};
export function cleanDefaults(d: Defaults) {
  if (
    !d ||
    ![d.width, d.height].every((x) => Number.isInteger(x) && x >= 256 && x <= 1024 && x % 16 === 0)
  )
    fail("宽高须为 256 至 1024 之间的 16 倍数");
  if (!Number.isInteger(d.steps) || d.steps < 1 || d.steps > 12) fail("步数须为 1 至 12");
  return { width: d.width, height: d.height, steps: d.steps };
}

// Accept a deliberately narrow, typed ComfyUI subgraph. Remove every sample
// prompt, seed, output path and metadata field before the graph leaves the client.
export function inspect(raw: unknown, override?: Defaults): Definition {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) fail("请选择 ComfyUI API 格式的工作流");
  const entries = Object.entries(raw as Graph);
  if (!entries.length || entries.length > 48) fail("需要 1 至 48 个 API 节点");
  const graph: Graph = {};
  const models = new Set<string>();
  for (const [id, node] of entries) {
    if (!/^[0-9:]{1,50}$/.test(id) || !node?.inputs || typeof node.inputs !== "object")
      fail("请选择 API JSON，不能发布画布 JSON");
    const kind =
      node.class_type === "SaveImageAdvanced" && node.inputs.format === "png"
        ? "SaveImage"
        : node.class_type;
    if (!Object.hasOwn(rules, kind)) fail("暂不支持节点 " + String(kind).slice(0, 64));
    const allowed = rules[kind].split(" ");
    const inputs: Node["inputs"] = {};
    for (const [field, value] of Object.entries(node.inputs)) {
      if (node.class_type === "SaveImageAdvanced" && (field === "format" || field.startsWith("format.")))
        continue;
      if (!allowed.includes(field)) fail("未开放的节点参数 " + kind + "." + field);
      if (field === "filename_prefix") inputs[field] = "ColabStudio";
      else if (field === "seed") inputs[field] = 0;
      else if (field === "batch_size") inputs[field] = 1;
      else if (fileFields.includes(field)) {
        if (
          typeof value !== "string" ||
          !/^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,140}\.safetensors$/.test(value)
        )
          return fail("模型必须使用 safetensors 文件名");
        models.add(value);
        inputs[field] = value;
      } else if (Array.isArray(value)) {
        if (
          value.length !== 2 ||
          typeof value[0] !== "string" ||
          !Object.hasOwn(raw as object, value[0]) ||
          !Number.isInteger(value[1]) ||
          value[1] < 0 ||
          value[1] > 3
        )
          fail("节点连接无效");
        inputs[field] = value;
      } else if (textFields.includes(field)) inputs[field] = "";
      else if (safeNumber(value) || (typeof value === "string" && /^[a-zA-Z0-9_-]{1,48}$/.test(value)))
        inputs[field] = value;
      else fail("不支持的参数 " + field);
    }
    const optional = new Set([
      "device",
      "weight_dtype",
      "sampling",
      "batch_size",
      "filename_prefix",
      "seed",
    ]);
    if (allowed.some((field) => !optional.has(field) && !Object.hasOwn(inputs, field)))
      fail(kind + " 缺少必要参数");
    graph[id] = { class_type: kind, inputs };
  }
  const one = (...types: string[]) => {
    const ids = Object.keys(graph).filter((id) => types.includes(graph[id].class_type));
    if (ids.length !== 1) fail("需要唯一的 " + types.join(" 或 ") + " 节点");
    return ids[0];
  };
  const sampler = one("KSampler"),
    latent = one("EmptyLatentImage", "EmptySD3LatentImage");
  const save = one("SaveImage"),
    decode = one("VAEDecode");
  const visited = new Set<string>(),
    visiting = new Set<string>();
  function visit(id: string) {
    if (visiting.has(id)) fail("工作流存在循环连接");
    if (visited.has(id)) return;
    visiting.add(id);
    for (const val of Object.values(graph[id].inputs)) if (Array.isArray(val)) visit(val[0]);
    visiting.delete(id);
    visited.add(id);
  }
  visit(save);
  if (visited.size !== entries.length) fail("请移除未连接到输出的节点");
  const link = (id: string, key: string): string => {
    const x = graph[id].inputs[key];
    if (!Array.isArray(x)) return fail("缺少连接 " + key);
    return x[0];
  };
  if (
    link(save, "images") !== decode ||
    link(decode, "samples") !== sampler ||
    link(sampler, "latent_image") !== latent
  )
    fail("需要单图文生图采样和解码流程");
  link(decode, "vae");
  link(sampler, "negative");
  link(sampler, "model");
  let positive = link(sampler, "positive");
  const kind = graph[positive].class_type;
  if (!["CLIPTextEncode", "TextEncodeQwenImage21"].includes(kind)) fail("无法识别正向提示词");
  let field = kind === "CLIPTextEncode" ? "text" : "prompt";
  if (Array.isArray(graph[positive].inputs[field])) {
    positive = link(positive, field);
    if (graph[positive].class_type !== "PrimitiveStringMultiline") fail("无法映射文本节点");
    field = "value";
  }
  const p = graph[sampler].inputs,
    l = graph[latent].inputs;
  if (
    !models.size ||
    !safeNumber(p.cfg) ||
    !safeNumber(p.denoise) ||
    typeof p.sampler_name !== "string" ||
    typeof p.scheduler !== "string"
  )
    fail("模型或采样参数不完整");
  const defaults = cleanDefaults(
    override ?? { width: Number(l.width), height: Number(l.height), steps: Number(p.steps) },
  );
  Object.assign(l, { width: defaults.width, height: defaults.height, batch_size: 1 });
  Object.assign(p, { seed: 0, steps: defaults.steps });
  graph[save].inputs.filename_prefix = "ColabStudio";
  return { graph, models: [...models].sort(), defaults, sampler, latent, positive, field };
}
