import { type FormEvent, type KeyboardEvent, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { ApiError, api, type Citation, type Message } from "../api.ts";
import { useAction, useAuth } from "../auth.tsx";
import { useLoad } from "../load.ts";
import { Text } from "../markdown.tsx";
import { Alert, Loaded, PageTitle, TextArea } from "../ui.tsx";

const MAX_QUESTION = 2000;
const CHECK_FOR_TEACHER_MS = 30_000;

export function ChatPage({ id }: { id: string }) {
  const course = useLoad(() => api.course(id));
  return (
    <Loaded from={course}>
      {(data) => (
        <>
          <div className="heading">
            <p>Курс <Link to={`/courses/${id}`}>{data.title}</Link></p>
            <PageTitle>Вопросы куратору</PageTitle>
          </div>
          <Conversation courseId={id} />
        </>
      )}
    </Loaded>
  );
}

function Conversation({ courseId }: { courseId: string }) {
  const { explain } = useAuth();
  const [params, setParams] = useSearchParams();
  const threadId = params.get("thread");
  const [messages, setMessages] = useState<Message[]>([]);
  const [error, setError] = useState("");
  // The conversation on the screen. A thread created by the first question is already shown.
  const shown = useRef<string | null>(null);
  const answering = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);

  async function load(id: string) {
    try {
      const { messages } = await api.thread(id);
      if (shown.current !== id) return;
      setMessages(messages);
      setError("");
    } catch (e) {
      if (shown.current === id) setError(e instanceof ApiError && e.status === 404 ? "Такой беседы нет" : explain(e));
    }
  }

  // Before the browser paints: a question typed on an empty page must not go to the old conversation.
  useLayoutEffect(() => {
    if (threadId === shown.current) return;
    answering.current?.abort();
    shown.current = threadId;
    setMessages([]);
    setError("");
    if (threadId) void load(threadId);
  }, [threadId]);
  // Leaving the page stops the model: nobody would read the rest.
  useEffect(() => () => answering.current?.abort(), []);

  const waitsForTeacher = messages.some((message) => message.handoff === "open");
  useEffect(() => {
    if (!threadId || !waitsForTeacher || busy) return;
    const timer = setInterval(() => void load(threadId), CHECK_FOR_TEACHER_MS);
    return () => clearInterval(timer);
  }, [threadId, waitsForTeacher, busy]);

  const change = (id: string, changes: (message: Message) => Partial<Message>) =>
    setMessages((all) => all.map((m) => (m.id === id ? { ...m, ...changes(m) } : m)));

  /** Resolves to false if the question was not accepted, so that its text stays in the field. */
  async function ask(text: string): Promise<boolean> {
    if (busy) return false;
    setBusy(true);
    setError("");
    const stop = new AbortController();
    answering.current = stop;
    let questionId = "";
    let answerId = "";
    let isFinished = false;
    try {
      let id = shown.current;
      if (!id) {
        id = (await api.createThread(courseId)).id;
        shown.current = id;
        setParams({ thread: id }, { replace: true });
      }
      for await (const { name, data } of await api.ask(id, text, stop.signal)) {
        if (stop.signal.aborted) break;
        if (name === "meta") {
          questionId = data.question_id;
          answerId = data.answer_id;
          const now = new Date().toISOString();
          const empty = { created_at: now, citations: [], handoff: null };
          setMessages((all) => [
            ...all,
            { ...empty, id: questionId, author: "student", status: "complete", content: text, reply_to_id: null },
            { ...empty, id: answerId, author: "assistant", status: "streaming", content: "", reply_to_id: questionId },
          ]);
        } else if (name === "delta") {
          change(answerId, (m) => ({ content: m.content + data.text }));
        } else if (name === "citation") {
          change(answerId, (m) => ({ citations: [...m.citations, data] }));
        } else {
          isFinished = true;
          if (name === "done") change(answerId, () => ({ status: "complete", content: data.text }));
          if (name === "refusal") {
            change(answerId, () => ({ status: "refused", content: data.text }));
            change(questionId, () => ({ handoff: "open" }));
          }
          if (name === "error") change(answerId, () => ({ status: "failed", content: "" }));
        }
      }
    } catch (e) {
      if (!stop.signal.aborted && !answerId) setError(explain(e));
    }
    // The connection broke in the middle. An unchecked piece of an answer is not shown as an answer.
    if (answerId && !isFinished) change(answerId, () => ({ status: "interrupted", content: "", citations: [] }));
    setBusy(false);
    return answerId !== "";
  }

  return (
    <>
      <Alert>{error}</Alert>
      {messages.length > 0 && (
        <ol className="talk">
          {messages.map((message) => (
            <li key={message.id} className={`said said-${message.author}`}>
              <Said message={message} question={messages.find((m) => m.id === message.reply_to_id)}
                isRefused={messages.some((m) => m.reply_to_id === message.id && m.status === "refused")}
                onRetry={busy ? undefined : ask} onHandoff={(id) => change(id, () => ({ handoff: "open" }))} />
            </li>
          ))}
        </ol>
      )}
      <QuestionForm busy={busy} isFirst={messages.length === 0} onAsk={ask} />
      {threadId ? <p><Link to={`/courses/${courseId}/chat`}>Начать новую беседу</Link></p> : <Earlier courseId={courseId} />}
    </>
  );
}

interface SaidProps {
  message: Message;
  /** The one this message answers. */
  question: Message | undefined;
  /** The curator's answer below already says that the teacher has the question. */
  isRefused: boolean;
  onRetry: ((text: string) => Promise<boolean>) | undefined;
  onHandoff: (questionId: string) => void;
}

function Said({ message, question, isRefused, onRetry, onHandoff }: SaidProps) {
  const { author, status, content } = message;
  if (author === "student") {
    return (
      <>
        <p className="question">{content}</p>
        {message.handoff === "open" && !isRefused && <p className="note">Вопрос у преподавателя, ответа пока нет</p>}
        {message.handoff === "closed" && <p className="note">Преподаватель закрыл вопрос без ответа</p>}
      </>
    );
  }
  if (author === "teacher") {
    return (
      <>
        <p className="who-said">Ответ преподавателя</p>
        <Text>{content}</Text>
      </>
    );
  }
  if (status === "streaming") {
    return (
      <>
        {content && <Text cite={(n) => <sup className="cite">{n}</sup>}>{content}</Text>}
        <p className="note" role="status">{content ? "Пишет и сверяет с материалами…" : "Ищет в материалах курса…"}</p>
      </>
    );
  }
  if (status === "refused") return <p>{content}</p>;
  if (status === "complete") {
    return (
      <>
        <Answer content={content} citations={message.citations} />
        {question && question.handoff === null && (
          <AskTeacher question={question} lead="Ответ не помог?" onHandoff={onHandoff} />
        )}
      </>
    );
  }
  return (
    <>
      <p>{status === "failed" ? "Куратор сейчас не отвечает." : "Ответ прервался."}</p>
      {question && (
        <div className="actions">
          {onRetry && (
            <button type="button" className="button-outlined" onClick={() => void onRetry(question.content)}>
              Спросить ещё раз
            </button>
          )}
          {question.handoff === null && <AskTeacher question={question} onHandoff={onHandoff} />}
        </div>
      )}
    </>
  );
}

function Answer({ content, citations }: { content: string; citations: Citation[] }) {
  const prefix = useId();
  function show(marker: number) {
    const source = document.getElementById(`${prefix}-${marker}`) as HTMLDetailsElement | null;
    if (!source) return;
    source.open = true;
    source.querySelector("summary")?.focus();
  }
  return (
    <>
      <Text cite={(n) => (
        <sup className="cite"><button type="button" aria-label={`Источник ${n}`} onClick={() => show(n)}>{n}</button></sup>
      )}>{content}</Text>
      <ol className="sources" aria-label="Источники">
        {citations.map((c) => (
          <li key={c.marker} value={c.marker}>
            <span className="number" aria-hidden="true">{c.marker}</span>
            <details id={`${prefix}-${c.marker}`}>
              <summary>{c.lesson_title}{c.heading_path.length > 0 && `: ${c.heading_path.at(-1)}`}{pages(c)}</summary>
              {/* Only a PDF has pages. Its text is plain, the others keep their Markdown. */}
              <blockquote>{c.page_from === null ? <Text>{c.quote}</Text> : <p className="plain">{c.quote}</p>}</blockquote>
              <p><Link to={`/lessons/${c.lesson_id}`}>Открыть урок</Link></p>
            </details>
          </li>
        ))}
      </ol>
    </>
  );
}

function pages({ page_from, page_to }: Citation): string {
  if (page_from === null) return "";
  return page_to === null || page_to === page_from ? `, стр. ${page_from}` : `, стр. ${page_from}-${page_to}`;
}

interface AskTeacherProps {
  question: Message;
  lead?: string;
  onHandoff: (questionId: string) => void;
}

function AskTeacher({ question, lead, onHandoff }: AskTeacherProps) {
  const { busy, error, run } = useAction();
  const ask = () =>
    run(async () => {
      await api.askTeacher(question.id);
      onHandoff(question.id);
    });
  return (
    <div className="actions">
      {lead && <span className="note">{lead}</span>}
      <button type="button" className="button-outlined" aria-disabled={busy} onClick={() => void ask()}>
        Спросить преподавателя
      </button>
      <Alert>{error?.message}</Alert>
    </div>
  );
}

interface QuestionFormProps {
  busy: boolean;
  isFirst: boolean;
  onAsk: (text: string) => Promise<boolean>;
}

function QuestionForm({ busy, isFirst, onAsk }: QuestionFormProps) {
  const [text, setText] = useState("");
  const form = useRef<HTMLFormElement>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const question = text.trim();
    if (!question || busy) return;
    // Cleared at once, as in any chat. Returned if the server has not accepted the question.
    setText("");
    if (!(await onAsk(question))) setText((typed) => typed || question);
  }
  function onKeyDown(event: KeyboardEvent) {
    // Not while an input method is composing a character.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      form.current?.requestSubmit();
    }
  }
  return (
    <form ref={form} className="form form-wide" onSubmit={(event) => void submit(event)}>
      <TextArea label={isFirst ? "Ваш вопрос" : "Следующий вопрос"} name="question" rows={3} maxLength={MAX_QUESTION}
        value={text} onChange={(event) => setText(event.target.value)} onKeyDown={onKeyDown}
        hint="Отвечает ИИ, только по материалам курса, и может ошибиться: сверяйтесь с источником. Если ответа нет, вопрос получит преподаватель." />
      <button className="button" aria-disabled={busy}>{busy ? "Куратор отвечает…" : "Спросить"}</button>
    </form>
  );
}

function Earlier({ courseId }: { courseId: string }) {
  const threads = useLoad(() => api.threads(courseId));
  return (
    <Loaded from={threads}>
      {({ items }) => items.length > 0 && (
        <section>
          <h2>Прошлые беседы</h2>
          <ul className="rows">
            {items.map((thread) => (
              <li key={thread.id} className="member">
                <Link className="title clip" to={`/courses/${courseId}/chat?thread=${thread.id}`}>{thread.title}</Link>
                <span className="note">{new Date(thread.created_at).toLocaleDateString("ru")}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Loaded>
  );
}
