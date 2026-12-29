import { cleanup } from "@testing-library/react";
import type { User } from "../src/api.ts";

export const ADMIN: User = {
  id: "1", email: "admin@demo.example", full_name: "Демо Администратор", role: "admin",
  is_active: true, is_demo: true, created_at: "2026-12-28T00:00:00Z",
};
export const STUDENT: User = { ...ADMIN, id: "2", email: "student@demo.example", full_name: "Демо Ученик", role: "student" };
export const TEACHER: User = { ...ADMIN, id: "3", email: "teacher@demo.example", full_name: "Демо Преподаватель", role: "teacher" };

export type Handler = (body: unknown, query: URLSearchParams, init: RequestInit) => [status: number, body?: unknown];
const realFetch = globalThis.fetch;
export const requests: string[] = [];

/** Fake server: answers only the listed requests. */
export function serve(handlers: Record<string, Handler>) {
  globalThis.fetch = (async (url: string, init: RequestInit = {}) => {
    const [path, query] = url.split("?");
    const key = `${init.method} ${path}`;
    requests.push(key);
    const handler = handlers[key];
    if (!handler) throw new Error(`Unexpected request ${key}`);
    // The server reads the body only when the header says that it is JSON.
    const isJson = new Headers(init.headers).get("Content-Type") === "application/json";
    const [status, body] = handler(isJson ? JSON.parse(String(init.body)) : undefined, new URLSearchParams(query), init);
    // A stream of events is given as it is.
    const isText = body === undefined || typeof body === "string" || body instanceof ReadableStream;
    return new Response(isText ? (body as BodyInit) : JSON.stringify(body), { status });
  }) as unknown as typeof fetch;
}

export const guest: Handler = () => [401, { error: { code: "not_authenticated", message: "Войдите в систему" } }];
export const NOT_FOUND: Handler = () => [404, { error: { code: "not_found", message: "Не найдено" } }];

/** Opens the application at an address. */
export function at(path: string) {
  window.history.replaceState(null, "", path);
}

/** Runs after every test, see setup.ts. */
export function reset() {
  cleanup();
  requests.length = 0;
  globalThis.fetch = realFetch;
  at("/");
}
