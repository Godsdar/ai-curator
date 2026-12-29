import { expect, newWord, openCourse, PASSWORD, test } from "./stand.ts";

test("signing in and out", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Почта").fill("student@demo.example");
  await page.getByLabel("Пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("heading", { name: "Мои курсы" })).toBeVisible();
  await page.getByRole("button", { name: "Выйти" }).click();
  await expect(page.getByLabel("Пароль")).toBeVisible();
});

test("a file of the teacher becomes an answer with a link for the student", async ({ as }) => {
  const word = newWord();
  const teacher = await as("teacher");
  await openCourse(teacher);
  await teacher.getByLabel("Название урока").fill(`Урок про ${word}`);
  await teacher.getByRole("button", { name: "Добавить урок" }).click();
  await expect(teacher.getByText("Это черновик, ученики его не видят.")).toBeVisible();
  await teacher.locator('input[type="file"]').setInputFiles({
    name: "конспект.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(`# Конспект\n\n## Термин ${word}\n\nСлово ${word} придумано для проверки. Больше оно ничего не значит.\n`),
  });
  await expect(teacher.getByRole("listitem").filter({ hasText: "конспект.md" })).toContainText("Готов");
  const lesson = new URL(teacher.url()).pathname;

  // The lesson is still a draft, so its text must not reach the student.
  const student = await as("student");
  await openCourse(student);
  await student.getByRole("link", { name: "Спросить куратора" }).click();
  const question = student.getByRole("textbox");
  // Only the new word: common ones would find lessons left by previous runs.
  await question.fill(`${word}?`);
  await question.press("Enter");
  await expect(student.getByText("Я передал вопрос преподавателю")).toBeVisible();

  await teacher.getByRole("button", { name: "Опубликовать" }).click();
  await expect(teacher.getByText("Урок сохранён и опубликован")).toBeVisible();
  await student.getByRole("link", { name: "Начать новую беседу" }).click();
  await expect(student.getByRole("heading", { name: "Прошлые беседы" })).toBeVisible();
  await question.fill(`${word}?`);
  await question.press("Enter");
  await student.getByRole("button", { name: "Источник 1" }).click();
  await expect(student.getByRole("blockquote")).toContainText("Больше оно ничего не значит.");
  await student.getByRole("link", { name: "Открыть урок" }).click();
  await expect(student).toHaveURL(lesson);
  await expect(student.getByRole("heading", { name: `Урок про ${word}` })).toBeVisible();
});

test("a question without an answer in the materials reaches the teacher and comes back", async ({ as }) => {
  const word = newWord();
  const student = await as("student");
  await openCourse(student);
  await student.getByRole("link", { name: "Спросить куратора" }).click();
  await student.getByRole("textbox").fill(`${word}?`);
  await student.getByRole("button", { name: "Спросить" }).click();
  await expect(student.getByText("Я передал вопрос преподавателю")).toBeVisible();

  const teacher = await as("teacher");
  await teacher.goto("/courses");
  await teacher.getByRole("link", { name: "Вопросы" }).click();
  const item = teacher.getByRole("listitem").filter({ hasText: word });
  await item.getByLabel("Ответ ученику").fill(`Ответ про ${word}`);
  await item.getByRole("button", { name: "Ответить" }).click();
  await expect(item).toHaveCount(0);

  await student.reload();
  await expect(student.getByText(`Ответ про ${word}`)).toBeVisible();
});

test("a student who is not in the course cannot open it", async ({ as }) => {
  const student = await as("student");
  await openCourse(student);
  const outsider = await as("student2");
  await outsider.goto(new URL(student.url()).pathname);
  await expect(outsider.getByRole("heading", { name: "Страница не найдена" })).toBeVisible();
});
