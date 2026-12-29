import { expect, test } from "bun:test";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../src/app.tsx";
import { parseRoster, toCsv } from "../src/roster.tsx";
import { ADMIN, at, type Handler, requests, serve } from "./server.ts";

const COURSE = { id: "c1", title: "Базы данных", description: "", is_published: true, is_demo: true, lessons: [] };

function open(answer: Handler) {
  at("/courses/c1");
  serve({
    "GET /api/auth/me": () => [200, ADMIN],
    "GET /api/courses/c1": () => [200, COURSE],
    "GET /api/courses/c1/people": () => [200, { teachers: [], students: [] }],
    "POST /api/courses/c1/students": answer,
  });
  render(<App />);
}

test("a list copied from a table, a letter or a file is understood", () => {
  const text = 'Анна Петрова, anna@demo.example\n\nivan@demo.example;Иван Орлов\nОльга\tДемо\tolga@demo.example\n"Пётр" <petr@demo.example>\nбез почты\nonly@demo.example';
  expect(parseRoster(text)).toEqual({
    students: [
      { email: "anna@demo.example", full_name: "Анна Петрова" },
      { email: "ivan@demo.example", full_name: "Иван Орлов" },
      { email: "olga@demo.example", full_name: "Ольга Демо" },
      { email: "petr@demo.example", full_name: "Пётр" },
    ],
    wrong: [6, 7],
  });
});

test("a name cannot become a formula in the downloaded table", () => {
  expect(toCsv([['=HYPERLINK("x")', "a@demo.example"]])).toBe('\uFEFF"\'=HYPERLINK(""x"")";"a@demo.example"\r\n');
});

test("new students are shown with passwords, wrong lines are not sent", async () => {
  const user = userEvent.setup();
  let sent: unknown;
  open((body) => {
    sent = body;
    return [200, {
      created: [{ email: "anna@demo.example", full_name: "Анна Демо", password: "abcdefghjkmnpq" }],
      enrolled: [{ id: "5", email: "old@demo.example", full_name: "Старый Ученик" }],
      refused: [{ id: "3", email: "teacher@demo.example", full_name: "Демо Преподаватель" }],
    }];
  });
  const list = await screen.findByLabelText("Добавить списком");
  await user.type(list, "Анна Демо");
  await user.click(screen.getByRole("button", { name: "Добавить учеников" }));
  expect(await screen.findByText("Нужны и почта, и имя. Проверьте строки: 1")).toBeTruthy();
  expect(requests).not.toContain("POST /api/courses/c1/students");

  await user.type(list, " anna@demo.example");
  await user.click(screen.getByRole("button", { name: "Добавить учеников" }));
  expect(await screen.findByText("abcdefghjkmnpq")).toBeTruthy();
  expect(sent).toEqual({ students: [{ email: "anna@demo.example", full_name: "Анна Демо" }] });
  expect(screen.getByText(/Уже были в системе/).textContent).toContain("1");
  expect(screen.getByRole("alert").textContent).toContain("teacher@demo.example");
  // The list of the course was loaded again, and the passwords did not disappear.
  expect(requests.filter((r) => r === "GET /api/courses/c1/people").length).toBe(2);
});

test("the passwords of the first list stay when the second one is added", async () => {
  const user = userEvent.setup();
  open((body) => {
    const [student] = (body as { students: { email: string; full_name: string }[] }).students;
    return [200, { created: [{ ...student, password: `password of ${student!.full_name}` }], enrolled: [], refused: [] }];
  });
  for (const name of ["Анна", "Борис"]) {
    const list = await screen.findByLabelText("Добавить списком");
    await user.clear(list);
    await user.type(list, `${name} ${name === "Анна" ? "a" : "b"}@demo.example`);
    await user.click(screen.getByRole("button", { name: "Добавить учеников" }));
    await screen.findByText(`password of ${name}`);
  }
  expect(screen.getByText("password of Анна")).toBeTruthy();
  expect(screen.getByText(/^Новых учеников: 2/)).toBeTruthy();
});
