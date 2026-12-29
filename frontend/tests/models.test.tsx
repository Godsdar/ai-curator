import { expect, test } from "bun:test";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { LlmModel, LlmSettings } from "../src/api.ts";
import { App } from "../src/app.tsx";
import { ADMIN, at, type Handler, requests, serve, TEACHER } from "./server.ts";

const URL = "/api/admin/settings/llm";
const LOCAL: LlmModel = {
  provider: "ollama", model: "gemma4:12b-it-qat", is_external: false, input_price: null, output_price: null,
};
const OPUS: LlmModel = {
  provider: "anthropic", model: "claude-opus-5-6", is_external: true, input_price: "4", output_price: "20",
};
const WITH_KEY: LlmSettings = {
  current: LOCAL, available: [OPUS, LOCAL], missing: null, has_key: true, spent_today_usd: "0.012345", daily_limit_usd: 5,
};

function open(settings: Partial<LlmSettings> = {}, more: Record<string, Handler> = {}) {
  at("/models");
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    [`GET ${URL}`]: () => [200, { ...WITH_KEY, ...settings }],
    ...more,
  });
  render(<App />);
}

const select = () => screen.findByLabelText<HTMLSelectElement>("Кто отвечает ученикам");
/** Before the answer to the first click: the fake server is faster than any finger. */
const twice = (name: string) => act(() => {
  const button = screen.getByRole("button", { name });
  button.click();
  button.click();
});
const count = (request: string) => requests.filter((r) => r === request).length;

test("the page tells that an external model gets the texts before it is saved", async () => {
  open();
  expect((await select()).value).toBe(LOCAL.model);
  expect(screen.getByText("Тексты остаются в школе.")).toBeTruthy();

  await userEvent.selectOptions(await select(), OPUS.model);
  expect(screen.getByText("Тексты уходят из школы.")).toBeTruthy();
  const place = document.querySelector("#model-place")!.textContent;
  expect(place).toContain("отправляются в Anthropic");
  expect(place).toContain("заменяются метками");
  expect(place).toContain("Имена других людей система не узнаёт");
  expect(place).toContain("запроса стоит $4, миллион токенов ответа $20");
  expect(count(`PUT ${URL}`)).toBe(0);
});

test("a choice is saved once, even after a double click", async () => {
  let sent: unknown;
  open({}, {
    [`PUT ${URL}`]: (body) => {
      sent = body;
      return [200, { ...WITH_KEY, current: OPUS }];
    },
  });
  await userEvent.selectOptions(await select(), OPUS.model);
  twice("Сохранить выбор");
  expect(await screen.findByText(`Сохранено. Теперь отвечает ${OPUS.model}`)).toBeTruthy();
  expect(sent).toEqual({ provider: "anthropic", model: OPUS.model });
  expect(count(`PUT ${URL}`)).toBe(1);
  expect(screen.getByText(new RegExp(`Короткий запрос к модели ${OPUS.model}`))).toBeTruthy();
});

test("a refused choice stays in the form with the reason", async () => {
  const message = "Этой модели нет в списке доступных";
  open({}, { [`PUT ${URL}`]: () => [422, { error: { code: "unknown_model", message } }] });
  await userEvent.selectOptions(await select(), OPUS.model);
  await userEvent.click(screen.getByRole("button", { name: "Сохранить выбор" }));
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect((await select()).value).toBe(OPUS.model);
});

test("the administrator sees that another model answers instead of the chosen one", async () => {
  open({ missing: OPUS.model, available: [LOCAL], has_key: false });
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain(`Выбранная модель ${OPUS.model} сейчас недоступна, вместо неё отвечает ${LOCAL.model}`);
  expect(screen.getByText("Не задан, поэтому внешних моделей в списке нет")).toBeTruthy();
});

test("money is shown with its limit", async () => {
  open();
  await select();
  expect(document.querySelector(".facts dd")!.textContent).toBe("$0,0123 из $5");
});

test("a check shows the answer time or the reason of a failure", async () => {
  const results = [
    { model: LOCAL.model, ok: false, latency_ms: 3, message: "Нет связи с моделью" },
    { model: LOCAL.model, ok: true, latency_ms: 1240, message: "Модель отвечает" },
  ];
  open({}, { [`POST ${URL}/check`]: () => [200, results.shift()] });
  await select();
  twice("Проверить");
  expect((await screen.findByRole("alert")).textContent).toBe("Нет связи с моделью");
  expect(count(`POST ${URL}/check`)).toBe(1);

  await userEvent.click(screen.getByRole("button", { name: "Проверить" }));
  expect(await screen.findByText(`Модель отвечает: ${LOCAL.model}, 1,2 с`)).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("the result of a check disappears when another model is saved", async () => {
  open({}, {
    [`POST ${URL}/check`]: () => [200, { model: LOCAL.model, ok: true, latency_ms: 100, message: "Модель отвечает" }],
    [`PUT ${URL}`]: () => [200, { ...WITH_KEY, current: OPUS }],
  });
  await select();
  await userEvent.click(screen.getByRole("button", { name: "Проверить" }));
  await screen.findByText(/^Модель отвечает/);
  await userEvent.selectOptions(await select(), OPUS.model);
  await userEvent.click(screen.getByRole("button", { name: "Сохранить выбор" }));
  await waitFor(() => expect(screen.queryByText(/^Модель отвечает/)).toBeNull());
});

test("a teacher has no page about models", async () => {
  at("/models");
  serve({ "GET /api/auth/me": () => [200, TEACHER], "GET /api/courses": () => [200, { items: [] }] });
  render(<App />);
  await waitFor(() => expect(window.location.pathname).toBe("/courses"));
  expect(screen.queryByRole("link", { name: "Модели" })).toBeNull();
});
