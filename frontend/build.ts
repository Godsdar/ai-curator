import { rm } from "node:fs/promises";
import { FONTS } from "./fonts.ts";

await rm("dist", { recursive: true, force: true });
const result = await Bun.build({
  entrypoints: ["./index.html"],
  outdir: "dist",
  minify: true,
  publicPath: "/",
  external: ["/fonts/*"],
  // Without this the build gets the development version of React: twice as big and slower.
  define: { "process.env.NODE_ENV": '"production"' },
});
for (const [path, source] of Object.entries(FONTS)) await Bun.write(`dist${path}`, Bun.file(source));
for (const file of result.outputs) console.log(`${(file.size / 1024).toFixed(0)} KB  ${file.path.split("/dist")[1]}`);
