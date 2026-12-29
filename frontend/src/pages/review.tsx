import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { api, type Review } from "../api.ts";
import { useAction } from "../auth.tsx";
import { ResultView } from "../homework.tsx";
import { useLoad } from "../load.ts";
import { Text } from "../markdown.tsx";
import { Alert, Field, Loaded, PageTitle, TextArea } from "../ui.tsx";
import { describe } from "./reviews.tsx";

const POLL_MS = 3000;

export function ReviewPage({ id }: { id: string }) {
  const review = useLoad(() => api.review(id));
  const [byHand, setByHand] = useState(false);
  const { data, error, reload } = review;
  const isPreparing = !byHand && (data?.status === "submitted" || data?.status === "drafting");

  useEffect(() => {
    // Every answer is a new object, so the timer starts again until the draft is there.
    if (!isPreparing || error) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [data, isPreparing, error, reload]);

  return (
    <Loaded from={review}>
      {(data) => (
        <>
          <div className="heading">
            <p><Link to="/reviews">Проверки</Link>, {data.course_title}, урок «{data.lesson_title}»</p>
            <PageTitle>{`${data.student_name}: ${data.assignment_title}`}</PageTitle>
            <p className="note">{describe(data)}</p>
          </div>
          <details className="condition">
            <summary>Условие задания</summary>
            <Text>{data.instructions_md}</Text>
          </details>
          {data.result ? (
            <div className="review">
              <Work text={data.text} quotes={data.result.items.map((item) => item.quote)} />
              <div>
                <p className="done" role="status">Проверка отправлена ученику</p>
                <ResultView result={data.result} />
              </div>
            </div>
          ) : isPreparing ? (
            <div className="review">
              <Work text={data.text} quotes={[]} />
              <div className="retry">
                <p role="status">ИИ готовит черновик, он появится здесь сам. Обычно это занимает до минуты, а если работ много, дольше.</p>
                <button type="button" className="button-outlined" onClick={() => setByHand(true)}>Проверить без черновика</button>
              </div>
            </div>
          ) : <DecisionForm review={data} onPublished={review.setData} />}
        </>
      )}
    </Loaded>
  );
}

function DecisionForm({ review, onPublished }: { review: Review; onPublished: (review: Review) => void }) {
  const { criteria, draft, text } = review;
  const { busy, error, run } = useAction();
  const form = useRef<HTMLFormElement>(null);
  const [summary, setSummary] = useState("");
  const [rows, setRows] = useState(() => criteria.map((criterion) => {
    const item = draft?.items.find((i) => i.criterion_id === criterion.id);
    return { score: item ? String(item.score) : "", quote: item?.quote ?? "", comment: item?.comment ?? "" };
  }));
  const fields = error?.fields ?? {};
  useEffect(() => {
    if (error) form.current?.querySelector<HTMLElement>("[aria-invalid=true]")?.focus();
  }, [error]);

  const change = (index: number, changes: Partial<(typeof rows)[number]>) =>
    setRows((all) => all.map((row, i) => (i === index ? { ...row, ...changes } : row)));

  function publish() {
    if (!form.current?.reportValidity()) return;
    void run(async () => onPublished(await api.publishReview(review.submission_id, {
      draft_id: draft?.id ?? null,
      summary,
      items: rows.map((row, index) => ({ ...row, criterion_id: criteria[index]!.id, score: Number(row.score) })),
    })));
  }
  const show = (index: number) =>
    document.querySelector(`mark[data-criteria~="${index + 1}"]`)?.scrollIntoView({ block: "center" });

  const total = rows.reduce((sum, row) => sum + Number(row.score), 0);
  const maxTotal = criteria.reduce((sum, criterion) => sum + criterion.max_score, 0);
  return (
    <div className="review">
      <Work text={text} quotes={rows.map((row) => row.quote)} />
      {/* Enter in a field must not send the review to the student, so the button does not submit the form. */}
      <form ref={form} className="form" aria-label="Проверка" onSubmit={(event) => event.preventDefault()}>
        {draft?.injection_suspected && (
          <p className="warning">В работе есть указания для проверяющего. Черновику нельзя верить на слово: сверьте баллы с работой.</p>
        )}
        {!draft && review.status === "draft_failed" && (
          <p className="warning">ИИ не смог подготовить черновик. Проверьте работу сами.</p>
        )}
        {draft && <p className="aside">Это черновик ИИ. Исправьте, что нужно: ученик увидит только то, что вы отправите.</p>}
        {criteria.map((criterion, index) => {
          const row = rows[index]!;
          const isFound = findQuote(text, row.quote) !== null;
          const isMadeUp = row.quote.trim() !== "" && !isFound;
          return (
            <fieldset key={criterion.id} className="criterion">
              <legend>{index + 1}. {criterion.title}</legend>
              <p className="note">{criterion.description}</p>
              <Field label={`Балл, от 0 до ${criterion.max_score}`} type="number" required min={0} max={criterion.max_score}
                value={row.score} onChange={(event) => change(index, { score: event.target.value })}
                error={fields[`items.${index}.score`]} />
              <TextArea label="Комментарий" rows={3} maxLength={4000} value={row.comment}
                onChange={(event) => change(index, { comment: event.target.value })} error={fields[`items.${index}.comment`]} />
              <TextArea label="Цитата" rows={2} maxLength={2000} value={row.quote}
                onChange={(event) => change(index, { quote: event.target.value })}
                hint="Дословно из работы. Можно оставить пустой."
                error={isMadeUp ? "Этой цитаты нет в работе. Исправьте её или уберите." : undefined} />
              {isFound && <button type="button" className="button-outlined" aria-label={`Показать в работе цитату ${index + 1}`}
                onClick={() => show(index)}>Показать в работе</button>}
              {isMadeUp && <button type="button" className="button-outlined" aria-label={`Убрать цитату ${index + 1}`}
                onClick={() => change(index, { quote: "" })}>Убрать цитату</button>}
            </fieldset>
          );
        })}
        <TextArea label="Общий комментарий" rows={3} maxLength={4000} value={summary} hint="Можно оставить пустым."
          onChange={(event) => setSummary(event.target.value)} error={fields.summary} />
        <p className="total" role="status">
          Итого: {total} из {maxTotal}{rows.some((row) => row.score === "") && ", оценены не все критерии"}
        </p>
        <Alert>{error?.message}</Alert>
        <button type="button" className="button" aria-disabled={busy} onClick={publish}>
          {busy ? "Отправляем…" : "Подтвердить и отправить ученику"}
        </button>
      </form>
    </div>
  );
}

/** Where the quote is in the work. Line breaks and spaces do not matter, as on the server. */
export function findQuote(text: string, quote: string): [start: number, end: number] | null {
  const words = quote.split(/\s+/).filter(Boolean).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (words.length === 0) return null;
  const match = new RegExp(words.join("\\s+")).exec(text);
  return match && [match.index, match.index + match[0].length];
}

/** The work as plain text, exactly what the model has read, with the quotes of the criteria marked. */
function Work({ text, quotes }: { text: string; quotes: string[] }) {
  const found = quotes.map((quote) => findQuote(text, quote));
  // Quotes may overlap, so the text is cut at every edge.
  const edges = [...new Set([0, text.length, ...found.flatMap((range) => range ?? [])])].sort((a, b) => a - b);
  return (
    <section className="work" aria-label="Работа ученика" tabIndex={0}>
      <p className="written">
        {edges.slice(0, -1).map((start, i) => {
          const end = edges[i + 1]!;
          const numbers = found.flatMap((range, n) => (range && range[0] <= start && end <= range[1] ? [n + 1] : []));
          const part = text.slice(start, end);
          return numbers.length ? <mark key={start} data-criteria={numbers.join(" ")}>{part}</mark> : part;
        })}
      </p>
    </section>
  );
}
