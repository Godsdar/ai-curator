import { type FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, api, type NewUser, type Role, type User, type UserPage } from "../api.ts";
import { useAuth } from "../auth.tsx";
import { Alert, Field, RoleOptions } from "../ui.tsx";

const PAGE_SIZE = 20;

export function UsersPage() {
  const { explain } = useAuth();
  const [page, setPage] = useState<UserPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");

  const load = useCallback(
    () => api.users(offset, PAGE_SIZE).then(setPage, (e: unknown) => setError(explain(e))),
    [offset, explain],
  );
  useEffect(() => void load(), [load]);

  async function update(user: User, changes: Partial<Pick<User, "role" | "is_active">>) {
    setError("");
    try {
      const saved = await api.updateUser(user.id, changes);
      setPage((p) => p && { ...p, items: p.items.map((u) => (u.id === saved.id ? saved : u)) });
    } catch (e) {
      setError(explain(e));
    }
  }

  return (
    <>
      <h1>Пользователи</h1>
      <Alert>{error}</Alert>
      {page && (
        <>
          <div className="table-scroll">
            <table>
              <thead>
                <tr><th>Имя</th><th>Почта</th><th>Роль</th><th>Доступ</th></tr>
              </thead>
              <tbody>
                {page.items.map((user) => (
                  <tr key={user.id} className={user.is_active ? undefined : "blocked"}>
                    <td>{user.full_name}{user.is_demo && <span className="tag">демо</span>}</td>
                    <td>{user.email}</td>
                    <td>
                      <select
                        aria-label={`Роль: ${user.full_name}`}
                        value={user.role}
                        onChange={(e) => void update(user, { role: e.target.value as Role })}
                      >
                        <RoleOptions />
                      </select>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="button-outlined"
                        aria-label={`${user.is_active ? "Заблокировать" : "Разблокировать"}: ${user.full_name}`}
                        onClick={() => void update(user, { is_active: !user.is_active })}
                      >
                        {user.is_active ? "Заблокировать" : "Разблокировать"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {page.total > PAGE_SIZE && (
            <nav className="pager" aria-label="Страницы списка">
              <button type="button" className="button-outlined" disabled={offset === 0}
                onClick={() => setOffset(offset - PAGE_SIZE)}>Назад</button>
              <span>{offset + 1}–{Math.min(offset + PAGE_SIZE, page.total)} из {page.total}</span>
              <button type="button" className="button-outlined" disabled={offset + PAGE_SIZE >= page.total}
                onClick={() => setOffset(offset + PAGE_SIZE)}>Дальше</button>
            </nav>
          )}
        </>
      )}
      <CreateUser onCreated={() => (offset === 0 ? void load() : setOffset(0))} />
    </>
  );
}

function CreateUser({ onCreated }: { onCreated: () => void }) {
  const { explain } = useAuth();
  const [error, setError] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [created, setCreated] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setBusy(true);
    setError("");
    setFields({});
    setCreated("");
    try {
      const user = await api.createUser(Object.fromEntries(new FormData(form)) as unknown as NewUser);
      setCreated(`Пользователь создан: ${user.full_name}`);
      form.reset();
      onCreated();
    } catch (e) {
      setError(explain(e));
      if (e instanceof ApiError) setFields(e.fields);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h2>Новый пользователь</h2>
      <form className="form" onSubmit={submit}>
        <Alert>{error}</Alert>
        <Field label="Имя и фамилия" name="full_name" required maxLength={200} error={fields.full_name} />
        <Field label="Почта" name="email" type="email" autoComplete="off" required error={fields.email} />
        <div className="field">
          <label htmlFor="new-role">Роль</label>
          <select id="new-role" name="role"><RoleOptions /></select>
        </div>
        <Field label="Пароль" name="password" type="password" autoComplete="new-password"
          required minLength={12} maxLength={128} error={fields.password}
          hint="Не короче 12 символов. Передайте его человеку сами: система письма не отправляет." />
        <button className="button" disabled={busy}>Создать пользователя</button>
        <p className="saved" role="status">{created}</p>
      </form>
    </section>
  );
}
