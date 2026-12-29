import { expect, test } from "bun:test";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { CourseAnalytics } from "../src/api.ts";
import { App } from "../src/app.tsx";
import { at, serve, TEACHER } from "./server.ts";

const DATA: CourseAnalytics = {
  days: 30, students: 10,
  questions: {
    total: 8, students: 3, by_curator: 6, handed_over: { no_answer: 1 }, unanswered: 1, waiting: 1,
    teacher_median_minutes: 130,
  },
  homework: {
    submitted: 5, waiting: 1, reviewed: 4, without_draft: 1, scores: 9, scores_kept: 6,
    mean_correction_percent: 12, median_minutes: 25,
  },
  lessons: [{ id: "l1", position: 1, title: "Индексы", completed: 4, cited: 5 }],
};
const rows = () => screen.getAllByRole("row").map((row) => [...row.children].map((cell) => cell.textContent).join(" | "));

test("a teacher sees how many questions the curator took", async () => {
  at("/courses/c1/analytics");
  const periods: (string | null)[] = [];
  serve({
    "GET /api/auth/me": () => [200, TEACHER],
    "GET /api/courses/c1": () => [200, { id: "c1", title: "Базы данных", lessons: [] }],
    "GET /api/courses/c1/analytics": (_, query) => {
      periods.push(query.get("days"));
      const empty = { ...DATA.questions, total: 0, waiting: 0, teacher_median_minutes: null };
      return [200, query.get("days") === "7" ? { ...DATA, questions: empty } : DATA];
    },
  });
  render(<App />);
  expect(await screen.findByText("Половина ответов преподавателя пришла быстрее, чем за 2 ч.")).toBeTruthy();
  expect(rows()).toEqual([
    "Задано вопросов | 8 | спрашивали 3 из 10 учеников",
    "Куратор ответил сам | 6 | 75%",
    "Передано преподавателю | 1 | 13%",
    "тема есть, ответа нет | 1 | ",
    "Остались без ответа | 1 | модель не ответила или страницу закрыли",
    "Сдано работ | 5 | ",
    "Проверено | 4 | 80%",
    "без черновика ИИ | 1 | ",
    "Баллы ИИ, которые остались | 67% | 6 из 9, в среднем правка 12% от максимума",
    "Урок | Прошли | Ответов по нему",
    "1. Индексы | 4 из 10 | 5",
  ]);
  expect(screen.getByText("Половина работ проверена быстрее, чем за 25 мин.")).toBeTruthy();
  await userEvent.setup().click(screen.getByRole("button", { name: "Неделя" }));
  expect(await screen.findByText("За это время вопросов не было.")).toBeTruthy();
  expect(periods).toEqual(["30", "7"]);
});
