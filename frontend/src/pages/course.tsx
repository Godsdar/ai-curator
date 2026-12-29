import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, type Course, type CourseDetails, type Members, type Person } from "../api.ts";
import { useAction, useAuth } from "../auth.tsx";
import { changed } from "../changes.ts";
import { useLoad } from "../load.ts";
import { Roster } from "../roster.tsx";
import { Alert, Field, Loaded, PageTitle, PublishForm, TextArea, TitleForm } from "../ui.tsx";

export function CoursePage({ id }: { id: string }) {
  const { user } = useAuth();
  const course = useLoad(() => api.course(id));
  const navigate = useNavigate();
  return (
    <Loaded from={course}>
      {(data) => (
        <>
          <PageTitle>{data.title}</PageTitle>
          {data.description && <p className="lead">{data.description}</p>}
          {user.role === "student" && (
            <p><Link to={`/courses/${id}/chat`}>Спросить куратора</Link>. Он отвечает по материалам этого курса.</p>
          )}
          {user.role !== "student" && <p><Link to={`/courses/${id}/analytics`}>Аналитика курса</Link></p>}
          <Lessons course={data} isStudent={user.role === "student"} />
          {user.role !== "student" && (
            <section>
              <h2>Новый урок</h2>
              <TitleForm label="Название урока" button="Добавить урок"
                hint="Встанет в конец списка черновиком. Текст и файлы добавите на странице урока."
                create={async (title) => void navigate(`/lessons/${(await api.createLesson(id, title)).id}`)} />
            </section>
          )}
          {user.role === "admin" && (
            <>
              <People courseId={id} />
              <Settings course={data} onSaved={(saved) => course.setData({ ...data, ...saved })} />
            </>
          )}
        </>
      )}
    </Loaded>
  );
}

function Lessons({ course, isStudent }: { course: CourseDetails; isStudent: boolean }) {
  const { lessons } = course;
  if (lessons.length === 0) {
    return <p className="empty">{isStudent ? "Уроков пока нет. Они появятся, когда преподаватель их опубликует." : "Уроков пока нет. Добавьте первый."}</p>;
  }
  const done = lessons.filter((lesson) => lesson.completed).length;
  return (
    <>
      {isStudent && <p>Пройдено {done} из {lessons.length}</p>}
      <ol className="rows lessons">
        {lessons.map((lesson) => (
          <li key={lesson.id} value={lesson.position}>
            <span className="number" aria-hidden="true">{lesson.position}</span>
            <Link className="title" to={`/lessons/${lesson.id}`}>{lesson.title}</Link>
            {lesson.completed && <span className="done">Пройден</span>}
            {!lesson.is_published && <span className="note">Черновик</span>}
          </li>
        ))}
      </ol>
    </>
  );
}

function Settings({ course, onSaved }: { course: Course; onSaved: (course: Course) => void }) {
  const { busy, error, run } = useAction();
  const [done, setDone] = useState("");
  const save = (values: Record<string, string>, togglesPublished: boolean) =>
    run(async () => {
      setDone("");
      const is_published = !course.is_published;
      const text = changed(values, { title: course.title, description: course.description });
      onSaved(await api.updateCourse(course.id, { ...text, ...(togglesPublished && { is_published }) }));
      if (!togglesPublished) setDone("Изменения сохранены");
      else setDone(is_published ? "Курс сохранён и опубликован" : "Курс сохранён и скрыт от учеников");
    });
  const fields = error?.fields ?? {};
  return (
    <section>
      <h2>Настройки курса</h2>
      <PublishForm className="form" isPublished={course.is_published} busy={busy} done={done}
        onSave={(values, toggles) => void save(values, toggles)}>
        <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
        <Field label="Название" name="title" required maxLength={200} defaultValue={course.title} error={fields.title} />
        <TextArea label="Описание" name="description" rows={3} defaultValue={course.description} error={fields.description} />
      </PublishForm>
    </section>
  );
}

const GROUPS = {
  teachers: { title: "Преподаватели", role: "teacher", empty: "Преподавателя пока нет.", find: "Найти преподавателя" },
  students: { title: "Ученики", role: "student", empty: "Учеников пока нет.", find: "Найти ученика" },
} as const;

function People({ courseId }: { courseId: string }) {
  const people = useLoad(() => api.people(courseId));
  return (
    <Loaded from={people}>
      {(data) => (["teachers", "students"] as const).map((group) => (
        <Group key={group} courseId={courseId} group={group} people={data[group]} onChanged={people.reload} />
      ))}
    </Loaded>
  );
}

interface GroupProps {
  courseId: string;
  group: Members;
  people: Person[];
  onChanged: () => void;
}

const FOUND_LIMIT = 10;

function Group({ courseId, group, people, onChanged }: GroupProps) {
  const { busy, error, run } = useAction();
  const [found, setFound] = useState<{ items: Person[]; total: number } | null>(null);
  const text = GROUPS[group];
  const inCourse = new Set(people.map((person) => person.id));

  const change = (action: typeof api.addPerson, person: Person) =>
    run(async () => {
      await action(courseId, group, person.id);
      onChanged();
    });
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const q = String(new FormData(event.currentTarget).get("q"));
    void run(async () => setFound(await api.findUsers(text.role, q, FOUND_LIMIT)));
  }

  return (
    <section>
      <h2>{text.title}</h2>
      {people.length === 0 ? <p className="aside">{text.empty}</p> : (
        <ul className="rows">
          {people.map((person) => (
            <PersonRow key={person.id} person={person} button="Убрать" busy={busy}
              onClick={() => void change(api.removePerson, person)} />
          ))}
        </ul>
      )}
      <form className="form search" role="search" aria-label={text.find} onSubmit={search}>
        <Field label={text.find} name="q" type="search" maxLength={200} hint="Имя или почта. Пустая строка покажет всех." />
        <button className="button-outlined" aria-disabled={busy}>Найти</button>
      </form>
      <Alert>{error?.message}</Alert>
      <div role="status">
        {found?.total === 0 && <p>Никого не нашлось.</p>}
        {found && found.total > found.items.length && (
          <p className="note">Показаны первые {found.items.length} из {found.total}. Уточните запрос.</p>
        )}
      </div>
      {found && found.items.length > 0 && (
        <ul className="rows">
          {found.items.map((person) => (
            <PersonRow key={person.id} person={person} busy={busy} button={inCourse.has(person.id) ? "" : "Добавить"}
              onClick={() => void change(api.addPerson, person)} />
          ))}
        </ul>
      )}
      {group === "students" && <Roster courseId={courseId} onAdded={onChanged} />}
    </section>
  );
}

interface PersonRowProps {
  person: Person;
  /** Empty when there is nothing to do: the person is already in the course. */
  button: string;
  busy: boolean;
  onClick: () => void;
}

function PersonRow({ person, button, busy, onClick }: PersonRowProps) {
  return (
    <li className="member">
      <div>
        <p>{person.full_name}</p>
        <p className="note">{person.email}</p>
      </div>
      {button ? (
        <button type="button" className="button-outlined" aria-disabled={busy}
          aria-label={`${button}: ${person.full_name}`} onClick={onClick}>{button}</button>
      ) : <span className="note">Уже в курсе</span>}
    </li>
  );
}
