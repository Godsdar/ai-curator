import { type FormEvent, useEffect, useRef, useState } from "react";
import { api, type NewUser, type Role, type User, type UserChanges, type UserPage } from "../api.ts";
import { useAction, useAuth } from "../auth.tsx";
import { Alert, Field, PageTitle, ROLE_NAMES, RoleOptions } from "../ui.tsx";

const PAGE_SIZE = 20;

export function UsersPage() {
  const { user: me, explain } = useAuth();
  // A new object asks for a reload even when the offset is the same.
  const [wanted, setWanted] = useState({ offset: 0 });
  // The offset is kept with the rows, so the counter always describes what is on the screen.
  const [page, setPage] = useState<(UserPage & { offset: number }) | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    // A late answer to an earlier request must not replace a newer page.
    let current = true;
    api.users(wanted.offset, PAGE_SIZE).then(
      (loaded) => {
        if (!current) return;
        setPage({ ...loaded, offset: wanted.offset });
        setError("");
      },
      (e: unknown) => current && setError(explain(e)),
    );
    return () => void (current = false);
  }, [wanted, explain]);

  const go = (offset: number) => setWanted({ offset });
  const replace = (saved: User) =>
    setPage((p) => p && { ...p, items: p.items.map((u) => (u.id === saved.id ? saved : u)) });

  return (
    <>
      <PageTitle>Пользователи</PageTitle>
      {error && (
        <div className="retry">
          <Alert>{error}</Alert>
          <button type="button" className="button-outlined" onClick={() => go(wanted.offset)}>Повторить</button>
        </div>
      )}
      {page && (
        <>
          <ul className="people">
            {page.items.map((user) => (
              <Person key={user.id} user={user} isMe={user.id === me.id} onSaved={replace} />
            ))}
          </ul>
          {page.total > PAGE_SIZE && (
            <nav className="pager" aria-label="Страницы списка">
              <button type="button" className="button-outlined" disabled={page.offset === 0}
                onClick={() => go(page.offset - PAGE_SIZE)}>Назад</button>
              <span>{page.offset + 1}–{page.offset + page.items.length} из {page.total}</span>
              <button type="button" className="button-outlined"
                disabled={page.offset + PAGE_SIZE >= page.total}
                onClick={() => go(page.offset + PAGE_SIZE)}>Дальше</button>
            </nav>
          )}
        </>
      )}
      <CreateUser onCreated={() => go(0)} />
    </>
  );
}

interface PersonProps {
  user: User;
  isMe: boolean;
  onSaved: (user: User) => void;
}

function Person({ user, isMe, onSaved }: PersonProps) {
  const { busy, error, run } = useAction();
  const [role, setRole] = useState(user.role);
  const [editsPassword, setEditsPassword] = useState(false);
  const [done, setDone] = useState("");
  const roleSelect = useRef<HTMLSelectElement>(null);
  const passwordButton = useRef<HTMLButtonElement>(null);

  const save = (changes: UserChanges, after?: () => void) =>
    run(async () => {
      setDone("");
      onSaved(await api.updateUser(user.id, changes));
      after?.();
    });

  function savePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = String(new FormData(event.currentTarget).get("password"));
    void save({ password }, () => {
      setEditsPassword(false);
      setDone(user.role === "student" ? "Пароль изменён, прежние входы закрыты, Telegram отключён" : "Пароль изменён, прежние входы закрыты");
      passwordButton.current?.focus();
    });
  }

  const details = [user.email, user.is_demo && "демо", !user.is_active && "доступ закрыт"];
  return (
    <li className={user.is_active ? "person" : "person blocked"}>
      <div className="person-name">
        <p>{user.full_name}</p>
        <p className="note">{details.filter(Boolean).join(", ")}</p>
      </div>
      {isMe ? (
        // Otherwise one wrong click would take away your own access.
        <p className="person-role">{ROLE_NAMES[user.role]}, это вы</p>
      ) : (
        <>
          <select ref={roleSelect} className="person-role" aria-label={`Роль: ${user.full_name}`}
            value={role} onChange={(e) => setRole(e.target.value as Role)}>
            <RoleOptions />
          </select>
          <div className="person-actions">
            {role === user.role ? (
              <>
                <button key="password" ref={passwordButton} type="button" className="button-outlined"
                  aria-label={`Сменить пароль: ${user.full_name}`} aria-expanded={editsPassword}
                  onClick={() => setEditsPassword(!editsPassword)}>Сменить пароль</button>
                <button key="access" type="button" className="button-outlined" aria-disabled={busy}
                  aria-label={`${user.is_active ? "Заблокировать" : "Разблокировать"}: ${user.full_name}`}
                  onClick={() => void save({ is_active: !user.is_active })}>
                  {user.is_active ? "Заблокировать" : "Разблокировать"}
                </button>
              </>
            ) : (
              // A role is granted by a separate button: in a list one key press picks another value.
              <>
                <button key="save" type="button" className="button-outlined" aria-disabled={busy}
                  aria-label={`Сохранить роль: ${user.full_name}`}
                  onClick={() => void save({ role }, () => roleSelect.current?.focus())}>Сохранить роль</button>
                <button key="cancel" type="button" className="button-outlined"
                  aria-label={`Отменить смену роли: ${user.full_name}`}
                  onClick={() => { setRole(user.role); roleSelect.current?.focus(); }}>Отмена</button>
              </>
            )}
          </div>
        </>
      )}
      {editsPassword && role === user.role && (
        <form className="person-more form" onSubmit={savePassword}>
          <Field label="Новый пароль" name="password" type="password" autoComplete="new-password" autoFocus
            required minLength={12} maxLength={128} error={error?.fields.password}
            hint="Не короче 12 символов. Передайте его человеку сами: система письма не отправляет." />
          <button className="button" aria-disabled={busy}>Сохранить пароль</button>
        </form>
      )}
      {error && !error.fields.password && <div className="person-more"><Alert>{error.message}</Alert></div>}
      <p className="person-more saved" role="status">{done}</p>
    </li>
  );
}

function CreateUser({ onCreated }: { onCreated: () => void }) {
  const { busy, error, run } = useAction();
  const [created, setCreated] = useState("");
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [error]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    void run(async () => {
      setCreated("");
      const user = await api.createUser(Object.fromEntries(new FormData(form)) as unknown as NewUser);
      setCreated(`Пользователь создан: ${user.full_name}`);
      form.reset();
      form.querySelector("input")?.focus();
      onCreated();
    });
  }

  const fields = error?.fields ?? {};
  return (
    <section>
      <h2>Новый пользователь</h2>
      <form ref={formRef} className="form" onSubmit={submit}>
        <p className="saved" role="status">{created}</p>
        {/* When the error belongs to a field, it is shown there and the field gets the focus. */}
        <Alert>{Object.keys(fields).length === 0 && error?.message}</Alert>
        <Field label="Имя и фамилия" name="full_name" required maxLength={200} error={fields.full_name} />
        <Field label="Почта" name="email" type="email" autoComplete="off" required error={fields.email} />
        <div className="field">
          <label htmlFor="new-role">Роль</label>
          <select id="new-role" name="role"><RoleOptions /></select>
        </div>
        <Field label="Пароль" name="password" type="password" autoComplete="new-password"
          required minLength={12} maxLength={128} error={fields.password}
          hint="Не короче 12 символов. Передайте его человеку сами: система письма не отправляет." />
        <button className="button" aria-disabled={busy}>Создать пользователя</button>
      </form>
    </section>
  );
}
