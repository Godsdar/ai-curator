import { createContext, type ReactNode, use, useCallback, useEffect, useMemo, useState } from "react";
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

type State =
  | { status: "loading" }
  | { status: "guest" }
  | { status: "failed"; message: string }
  | { status: "ready"; user: User };

interface Props {
  children: ReactNode;
  login: (onLogin: (user: User) => void) => ReactNode;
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
      if (error.status === 401) setState({ status: "guest" });
      return error.message;
    }
    console.error(error);
    return "Что-то сломалось на странице. Обновите её";
  }, []);

  const logout = useCallback(async () => {
    await api.logout();
    setState({ status: "guest" });
  }, []);

  const user = state.status === "ready" ? state.user : null;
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
  if (!value) return login((user) => setState({ status: "ready", user }));
  return <AuthContext value={value}>{children}</AuthContext>;
}
