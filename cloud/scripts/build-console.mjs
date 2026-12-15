import { build } from "esbuild";
import { mkdirSync, copyFileSync, readdirSync } from "node:fs";
mkdirSync("public/console", { recursive: true });
copyFileSync("console/index.html", "public/console/index.html");
copyFileSync("console/_headers", "public/_headers");
await build({
  entryPoints: ["console/main.tsx"],
  bundle: true,
  format: "esm",
  target: "es2022",
  jsx: "automatic",
  minify: true,
  outfile: "public/console/main.js",
  legalComments: "none",
});
const allowed = new Set([
  "console",
  "_headers",
  "console/index.html",
  "console/main.js",
  "console/main.css",
]);
for (const entry of readdirSync("public", { recursive: true })) {
  if (!allowed.has(entry.replaceAll("\\", "/")))
    throw new Error("静态目录出现额外文件，已停止打包 " + entry);
}
