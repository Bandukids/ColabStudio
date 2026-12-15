import { readFileSync, writeFileSync } from "node:fs";

// Only ship the executable nodes, never the user's DB, credentials or UI graph.
const source = new URL("../../backend/app/builtin_workflows/z-image-turbo.json", import.meta.url);
const { prompt } = JSON.parse(readFileSync(source, "utf8"));
for (const node of Object.values(prompt)) delete node._meta;
prompt["57:27"].inputs.text = "";
writeFileSync(
  new URL("../src/z-image-turbo.json", import.meta.url),
  JSON.stringify(prompt, null, 2) + "\n",
);
