import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { api, type User } from "../api.ts";
import { Alert, Field, PageTitle } from "../ui.tsx";

interface Props {
  onLogin: (user: User) => void;
  notice?: string;
}

export function LoginPage({ onLogin, notice }: Props) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      onLogin(await api.login(String(form.get("email")), String(form.get("password"))));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="sheet sheet-login">
      <div className="margin"><p className="brand">Куратор</p></div>
      <main className="page">
        <PageTitle>Вход в школу</PageTitle>
        {notice && <p role="status">{notice}</p>}
        <form className="form" onSubmit={submit}>
          <Alert>{error}</Alert>
          <Field label="Почта" name="email" type="email" autoComplete="username" required autoFocus />
          <Field label="Пароль" name="password" type="password" autoComplete="current-password" required />
          <button className="button" aria-disabled={busy}>{busy ? "Входим…" : "Войти"}</button>
        </form>
        <p className="aside">Нет доступа или забыли пароль? Обратитесь к администратору школы.</p>
        {/* Not when the session has expired: leaving would lose the page that waits underneath. */}
        {!notice && <p><Link to="/apply">Оставить заявку на курс</Link></p>}
      </main>
    </div>
  );
}
