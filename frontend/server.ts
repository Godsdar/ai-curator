// Development server: serves the page and forwards /api to the backend.
// The page and the API share one address so that cookies and the Origin check work as in production.
import { FONTS } from "./fonts.ts";
import index from "./index.html";

const api = process.env.API_URL ?? "http://localhost:8000";

const server = Bun.serve({
  port: Number(process.env.PORT ?? 5173),
  development: { hmr: true, console: true },
  routes: {
    "/api/*": (request) => {
      const url = new URL(request.url);
      return fetch(new Request(api + url.pathname + url.search, request));
    },
    ...Object.fromEntries(Object.entries(FONTS).map(([path, file]) => [path, new Response(Bun.file(file))])),
    "/*": index,
  },
});

console.log(`Interface: ${server.url}`);
