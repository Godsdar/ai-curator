import { Link } from "react-router";
import { api, type QueueItem } from "../api.ts";
import { useLoad } from "../load.ts";
import { formatTime, Loaded, PageTitle } from "../ui.tsx";

const DRAFTS: Record<QueueItem["status"], string> = {
  submitted: "Черновик в очереди",
  drafting: "Черновик готовится",
  draft_ready: "Черновик готов",
  draft_failed: "Без черновика",
  published: "Проверено",
};

/** When and where the work was submitted. */
export function describe({ attempt_no, submitted_at, due_at }: QueueItem): string {
  const late = due_at && new Date(submitted_at) > new Date(due_at) ? ", после срока" : "";
  return `Попытка ${attempt_no}, сдана ${formatTime(submitted_at)}${late}`;
}

export function ReviewsPage() {
  const queue = useLoad(api.reviewQueue);
  return (
    <>
      <PageTitle>Проверки</PageTitle>
      <Loaded from={queue}>
        {({ items, waiting }) => waiting === 0 ? (
          <p className="empty">Все работы проверены. Новые появятся здесь, когда ученики их сдадут.</p>
        ) : (
          <>
            <p>Ждут проверки: {waiting}. Сверху те, кто ждёт дольше всех.</p>
            <ul className="rows">
              {items.map((item) => (
                <li key={item.submission_id} className="waiting">
                  <div>
                    <Link className="title" to={`/reviews/${item.submission_id}`}>{item.student_name}: {item.assignment_title}</Link>
                    <p className="note">{item.course_title}, урок «{item.lesson_title}»</p>
                    <p className="note">{describe(item)}</p>
                  </div>
                  <p className={item.status === "draft_ready" ? "done" : "note"}>{DRAFTS[item.status]}</p>
                </li>
              ))}
            </ul>
            {waiting > items.length && <p className="note">Показаны первые {items.length}. Остальные появятся, когда вы проверите эти.</p>}
          </>
        )}
      </Loaded>
    </>
  );
}
