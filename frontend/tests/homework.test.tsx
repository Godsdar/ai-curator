import { expect, test } from "bun:test";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Assignment, Lesson, QueueItem, Result, Review, Submission } from "../src/api.ts";
import { App } from "../src/app.tsx";
import { findQuote } from "../src/pages/review.tsx";
import { at, type Handler, requests, serve, STUDENT, TEACHER } from "./server.ts";

const LESSON: Lesson = {
  id: "l1", position: 1, title: "Индексы", is_published: true, completed: false,
  course_id: "c1", course_title: "Базы данных", body_md: "",
};
const TASK: Assignment = {
  id: "a1", title: "Выбор индекса", instructions_md: "Опишите **индекс**.", due_at: null, max_attempts: 2,
  is_published: true, criteria_locked: false,
  criteria: [
    { id: "k1", title: "Польза", description: "Ускоряет поиск", max_score: 5 },
    { id: "k2", title: "Цена", description: "Занимает место", max_score: 3 },
  ],
};
const SENT: Submission = { id: "s1", attempt_no: 1, submitted_at: "2026-12-29T09:00:00Z", status: "under_review" };
const RESULT: Result = {
  summary: "Хорошая работа", published_at: "2026-12-29T10:00:00Z", total: 6, max_total: 8,
  items: [
    { title: "Польза", max_score: 5, score: 4, quote: "Индекс ускоряет", comment: "Верно <b>всё</b>" },
    { title: "Цена", max_score: 3, score: 2, quote: "", comment: "Мало" },
  ],
};
const WORK = "Индекс ускоряет\nпоиск. Он занимает место.";
const QUEUED: QueueItem = {
  submission_id: "s1", course_title: "Базы данных", lesson_title: "Индексы", assignment_title: "Выбор индекса",
  student_name: "Демо Ученик", attempt_no: 1, submitted_at: "2026-12-29T09:00:00Z", due_at: null, status: "draft_ready",
};
const REVIEW: Review = {
  ...QUEUED, text: WORK, instructions_md: "Опишите индекс.", criteria: TASK.criteria, result: null,
  draft: {
    id: "d1", injection_suspected: false,
    items: [
      { criterion_id: "k1", score: 4, quote: "Индекс ускоряет поиск.", quote_found: true, comment: "Верно" },
      { criterion_id: "k2", score: 1, quote: "Индекс бесплатный", quote_found: false, comment: "Не раскрыто" },
    ],
  },
};
const BROKEN: Handler = () => [503, { error: { code: "unavailable", message: "Сервер временно недоступен" } }];

function openTask(task: Partial<Assignment & { submissions: Submission[] }>, more: Record<string, Handler> = {}) {
  at("/lessons/l1");
  serve({
    "GET /api/auth/me": () => [200, STUDENT],
    "GET /api/lessons/l1": () => [200, LESSON],
    "GET /api/lessons/l1/assignments": () => [200, { items: [TASK] }],
    "GET /api/assignments/a1": () => [200, { ...TASK, submissions: [], ...task }],
    ...more,
  });
  render(<App />);
}

function openReview(review: Handler, more: Record<string, Handler> = {}) {
  at("/reviews/s1");
  serve({ "GET /api/auth/me": () => [200, TEACHER], "GET /api/reviews/s1": review, ...more });
  render(<App />);
}

const input = (label: string | RegExp, index = 0) => screen.getAllByLabelText<HTMLInputElement>(label)[index]!;

test("a failed sending keeps the text, a successful one shows that the work is under review", async () => {
  const sent: unknown[] = [];
  let isDown = true;
  openTask({}, {
    "POST /api/assignments/a1/submissions": (body, ...rest) =>
      (sent.push(body), isDown ? BROKEN(body, ...rest) : [201, SENT]),
    "GET /api/me/submissions/s1": () => [200, { ...SENT, text: WORK, result: null }],
  });
  const actor = userEvent.setup();
  await actor.type(await screen.findByLabelText("Ваша работа"), "Мой ответ");
  await actor.click(screen.getByRole("button", { name: "Отправить на проверку" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Сервер временно недоступен");
  expect(input("Ваша работа").value).toBe("Мой ответ");

  isDown = false;
  await actor.dblClick(screen.getByRole("button", { name: "Отправить на проверку" }));
  expect(await screen.findByText("На проверке")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Отправить на проверку" })).toBeNull();
  expect(sent).toEqual([{ text: "Мой ответ" }, { text: "Мой ответ" }]);
});

test("a student sees the published result and starts the next attempt from the old text", async () => {
  openTask({ submissions: [{ ...SENT, status: "reviewed" }] }, {
    "GET /api/me/submissions/s1": () => [200, { ...SENT, status: "reviewed", text: WORK, result: RESULT }],
  });
  expect(await screen.findByText("Итого: 6 из 8")).toBeTruthy();
  expect(screen.getByText("Хорошая работа")).toBeTruthy();
  // The comment is text, not HTML.
  expect(screen.getByText("Верно <b>всё</b>")).toBeTruthy();
  expect(document.querySelectorAll("blockquote").length).toBe(1);
  await userEvent.setup().click(screen.getByRole("button", { name: "Сдать ещё раз" }));
  expect(input("Ваша работа, попытка 2").value).toBe(WORK);
});

test("after the last attempt there is no form, and the earlier attempt can be opened", async () => {
  const reviewed: Submission = { ...SENT, id: "s2", attempt_no: 2, status: "reviewed" };
  openTask({ submissions: [reviewed, { ...SENT, status: "reviewed" }] }, {
    "GET /api/me/submissions/s2": () => [200, { ...reviewed, text: WORK, result: RESULT }],
  });
  expect(await screen.findByText("Итого: 6 из 8")).toBeTruthy();
  expect(screen.queryAllByRole("button", { name: "Сдать ещё раз" }).length).toBe(0);
  // The earlier attempt is loaded only when it is opened.
  expect(screen.getByText("Попытка 1")).toBeTruthy();
  expect(requests).not.toContain("GET /api/me/submissions/s1");
});

test("a closed assignment shows the result and takes no new works", async () => {
  openTask({ submissions: [{ ...SENT, status: "reviewed" }], is_published: false }, {
    "GET /api/me/submissions/s1": () => [200, { ...SENT, status: "reviewed", text: WORK, result: RESULT }],
  });
  expect(await screen.findByText("Итого: 6 из 8")).toBeTruthy();
  expect(screen.getByText("Задание закрыто, новые работы не принимаются.")).toBeTruthy();
  expect(screen.queryAllByRole("button", { name: "Сдать ещё раз" }).length).toBe(0);
});

function openEditing(items: Assignment[], more: Record<string, Handler> = {}) {
  at("/lessons/l1");
  serve({
    "GET /api/auth/me": () => [200, TEACHER],
    "GET /api/lessons/l1": () => [200, LESSON],
    "GET /api/lessons/l1/materials": () => [200, { items: [] }],
    "GET /api/lessons/l1/assignments": () => [200, { items }],
    ...more,
  });
  render(<App />);
}

test("a teacher writes an assignment with criteria and publishes it in one step", async () => {
  const sent: unknown[] = [];
  openEditing([], {
    "POST /api/lessons/l1/assignments": (body) => (sent.push(body), [201, TASK]),
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Добавить задание" }));
  await actor.type(input("Название задания"), "Новое");
  await actor.type(input("Условие"), "Сделайте");
  await actor.type(input("Что оцениваем"), "Лишний");
  await actor.click(screen.getByRole("button", { name: "Добавить критерий" }));
  await actor.type(input("Что оцениваем", 1), "Польза");
  await actor.type(input("За что ставить баллы", 1), "Назвал");
  await actor.clear(input("Наибольший балл", 1));
  await actor.type(input("Наибольший балл", 1), "7");
  await actor.click(screen.getByRole("button", { name: "Убрать критерий 1" }));
  await actor.type(input("Срок сдачи"), "2027-01-10T18:00");
  const form = input("Название задания").closest("form")!;
  await actor.click(within(form).getByRole("button", { name: "Опубликовать" }));
  await waitFor(() => expect(sent).toEqual([{
    title: "Новое", instructions_md: "Сделайте", max_attempts: 2, is_published: true,
    due_at: new Date("2027-01-10T18:00").toISOString(),
    criteria: [{ title: "Польза", description: "Назвал", max_score: 7 }],
  }]));
  expect(await screen.findByText("Опубликовано, критериев: 2, всего баллов: 8")).toBeTruthy();
});

test("an error is shown at its criterion, and the text stays", async () => {
  openEditing([TASK], {
    "PATCH /api/assignments/a1": () => [422, { error: {
      code: "validation_error", message: "Проверьте", fields: [{ field: "criteria.1.title", message: "Не длиннее 200 символов" }],
    } }],
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Изменить: Выбор индекса" }));
  await actor.type(input("Что оцениваем", 1), " и место");
  const form = input("Название задания").closest("form")!;
  await actor.click(within(form).getByRole("button", { name: "Сохранить" }));
  expect(await screen.findByText("Не длиннее 200 символов")).toBeTruthy();
  expect(input("Что оцениваем", 1).getAttribute("aria-invalid")).toBe("true");
  expect(input("Что оцениваем", 1).value).toBe("Цена и место");
  // Folding the row does not lose it either.
  await actor.click(screen.getByRole("button", { name: "Изменить: Выбор индекса" }));
  await actor.click(screen.getByRole("button", { name: "Изменить: Выбор индекса" }));
  expect(input("Что оцениваем", 1).value).toBe("Цена и место");
});

test("a page opened yesterday does not undo the work of a colleague", async () => {
  const sent: unknown[] = [];
  // Here it is still a draft. Meanwhile it was published with a deadline and another criterion.
  const now = { ...TASK, due_at: "2027-01-10T13:00:00Z", criteria: [TASK.criteria[0]!] };
  openEditing([{ ...TASK, is_published: false }], {
    "PATCH /api/assignments/a1": (body) => (sent.push(body), [200, { ...now, ...(body as object) }]),
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Изменить: Выбор индекса" }));
  await actor.type(input("Название задания"), "!");
  const save = () => within(input("Название задания").closest("form")!).getByRole("button", { name: "Сохранить" });
  await actor.click(save());
  expect(await screen.findByText("Задание сохранено")).toBeTruthy();
  expect(screen.getByText(/^Опубликовано, критериев: 1/)).toBeTruthy();
  // The fields that were not touched show the new values now, so they are not sent either.
  expect(screen.getAllByLabelText("Что оцениваем").length).toBe(1);
  await actor.type(input("Условие"), "!");
  await actor.click(save());
  await waitFor(() => expect(sent).toEqual([{ title: "Выбор индекса!" }, { instructions_md: "Опишите **индекс**.!" }]));
});

test("criteria with works cannot be edited and are not sent", async () => {
  const sent: object[] = [];
  openEditing([{ ...TASK, criteria_locked: true }], {
    "PATCH /api/assignments/a1": (body) => (sent.push(body as object), [200, { ...TASK, criteria_locked: true }]),
  });
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Изменить: Выбор индекса" }));
  expect(screen.getByText(/уже сданы работы/)).toBeTruthy();
  expect(screen.queryAllByLabelText("Что оцениваем").length).toBe(0);
  const form = input("Название задания").closest("form")!;
  await actor.click(within(form).getByRole("button", { name: "Сохранить" }));
  expect(await screen.findByText("Задание сохранено")).toBeTruthy();
  expect(sent).toEqual([{}]);
});

test("the queue shows every work with the state of its draft", async () => {
  at("/courses");
  const late: QueueItem = { ...QUEUED, submission_id: "s2", student_name: "Другой Ученик", due_at: "2026-12-29T08:00:00Z", status: "draft_failed" };
  serve({
    "GET /api/auth/me": () => [200, TEACHER],
    "GET /api/courses": () => [200, { items: [] }],
    "GET /api/reviews/queue": () => [200, { items: [late, QUEUED], waiting: 2 }],
  });
  render(<App />);
  await userEvent.setup().click(await screen.findByRole("link", { name: "Проверки" }));
  expect(await screen.findByText(/^Ждут проверки: 2/)).toBeTruthy();
  const [first, second] = screen.getAllByRole("listitem");
  expect(first!.textContent).toContain("после срока");
  expect(first!.textContent).toContain("Без черновика");
  expect(second!.textContent).not.toContain("после срока");
  expect(within(second!).getByRole("link").getAttribute("href")).toBe("/reviews/s1");
});

test("a student has no way to the reviews", async () => {
  at("/reviews/s1");
  serve({ "GET /api/auth/me": () => [200, STUDENT], "GET /api/courses": () => [200, { items: [] }] });
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Мои курсы" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Проверки" })).toBeNull();
});

test("a teacher corrects the draft and sends it", async () => {
  const sent: unknown[] = [];
  let isDown = true;
  openReview(() => [200, REVIEW], {
    "POST /api/reviews/s1/publish": (body, ...rest) =>
      (sent.push(body), isDown ? BROKEN(body, ...rest) : [200, { ...REVIEW, status: "published", result: RESULT }]),
  });
  const actor = userEvent.setup();
  expect(await screen.findByText("Итого: 5 из 8")).toBeTruthy();
  // A line break inside the work does not hide the quote.
  expect([...document.querySelectorAll("mark")].map((m) => m.textContent)).toEqual(["Индекс ускоряет\nпоиск."]);
  expect(screen.getAllByText("Этой цитаты нет в работе. Исправьте её или уберите.").length).toBe(1);
  expect(screen.queryByText(/указания для проверяющего/)).toBeNull();

  await actor.click(screen.getByRole("button", { name: "Убрать цитату 2" }));
  expect(screen.queryByText(/Этой цитаты нет/)).toBeNull();
  await actor.type(input("Цитата", 1), "занимает место");
  expect(document.querySelectorAll("mark").length).toBe(2);
  await actor.clear(input(/^Балл/, 1));
  expect(screen.getByText("Итого: 4 из 8, оценены не все критерии")).toBeTruthy();
  // Enter in a field sends nothing.
  await actor.type(input(/^Балл/, 1), "3{Enter}");
  expect(screen.getByText("Итого: 7 из 8")).toBeTruthy();
  expect(sent).toEqual([]);

  const button = screen.getByRole("button", { name: "Подтвердить и отправить ученику" });
  await actor.click(button);
  expect((await screen.findByRole("alert")).textContent).toBe("Сервер временно недоступен");
  expect(input("Цитата", 1).value).toBe("занимает место");
  isDown = false;
  await actor.dblClick(button);
  expect(await screen.findByText("Проверка отправлена ученику")).toBeTruthy();
  const decision = {
    draft_id: "d1", summary: "",
    items: [
      { criterion_id: "k1", score: 4, quote: "Индекс ускоряет поиск.", comment: "Верно" },
      { criterion_id: "k2", score: 3, quote: "занимает место", comment: "Не раскрыто" },
    ],
  };
  expect(sent).toEqual([decision, decision]);
});

test("a teacher is warned about orders in the work", async () => {
  openReview(() => [200, { ...REVIEW, draft: { ...REVIEW.draft!, injection_suspected: true } }]);
  expect(await screen.findByText(/В работе есть указания для проверяющего/)).toBeTruthy();
});

test("without a draft every score is entered by hand", async () => {
  const sent: unknown[] = [];
  openReview(() => [200, { ...REVIEW, status: "draft_failed", draft: null }], {
    "POST /api/reviews/s1/publish": (body) => (sent.push(body), [200, { ...REVIEW, result: RESULT }]),
  });
  expect(await screen.findByText(/ИИ не смог подготовить черновик/)).toBeTruthy();
  const actor = userEvent.setup();
  const button = screen.getByRole("button", { name: "Подтвердить и отправить ученику" });
  await actor.click(button);
  expect(sent).toEqual([]);
  await actor.type(input(/^Балл/, 0), "5");
  await actor.type(input(/^Балл/, 1), "0");
  await actor.click(button);
  await waitFor(() => expect(sent).toMatchObject([{ draft_id: null, items: [{ score: 5 }, { score: 0 }] }]));
});

test("the page waits for the draft, but the teacher does not have to", async () => {
  let review: Review = { ...REVIEW, status: "drafting", draft: null };
  openReview(() => [200, review]);
  expect(await screen.findByText(/ИИ готовит черновик/)).toBeTruthy();
  review = REVIEW;
  expect(await screen.findByText("Итого: 5 из 8", {}, { timeout: 4000 })).toBeTruthy();
}, 10_000);

test("a draft that comes late does not touch what the teacher has written", async () => {
  let review: Review = { ...REVIEW, status: "submitted", draft: null };
  openReview(() => [200, review]);
  const actor = userEvent.setup();
  await actor.click(await screen.findByRole("button", { name: "Проверить без черновика" }));
  await actor.type(input("Комментарий"), "Мой текст");
  review = REVIEW;
  await new Promise((resolve) => setTimeout(resolve, 3300));
  expect(requests.filter((r) => r === "GET /api/reviews/s1").length).toBe(1);
  expect(input("Комментарий").value).toBe("Мой текст");
}, 10_000);

test("quotes are found as on the server", () => {
  const found = (quote: string) => {
    const range = findQuote("a (b)*  c\n d. a", quote);
    return range && "a (b)*  c\n d. a".slice(...range);
  };
  expect(found(" (b)* c d. ")).toBe("(b)*  c\n d.");
  expect(found("d. a")).toBe("d. a");
  expect(found("dX")).toBeNull();
  expect(found("D.")).toBeNull();
  expect(found("  ")).toBeNull();
});
