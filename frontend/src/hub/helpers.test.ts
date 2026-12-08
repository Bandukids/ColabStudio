import { describe, expect, it } from "vitest";
import {
  buildCurlSnippet,
  buildOpenAISnippet,
  buildPythonSnippet,
  buildSampleOverrides,
  categoryCoverClass,
  formatDuration,
  formatDurationMs,
  formatFileSize,
  isWorkflowRunnable,
  slugify,
  stageBadgeText,
  stageIndex,
} from "./helpers";

describe("hub gateway helpers", () => {
  it("normalizes workflow slugs cleanly", () => {
    expect(slugify("SDXL Cinema v1!")).toBe("sdxl-cinema-v1");
    expect(slugify("  Flux_Schnell  ")).toBe("flux_schnell");
    expect(slugify("纯中文标题", "my-wf")).toBe("my-wf");
  });

  it("formats file sizes and durations cleanly", () => {
    expect(formatFileSize(0)).toBe("0 B");
    expect(formatFileSize(512)).toBe("512 B");
    expect(formatFileSize(1536)).toBe("1.5 KB");
    expect(formatFileSize(5 * 1024 * 1024)).toBe("5.0 MB");
    expect(formatFileSize(3.5 * 1024 * 1024 * 1024)).toBe("3.50 GB");

    expect(formatDuration(0)).toBe("0m");
    expect(formatDuration(45)).toBe("45s");
    expect(formatDuration(125)).toBe("2m");
    expect(formatDuration(3720)).toBe("1h 2m");

    expect(formatDurationMs(0)).toBe("0.0s");
    expect(formatDurationMs(420)).toBe("420ms");
    expect(formatDurationMs(12450)).toBe("12.4s");
    expect(formatDurationMs(95000)).toBe("1m 35s");
  });

  it("generates accurate cURL, Python, and OpenAI snippets", () => {
    const sample = buildSampleOverrides([
      { path: "6.text", node_id: "6", title: "正向提示词", class_type: "CLIPTextEncode", field: "text", type: "string", default: "a cat" },
      { path: "3.steps", node_id: "3", title: "采样器", class_type: "KSampler", field: "steps", type: "integer", default: 20 },
      { path: "3.seed", node_id: "3", title: "采样器", class_type: "KSampler", field: "seed", type: "integer", default: 42 },
    ]);
    expect(sample).toEqual({ "6.text": "a cat", "3.steps": 20, "3.seed": -1 });

    const curl = buildCurlSnippet("https://demo.trycloudflare.com/v1/", "sdxl-txt2img", "cs_live_abc", sample, true, false);
    expect(curl).toContain("https://demo.trycloudflare.com/v1/workflows/sdxl-txt2img/run");
    expect(curl).toContain("Authorization: Bearer cs_live_abc");
    expect(curl).toContain("Idempotency-Key:");
    expect(curl).toContain('"wait": false');

    const curlSync = buildCurlSnippet("https://comfy.example.com/v1", "sdxl-txt2img", "cs_live_abc", sample, false, false);
    expect(curlSync).toContain('"timeout_sec": 80');
    expect(curlSync).toContain("524");

    const py = buildPythonSnippet("http://127.0.0.1:8788/v1", "sdxl-img2img", "", sample, true);
    expect(py).toContain("images");

    const oai = buildOpenAISnippet("http://127.0.0.1:8788/v1", "flux-schnell", "cs_live_xyz");
    expect(oai).toContain('model="flux-schnell"');
  });

  it("maps lifecycle stages, cover classes, and runnability accurately", () => {
    expect(stageIndex("COLD")).toBe(-1);
    expect(stageIndex("ALLOCATING")).toBe(0);
    expect(stageIndex("READY")).toBe(5);
    expect(stageBadgeText("READY")).toBe("引擎就绪");
    expect(categoryCoverClass("文生图", "app-flux-schnell")).toBe("hub-cover-flux");
    expect(categoryCoverClass("图生视频")).toBe("hub-cover-video");
    expect(isWorkflowRunnable({ runnable: false, has_prompt: false })).toBe(false);
    expect(isWorkflowRunnable({ runnable: false, has_prompt: true })).toBe(true);
  });
});
