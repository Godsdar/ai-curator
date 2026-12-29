import { expect, test } from "bun:test";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Application, NewApplication } from "../src/api.ts";
import { App } from "../src/app.tsx";
import { ADMIN, at, guest, type Handler, requests, serve, STUDENT, TEACHER } from "./server.ts";

const COURSES = [
  { id: "c1", title: "PostgreSQL", description: "Запросы и индексы" },
  { id: "c2", title: "Python", description: "" },
];
const open: Handler = () => [200, { items: COURSES }];
const refuse = (field: string, message: string): ReturnType<Handler> =>
  [422, { error: { code: "invalid_request", message: "Проверьте поля", fields: [{ field, message }] } }];

async function fillIn(actor: ReturnType<typeof userEvent.setup>) {
  await actor.selectOptions(await screen.findByLabelText("Курс"), "c1");
  await actor.type(screen.getByLabelText("Имя и фамилия"), "Анна Петрова");
  await actor.type(screen.getByLabelText("Почта"), "anna@demo.example");
  await actor.type(screen.getByLabelText("Телефон"), "8 900 123-45-67");
  await actor.click(screen.getByRole("checkbox"));
}
const send = () => screen.getByRole("button", { name: "Отправить заявку" });

test("a guest finds the form from the sign-in page and applies", async () => {
  const sent: NewApplication[] = [];
  serve({
    "GET /api/auth/me": guest,
    "GET /api/applications/courses": open,
    "POST /api/applications": (body) => {
      sent.push(body as NewApplication);
      return [204];
    },
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("link", { name: "Оставить заявку на курс" }));
  await actor.selectOptions(await screen.findByLabelText("Курс"), "c1");
  expect(screen.getByText("Запросы и индексы")).toBeTruthy();
  await fillIn(actor);
  await actor.click(send());

  const heading = await screen.findByRole("heading", { name: "Заявка принята" });
  expect(document.activeElement).toBe(heading);
  expect(screen.getByText(/Курс «PostgreSQL»/).textContent).toContain("anna@demo.example");
  expect(sent.length).toBe(1);
  expect(sent[0]).toMatchObject({
    course_id: "c1", full_name: "Анна Петрова", email: "anna@demo.example", phone: "8 900 123-45-67", consent: true,
  });
  expect(sent[0]!.idempotency_key).toMatch(/^[0-9a-f]{32}$/);
});

test("the same form keeps its key, a changed one gets a new key", async () => {
  at("/apply");
  const keys: string[] = [];
  const answers: ReturnType<Handler>[] = [[502], [502], refuse("phone", "Введите номер с кодом страны"), [204]];
  serve({
    "GET /api/applications/courses": open,
    "POST /api/applications": (body) => {
      keys.push((body as NewApplication).idempotency_key);
      return answers[keys.length - 1]!;
    },
  });
  render(<App />);
  const actor = userEvent.setup();
  await fillIn(actor);
  await actor.click(send());
  expect((await screen.findByRole("alert")).textContent).toContain("Сервер не ответил");
  await actor.click(send());
  await screen.findByRole("alert");
  await actor.type(screen.getByLabelText("Имя и фамилия"), " Ивановна");
  await actor.click(send());
  // The error belongs to a field: it is shown there, and the field gets the focus.
  expect(await screen.findByText("Введите номер с кодом страны")).toBeTruthy();
  const phone = screen.getByLabelText("Телефон");
  expect(phone.getAttribute("aria-invalid")).toBe("true");
  expect(document.activeElement).toBe(phone);
  await actor.clear(phone);
  await actor.type(phone, "+79001234567");
  await actor.click(send());
  await screen.findByRole("heading", { name: "Заявка принята" });
  expect(keys[1]).toBe(keys[0]!);
  expect(new Set(keys).size).toBe(3);
});

test("two quick clicks send one application", async () => {
  at("/apply");
  serve({ "GET /api/applications/courses": open, "POST /api/applications": () => [204] });
  // The answer comes after the second click, as in life.
  const instant = globalThis.fetch;
  globalThis.fetch = (async (...request: Parameters<typeof fetch>) => {
    await new Promise((resolve) => setTimeout(resolve, 50));
    return instant(...request);
  }) as typeof fetch;
  render(<App />);
  const actor = userEvent.setup();
  await fillIn(actor);
  await actor.dblClick(send());
  await screen.findByRole("heading", { name: "Заявка принята" });
  expect(requests.filter((r) => r === "POST /api/applications").length).toBe(1);
  // Another application starts from an empty form, with a new consent.
  await actor.click(screen.getByRole("button", { name: "Заявка на другой курс" }));
  expect((screen.getByLabelText("Почта") as HTMLInputElement).value).toBe("");
  expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(false);
});

test("a course that has been closed meanwhile disappears from the form", async () => {
  at("/apply");
  let courses = COURSES;
  serve({
    "GET /api/applications/courses": () => [200, { items: courses }],
    "POST /api/applications": () => {
      courses = [COURSES[1]!];
      const message = "На этот курс сейчас не записывают. Выберите другой";
      return [404, { error: { code: "course_closed", message, fields: [{ field: "course_id", message }] } }];
    },
  });
  render(<App />);
  const actor = userEvent.setup();
  await fillIn(actor);
  await actor.click(send());
  expect(await screen.findByText(/Выберите другой/)).toBeTruthy();
  await waitFor(() => expect(screen.queryAllByRole("option", { name: "PostgreSQL" }).length).toBe(0));
  // Nothing has to be typed again.
  expect((screen.getByLabelText("Имя и фамилия") as HTMLInputElement).value).toBe("Анна Петрова");
});

test("the form says when there is nothing to choose and when the server is down", async () => {
  at("/apply");
  let answer: ReturnType<Handler> = [502];
  serve({ "GET /api/applications/courses": () => answer });
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("Сервер не ответил");
  answer = [200, { items: [] }];
  await userEvent.setup().click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText(/Сейчас набора нет/)).toBeTruthy();
});

test("an expired session does not offer to leave the page", async () => {
  at("/courses");
  let expired = false;
  serve({
    "GET /api/auth/me": () => [200, TEACHER],
    "GET /api/courses": () => (expired ? guest(undefined, new URLSearchParams(), {}) : [502]),
  });
  render(<App />);
  await screen.findByRole("alert");
  expired = true;
  await userEvent.setup().click(screen.getByRole("button", { name: "Повторить" }));
  await screen.findByText(/Сессия закончилась/);
  expect(screen.queryAllByRole("link", { name: "Оставить заявку на курс" }).length).toBe(0);
});

const APPLICATION: Application = {
  id: "a1", course_title: "PostgreSQL", full_name: "Анна Петрова", email: "anna@demo.example", phone: "+79001234567",
  other_phone: null, created_at: "2026-12-29T09:00:00Z", crm_status: "sent", crm_deal_id: "101", crm_error: null,
};
const SETTINGS = { pipeline_id: null, stage_id: null, responsible_id: null, connected: true };
const page = (...items: Application[]): ReturnType<Handler> =>
  [200, { items, total: items.length, failed: items.filter((a) => a.crm_status === "failed").length }];
const change = (id: string, changes: Partial<Application>) =>
  ({ ...APPLICATION, id, full_name: `Человек ${id}`, crm_deal_id: null, ...changes });

function admin(handlers: Record<string, Handler>) {
  at("/applications");
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/admin/settings/crm": () => [200, SETTINGS],
    ...handlers,
  });
  render(<App />);
}
const row = (name: string) => screen.getByText(name).closest("li")!;

test("every state of an application is explained in plain words", async () => {
  admin({
    "GET /api/admin/applications": () => page(
      APPLICATION,
      change("b", { crm_status: "failed", crm_error: "bad_settings" }),
      change("c", { crm_status: "failed", crm_error: "something_new" }),
      change("d", { crm_status: "not_connected" }),
    ),
  });
  await screen.findByText("Анна Петрова");
  expect(row("Анна Петрова").textContent).toContain("Сделка № 101");
  expect(row("Человек b").textContent).toContain("не нашла воронку, стадию или сотрудника");
  expect(row("Человек c").textContent).toContain("Причина записана в журнале");
  expect(row("Человек d").textContent).toContain("CRM не подключена");
  expect(screen.getByRole("alert").textContent).toBe("Не отправлено в CRM: 2");
  // Only what has failed can be sent again.
  expect(screen.getAllByRole("button", { name: /Отправить ещё раз/ }).length).toBe(2);
});

test("after a retry the page waits for the deal by itself", async () => {
  let state: Partial<Application> = { crm_status: "failed", crm_error: "no_connection" };
  admin({
    "GET /api/admin/applications": () => page(change("a", state)),
    "POST /api/admin/applications/a/retry": () => {
      state = { crm_status: "waiting", crm_error: null };
      return [202, change("a", state)];
    },
  });
  await userEvent.setup().click(await screen.findByRole("button", { name: "Отправить ещё раз: Человек a" }));
  await screen.findByText("Отправляется в CRM");
  state = { crm_status: "sent", crm_deal_id: "102" };
  expect(await screen.findByText("Сделка № 102", {}, { timeout: 4000 })).toBeTruthy();
  const asked = requests.length;
  await new Promise((resolve) => setTimeout(resolve, 2300));
  expect(requests.length).toBe(asked);
}, 10_000);

test("the list is filtered and turned over", async () => {
  const asked: string[] = [];
  admin({
    "GET /api/admin/applications": (_, query) => {
      asked.push(query.toString());
      return [200, { items: [change(query.get("offset")!, {})], total: 21, failed: 0 }];
    },
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Дальше" }));
  await screen.findByText("Человек 20");
  expect(screen.getByText("21–21 из 21")).toBeTruthy();
  await actor.selectOptions(screen.getByLabelText("Показать"), "failed");
  await screen.findByText("Человек 0");
  expect(asked).toEqual(["offset=0&limit=20", "offset=20&limit=20", "status=failed&offset=0&limit=20"]);
});

test("the settings of the CRM are saved, an empty field means the default", async () => {
  const sent: unknown[] = [];
  admin({
    "GET /api/admin/applications": () => page(),
    "GET /api/admin/settings/crm": () => [200, { ...SETTINGS, pipeline_id: 9, connected: false }],
    "PUT /api/admin/settings/crm": (body) => {
      sent.push(body);
      return sent.length === 1 ? refuse("stage_id", "Неверное значение") : [200, { ...(body as object), connected: false }];
    },
  });
  const pipeline = await screen.findByLabelText("Номер воронки");
  expect((pipeline as HTMLInputElement).value).toBe("9");
  expect(screen.getByText(/Битрикс24 не подключён/)).toBeTruthy();
  const actor = userEvent.setup();
  const save = screen.getByRole("button", { name: "Сохранить настройки" });
  await actor.type(screen.getByLabelText("Код стадии"), "a b");
  await actor.click(save);
  expect(await screen.findByText("Неверное значение")).toBeTruthy();
  await actor.clear(screen.getByLabelText("Код стадии"));
  await actor.clear(pipeline);
  await actor.type(screen.getByLabelText("Номер ответственного сотрудника"), "7");
  await actor.click(save);
  await screen.findByText(/Настройки сохранены/);
  expect(sent[1]).toEqual({ pipeline_id: null, stage_id: null, responsible_id: 7 });
});

test("a teacher has no way to the applications", async () => {
  at("/applications");
  serve({ "GET /api/auth/me": () => [200, TEACHER], "GET /api/courses": () => [200, { items: [] }] });
  render(<App />);
  await screen.findByRole("heading", { name: "Мои курсы" });
  expect(window.location.pathname).toBe("/courses");
});

function student(handlers: Record<string, Handler>) {
  at("/courses");
  serve({ "GET /api/auth/me": () => [200, STUDENT], "GET /api/courses": () => [200, { items: [] }], ...handlers });
  render(<App />);
}

test("a student connects Telegram, and the page notices it", async () => {
  let connected = false;
  student({
    "GET /api/me/telegram": () => [200, { available: true, connected }],
    "POST /api/me/telegram/link": () => [200, { url: "https://t.me/demo_bot?start=abc", expires_in: 900 }],
    "DELETE /api/me/telegram": () => {
      connected = false;
      return [204];
    },
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Подключить Telegram" }));
  const link = await screen.findByRole("link", { name: "Открыть Telegram" });
  expect(link.getAttribute("href")).toBe("https://t.me/demo_bot?start=abc");
  connected = true;
  await actor.click(await screen.findByRole("button", { name: "Отключить уведомления" }, { timeout: 4000 }));
  expect(await screen.findByRole("button", { name: "Подключить Telegram" })).toBeTruthy();
}, 10_000);

test("an old link is taken away", async () => {
  student({
    "GET /api/me/telegram": () => [200, { available: true, connected: false }],
    "POST /api/me/telegram/link": () => [200, { url: "https://t.me/demo_bot?start=abc", expires_in: 1 }],
  });
  await userEvent.setup().click(await screen.findByRole("button", { name: "Подключить Telegram" }));
  await screen.findByRole("link", { name: "Открыть Telegram" });
  await screen.findByRole("button", { name: "Подключить Telegram" }, { timeout: 4000 });
}, 10_000);

for (const [name, answer] of [
  ["without a bot", [200, { available: false, connected: false }]],
  ["when its state does not load", [502]],
] as [string, ReturnType<Handler>][]) {
  test(`${name} the courses page says nothing about Telegram`, async () => {
    student({ "GET /api/me/telegram": () => answer });
    const main = within(await screen.findByRole("main"));
    await main.findByText(/Курсов пока нет/);
    await waitFor(() => expect(requests).toContain("GET /api/me/telegram"));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(main.queryAllByText(/Telegram/).length).toBe(0);
    expect(main.queryAllByRole("alert").length).toBe(0);
  });
}

test("a slow network does not hide that Telegram is connected", async () => {
  let connected = false;
  student({
    "GET /api/me/telegram": () => [200, { available: true, connected }],
    "POST /api/me/telegram/link": () => [200, { url: "https://t.me/demo_bot?start=abc", expires_in: 900 }],
  });
  await userEvent.setup().click(await screen.findByRole("button", { name: "Подключить Telegram" }));
  await screen.findByRole("link", { name: "Открыть Telegram" });
  connected = true;
  const fast = globalThis.fetch;
  // Longer than the pause between two questions.
  globalThis.fetch = (async (...args: Parameters<typeof fetch>) => {
    await Bun.sleep(2300);
    return fast(...args);
  }) as typeof fetch;
  await screen.findByRole("button", { name: "Отключить уведомления" }, { timeout: 6000 });
}, 9000);

test("another phone in a repeated application is shown", async () => {
  admin({ "GET /api/admin/applications": () => page({ ...APPLICATION, other_phone: "+79007654321" }) });
  const phone = await screen.findByRole("link", { name: "+79007654321" });
  expect(phone.closest("p")!.textContent).toBe("В повторной заявке: +79007654321");
});
