import { randomInt } from "node:crypto";
import { COURSE, expect, FAKE_BITRIX, FAKE_TELEGRAM, newWord, openCourse, test } from "./stand.ts";

test("an application becomes one deal in the CRM, and the second one changes nothing", async ({ as, page, request }) => {
  const word = newWord();
  const email = `${Date.now()}@demo.example`;
  const apply = async () => {
    await page.goto("/");
    await page.getByRole("link", { name: "Оставить заявку" }).click();
    await page.getByLabel("Курс").selectOption({ label: COURSE });
    await page.getByLabel("Имя и фамилия").fill(`Гость ${word}`);
    await page.getByLabel("Почта").fill(email);
    await page.getByLabel("Телефон", { exact: true }).fill("+7 900 000-00-00");
    await page.getByLabel("Разрешаю школе").check();
    await page.getByRole("button", { name: "Отправить заявку" }).click();
    await expect(page.getByRole("heading", { name: "Заявка принята" })).toBeVisible();
  };
  const deals = async () => {
    const found = (await (await request.get(FAKE_BITRIX)).json()) as { deals: { id: number; comments: string }[] };
    return found.deals.filter((deal) => deal.comments.includes(email));
  };

  await apply();
  const admin = await as("admin");
  await admin.goto("/applications");
  const row = admin.getByRole("listitem").filter({ hasText: word });
  await expect(row).toContainText("Сделка №");
  const [deal] = await deals();
  await expect(row).toContainText(`Сделка № ${deal!.id}`);

  await apply();
  await admin.reload();
  await expect(row).toHaveCount(1);
  expect(await deals()).toHaveLength(1);
});

test("an answer of the teacher reaches the student in Telegram", async ({ as, request }) => {
  // The scheduler collects notifications once a minute.
  test.setTimeout(120_000);
  const word = newWord();
  const chat = randomInt(1, 2 ** 31);
  const received = async () => {
    const { sent } = (await (await request.get(FAKE_TELEGRAM)).json()) as { sent: { chat_id: number; text: string }[] };
    return sent.filter((message) => message.chat_id === chat).map((message) => message.text);
  };

  const student = await as("student");
  await student.goto("/courses");
  const connect = student.getByRole("button", { name: "Подключить Telegram" });
  const disconnect = student.getByRole("button", { name: "Отключить уведомления" });
  await connect.or(disconnect).waitFor();
  // Left by a run that has failed half-way.
  if (await disconnect.isVisible()) await disconnect.click();
  await connect.click();
  const link = await student.getByRole("link", { name: "Открыть Telegram" }).getAttribute("href");
  const text = `/start ${new URL(link!).searchParams.get("start")}`;
  await request.post(FAKE_TELEGRAM, { data: { chat_id: chat, text } });
  await expect(disconnect).toBeVisible();

  await openCourse(student);
  await student.getByRole("link", { name: "Спросить куратора" }).click();
  await student.getByRole("textbox").fill(`${word}?`);
  await student.getByRole("button", { name: "Спросить" }).click();
  await expect(student.getByText("Я передал вопрос преподавателю")).toBeVisible();
  const teacher = await as("teacher");
  await teacher.goto("/questions");
  const item = teacher.getByRole("listitem").filter({ hasText: word });
  await item.getByLabel("Ответ ученику").fill(`Ответ про ${word}`);
  await item.getByRole("button", { name: "Ответить" }).click();

  await expect.poll(async () => (await received()).join(), { timeout: 90_000 }).toContain(`Ответ про ${word}`);
  await student.goto("/courses");
  await disconnect.click();
  await expect(connect).toBeVisible();
});
