import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { api, type Lesson, type LessonChanges } from "../api.ts";
import { useAction, useAuth } from "../auth.tsx";
import { useLoad } from "../load.ts";
import { Text } from "../markdown.tsx";
import { Materials } from "../materials.tsx";
import { Alert, Field, Loaded, PageTitle, TextArea } from "../ui.tsx";

export function LessonPage({ id }: { id: string }) {
  const { user } = useAuth();
  const lesson = useLoad(() => api.lesson(id));
  return (
    <Loaded from={lesson}>
      {(data) => (
        <>
          <div className="heading">
            <p>Курс <Link to={`/courses/${data.course_id}`}>{data.course_title}</Link>, урок {data.position}</p>
            <PageTitle>{data.title}</PageTitle>
          </div>
          {user.role === "student"
            ? <Reading lesson={data} onSaved={lesson.setData} />
            : <Editing lesson={data} onSaved={lesson.setData} />}
        </>
      )}
    </Loaded>
  );
}

interface Props {
  lesson: Lesson;
  onSaved: (lesson: Lesson) => void;
}

function Reading({ lesson, onSaved }: Props) {
  const { busy, error, run } = useAction();
  const completed = !lesson.completed;
  const toggle = () =>
    run(async () => {
      await api.setProgress(lesson.id, completed);
      onSaved({ ...lesson, completed });
    });
  return (
    <>
      {lesson.body_md ? <Text>{lesson.body_md}</Text> : <p className="empty">В уроке пока нет текста.</p>}
      <div className="actions finish">
        <p role="status">{lesson.completed && <span className="done">Урок пройден</span>}</p>
        <button type="button" className={lesson.completed ? "button-outlined" : "button"} aria-disabled={busy}
          onClick={() => void toggle()}>{lesson.completed ? "Снять отметку" : "Отметить пройденным"}</button>
        <Alert>{error?.message}</Alert>
      </div>
    </>
  );
}

function Editing({ lesson, onSaved }: Props) {
  const { busy, error, run } = useAction();
  const [done, setDone] = useState("");
  const save = (changes: LessonChanges, message: string) =>
    run(async () => {
      setDone("");
      onSaved(await api.updateLesson(lesson.id, changes));
      setDone(message);
    });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void save({ title: String(form.get("title")), body_md: String(form.get("body_md")) }, "Урок сохранён");
  }
  const fields = error?.fields ?? {};
  return (
    <>
      <p>{lesson.is_published ? "Урок опубликован, ученики курса его видят." : "Это черновик, ученики его не видят."}</p>
      <Materials lessonId={lesson.id} />
      <section>
        <h2>Текст урока</h2>
        <form className="form form-wide" onSubmit={submit}>
          <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
          <Field label="Название" name="title" required maxLength={200} defaultValue={lesson.title} error={fields.title} />
          <TextArea label="Текст" name="body_md" rows={16} maxLength={100_000} defaultValue={lesson.body_md}
            error={fields.body_md} hint="Разметка Markdown: ## заголовок, **важно**, ``` код ```" />
          <div className="actions">
            <button className="button" aria-disabled={busy}>Сохранить</button>
            <button type="button" className="button-outlined" aria-disabled={busy}
              onClick={() => void save({ is_published: !lesson.is_published },
                lesson.is_published ? "Урок скрыт от учеников" : "Урок опубликован")}>
              {lesson.is_published ? "Снять с публикации" : "Опубликовать"}
            </button>
          </div>
          <p className="saved" role="status">{done}</p>
        </form>
        {lesson.body_md && (
          <details>
            <summary>Как урок видит ученик</summary>
            <Text>{lesson.body_md}</Text>
          </details>
        )}
      </section>
    </>
  );
}
