import { build } from "esbuild";
import { mkdir, readFile, writeFile } from "node:fs/promises";

const output = await build({ entryPoints: ["dashboard.js"], bundle: true, minify: true, write: false, format: "iife" });
const script = output.outputFiles[0].text.replace(/<\/script/gi, "<\\/script");
const html = await readFile("dashboard.html", "utf8");
await mkdir("dist", { recursive: true });
await writeFile("dist/index.html", html.replace("<!-- SCRIPT -->", () => `<script>${script}</script>`));
