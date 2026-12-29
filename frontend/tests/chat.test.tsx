import { expect, test } from "bun:test";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnswerEvent, Citation, Handoff, Message } from "../src/api.ts";
import { App } from "../src/app.tsx";
import { at, type Handler, requests, serve, STUDENT, TEACHER } from "./server.ts";

const COURSE = { id: "c1", title: "Базы данных", description: "", is_published: true, is_demo: true, lessons: [] };
const SOURCE: Citation = {
  marker: 1, lesson_id: "l1", lesson_title: "Индексы", quote: "Индекс ускоряет поиск.",
  heading_path: ["Конспект", "B-tree"], page_from: 3, page_to: 4,
};
const META: AnswerEvent = { name: "meta", data: { question_id: "q1", answer_id: "a1" } };
const MESSAGE: Message = {
  id: "q1", author: "student", status: "complete", content: "Зачем индекс?", reply_to_id: null,
  created_at: "2026-12-29T10:00:00Z", citations: [], handoff: null,
};
const encode = (...events: AnswerEvent[]) =>
  events.map(({ name, data }) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join("");

/** An answer that arrives when the test says so. */
function slowAnswer() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const stream = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) });
  return {
    stream,
    send: (text: string) => act(async () => controller.enqueue(new TextEncoder().encode(text))),
    end: () => act(async () => controller.close()),
    fail: () => act(async () => controller.error(new Error("connection lost"))),
  };
}

function open(answer: Handler, more: Record<string, Handler> = {}, path = "/courses/c1/chat") {
  at(path);
  serve({
    "GET /api/auth/me": () => [200, STUDENT],
    "GET /api/courses/c1": () => [200, COURSE],
    "GET /api/courses/c1/threads": () => [200, { items: [] }],
    "POST /api/courses/c1/threads": () => [201, { id: "t1", course_id: "c1", created_at: "", title: "" }],
    "POST /api/threads/t1/messages": answer,
    ...more,
  });
  render(<App />);
}

async function ask(text: string) {
  const user = userEvent.setup();
  await user.type(await screen.findByRole("textbox"), `${text}{Enter}`);
  return user;
}

test("an answer grows piece by piece and ends with numbered sources", async () => {
  const answer = slowAnswer();
  const sent: unknown[] = [];
  open((body) => (sent.push(body), [200, answer.stream]));
  const user = await ask("Зачем индекс?");
  await answer.send(encode(META));
  expect(screen.getByText("Ищет в материалах курса…")).toBeTruthy();
  // Pieces do not respect the borders of events.
  const text = encode({ name: "delta", data: { text: "Он ускоряет " } }, { name: "delta", data: { text: "поиск [1]." } });
  await answer.send(text.slice(0, 30));
  await answer.send(text.slice(30));
  expect(document.querySelector(".prose")?.textContent).toBe("Он ускоряет поиск1.");
  expect(screen.getByText("Пишет и сверяет с материалами…")).toBeTruthy();
  // The number is not a link yet: there is nothing to show.
  expect(screen.queryByRole("button", { name: "Источник 1" })).toBeNull();

  await answer.send(encode({ name: "citation", data: SOURCE }, { name: "done", data: { text: "Он ускоряет поиск [1]." } }));
  await answer.end();
  expect(screen.getByText("Индексы: B-tree, стр. 3-4")).toBeTruthy();
  const details = document.querySelector<HTMLDetailsElement>(".sources details")!;
  expect(details.open).toBe(false);
  await user.click(screen.getByRole("button", { name: "Источник 1" }));
  expect(details.open).toBe(true);
  expect(within(details).getByRole("link", { name: "Открыть урок" }).getAttribute("href")).toBe("/lessons/l1");
  expect(sent).toEqual([{ text: "Зачем индекс?", client_message_id: expect.any(String) }]);
  expect(window.location.search).toBe("?thread=t1");
});

test("the second question goes to the same conversation", async () => {
  let n = 0;
  open(() => {
    n += 1;
    const meta: AnswerEvent = { name: "meta", data: { question_id: `q${n}`, answer_id: `a${n}` } };
    return [200, encode(meta, { name: "done", data: { text: "Да." } })];
  });
  await ask("Первый");
  await screen.findByText("Да.");
  await ask("Второй");
  await waitFor(() => expect(requests.filter((r) => r === "POST /api/threads/t1/messages").length).toBe(2));
  expect(requests.filter((r) => r === "POST /api/courses/c1/threads").length).toBe(1);
  // The address has changed on the way, and that must not have reloaded the conversation.
  expect(requests).not.toContain("GET /api/threads/t1");
});

test("a refusal says that the teacher has the question", async () => {
  open(() => [200, encode(META, { name: "refusal", data: { reason: "no_answer", text: "Ответа нет." } })]);
  await ask("Как варить борщ?");
  expect(await screen.findByText("Ответа нет.")).toBeTruthy();
  // The refusal itself says so, a second line about the same would be noise.
  expect(screen.queryByText("Вопрос у преподавателя, ответа пока нет")).toBeNull();
  expect(screen.queryByRole("button", { name: "Спросить преподавателя" })).toBeNull();
});

test("a broken connection never leaves half of an answer", async () => {
  const answer = slowAnswer();
  open(() => [200, answer.stream], { "POST /api/messages/q1/handoff": () => [204] });
  const user = await ask("Зачем индекс?");
  await answer.send(encode(META, { name: "delta", data: { text: "Он ускоряет" } }));
  await answer.fail();
  expect(await screen.findByText("Ответ прервался.")).toBeTruthy();
  expect(screen.queryByText("Он ускоряет")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Спросить преподавателя" }));
  expect(await screen.findByText("Вопрос у преподавателя, ответа пока нет")).toBeTruthy();
});

test("a question that was not accepted stays in the field", async () => {
  open(() => [429, { error: { code: "too_many_requests", message: "Слишком много вопросов" } }]);
  await ask("Длинный вопрос");
  expect((await screen.findByRole("alert")).textContent).toBe("Слишком много вопросов");
  expect(screen.getByRole<HTMLTextAreaElement>("textbox").value).toBe("Длинный вопрос");
});

test("the button does not send an empty question or a second one during an answer", async () => {
  const answer = slowAnswer();
  open(() => [200, answer.stream]);
  await ask("   ");
  expect(requests).not.toContain("POST /api/courses/c1/threads");
  await ask("Первый");
  await answer.send(encode(META));
  const user = await ask("Второй");
  await user.click(screen.getByRole("button", { name: "Куратор отвечает…" }));
  expect(requests.filter((r) => r === "POST /api/threads/t1/messages").length).toBe(1);
  expect(screen.getByRole<HTMLTextAreaElement>("textbox").value).toBe("Второй");
});

test("an old conversation opens by its address with the teacher's answer", async () => {
  const messages: Message[] = [
    { ...MESSAGE, handoff: "answered" },
    { ...MESSAGE, id: "a1", author: "assistant", status: "refused", content: "Ответа нет.", reply_to_id: "q1" },
    { ...MESSAGE, id: "a2", author: "teacher", content: "Для **скорости**", reply_to_id: "q1" },
  ];
  open(() => [500], { "GET /api/threads/t7": () => [200, { id: "t7", messages }] }, "/courses/c1/chat?thread=t7");
  expect(await screen.findByText("Ответ преподавателя")).toBeTruthy();
  expect(screen.getByText("скорости").tagName).toBe("STRONG");
});

const HANDOFF: Handoff = {
  id: "h1", status: "open", reason: "no_answer", created_at: "2026-12-29T10:00:00Z", course_id: "c1",
  course_title: "Базы данных", student_name: "Демо Ученик", question: "Зачем индекс?", curator_answer: null, teacher_answer: null,
};

test("a teacher answers a question, and it leaves the list", async () => {
  at("/questions");
  let items = [HANDOFF];
  const sent: unknown[] = [];
  serve({
    "GET /api/auth/me": () => [200, TEACHER],
    "GET /api/handoffs": () => [200, { items, open: items.length }],
    "POST /api/handoffs/h1/answer": (body) => (sent.push(body), items = [], [204]),
  });
  render(<App />);
  const user = userEvent.setup();
  expect(await screen.findByText("В материалах есть близкая тема, но нет ответа.")).toBeTruthy();
  await user.type(screen.getByLabelText("Ответ ученику"), "Для скорости");
  await user.click(screen.getByRole("button", { name: "Ответить" }));
  expect(await screen.findByText(/Новых вопросов нет/)).toBeTruthy();
  expect(sent).toEqual([{ text: "Для скорости" }]);
});

test("a failed answer of a teacher keeps the text", async () => {
  at("/questions");
  serve({
    "GET /api/auth/me": () => [200, TEACHER],
    "GET /api/handoffs": () => [200, { items: [HANDOFF], open: 1 }],
    "POST /api/handoffs/h1/answer": () => [409, { error: { code: "already_closed", message: "На этот вопрос уже ответили" } }],
  });
  render(<App />);
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Ответ ученику"), "Долгий ответ");
  await user.click(screen.getByRole("button", { name: "Ответить" }));
  expect((await screen.findByRole("alert")).textContent).toBe("На этот вопрос уже ответили");
  expect(screen.getByLabelText<HTMLTextAreaElement>("Ответ ученику").value).toBe("Долгий ответ");
});

test("a number in a code example is not a link to a source", async () => {
  const text = "Берём `names[1]` из списка [1].\n\n```\nrow[1]\n```";
  open(() => [200, encode(META, { name: "citation", data: SOURCE }, { name: "done", data: { text } })]);
  await ask("Как взять имя?");
  expect(await screen.findByText("names[1]")).toBeTruthy();
  expect(screen.getByText("row[1]")).toBeTruthy();
  expect(screen.getAllByRole("button", { name: "Источник 1" }).length).toBe(1);
});
