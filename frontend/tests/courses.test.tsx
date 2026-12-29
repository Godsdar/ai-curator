import { expect, test } from "bun:test";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { CourseDetails, Lesson, Material } from "../src/api.ts";
import { App } from "../src/app.tsx";
import { ADMIN, at, type Handler, NOT_FOUND, requests, serve, STUDENT, TEACHER } from "./server.ts";

const COURSE: CourseDetails = {
  id: "c1", title: "Базы данных", description: "Описание", is_published: true, is_demo: true,
  lessons: [
    { id: "l1", position: 1, title: "Индексы", is_published: true, completed: true },
    { id: "l2", position: 2, title: "Транзакции", is_published: false, completed: false },
  ],
};
const LESSON: Lesson = {
  id: "l1", position: 1, title: "Индексы", is_published: true, completed: false,
  course_id: "c1", course_title: "Базы данных", body_md: "",
};
const FILE: Material = {
  id: "m1", original_name: "урок.pdf", kind: "pdf", size_bytes: 11338,
  status: "queued", error_code: null, chunk_count: 0,
};
const me = (user: object): Handler => () => [200, user];
const files = (...items: Partial<Material>[]): Handler => () => [200, { items: items.map((m) => ({ ...FILE, ...m })) }];

const noHomework = { "GET /api/lessons/l1/assignments": (() => [200, { items: [] }]) as Handler };

function openLesson(materials: Handler, more: Record<string, Handler> = {}) {
  at("/lessons/l1");
  serve({
    "GET /api/auth/me": me(TEACHER),
    "GET /api/lessons/l1": () => [200, LESSON],
    "GET /api/lessons/l1/materials": materials,
    ...noHomework,
    ...more,
  });
  render(<App />);
}

test("a student sees progress and has no editing controls", async () => {
  at("/courses/c1");
  serve({ "GET /api/auth/me": me(STUDENT), "GET /api/courses/c1": () => [200, COURSE] });
  render(<App />);
  expect(await screen.findByText("Пройдено 1 из 2")).toBeTruthy();
  expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["1ИндексыПройден", "2ТранзакцииЧерновик"]);
  expect(screen.queryAllByRole("textbox").length).toBe(0);
});

test("someone else's course looks like a missing page", async () => {
  at("/courses/c9");
  serve({ "GET /api/auth/me": me(STUDENT), "GET /api/courses/c9": NOT_FOUND });
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Страница не найдена" })).toBeTruthy();
});

test("HTML and dangerous links in a lesson stay harmless", async () => {
  at("/lessons/l1");
  const body_md = '<img src=x onerror="alert(1)">\n\n[нажми](javascript:alert(1))\n\n| a | b |\n|---|---|\n| 1 | 2 |';
  serve({ "GET /api/auth/me": me(STUDENT), "GET /api/lessons/l1": () => [200, { ...LESSON, body_md }], ...noHomework });
  render(<App />);
  expect((await screen.findByText("нажми")).getAttribute("href")).toBe("");
  expect(document.querySelectorAll(".prose img").length).toBe(0);
  expect(document.querySelector(".prose")?.textContent).toContain("onerror");
  expect(screen.getAllByRole("cell").length).toBe(2);
});

test("a student marks a lesson as done", async () => {
  at("/lessons/l1");
  const sent: unknown[] = [];
  serve({
    "GET /api/auth/me": me(STUDENT),
    "GET /api/lessons/l1": () => [200, LESSON],
    "PUT /api/lessons/l1/progress": (body) => (sent.push(body), [204]),
    ...noHomework,
  });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("button", { name: "Отметить пройденным" }));
  expect(await screen.findByText("Урок пройден")).toBeTruthy();
  expect(sent).toEqual([{ completed: true }]);
});

test("a file is sent as it is, and its status is followed to the end", async () => {
  let step = 0;
  const statuses: Partial<Material>[][] = [[], [{}], [{ status: "processing" }], [{ status: "ready", chunk_count: 7 }]];
  let sent: RequestInit = {};
  openLesson(() => [200, { items: statuses[Math.min(step++, 3)]!.map((m) => ({ ...FILE, ...m })) }], {
    "POST /api/lessons/l1/materials": (_, __, init) => ((sent = init), [202, FILE]),
  });
  const file = new File(["%PDF-1.7"], "урок 1; копия.pdf");
  await userEvent.setup().upload(await screen.findByLabelText("Загрузить файлы"), file);
  expect(await screen.findByText("В очереди")).toBeTruthy();
  expect(new Headers(sent.headers).get("Content-Disposition"))
    .toBe(`attachment; filename*=UTF-8''${encodeURIComponent("урок 1; копия.pdf")}`);
  expect(sent.body === file).toBe(true);
  expect(await screen.findByText("Обрабатывается", {}, { timeout: 3000 })).toBeTruthy();
  expect(await screen.findByText("Готово, фрагментов: 7", {}, { timeout: 3000 })).toBeTruthy();
  // Nothing is unfinished any more, so the page stops asking.
  const asked = requests.length;
  await new Promise((resolve) => setTimeout(resolve, 1800));
  expect(requests.length).toBe(asked);
}, 10_000);

test("each refused file has its own reason, and the others are still sent", async () => {
  openLesson(files(), {
    "POST /api/lessons/l1/materials": (_, __, init) =>
      (init.body as File).name === "b.md"
        ? [409, { error: { code: "duplicate_file", message: "Этот файл уже есть в уроке" } }]
        : [202, FILE],
  });
  const big = new File([new Uint8Array(20 * 1024 * 1024 + 1)], "a.pdf");
  const input = await screen.findByLabelText("Загрузить файлы");
  await userEvent.setup().upload(input, [big, new File(["b"], "b.md"), new File(["c"], "c.md")]);
  await waitFor(() => expect(screen.getAllByRole("alert").map((a) => a.textContent)).toEqual([
    "a.pdf: Файл больше 20 МБ", "b.md: Этот файл уже есть в уроке",
  ]));
  expect(requests.filter((r) => r.startsWith("POST")).length).toBe(2);
});

test("retry is offered only when it can help", async () => {
  openLesson(files(
    { id: "m1", original_name: "скан.pdf", status: "failed", error_code: "no_text" },
    { id: "m2", original_name: "сбой.pdf", status: "failed", error_code: "retries_exhausted" },
  ));
  expect(await screen.findByText(/это скан/)).toBeTruthy();
  expect(screen.getAllByRole("button", { name: /^Повторить/ }).map((b) => b.getAttribute("aria-label"))).toEqual(["Повторить: сбой.pdf"]);
});

test("a file is deleted only after a second click", async () => {
  let deleted = false;
  openLesson(() => [200, { items: deleted ? [] : [{ ...FILE, status: "ready" }] }], {
    "DELETE /api/materials/m1": () => ((deleted = true), [204]),
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Удалить: урок.pdf" }));
  expect(deleted).toBe(false);
  await actor.click(screen.getByRole("button", { name: "Удалить навсегда: урок.pdf" }));
  await waitFor(() => expect(screen.queryAllByText("урок.pdf").length).toBe(0));
});

test("extracted text is shown as text", async () => {
  const chunk = { ordinal: 1, text: "<b>Индекс</b>", heading_path: ["Глава", "Раздел"], page_from: 2, page_to: 3 };
  openLesson(files({ status: "ready", chunk_count: 60 }), {
    "GET /api/materials/m1": () => [200, { ...FILE, chunks: [chunk] }],
  });
  await userEvent.setup().click(await screen.findByRole("button", { name: "Извлечённый текст: урок.pdf" }));
  expect(await screen.findByText("<b>Индекс</b>")).toBeTruthy();
  expect(screen.getByText("Фрагмент 1, стр. 2–3, Глава / Раздел")).toBeTruthy();
  expect(screen.getByText("Показаны первые 1 из 60")).toBeTruthy();
});

test("an administrator finds a person and adds them to the course", async () => {
  at("/courses/c1");
  const students = [{ id: "7", full_name: "Уже Записан", email: "old@demo.example" }];
  const queries: string[] = [];
  serve({
    "GET /api/auth/me": me(ADMIN),
    "GET /api/courses/c1": () => [200, COURSE],
    "GET /api/courses/c1/people": () => [200, { teachers: [], students: [...students] }],
    "GET /api/admin/users": (_, query) => {
      queries.push(query.toString());
      return [200, { items: [students[0], STUDENT], total: 2 }];
    },
    "PUT /api/courses/c1/students/2": () => (students.push(STUDENT), [204]),
  });
  render(<App />);
  const actor = userEvent.setup();
  const search = await screen.findByRole("search", { name: "Найти ученика" });
  await actor.type(within(search).getByLabelText("Найти ученика"), "демо");
  await actor.click(within(search).getByRole("button", { name: "Найти" }));
  expect((await screen.findAllByText("Уже в курсе")).length).toBe(1);
  await actor.click(screen.getByRole("button", { name: "Добавить: Демо Ученик" }));
  expect(await screen.findByRole("button", { name: "Убрать: Демо Ученик" })).toBeTruthy();
  expect(new URLSearchParams(queries[0]).get("q")).toBe("демо");
  expect(new URLSearchParams(queries[0]).get("role")).toBe("student");
});

test("a new course opens as a draft", async () => {
  at("/courses");
  serve({
    "GET /api/auth/me": me(ADMIN),
    "GET /api/courses": () => [200, { items: [] }],
    "POST /api/courses": (body) => [201, { ...COURSE, ...(body as object) }],
    "GET /api/courses/c1": () => [200, { ...COURSE, title: "Новый", is_published: false, lessons: [] }],
    "GET /api/courses/c1/people": () => [200, { teachers: [], students: [] }],
  });
  render(<App />);
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Название"), "Новый");
  await actor.click(screen.getByRole("button", { name: "Создать курс" }));
  expect(await screen.findByRole("heading", { name: "Новый" })).toBeTruthy();
  expect(window.location.pathname).toBe("/courses/c1");
  expect(screen.getByRole("button", { name: "Опубликовать" })).toBeTruthy();
});

test("publishing also sends the text that is not saved yet, and only what is new", async () => {
  const sent: unknown[] = [];
  openLesson(files(), {
    "GET /api/lessons/l1": () => [200, { ...LESSON, is_published: false }],
    "PATCH /api/lessons/l1": (body) => (sent.push(body), [200, { ...LESSON, ...(body as object) }]),
  });
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Текст"), "Новый текст");
  await actor.click(screen.getByRole("button", { name: "Опубликовать" }));
  expect(await screen.findByText("Урок сохранён и опубликован")).toBeTruthy();
  await actor.click(screen.getByRole("button", { name: "Сохранить" }));
  expect(await screen.findByText("Урок сохранён")).toBeTruthy();
  // The second time nothing is new. Old values would undo what a colleague has changed meanwhile.
  expect(sent).toEqual([{ body_md: "Новый текст", is_published: true }, {}]);
});
