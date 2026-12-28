import { Activity, createContext, type ReactNode, use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, type User } from "./api.ts";

interface Auth {
  user: User;
  logout: () => Promise<void>;
  /** Returns the error text. If the session has ended, opens the sign-in form. */
  explain: (error: unknown) => string;
}

const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const auth = use(AuthContext);
  if (!auth) throw new Error("useAuth was called outside AuthProvider");
  return auth;
}

interface Failure {
  message: string;
  fields: Record<string, string>;
}

/** Runs one request at a time and keeps its error. */
export function useAction() {
  const { explain } = useAuth();
  const running = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Failure | null>(null);

  async function run(action: () => Promise<void>) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      const message = explain(e);
      // After signing in again, "please sign in" next to the form would be confusing.
      if (e instanceof ApiError && e.status === 401) return;
      setError({ message, fields: e instanceof ApiError ? e.fields : {} });
    } finally {
      running.current = false;
      setBusy(false);
    }
  }
  return { busy, error, run };
}

type State =
  | { status: "loading" }
  | { status: "guest" }
  | { status: "failed"; message: string }
  | { status: "ready"; user: User }
  | { status: "expired"; user: User };

interface Props {
  children: ReactNode;
  login: (onLogin: (user: User) => void, notice?: string) => ReactNode;
}

export function AuthProvider({ children, login }: Props) {
  const [state, setState] = useState<State>({ status: "loading" });

  const load = useCallback(() => {
    setState({ status: "loading" });
    api.me().then(
      (user) => setState({ status: "ready", user }),
      (error: unknown) => {
        const isGuest = error instanceof ApiError && error.status === 401;
        // A server failure is not "you are signed out": people would retype the password for nothing.
        setState(isGuest ? { status: "guest" } : { status: "failed", message: String((error as Error).message) });
      },
    );
  }, []);
  useEffect(load, [load]);

  const explain = useCallback((error: unknown) => {
    if (error instanceof ApiError) {
      if (error.status === 401) {
        setState((s) => (s.status === "ready" ? { status: "expired", user: s.user } : s));
      }
      // Someone may have changed our role while the page was open: show what we can do now.
      if (error.status === 403) {
        api.me().then((user) => setState({ status: "ready", user }), () => undefined);
      }
      return error.message;
    }
    console.error(error);
    return "Что-то сломалось на странице. Обновите её";
  }, []);

  const logout = useCallback(async () => {
    await api.logout();
    setState({ status: "guest" });
  }, []);

  const user = state.status === "ready" || state.status === "expired" ? state.user : null;
  const value = useMemo(() => (user ? { user, logout, explain } : null), [user, logout, explain]);

  if (state.status === "loading") return <p className="notice" role="status">Загружаем…</p>;
  if (state.status === "failed") {
    return (
      <div className="notice" role="alert">
        <p>{state.message}</p>
        <button type="button" className="button" onClick={load}>Повторить</button>
      </div>
    );
  }

  const enter = (entered: User) => setState({ status: "ready", user: entered });
  if (!value) return login(enter);
  const expired = state.status === "expired";
  return (
    <>
      {expired && login(enter, "Сессия закончилась. Войдите снова: введённое на странице сохранится.")}
      {/* The hidden page keeps an unfinished form. Another user gets a new page because of the key. */}
      <Activity key={value.user.id} mode={expired ? "hidden" : "visible"}>
        <AuthContext value={value}>{children}</AuthContext>
      </Activity>
    </>
  );
}
