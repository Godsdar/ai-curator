import { type FormEvent, useState } from "react";
import { api, type Handoff, type HandoffStatus } from "../api.ts";
import { useAction } from "../auth.tsx";
import { useLoad } from "../load.ts";
import { Text } from "../markdown.tsx";
import { Alert, Loaded, PageTitle, TextArea } from "../ui.tsx";

const LISTS: { status: HandoffStatus; name: string; empty: string }[] = [
  { status: "open", name: "Ждут ответа", empty: "Новых вопросов нет. Они появятся, когда куратор не найдёт ответа в материалах." },
  { status: "answered", name: "С ответом", empty: "Вы ещё не отвечали на вопросы." },
  { status: "closed", name: "Закрытые", empty: "Закрытых вопросов нет." },
];
const REASONS: Record<Handoff["reason"], string> = {
  no_material: "В материалах курса нет ничего похожего.",
  no_answer: "В материалах есть близкая тема, но нет ответа.",
  no_citation: "Куратор ответил без ссылки на материалы, поэтому ответ не показан.",
  student_asked: "Ученик попросил ответ преподавателя.",
};

export function QuestionsPage() {
  const [status, setStatus] = useState<HandoffStatus>("open");
  const list = LISTS.find((item) => item.status === status)!;
  return (
    <>
      <PageTitle>Вопросы учеников</PageTitle>
      <div className="actions" role="group" aria-label="Какие вопросы показать">
        {LISTS.map((item) => (
          <button key={item.status} type="button" className="button-outlined" aria-pressed={item.status === status}
            onClick={() => setStatus(item.status)}>{item.name}</button>
        ))}
      </div>
      <Questions key={status} status={status} empty={list.empty} />
    </>
  );
}

function Questions({ status, empty }: { status: HandoffStatus; empty: string }) {
  const handoffs = useLoad(() => api.handoffs(status));
  return (
    <Loaded from={handoffs}>
      {({ items, open }) => items.length === 0 ? <p className="empty">{empty}</p> : (
        <>
          {status === "open" && open > items.length && <p className="note">Показаны первые {items.length} из {open}.</p>}
          <ul className="rows">
            {items.map((item) => (
              <li key={item.id} className="asked">
                <p className="note">
                  {item.student_name}, курс «{item.course_title}», {new Date(item.created_at).toLocaleString("ru", { dateStyle: "long", timeStyle: "short" })}
                </p>
                <p className="question">{item.question}</p>
                <p className="note">{REASONS[item.reason]}</p>
                {item.curator_answer && (
                  <details>
                    <summary>Что ответил куратор</summary>
                    <Text>{item.curator_answer}</Text>
                  </details>
                )}
                {item.teacher_answer && <Text>{item.teacher_answer}</Text>}
                {status === "open" && <Reply id={item.id} onDone={handoffs.reload} />}
              </li>
            ))}
          </ul>
        </>
      )}
    </Loaded>
  );
}

function Reply({ id, onDone }: { id: string; onDone: () => void }) {
  const { busy, error, run } = useAction();
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = String(new FormData(event.currentTarget).get("text"));
    void run(async () => {
      await api.answerHandoff(id, text);
      onDone();
    });
  }
  const close = () =>
    run(async () => {
      await api.closeHandoff(id);
      onDone();
    });
  return (
    <form className="form form-wide" onSubmit={submit}>
      <Alert>{!error?.fields.text && error?.message}</Alert>
      <TextArea label="Ответ ученику" name="text" rows={3} required maxLength={10_000} error={error?.fields.text} />
      <div className="actions">
        <button className="button" aria-disabled={busy}>Ответить</button>
        <button type="button" className="button-outlined" aria-disabled={busy} onClick={() => void close()}>
          Закрыть без ответа
        </button>
      </div>
    </form>
  );
}
