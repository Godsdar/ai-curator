import { type FormEvent, useState } from "react";
import { api, type Assignment, type Criterion, type Result, type Submission } from "./api.ts";
import { useAction } from "./auth.tsx";
import { useLoad } from "./load.ts";
import { Text } from "./markdown.tsx";
import { Alert, formatTime, Loaded, TextArea } from "./ui.tsx";

const MAX_WORK = 20_000;

/** What a student does with the assignments of a lesson. */
export function Homework({ lessonId }: { lessonId: string }) {
  const assignments = useLoad(() => api.assignments(lessonId));
  return (
    <Loaded from={assignments}>
      {({ items }) => items.map(({ id }) => <Task key={id} id={id} />)}
    </Loaded>
  );
}

function Task({ id }: { id: string }) {
  const task = useLoad(() => api.assignment(id));
  return (
    <Loaded from={task}>
      {(data) => {
        const [latest, ...earlier] = data.submissions;
        // The answer of the server is enough: with a reload the form could be sent once more.
        const add = (sent: Submission) => task.setData({ ...data, submissions: [sent, ...data.submissions] });
        return (
          <section>
            <h2>Домашнее задание: {data.title}</h2>
            <p className="note">{terms(data)}</p>
            <Text>{data.instructions_md}</Text>
            <Criteria criteria={data.criteria} />
            {latest
              ? <Work key={latest.id} task={data} submission={latest} onSent={add} />
              : <WorkForm task={data} attempt={1} text="" onSent={add} />}
            {earlier.map((submission) => <Earlier key={submission.id} task={data} submission={submission} />)}
          </section>
        );
      }}
    </Loaded>
  );
}

function terms({ due_at, max_attempts }: Assignment): string {
  const due = due_at ? `Сдать до ${formatTime(due_at)}. ` : "";
  return `${due}Попыток: ${max_attempts}.`;
}

function Criteria({ criteria }: { criteria: Criterion[] }) {
  const total = criteria.reduce((sum, c) => sum + c.max_score, 0);
  return (
    <details>
      <summary>Как оценивается работа, всего баллов: {total}</summary>
      <ul className="rows">
        {criteria.map((c) => (
          <li key={c.id}>
            <p><span className="title">{c.title}</span>, до {c.max_score}</p>
            <p>{c.description}</p>
          </li>
        ))}
      </ul>
    </details>
  );
}

interface WorkProps {
  task: Assignment;
  submission: Submission;
  /** Missing for an earlier attempt: the next one already exists. */
  onSent?: (submission: Submission) => void;
}

function Work({ task, submission, onSent }: WorkProps) {
  const work = useLoad(() => api.submission(submission.id));
  const [again, setAgain] = useState(false);
  const { attempt_no: attempt } = submission;
  return (
    <Loaded from={work}>
      {({ result, text, submitted_at }) => (
        <>
          <div className="verdict" role="status">
            <p className="done">{result ? "Проверено" : "На проверке"}</p>
            <p className="note">
              {task.max_attempts > 1 && `Попытка ${attempt} из ${task.max_attempts}. `}Отправлено {formatTime(submitted_at)}.
              {!result && " Результат появится здесь, когда преподаватель проверит работу."}
            </p>
          </div>
          {result && <ResultView result={result} />}
          <details>
            <summary>Ваша работа</summary>
            <p className="written">{text}</p>
          </details>
          {result && onSent && attempt < task.max_attempts && task.is_published && (again
            ? <WorkForm task={task} attempt={attempt + 1} text={text} onSent={onSent} />
            : <button type="button" className="button-outlined again" onClick={() => setAgain(true)}>Сдать ещё раз</button>
          )}
          {result && onSent && !task.is_published && <p className="note">Задание закрыто, новые работы не принимаются.</p>}
        </>
      )}
    </Loaded>
  );
}

function Earlier({ task, submission }: WorkProps) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Попытка {submission.attempt_no}</summary>
      {open && <Work task={task} submission={submission} />}
    </details>
  );
}

interface WorkFormProps {
  task: Assignment;
  attempt: number;
  text: string;
  onSent: (submission: Submission) => void;
}

function WorkForm({ task, attempt, text, onSent }: WorkFormProps) {
  const { busy, error, run } = useAction();
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const written = String(new FormData(event.currentTarget).get("text"));
    void run(async () => onSent(await api.submitWork(task.id, written)));
  }
  const left = task.max_attempts - attempt;
  return (
    <form className="form form-wide" onSubmit={submit}>
      <TextArea label={attempt > 1 ? `Ваша работа, попытка ${attempt}` : "Ваша работа"} name="text" rows={12} required
        maxLength={MAX_WORK} defaultValue={text} error={error?.fields.text}
        hint={left > 0 ? "После проверки работу можно будет сдать ещё раз." : "Это последняя попытка, исправить работу после отправки нельзя."} />
      <Alert>{!error?.fields.text && error?.message}</Alert>
      <button className="button" aria-disabled={busy}>{busy ? "Отправляем…" : "Отправить на проверку"}</button>
    </form>
  );
}

/** The published review. The same for the student and the teacher. */
export function ResultView({ result }: { result: Result }) {
  return (
    <div className="result">
      <p className="total">Итого: {result.total} из {result.max_total}</p>
      {result.summary && <p className="written">{result.summary}</p>}
      <ol className="rows">
        {result.items.map((item, index) => (
          <li key={index}>
            <p><span className="title">{item.title}</span>: {item.score} из {item.max_score}</p>
            {item.quote && <blockquote className="written">{item.quote}</blockquote>}
            {item.comment && <p className="written">{item.comment}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}
