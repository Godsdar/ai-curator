import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { api, type CourseAnalytics } from "../api.ts";
import { useAuth } from "../auth.tsx";
import { useLoad } from "../load.ts";
import { Loaded, PageTitle } from "../ui.tsx";

const PERIODS = [{ days: 7, name: "Неделя" }, { days: 30, name: "30 дней" }, { days: 90, name: "90 дней" }];
const REASONS = {
  no_material: "в материалах нет такой темы",
  no_answer: "тема есть, ответа нет",
  no_citation: "ответ без ссылки на материалы",
  student_asked: "ученик попросил сам",
} as const;

export function AnalyticsPage({ id }: { id: string }) {
  const course = useLoad(() => api.course(id));
  return (
    <Loaded from={course}>
      {({ title }) => (
        <>
          <div className="heading">
            <p>Курс <Link to={`/courses/${id}`}>{title}</Link></p>
            <PageTitle>Аналитика</PageTitle>
          </div>
          <Periods id={id} />
        </>
      )}
    </Loaded>
  );
}

function Periods({ id }: { id: string }) {
  const [days, setDays] = useState(30);
  return (
    <>
      <div className="actions" role="group" aria-label="Период">
        {PERIODS.map((period) => (
          <button key={period.days} type="button" className="button-outlined" aria-pressed={period.days === days}
            onClick={() => setDays(period.days)}>{period.name}</button>
        ))}
      </div>
      <Report key={days} id={id} days={days} />
    </>
  );
}

function Report({ id, days }: { id: string; days: number }) {
  const analytics = useLoad(() => api.analytics(id, days));
  return (
    <Loaded from={analytics}>
      {(data) => (
        <>
          <Questions data={data} />
          <Homework data={data} />
          <Lessons data={data} />
        </>
      )}
    </Loaded>
  );
}

/** After "из": 1 ученика, 21 ученика, 5 учеников. */
const ofStudents = (n: number) => new Intl.PluralRules("ru").select(n) === "one" ? "ученика" : "учеников";
const percent = (part: number, all: number) => `${Math.round((part / all) * 100)}%`;

function Questions({ data: { questions: q, students } }: { data: CourseAnalytics }) {
  const reasons = Object.entries(q.handed_over) as [keyof typeof REASONS, number][];
  const handedOver = reasons.reduce((sum, [, count]) => sum + count, 0);
  return (
    <section>
      <h2>Вопросы</h2>
      {q.total === 0 ? <p className="aside">За это время вопросов не было.</p> : (
        <div className="scroll" tabIndex={0}>
          <table className="figures">
            <tbody>
              <Row name="Задано вопросов" value={q.total} note={`спрашивали ${q.students} из ${students} ${ofStudents(students)}`} />
              <Row name="Куратор ответил сам" value={q.by_curator} note={percent(q.by_curator, q.total)} />
              <Row name="Передано преподавателю" value={handedOver} note={percent(handedOver, q.total)} />
              {reasons.map(([reason, count]) => <Row key={reason} name={REASONS[reason]} value={count} isPart />)}
              {q.unanswered > 0 && (
                <Row name="Остались без ответа" value={q.unanswered} note="модель не ответила или страницу закрыли" />
              )}
            </tbody>
          </table>
        </div>
      )}
      {q.waiting > 0 && <p>Сейчас ждут ответа: {q.waiting}. <Link to="/questions">Ответить</Link></p>}
      {q.teacher_median_minutes !== null && (
        <p>Половина ответов преподавателя пришла быстрее, чем за {duration(q.teacher_median_minutes)}.</p>
      )}
    </section>
  );
}

interface RowProps {
  name: string;
  value: ReactNode;
  note?: string;
  /** One of the numbers that make up the row above. */
  isPart?: boolean;
}

function Row({ name, value, note, isPart }: RowProps) {
  return (
    <tr className={isPart ? "part" : undefined}>
      <th scope="row">{name}</th>
      <td className="amount">{value}</td>
      <td className="note">{note}</td>
    </tr>
  );
}

function Homework({ data: { homework: h } }: { data: CourseAnalytics }) {
  const { user } = useAuth();
  return (
    <section>
      <h2>Домашние работы</h2>
      {h.submitted === 0 ? <p className="aside">За это время работ не сдавали.</p> : (
        <div className="scroll" tabIndex={0}>
          <table className="figures">
            <tbody>
              <Row name="Сдано работ" value={h.submitted} />
              <Row name="Проверено" value={h.reviewed} note={percent(h.reviewed, h.submitted)} />
              {h.without_draft > 0 && <Row name="без черновика ИИ" value={h.without_draft} isPart />}
              {h.scores > 0 && (
                <Row name="Баллы ИИ, которые остались" value={percent(h.scores_kept, h.scores)}
                  note={`${h.scores_kept} из ${h.scores}, в среднем правка ${h.mean_correction_percent}% от максимума`} />
              )}
            </tbody>
          </table>
        </div>
      )}
      {h.waiting > 0 && (
        <p>Сейчас ждут проверки: {h.waiting}.{user.role === "teacher" && <> <Link to="/reviews">Проверить</Link></>}</p>
      )}
      {h.median_hours !== null && <p>Половина работ проверена быстрее, чем за {duration(h.median_hours * 60)}.</p>}
    </section>
  );
}

function Lessons({ data: { lessons, students } }: { data: CourseAnalytics }) {
  return (
    <section>
      <h2>Уроки</h2>
      {lessons.length === 0 ? <p className="aside">Опубликованных уроков пока нет.</p> : (
        <div className="scroll" tabIndex={0}>
          <table className="figures">
            <thead>
              <tr><th scope="col">Урок</th><th scope="col" className="amount">Прошли</th><th scope="col" className="amount">Ответов по нему</th></tr>
            </thead>
            <tbody>
              {lessons.map((lesson) => (
                <tr key={lesson.id}>
                  <th scope="row"><Link to={`/lessons/${lesson.id}`}>{lesson.position}. {lesson.title}</Link></th>
                  <td className="amount">{lesson.completed} из {students}</td>
                  <td className="amount">{lesson.cited}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function duration(minutes: number): string {
  if (minutes < 1) return "минуту";
  if (minutes < 60) return `${minutes} мин`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} ч` : `${Math.round(hours / 24)} дн.`;
}
