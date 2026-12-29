import { afterEach, expect, test } from "bun:test";
import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { User } from "../src/api.ts";
import { App } from "../src/app.tsx";

const ADMIN: User = {
  id: "1", email: "admin@demo.example", full_name: "Демо Администратор", role: "admin",
  is_active: true, is_demo: true, created_at: "2026-12-28T00:00:00Z",
};

type Handler = (body: unknown, query: URLSearchParams) => [status: number, body?: unknown];
const realFetch = globalThis.fetch;
let requests: string[] = [];

/** Fake server: answers only the listed requests. */
function serve(handlers: Record<string, Handler>) {
  globalThis.fetch = (async (url: string, init: RequestInit = {}) => {
    const [path, query] = url.split("?");
    const key = `${init.method} ${path}`;
    requests.push(key);
    const handler = handlers[key];
    if (!handler) throw new Error(`Unexpected request ${key}`);
    // The server reads the body only when the header says that it is JSON.
    const isJson = new Headers(init.headers).get("Content-Type") === "application/json";
    const [status, body] = handler(isJson ? JSON.parse(String(init.body)) : undefined, new URLSearchParams(query));
    return new Response(body === undefined ? null : JSON.stringify(body), { status });
  }) as unknown as typeof fetch;
}

const guest: Handler = () => [401, { error: { code: "not_authenticated", message: "Войдите в систему" } }];

afterEach(() => {
  cleanup();
  requests = [];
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
  expect(screen.queryAllByLabelText("Пароль").length).toBe(0);
});

for (const [role, home] of [["student", "/courses"], ["teacher", "/teaching"]] as const) {
  test(`a ${role} has no way to the users page`, async () => {
    window.history.replaceState(null, "", "/users");
    serve({ "GET /api/auth/me": () => [200, { ...ADMIN, role }] });
    render(<App />);
    await screen.findByRole("heading", { name: "Мои курсы" });
    expect(window.location.pathname).toBe(home);
    expect(screen.queryAllByRole("link", { name: "Пользователи" }).length).toBe(0);
  });
}

const STUDENT: User = { ...ADMIN, id: "2", email: "student@demo.example", full_name: "Демо Ученик", role: "student" };
const list = (...items: User[]): Handler => () => [200, { items, total: items.length }];

test("a refused block is shown in the row of that person", async () => {
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN, STUDENT),
    "PATCH /api/admin/users/2": () =>
      [409, { error: { code: "last_admin", message: "Нельзя убрать последнего администратора" } }],
  });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: "Заблокировать: Демо Ученик" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("последнего администратора");
  expect(alert.closest("li")?.textContent).toContain("Демо Ученик");
  expect(screen.getByRole("button", { name: "Заблокировать: Демо Ученик" })).toBeTruthy();
});

test("choosing a role sends nothing until it is saved", async () => {
  const sent: unknown[] = [];
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN, STUDENT),
    "PATCH /api/admin/users/2": (body) => {
      sent.push(body);
      return [200, { ...STUDENT, role: "teacher" }];
    },
  });
  render(<App />);
  const actor = userEvent.setup();
  const role = await screen.findByLabelText("Роль: Демо Ученик");
  await actor.selectOptions(role, "admin");
  expect(sent).toEqual([]);
  await actor.click(screen.getByRole("button", { name: "Отменить смену роли: Демо Ученик" }));
  expect((role as HTMLSelectElement).value).toBe("student");

  await actor.selectOptions(role, "teacher");
  await actor.click(screen.getByRole("button", { name: "Сохранить роль: Демо Ученик" }));
  await screen.findByRole("button", { name: "Заблокировать: Демо Ученик" });
  expect(sent).toEqual([{ role: "teacher" }]);
  // You cannot take away your own access.
  expect(screen.queryAllByLabelText("Роль: Демо Администратор").length).toBe(0);
});

test("an administrator sets a new password", async () => {
  const sent: unknown[] = [];
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(STUDENT),
    "PATCH /api/admin/users/2": (body) => {
      sent.push(body);
      return [200, STUDENT];
    },
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Сменить пароль: Демо Ученик" }));
  await actor.type(screen.getByLabelText("Новый пароль"), "новый-пароль-123{Enter}");
  expect(await screen.findByText("Пароль изменён, прежние входы закрыты")).toBeTruthy();
  expect(sent).toEqual([{ password: "новый-пароль-123" }]);
  expect(screen.queryAllByLabelText("Новый пароль").length).toBe(0);
});

test("an expired session asks to sign in again and keeps the unfinished form", async () => {
  let expired = false;
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN),
    "POST /api/admin/users": (body) => {
      expired = true;
      return guest(body, new URLSearchParams());
    },
    "POST /api/auth/login": () => [200, ADMIN],
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Имя и фамилия"), "Новый Ученик");
  await actor.type(screen.getByLabelText("Почта"), "new@demo.example");
  await actor.type(screen.getByLabelText("Пароль"), "длинный-пароль-42{Enter}");

  await screen.findByRole("heading", { name: "Вход в школу" });
  expect(expired).toBe(true);
  expect(screen.getByText(/Сессия закончилась/)).toBeTruthy();
  const signIn = screen.getByRole("button", { name: "Войти" }).closest("form") as HTMLFormElement;
  await actor.type(within(signIn).getByLabelText("Почта"), "admin@demo.example");
  await actor.type(within(signIn).getByLabelText("Пароль"), "верный{Enter}");

  await screen.findByRole("heading", { name: "Пользователи" });
  expect((screen.getByLabelText("Имя и фамилия") as HTMLInputElement).value).toBe("Новый Ученик");
  expect(screen.queryAllByText("Войдите в систему").length).toBe(0);
});

test("another person who signs in does not see the unfinished form", async () => {
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN),
    "POST /api/admin/users": guest,
    "POST /api/auth/login": () => [200, { ...ADMIN, id: "9" }],
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Имя и фамилия"), "Чужой черновик");
  await actor.type(screen.getByLabelText("Почта"), "new@demo.example");
  await actor.type(screen.getByLabelText("Пароль"), "длинный-пароль-42{Enter}");
  await screen.findByRole("heading", { name: "Вход в школу" });
  const signIn = screen.getByRole("button", { name: "Войти" }).closest("form") as HTMLFormElement;
  await actor.type(within(signIn).getByLabelText("Почта"), "other@demo.example");
  await actor.type(within(signIn).getByLabelText("Пароль"), "верный{Enter}");
  await screen.findByRole("heading", { name: "Пользователи" });
  expect((screen.getByLabelText("Имя и фамилия") as HTMLInputElement).value).toBe("");
});

test("two quick clicks send one request", async () => {
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN, STUDENT),
    "PATCH /api/admin/users/2": () => [200, { ...STUDENT, is_active: false }],
  });
  render(<App />);
  const button = await screen.findByRole("button", { name: "Заблокировать: Демо Ученик" });
  await act(async () => {
    button.click();
    button.click();
  });
  await screen.findByRole("button", { name: "Разблокировать: Демо Ученик" });
  expect(requests.filter((r) => r.startsWith("PATCH")).length).toBe(1);
});

test("a first visit without a session does not mention an expired one", async () => {
  serve({ "GET /api/auth/me": guest });
  render(<App />);
  await screen.findByRole("heading", { name: "Вход в школу" });
  expect(screen.queryAllByText(/Сессия закончилась/).length).toBe(0);
});

test("losing the administrator role closes the users page", async () => {
  let me = ADMIN;
  serve({
    "GET /api/auth/me": () => [200, me],
    "GET /api/admin/users": list(ADMIN, STUDENT),
    "PATCH /api/admin/users/2": () => {
      me = { ...ADMIN, role: "teacher" };
      return [403, { error: { code: "forbidden", message: "Недостаточно прав" } }];
    },
  });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: "Заблокировать: Демо Ученик" }));
  await screen.findByRole("heading", { name: "Мои курсы" });
  expect(window.location.pathname).toBe("/teaching");
});

test("a taken address is shown at the field and the field gets the focus", async () => {
  const message = "Этот адрес уже занят";
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN),
    "POST /api/admin/users": () =>
      [409, { error: { code: "email_taken", message, fields: [{ field: "email", message }] } }],
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Имя и фамилия"), "Новый Ученик");
  await actor.type(screen.getByLabelText("Почта"), "student@demo.example");
  await actor.type(screen.getByLabelText("Пароль"), "длинный-пароль-42{Enter}");
  const note = await screen.findByText(message);
  expect(screen.getByLabelText("Почта").getAttribute("aria-describedby")).toBe(note.id);
  expect(document.activeElement?.getAttribute("name")).toBe("email");
});

test("the list recovers after a failed page and the counter matches the rows", async () => {
  const people = Array.from({ length: 20 }, (_, n) => ({ ...STUDENT, id: `s${n}` }));
  let answer: ReturnType<Handler> = [200, { items: people, total: 30 }];
  let offset: string | null = null;
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": (_, query) => {
      offset = query.get("offset");
      return answer;
    },
  });
  render(<App />);
  const actor = userEvent.setup();
  expect(await screen.findByText("1–20 из 30")).toBeTruthy();
  answer = [502];
  await actor.click(screen.getByRole("button", { name: "Дальше" }));
  await screen.findByRole("alert");
  expect(screen.getByText("1–20 из 30")).toBeTruthy();
  answer = [200, { items: people.slice(0, 10), total: 30 }];
  await actor.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("21–30 из 30")).toBeTruthy();
  expect(String(offset)).toBe("20");
  expect(screen.queryAllByRole("alert").length).toBe(0);
});

test("a failed sign-out is visible", async () => {
  serve({ "GET /api/auth/me": () => [200, STUDENT], "POST /api/auth/logout": () => [502] });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: "Выйти" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Выйти не удалось");
});

test("signing out closes the session on the server", async () => {
  serve({ "GET /api/auth/me": () => [200, STUDENT], "POST /api/auth/logout": () => [204] });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: "Выйти" }));
  await screen.findByRole("heading", { name: "Вход в школу" });
  expect(requests).toContain("POST /api/auth/logout");
  expect(screen.queryAllByText(/Сессия закончилась/).length).toBe(0);
});

test("blocking sends the new state and updates the row", async () => {
  const sent: unknown[] = [];
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/users": list(ADMIN, STUDENT),
    "PATCH /api/admin/users/2": (body) => {
      sent.push(body);
      return [200, { ...STUDENT, is_active: false }];
    },
  });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: "Заблокировать: Демо Ученик" }));
  await screen.findByRole("button", { name: "Разблокировать: Демо Ученик" });
  expect(sent).toEqual([{ is_active: false }]);
});

test("a late answer does not replace the page opened after it", async () => {
  const people = (name: string) =>
    Array.from({ length: 20 }, (_, n) => ({ ...STUDENT, id: `${name}${n}`, full_name: `${name} ${n}` }));
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "POST /api/admin/users": () => [201, STUDENT],
    "GET /api/admin/users": (_, query) =>
      [200, { items: people(query.get("offset") === "0" ? "Первая" : "Вторая"), total: 60 }],
  });
  // The second page answers only when the test lets it.
  const answer = globalThis.fetch;
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  let delayed: Promise<Response> | undefined;
  globalThis.fetch = ((url: string, init: RequestInit) => {
    if (!url.includes("offset=20")) return answer(url, init);
    delayed = held.then(() => answer(url, init));
    return delayed;
  }) as unknown as typeof fetch;

  render(<App />);
  const actor = userEvent.setup();
  await screen.findByText("Первая 0");
  await actor.click(screen.getByRole("button", { name: "Дальше" }));
  await actor.type(screen.getByLabelText("Имя и фамилия"), "Новый");
  // Creating a person returns the list to the first page while the second is still loading.
  await actor.type(screen.getByLabelText("Почта"), "new@demo.example");
  await actor.type(screen.getByLabelText("Пароль"), "длинный-пароль-42{Enter}");
  await screen.findByText(/Пользователь создан/);
  release();
  await act(async () => void (await delayed));
  expect(screen.getByText("Первая 0")).toBeTruthy();
  expect(screen.getByText("1–20 из 60")).toBeTruthy();
});
