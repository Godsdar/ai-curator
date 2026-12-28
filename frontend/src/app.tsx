import { BrowserRouter, Navigate, NavLink, Route, Routes } from "react-router";
import type { Role } from "./api.ts";
import { AuthProvider, useAction, useAuth } from "./auth.tsx";
import { HomePage } from "./pages/home.tsx";
import { LoginPage } from "./pages/login.tsx";
import { UsersPage } from "./pages/users.tsx";
import { ROLE_NAMES } from "./ui.tsx";

const HOME: Record<Role, { path: string; name: string }> = {
  student: { path: "/courses", name: "Мои курсы" },
  teacher: { path: "/teaching", name: "Мои курсы" },
  admin: { path: "/users", name: "Пользователи" },
};

function Shell() {
  const { user, logout } = useAuth();
  const { busy, error, run } = useAction();
  const home = HOME[user.role];
  return (
    <div className="sheet">
      <header className="margin">
        <p className="brand">Куратор</p>
        <nav aria-label="Разделы"><NavLink to={home.path}>{home.name}</NavLink></nav>
        <div className="who">
          <p>{user.full_name}</p>
          <p className="note">{ROLE_NAMES[user.role]}</p>
          <button type="button" className="button-outlined" aria-disabled={busy}
            onClick={() => void run(logout)}>{busy ? "Выходим…" : "Выйти"}</button>
          {error && <p className="note note-error" role="alert">Выйти не удалось. {error.message}</p>}
        </div>
      </header>
      <main className="page">
        {/* Pages depend on the role only for convenience. The server checks permissions. */}
        <Routes>
          {user.role === "student" && <Route path="/courses" element={<HomePage role="student" />} />}
          {user.role === "teacher" && <Route path="/teaching" element={<HomePage role="teacher" />} />}
          {user.role === "admin" && <Route path="/users" element={<UsersPage />} />}
          <Route path="*" element={<Navigate to={home.path} replace />} />
        </Routes>
      </main>
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider login={(onLogin, notice) => <LoginPage onLogin={onLogin} notice={notice} />}>
        <Shell />
      </AuthProvider>
    </BrowserRouter>
  );
}
