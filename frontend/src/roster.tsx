import { type FormEvent, useRef, useState } from "react";
import { api, type NewStudent, type StudentsAdded } from "./api.ts";
import { useAction } from "./auth.tsx";
import { Alert, TextArea } from "./ui.tsx";

const MAX = 200;

/** One person on a line: the address and the name in any order, as they are copied from a table. */
export function parseRoster(text: string): { students: NewStudent[]; wrong: number[] } {
  const students: NewStudent[] = [];
  const wrong: number[] = [];
  text.split("\n").forEach((line, index) => {
    if (!line.trim()) return;
    const email = line.match(/[^\s,;<>"]+@[^\s,;<>"]+/)?.[0];
    const full_name = line.replace(email ?? "", "").replace(/[,;<>"\s]+/g, " ").trim();
    if (email && /\p{L}/u.test(full_name)) students.push({ email, full_name });
    else wrong.push(index + 1);
  });
  return { students, wrong };
}

/** A table for Excel. A cell that starts like a formula would be executed there. */
export function toCsv(rows: string[][]): string {
  const cell = (value: string) => `"${(/^[=+\-@\t]/.test(value) ? `'${value}` : value).replaceAll('"', '""')}"`;
  // Without the mark at the beginning Excel reads Cyrillic letters wrongly.
  return `\uFEFF${rows.map((row) => row.map(cell).join(";")).join("\r\n")}\r\n`;
}

export function Roster({ courseId, onAdded }: { courseId: string; onAdded: () => void }) {
  const { busy, error, run } = useAction();
  const [added, setAdded] = useState<StudentsAdded | null>(null);
  const [problem, setProblem] = useState("");
  const form = useRef<HTMLFormElement>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const { students, wrong } = parseRoster(String(new FormData(event.currentTarget).get("list")));
    if (wrong.length > 0) return setProblem(`Нужны и почта, и имя. Проверьте строки: ${wrong.slice(0, 10).join(", ")}`);
    if (students.length === 0) return setProblem("Вставьте хотя бы одну строку");
    if (students.length > MAX) return setProblem(`За один раз можно добавить до ${MAX} человек, а в списке ${students.length}`);
    setProblem("");
    void run(async () => {
      const result = await api.addStudents(courseId, students);
      // Nobody has seen the passwords of the previous list yet, perhaps.
      setAdded((before) => ({ ...result, created: [...(before?.created ?? []), ...result.created] }));
      form.current?.reset();
      onAdded();
    });
  }

  // The server names the field of a wrong line by its number in the list.
  const message = problem || (error && (Object.keys(error.fields).length > 0 ? "Одна из почт или одно из имён записаны неверно. Никто не добавлен." : error.message)) || undefined;
  return (
    <>
      <form ref={form} className="form" onSubmit={submit} aria-label="Добавить учеников списком">
        <TextArea label="Добавить списком" name="list" rows={5} spellCheck={false} error={message}
          placeholder={"Анна Петрова, anna@example.com\nИван Орлов, ivan@example.com"}
          hint="Имя и почта, каждый ученик с новой строки. Кого ещё нет в системе, тот получит пароль." />
        <button className="button-outlined" aria-disabled={busy}>{busy ? "Добавляем…" : "Добавить учеников"}</button>
      </form>
      {added && <Added added={added} />}
    </>
  );
}

function Added({ added: { created, enrolled, refused } }: { added: StudentsAdded }) {
  function download() {
    const rows = [["Имя", "Почта", "Пароль"], ...created.map((a) => [a.full_name, a.email, a.password])];
    const url = URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv" }));
    Object.assign(document.createElement("a"), { href: url, download: "ученики.csv" }).click();
    URL.revokeObjectURL(url);
  }
  return (
    <div className="roster">
      <div role="status">
        {created.length > 0 && <p>Новых учеников: {created.length}. Передайте им пароли сами: система письма не отправляет.</p>}
        {enrolled.length > 0 && <p>Уже были в системе и теперь в курсе: {enrolled.length}. Их пароли не изменились.</p>}
      </div>
      {refused.length > 0 && <Alert>Не добавлены, это не ученики: {refused.map((p) => p.email).join(", ")}</Alert>}
      {created.length > 0 && (
        <>
          <p><strong>Пароли показаны один раз.</strong> После закрытия страницы их не восстановить, только задать новые.</p>
          <button type="button" className="button" onClick={download}>Скачать таблицу с паролями</button>
          <div className="scroll" tabIndex={0}>
            <table className="figures">
              <thead><tr><th scope="col">Имя</th><th scope="col">Почта</th><th scope="col">Пароль</th></tr></thead>
              <tbody>
                {created.map((a) => <tr key={a.email}><th scope="row">{a.full_name}</th><td>{a.email}</td><td><code>{a.password}</code></td></tr>)}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
