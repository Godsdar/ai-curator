import { useRef, useState } from "react";
import { api, type Assignment, type Criterion } from "./api.ts";
import { useAction } from "./auth.tsx";
import { useLoad } from "./load.ts";
import { Alert, Field, formatTime, Loaded, PublishForm, TextArea } from "./ui.tsx";

const MAX_CRITERIA = 10;

/** Where a teacher writes assignments. */
export function Assignments({ lessonId }: { lessonId: string }) {
  const assignments = useLoad(() => api.assignments(lessonId));
  const [adding, setAdding] = useState(false);
  return (
    <section>
      <h2>Домашние задания</h2>
      <p className="aside">ИИ готовит черновик проверки по вашим критериям. Ученик видит только то, что подтвердили вы.</p>
      <Loaded from={assignments}>
        {({ items }) => (
          <>
            {items.length > 0 && (
              <ul className="rows">
                {items.map((item) => (
                  <Row key={item.id} assignment={item}
                    onSaved={(saved) => assignments.setData({ items: items.map((i) => (i.id === saved.id ? saved : i)) })} />
                ))}
              </ul>
            )}
            {adding ? (
              <AssignmentForm save={(values) => api.createAssignment(lessonId, values)}
                onSaved={(created) => {
                  assignments.setData({ items: [...items, created] });
                  setAdding(false);
                }} />
            ) : (
              <button type="button" className="button-outlined again" onClick={() => setAdding(true)}>Добавить задание</button>
            )}
          </>
        )}
      </Loaded>
    </section>
  );
}

function Row({ assignment, onSaved }: { assignment: Assignment; onSaved: (saved: Assignment) => void }) {
  const [open, setOpen] = useState(false);
  const { criteria, due_at, is_published, title } = assignment;
  const total = criteria.reduce((sum, c) => sum + c.max_score, 0);
  return (
    <li>
      <div className="member">
        <div>
          <p className="title">{title}</p>
          <p className="note">
            {is_published ? "Опубликовано" : "Черновик"}, критериев: {criteria.length}, всего баллов: {total}
            {due_at && `, сдать до ${formatTime(due_at)}`}
          </p>
        </div>
        <button type="button" className="button-outlined" aria-expanded={open} aria-label={`Изменить: ${title}`}
          onClick={() => setOpen(!open)}>{open ? "Свернуть" : "Изменить"}</button>
      </div>
      {/* Hidden, not removed: an unfinished edit survives folding. */}
      <div hidden={!open}>
        <AssignmentForm assignment={assignment} onSaved={onSaved}
          save={({ criteria, ...values }) =>
            api.updateAssignment(assignment.id, assignment.criteria_locked ? values : { ...values, criteria })} />
      </div>
    </li>
  );
}

type Values = Parameters<typeof api.createAssignment>[1];

interface FormProps {
  assignment?: Assignment;
  save: (values: Values) => Promise<Assignment>;
  onSaved: (saved: Assignment) => void;
}

function AssignmentForm({ assignment, save, onSaved }: FormProps) {
  const { busy, error, run } = useAction();
  const [done, setDone] = useState("");
  const [rows, setRows] = useState<{ key: number; criterion?: Criterion }[]>(
    () => assignment?.criteria.map((criterion, key) => ({ key, criterion })) ?? [{ key: 0 }],
  );
  const nextKey = useRef(rows.length);
  const isPublished = assignment?.is_published ?? false;
  const fields = error?.fields ?? {};

  const submit = (values: Record<string, string>, togglesPublished: boolean) =>
    run(async () => {
      setDone("");
      const saved = await save({
        title: values.title!,
        instructions_md: values.instructions_md!,
        due_at: values.due_at ? new Date(values.due_at).toISOString() : null,
        max_attempts: Number(values.max_attempts),
        is_published: isPublished !== togglesPublished,
        criteria: rows.map(({ key }) => ({
          title: values[`title_${key}`]!,
          description: values[`description_${key}`]!,
          max_score: Number(values[`max_score_${key}`]),
        })),
      });
      setDone(togglesPublished
        ? saved.is_published ? "Задание сохранено и опубликовано" : "Задание сохранено и скрыто от учеников"
        : "Задание сохранено");
      onSaved(saved);
    });

  return (
    <PublishForm className="form form-wide" isPublished={isPublished} busy={busy} done={done}
      onSave={(values, toggles) => void submit(values, toggles)}>
      <Field label="Название задания" name="title" required maxLength={200} defaultValue={assignment?.title} error={fields.title} />
      <TextArea label="Условие" name="instructions_md" rows={8} required maxLength={5000}
        defaultValue={assignment?.instructions_md} error={fields.instructions_md}
        hint="Что нужно сделать. Разметка Markdown, как в тексте урока." />
      {assignment?.criteria_locked ? (
        <div className="locked">
          <p>По этим критериям уже сданы работы, поэтому изменить их нельзя.</p>
          <ol>{assignment.criteria.map((c) => <li key={c.id}>{c.title}, до {c.max_score}. {c.description}</li>)}</ol>
        </div>
      ) : (
        <>
          {rows.map(({ key, criterion }, index) => (
            <fieldset key={key} className="criterion">
              <legend>Критерий {index + 1}</legend>
              <Field label="Что оцениваем" name={`title_${key}`} required maxLength={200}
                defaultValue={criterion?.title} error={fields[`criteria.${index}.title`]} />
              <TextArea label="За что ставить баллы" name={`description_${key}`} rows={2} required maxLength={500}
                defaultValue={criterion?.description} error={fields[`criteria.${index}.description`]} />
              <Field label="Наибольший балл" name={`max_score_${key}`} type="number" required min={1} max={100}
                defaultValue={criterion?.max_score ?? 5} error={fields[`criteria.${index}.max_score`]} />
              {rows.length > 1 && (
                <button type="button" className="button-outlined" aria-label={`Убрать критерий ${index + 1}`}
                  onClick={() => setRows(rows.filter((row) => row.key !== key))}>Убрать критерий</button>
              )}
            </fieldset>
          ))}
          {rows.length < MAX_CRITERIA && (
            <button type="button" className="button-outlined"
              onClick={() => setRows([...rows, { key: nextKey.current++ }])}>Добавить критерий</button>
          )}
        </>
      )}
      <Field label="Сколько попыток" name="max_attempts" type="number" required min={1} max={10}
        defaultValue={assignment?.max_attempts ?? 2} error={fields.max_attempts} />
      <Field label="Срок сдачи" name="due_at" type="datetime-local" defaultValue={toLocal(assignment?.due_at)}
        error={fields.due_at} hint="Можно не указывать. Работы после срока принимаются с пометкой." />
      <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
    </PublishForm>
  );
}

/** The field works in the time zone of the teacher and does not accept a zone in its value. */
function toLocal(iso?: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}
