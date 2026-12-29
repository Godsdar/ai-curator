import { randomInt } from "node:crypto";
import { readFileSync } from "node:fs";
import { type BrowserContext, type Page, test as base } from "@playwright/test";

const file = process.env.ENV_FILE ?? new URL("../../.env", import.meta.url);
const env = Object.fromEntries(
  readFileSync(file, "utf8").split("\n").filter((line) => /^\w+=/.test(line)).map((line) => {
    const at = line.indexOf("=");
    return [line.slice(0, at), line.slice(at + 1)];
  }),
);

export const SITE = env.PUBLIC_ORIGIN!;
export const PASSWORD = env.DEMO_PASSWORD!;
/** Addresses of the imitations on this computer: what they have received, and a way to play the student. */
export const FAKE_BITRIX = `http://localhost:${env.FAKE_BITRIX_PORT}/imitation`;
export const FAKE_TELEGRAM = `http://localhost:${env.FAKE_TELEGRAM_PORT}/imitation`;
export const COURSE = "PostgreSQL для бэкенд-разработчиков";

type Who = "admin" | "teacher" | "student" | "student2";

/** Pages of different people. Each has its own cookies, like different computers. */
export const test = base.extend<{ as: (who: Who) => Promise<Page> }>({
  as: async ({ browser }, use) => {
    const contexts: BrowserContext[] = [];
    await use(async (who) => {
      const context = await browser.newContext();
      contexts.push(context);
      const reply = await context.request.post("/api/auth/login", {
        data: { email: `${who}@demo.example`, password: PASSWORD },
        headers: { Origin: SITE },
      });
      if (!reply.ok()) throw new Error(`${who} cannot sign in: ${reply.status()}`);
      return context.newPage();
    });
    for (const context of contexts) await context.close();
  },
});
export { expect } from "@playwright/test";

/** A word that nobody has used before, so that a repeated run does not find the previous one. */
export function newWord(): string {
  const letters = "бвгдзклмнпрст";
  const vowels = "аеиоу";
  let word = "";
  for (let i = 0; i < 5; i++) word += letters[randomInt(letters.length)]! + vowels[randomInt(vowels.length)]!;
  return word;
}

/** Leaves the teacher on the page of a new lesson, which students do not see yet. */
export async function createLesson(teacher: Page, title: string) {
  await openCourse(teacher);
  await teacher.getByLabel("Название урока").fill(title);
  await teacher.getByRole("button", { name: "Добавить урок" }).click();
  await teacher.getByText("Это черновик, ученики его не видят.").waitFor();
}

/** Opens the demo course from the list, the way a person does. */
export async function openCourse(page: Page) {
  await page.goto("/courses");
  await page.getByRole("link", { name: COURSE }).click();
  await page.getByRole("heading", { name: COURSE, level: 1 }).waitFor();
}
