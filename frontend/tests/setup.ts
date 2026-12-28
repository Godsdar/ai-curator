import { afterEach } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

GlobalRegistrator.register({ url: "http://localhost/" });

// Loaded after the browser globals: the testing library looks for them when it starts.
// Registered here and not in server.ts: a hook of a shared module works only for its first importer.
const { reset } = await import("./server.ts");
afterEach(reset);
