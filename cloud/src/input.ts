import graph from "./z-image-turbo.json";
import { inspect, type Definition } from "../shared/definition";
export const builtin = inspect(graph);

export class InvalidInput extends Error {}

function object(value: unknown, allowed: string[]) {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new InvalidInput("参数必须是 JSON 对象");
  if (Object.keys(value).some((key) => !allowed.includes(key)))
    throw new InvalidInput("包含未开放的参数");
  return value as Record<string, unknown>;
}

function integer(value: unknown, fallback: number, min: number, max: number) {
  if (value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max)
    throw new InvalidInput(`参数必须是 ${min} 到 ${max} 之间的整数`);
  return value;
}

export function parseRequest(value: unknown, defaults = builtin.defaults) {
  const body = object(value, ["overrides", "wait"]);
  if (body.wait !== undefined && body.wait !== false)
    throw new InvalidInput("仅支持异步提交，请使用 wait=false");
  const params = object(body.overrides, ["prompt", "width", "height", "steps", "seed"]);
  const prompt = params.prompt;
  if (typeof prompt !== "string" || !prompt.trim() || prompt.length > 2000)
    throw new InvalidInput("prompt 长度须为 1 至 2000 字符");
  const width = integer(params.width, defaults.width, 256, 1024);
  const height = integer(params.height, defaults.height, 256, 1024);
  if (width % 16 || height % 16) throw new InvalidInput("宽高必须是 16 的倍数");
  return {
    prompt: prompt.trim(),
    width,
    height,
    steps: integer(params.steps, defaults.steps, 1, 12),
    seed: integer(params.seed, -1, -1, 4294967295),
  };
}

export function compile(params: ReturnType<typeof parseRequest>, definition: Definition) {
  const workflow = structuredClone(definition.graph);
  workflow[definition.positive].inputs[definition.field] = params.prompt;
  Object.assign(workflow[definition.latent].inputs, { width: params.width, height: params.height });
  Object.assign(workflow[definition.sampler].inputs, { steps: params.steps, seed: params.seed });
  return workflow;
}
