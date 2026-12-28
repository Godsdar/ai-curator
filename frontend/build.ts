import { rm } from "node:fs/promises";
import { FONTS } from "./fonts.ts";

await rm("dist", { recursive: true, force: true });
const result = await Bun.build({
  entrypoints: ["./index.html"],
  outdir: "dist",
  minify: true,
  publicPath: "/",
  external: ["/fonts/*"],
  // Без этого в сборку попадёт React для разработки: он вдвое больше и медленнее.
  define: { "process.env.NODE_ENV": '"production"' },
});
for (const [path, source] of Object.entries(FONTS)) await Bun.write(`dist${path}`, Bun.file(source));
for (const file of result.outputs) console.log(`${(file.size / 1024).toFixed(0)} КБ  ${file.path.split("/dist")[1]}`);
