import { type FormEvent, useState } from "react";
import { api, type User } from "../api.ts";
import { Alert, Field } from "../ui.tsx";

export function LoginPage({ onLogin }: { onLogin: (user: User) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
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
        <h1>Вход в школу</h1>
        <form className="form" onSubmit={submit}>
          <Alert>{error}</Alert>
          <Field label="Почта" name="email" type="email" autoComplete="username" required autoFocus />
          <Field label="Пароль" name="password" type="password" autoComplete="current-password" required />
          <button className="button" disabled={busy}>{busy ? "Входим…" : "Войти"}</button>
        </form>
        <p className="aside">Нет доступа? Учётную запись создаёт администратор школы.</p>
      </main>
    </div>
  );
}
