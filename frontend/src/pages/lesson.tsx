import { useState } from "react";
import { Link } from "react-router";
import { api, type Lesson } from "../api.ts";
import { Assignments } from "../assignments.tsx";
import { useAction, useAuth } from "../auth.tsx";
import { changed } from "../changes.ts";
import { Homework } from "../homework.tsx";
import { useLoad } from "../load.ts";
import { Text } from "../markdown.tsx";
import { Materials } from "../materials.tsx";
import { Alert, Field, Loaded, PageTitle, PublishForm, TextArea } from "../ui.tsx";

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
      <p>Что-то непонятно? <Link to={`/courses/${lesson.course_id}/chat`}>Спросите куратора</Link>.</p>
      <Homework lessonId={lesson.id} />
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
  const save = (values: Record<string, string>, togglesPublished: boolean) =>
    run(async () => {
      setDone("");
      const is_published = !lesson.is_published;
      const text = changed(values, { title: lesson.title, body_md: lesson.body_md });
      onSaved(await api.updateLesson(lesson.id, { ...text, ...(togglesPublished && { is_published }) }));
      if (!togglesPublished) setDone("Урок сохранён");
      else setDone(is_published ? "Урок сохранён и опубликован" : "Урок сохранён и скрыт от учеников");
    });
  const fields = error?.fields ?? {};
  return (
    <>
      <p>{lesson.is_published ? "Урок опубликован, ученики курса его видят." : "Это черновик, ученики его не видят."}</p>
      <Materials lessonId={lesson.id} />
      <section>
        <h2>Текст урока</h2>
        <PublishForm className="form form-wide" isPublished={lesson.is_published} busy={busy} done={done}
          onSave={(values, toggles) => void save(values, toggles)}>
          <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
          <Field label="Название" name="title" required maxLength={200} defaultValue={lesson.title} error={fields.title} />
          <TextArea label="Текст" name="body_md" rows={16} maxLength={100_000} defaultValue={lesson.body_md}
            error={fields.body_md} hint="Разметка Markdown: ## заголовок, **важно**, ``` код ```" />
        </PublishForm>
        {lesson.body_md && (
          <details>
            <summary>Как урок видит ученик</summary>
            <Text>{lesson.body_md}</Text>
          </details>
        )}
      </section>
      <Assignments lessonId={lesson.id} />
    </>
  );
}
