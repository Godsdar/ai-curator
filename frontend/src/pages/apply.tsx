import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { ApiError, api, type NewApplication, type OpenCourse } from "../api.ts";
import { Alert, Field, PageTitle } from "../ui.tsx";

/** Open to everyone, so there is no user here and none of the helpers that need one. */
export function ApplyPage() {
  const [courses, setCourses] = useState<OpenCourse[] | null>(null);
  const [error, setError] = useState("");
  const [sent, setSent] = useState<NewApplication | null>(null);

  const load = useCallback(() => {
    setError("");
    api.openCourses().then(({ items }) => setCourses(items), (e: unknown) => setError((e as Error).message));
  }, []);
  useEffect(load, [load]);

  function content() {
    if (sent) {
      const title = courses?.find((c) => c.id === sent.course_id)?.title ?? "";
      return <Sent application={sent} course={title} onAnother={() => setSent(null)} />;
    }
    if (courses?.length === 0) return <p className="empty">Сейчас набора нет. Загляните сюда позже.</p>;
    if (courses) return <ApplyForm courses={courses} onSent={setSent} onClosed={load} />;
    if (!error) return <p className="note" role="status">Загружаем…</p>;
    return (
      <div className="retry">
        <Alert>{error}</Alert>
        <button type="button" className="button-outlined" onClick={load}>Повторить</button>
      </div>
    );
  }

  return (
    <div className="sheet sheet-login sheet-apply">
      <div className="margin">
        <p className="brand">Куратор</p>
        <nav aria-label="Разделы"><Link to="/">Вход для учеников</Link></nav>
      </div>
      <main className="page">
        <PageTitle>Заявка на курс</PageTitle>
        {content()}
      </main>
    </div>
  );
}

function Sent({ application, course, onAnother }: {
  application: NewApplication;
  course: string;
  onAnother: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  // The button that had the focus is gone, and a screen reader has to say what happened.
  useEffect(() => heading.current?.focus(), []);
  return (
    <div className="empty sent">
      <h2 ref={heading} tabIndex={-1}>Заявка принята</h2>
      <p>Курс «{course}». Школа свяжется с вами: {application.phone}, {application.email}.</p>
      <p className="note">Отправлять её ещё раз не нужно: повторная заявка на тот же курс не создаётся.</p>
      <button type="button" className="button-outlined" onClick={onAnother}>Заявка на другой курс</button>
    </div>
  );
}

function ApplyForm({ courses, onSent, onClosed }: {
  courses: OpenCourse[];
  onSent: (application: NewApplication) => void;
  onClosed: () => void;
}) {
  const [courseId, setCourseId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const form = useRef<HTMLFormElement>(null);
  // Sending the same form again, after a lost answer for example, keeps its key.
  const last = useRef({ content: "", key: "" });

  useEffect(() => {
    form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [error]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const text = (name: string) => String(data.get(name)).trim();
    const values = {
      course_id: courseId,
      full_name: text("full_name"),
      email: text("email"),
      phone: text("phone"),
      consent: data.has("consent"),
    };
    const content = JSON.stringify(values);
    if (last.current.content !== content) last.current = { content, key: randomKey() };
    const application = { ...values, idempotency_key: last.current.key };
    setBusy(true);
    setError(null);
    try {
      await api.apply(application);
      onSent(application);
    } catch (e) {
      setError(e as ApiError);
      setBusy(false);
      // The course was closed while the form was being filled in.
      if (e instanceof ApiError && e.code === "course_closed") onClosed();
    }
  }

  const fields = error?.fields ?? {};
  const course = courses.find((c) => c.id === courseId);
  const courseNote = fields.course_id ?? course?.description;
  return (
    <form ref={form} className="form" onSubmit={(event) => void submit(event)}>
      <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
      <div className="field">
        <label htmlFor="course">Курс</label>
        <select id="course" required value={courseId} onChange={(e) => setCourseId(e.target.value)}
          aria-invalid={fields.course_id ? true : undefined} aria-describedby="course-note">
          <option value="">Выберите курс</option>
          {courses.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
        </select>
        {courseNote && (
          <p id="course-note" className={fields.course_id ? "note note-error" : "note"}>{courseNote}</p>
        )}
      </div>
      <Field label="Имя и фамилия" name="full_name" autoComplete="name" required maxLength={200} error={fields.full_name} />
      <Field label="Почта" name="email" type="email" autoComplete="email" required maxLength={254} error={fields.email} />
      <Field label="Телефон" name="phone" type="tel" autoComplete="tel" required maxLength={40}
        hint="С кодом страны, например +7 900 123-45-67" error={fields.phone} />
      <label className="consent">
        <input type="checkbox" name="consent" required aria-invalid={fields.consent ? true : undefined} />
        <span>Разрешаю школе хранить и обрабатывать мои имя, почту и телефон, чтобы связаться со мной по этой заявке</span>
      </label>
      <button className="button" aria-disabled={busy}>{busy ? "Отправляем…" : "Отправить заявку"}</button>
    </form>
  );
}

/** Not crypto.randomUUID(): browsers offer it only over https. */
function randomKey(): string {
  return [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
}
