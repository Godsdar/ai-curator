import { type ComponentProps, type FormEvent, type ReactNode, useEffect, useId, useRef } from "react";
import { Link } from "react-router";
import type { Role } from "./api.ts";
import { useAction } from "./auth.tsx";
import type { Loading } from "./load.ts";

export const ROLE_NAMES: Record<Role, string> = {
  student: "Ученик",
  teacher: "Преподаватель",
  admin: "Администратор",
};

const TIME = new Intl.DateTimeFormat("ru", { dateStyle: "medium", timeStyle: "short" });
/** In the time zone of the reader. */
export const formatTime = (iso: string) => TIME.format(new Date(iso));

export function RoleOptions() {
  return Object.entries(ROLE_NAMES).map(([value, name]) => (
    <option key={value} value={value}>{name}</option>
  ));
}

export function PageTitle({ children }: { children: string }) {
  useEffect(() => {
    document.title = `${children} | Куратор`;
  }, [children]);
  return <h1>{children}</h1>;
}

interface NoteProps {
  label: string;
  hint?: string;
  error?: string;
}

/** What every field has in common: the label, the hint or error, and their links to the input. */
function useField({ label, hint, error }: NoteProps) {
  const id = useId();
  const note = error ?? hint;
  return {
    attributes: {
      id,
      "aria-invalid": error ? true : undefined,
      "aria-describedby": note ? `${id}-note` : undefined,
    },
    wrap: (input: ReactNode) => (
      <div className="field">
        <label htmlFor={id}>{label}</label>
        {input}
        {note && <p id={`${id}-note`} className={error ? "note note-error" : "note"}>{note}</p>}
      </div>
    ),
  };
}

export function Field({ label, hint, error, ...input }: NoteProps & ComponentProps<"input">) {
  const { attributes, wrap } = useField({ label, hint, error });
  return wrap(<input {...attributes} {...input} />);
}

export function TextArea({ label, hint, error, ...input }: NoteProps & ComponentProps<"textarea">) {
  const { attributes, wrap } = useField({ label, hint, error });
  return wrap(<textarea {...attributes} {...input} />);
}

interface PublishFormProps {
  isPublished: boolean;
  busy: boolean;
  /** What to tell after saving. */
  done: string;
  className: string;
  children: ReactNode;
  onSave: (values: Record<string, string>, togglesPublished: boolean) => void;
}

/** Both buttons save the fields: otherwise "publish" would show the students an old text. */
export function PublishForm({ isPublished, busy, done, className, children, onSave }: PublishFormProps) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const { submitter } = event.nativeEvent as SubmitEvent;
    onSave(
      Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>,
      submitter?.getAttribute("value") === "toggle",
    );
  }
  return (
    <form className={className} onSubmit={submit}>
      {children}
      <div className="actions">
        <button className="button" aria-disabled={busy}>Сохранить</button>
        <button className="button-outlined" value="toggle" aria-disabled={busy}>
          {isPublished ? "Снять с публикации" : "Опубликовать"}
        </button>
      </div>
      <p className="saved" role="status">{done}</p>
    </form>
  );
}

export function Alert({ children }: { children: ReactNode }) {
  return children ? <p className="alert" role="alert">{children}</p> : null;
}

/** Shows the data, or that it is loading, or the reason why there is none. */
export function Loaded<T>({ from, children }: { from: Loading<T>; children: (data: T) => ReactNode }) {
  const { data, error, isMissing, reload } = from;
  if (isMissing) {
    return (
      <>
        <PageTitle>Страница не найдена</PageTitle>
        <p>Её удалили, или у вас нет к ней доступа. <Link to="/courses">Открыть курсы</Link></p>
      </>
    );
  }
  return (
    <>
      {error && (
        <div className="retry">
          <Alert>{error}</Alert>
          <button type="button" className="button-outlined" onClick={reload}>Повторить</button>
        </div>
      )}
      {data !== null ? children(data) : !error && <p className="note" role="status">Загружаем…</p>}
    </>
  );
}

interface TitleFormProps {
  label: string;
  button: string;
  hint?: string;
  create: (title: string) => Promise<void>;
}

/** Creates a draft from a title. The rest is filled in on its own page. */
export function TitleForm({ label, button, hint, create }: TitleFormProps) {
  const { busy, error, run } = useAction();
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    if (error) form.current?.querySelector("input")?.focus();
  }, [error]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const title = String(new FormData(event.currentTarget).get("title"));
    void run(() => create(title));
  }
  return (
    <form ref={form} className="form" onSubmit={submit}>
      <Alert>{!error?.fields.title && error?.message}</Alert>
      <Field label={label} name="title" required maxLength={200} hint={hint} error={error?.fields.title} />
      <button className="button" aria-disabled={busy}>{button}</button>
    </form>
  );
}
