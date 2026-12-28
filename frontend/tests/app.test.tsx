import { afterEach, expect, test } from "bun:test";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { User } from "../src/api.ts";
import { App } from "../src/app.tsx";

const ADMIN: User = {
  id: "1", email: "admin@demo.example", full_name: "Демо Администратор", role: "admin",
  is_active: true, is_demo: true, created_at: "2026-12-28T00:00:00Z",
};

type Handler = (body: unknown) => [status: number, body?: unknown];
const realFetch = globalThis.fetch;

/** Fake server: answers only the listed requests. */
function serve(handlers: Record<string, Handler>) {
  globalThis.fetch = (async (url: string, init: RequestInit = {}) => {
    const key = `${init.method} ${url.split("?")[0]}`;
    const handler = handlers[key];
    if (!handler) throw new Error(`Unexpected request ${key}`);
    const [status, body] = handler(init.body ? JSON.parse(String(init.body)) : undefined);
    return new Response(body === undefined ? null : JSON.stringify(body), { status });
  }) as unknown as typeof fetch;
}

const guest: Handler = () => [401, { error: { code: "not_authenticated", message: "Войдите в систему" } }];

afterEach(() => {
  cleanup();
  globalThis.fetch = realFetch;
  window.history.replaceState(null, "", "/");
});

test("a sign-in error is shown, then the right password opens the page", async () => {
  serve({
    "GET /api/auth/me": guest,
    "POST /api/auth/login": (body) =>
      (body as { password: string }).password === "верный"
        ? [200, { ...ADMIN, role: "student", full_name: "Демо Ученик" }]
        : [401, { error: { code: "bad_credentials", message: "Неверная почта или пароль" } }],
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Почта"), "student@demo.example");
  await actor.type(screen.getByLabelText("Пароль"), "нет");
  await actor.click(screen.getByRole("button", { name: "Войти" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Неверная почта или пароль");

  await actor.clear(screen.getByLabelText("Пароль"));
  await actor.type(screen.getByLabelText("Пароль"), "верный");
  await actor.click(screen.getByRole("button", { name: "Войти" }));
  expect(await screen.findByRole("heading", { name: "Мои курсы" })).toBeTruthy();
});

test("a server failure does not look like being signed out", async () => {
  serve({ "GET /api/auth/me": () => [502] });
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("Сервер не ответил");
  expect(screen.queryByLabelText("Пароль")).toBeNull();
});

test("a student cannot open the users page by its address", async () => {
  window.history.replaceState(null, "", "/users");
  serve({ "GET /api/auth/me": () => [200, { ...ADMIN, role: "student" }] });
  render(<App />);
  await screen.findByRole("heading", { name: "Мои курсы" });
  expect(window.location.pathname).toBe("/courses");
});

test("a refused block is shown and the row does not change", async () => {
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": () => [200, { items: [ADMIN], total: 1 }],
    "PATCH /api/admin/users/1": () =>
      [409, { error: { code: "last_admin", message: "Нельзя убрать последнего администратора" } }],
  });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: /^Заблокировать/ }));
  expect((await screen.findByRole("alert")).textContent).toContain("последнего администратора");
  expect(screen.getByRole("button", { name: /^Заблокировать/ })).toBeTruthy();
});

test("an expired session leads back to the sign-in form", async () => {
  serve({ "GET /api/auth/me": () => [200, ADMIN], "GET /api/admin/users": guest });
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Вход в школу" })).toBeTruthy();
});
