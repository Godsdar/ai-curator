import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, api, type Application, type ApplicationPage, type CrmStatus } from "../api.ts";
import { useAction } from "../auth.tsx";
import { useLoad } from "../load.ts";
import { Alert, Field, Loaded, PageTitle } from "../ui.tsx";

const PAGE_SIZE = 20;
const POLL_MS = 2000;

const FILTERS: { value: CrmStatus | ""; name: string }[] = [
  { value: "", name: "Все" },
  { value: "failed", name: "Не отправленные" },
  { value: "waiting", name: "Отправляются" },
  { value: "not_connected", name: "Ждут подключения CRM" },
  { value: "sent", name: "Со сделкой в CRM" },
];

// The first five pass by themselves, the rest need a person.
const ERRORS: Record<string, string> = {
  limit: "CRM просит присылать запросы реже.",
  no_connection: "CRM не отвечает.",
  crm_error: "В CRM произошла ошибка.",
  bad_response: "CRM ответила непонятно. Проверьте, что адрес вебхука ведёт в Битрикс24.",
  not_found_yet: "Сделка уже создана, но CRM её пока не показывает.",
  bad_webhook: "CRM не приняла вебхук. Создайте новый и замените адрес на сервере.",
  no_rest: "В Битрикс24 выключен REST API. Он доступен на платных тарифах.",
  no_rights: "Вебхуку не хватает прав. Добавьте ему доступ к CRM в Битрикс24.",
  bad_settings: "CRM не нашла воронку, стадию или сотрудника. Исправьте настройки внизу страницы.",
  bad_contact: "CRM не приняла имя, почту или телефон. Создайте сделку вручную.",
};
const UNKNOWN_ERROR = "CRM отказалась создать сделку. Причина записана в журнале сервера.";

export function ApplicationsPage() {
  const [filter, setFilter] = useState<CrmStatus | "">("");
  const [offset, setOffset] = useState(0);
  return (
    <>
      <PageTitle>Заявки</PageTitle>
      <div className="field filter">
        <label htmlFor="filter">Показать</label>
        <select id="filter" value={filter}
          onChange={(e) => { setFilter(e.target.value as CrmStatus | ""); setOffset(0); }}>
          {FILTERS.map(({ value, name }) => <option key={value} value={value}>{name}</option>)}
        </select>
      </div>
      {/* The key: a late answer for another filter or page has nowhere to go. */}
      <List key={`${filter} ${offset}`} filter={filter} offset={offset} go={setOffset} />
      <Settings />
    </>
  );
}

interface ListProps {
  filter: CrmStatus | "";
  offset: number;
  go: (offset: number) => void;
}

function List({ filter, offset, go }: ListProps) {
  const page = useLoad(() => api.applications(filter, offset, PAGE_SIZE));
  const { data, error, reload } = page;

  useEffect(() => {
    // Every answer is a new object, so the timer starts again while something is being sent.
    if (error || !data?.items.some((a) => a.crm_status === "waiting")) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [data, error, reload]);

  return (
    <Loaded from={page}>
      {({ items, total, failed }: ApplicationPage) => (
        <>
          {failed > 0 && filter !== "failed" && <Alert>Не отправлено в CRM: {failed}</Alert>}
          {items.length === 0
            ? <p className="empty">{filter ? "Таких заявок нет." : "Заявок пока нет. Форма для них открыта всем по адресу /apply."}</p>
            : <ul className="rows">{items.map((a) => <Row key={a.id} application={a} onChanged={reload} />)}</ul>}
          {(total > PAGE_SIZE || offset > 0) && (
            <nav className="pager" aria-label="Страницы списка">
              <button type="button" className="button-outlined" disabled={offset === 0}
                onClick={() => go(offset - PAGE_SIZE)}>Назад</button>
              <span>{items.length > 0 ? `${offset + 1}–${offset + items.length}` : 0} из {total}</span>
              <button type="button" className="button-outlined" disabled={offset + PAGE_SIZE >= total}
                onClick={() => go(offset + PAGE_SIZE)}>Дальше</button>
            </nav>
          )}
        </>
      )}
    </Loaded>
  );
}

function describe({ crm_status, crm_deal_id, crm_error }: Application): string {
  const reason = crm_error ? ERRORS[crm_error] ?? UNKNOWN_ERROR : "";
  switch (crm_status) {
    case "sent": return `Сделка № ${crm_deal_id}`;
    case "not_connected": return "CRM не подключена";
    case "waiting": return reason ? `Попробуем ещё раз. ${reason}` : "Отправляется в CRM";
    case "failed": return `Не отправлена. ${reason}`;
  }
}

function Row({ application, onChanged }: { application: Application; onChanged: () => void }) {
  const { busy, error, run } = useAction();
  const { full_name, email, phone, other_phone, course_title, created_at, crm_status } = application;
  const retry = () =>
    run(async () => {
      try {
        await api.retryApplication(application.id);
      } catch (e) {
        // Someone else has pressed the button first. The new state says it all.
        if (!(e instanceof ApiError && e.code === "not_failed")) throw e;
      }
      onChanged();
    });
  return (
    <li className="application">
      <div>
        <p>{full_name}</p>
        <p className="note"><a href={`tel:${phone}`}>{phone}</a></p>
        <p className="note"><a href={`mailto:${email}`}>{email}</a></p>
        {other_phone && <p className="note">В повторной заявке: <a href={`tel:${other_phone}`}>{other_phone}</a></p>}
      </div>
      <div>
        <p>{course_title}</p>
        <p className="note">{formatTime(created_at)}</p>
      </div>
      <div className="state">
        <p className={crm_status === "failed" ? "note-error" : undefined} role="status">{describe(application)}</p>
        {crm_status === "failed" && (
          <button type="button" className="button-outlined" aria-disabled={busy}
            aria-label={`Отправить ещё раз: ${full_name}`} onClick={() => void retry()}>Отправить ещё раз</button>
        )}
      </div>
      {error && <Alert>{error.message}</Alert>}
    </li>
  );
}

function formatTime(time: string): string {
  return new Date(time).toLocaleString("ru", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
}

function Settings() {
  const settings = useLoad(api.crmSettings);
  const { busy, error, run } = useAction();
  const [done, setDone] = useState("");
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [error]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (name: string) => String(data.get(name)).trim();
    const number = (name: string) => (text(name) ? Number(text(name)) : null);
    void run(async () => {
      setDone("");
      settings.setData(await api.saveCrmSettings({
        pipeline_id: number("pipeline_id"),
        stage_id: text("stage_id") || null,
        responsible_id: number("responsible_id"),
      }));
      setDone("Настройки сохранены, они действуют для новых сделок");
    });
  }

  const fields = error?.fields ?? {};
  return (
    <section>
      <h2>Куда попадают сделки</h2>
      <Loaded from={settings}>
        {(saved) => (
          <form ref={form} className="form" onSubmit={submit}>
            <p className="aside">
              {saved.connected
                ? "Битрикс24 подключён. Пустое поле значит, что CRM выберет сама: основную воронку, её первую стадию и владельца вебхука."
                : "Битрикс24 не подключён. Заявки сохраняются здесь и уйдут в CRM после подключения. Адрес вебхука задаётся на сервере, в переменной BITRIX_WEBHOOK_URL."}
            </p>
            <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
            <Field label="Номер воронки" name="pipeline_id" type="number" min={0} max={2147483647}
              defaultValue={saved.pipeline_id ?? ""} error={fields.pipeline_id} />
            <Field label="Код стадии" name="stage_id" maxLength={50} hint="Например, C9:NEW"
              defaultValue={saved.stage_id ?? ""} error={fields.stage_id} />
            <Field label="Номер ответственного сотрудника" name="responsible_id" type="number" min={0} max={2147483647}
              defaultValue={saved.responsible_id ?? ""} error={fields.responsible_id} />
            <button className="button" aria-disabled={busy}>Сохранить настройки</button>
            <p className="saved" role="status">{done}</p>
          </form>
        )}
      </Loaded>
    </section>
  );
}
