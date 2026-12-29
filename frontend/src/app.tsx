import type { ComponentType } from "react";
import { BrowserRouter, Navigate, NavLink, Route, Routes, useParams } from "react-router";
import type { Role } from "./api.ts";
import { AuthProvider, useAction, useAuth } from "./auth.tsx";
import { ApplicationsPage } from "./pages/applications.tsx";
import { ApplyPage } from "./pages/apply.tsx";
import { AnalyticsPage } from "./pages/analytics.tsx";
import { ChatPage } from "./pages/chat.tsx";
import { CoursePage } from "./pages/course.tsx";
import { CoursesPage } from "./pages/courses.tsx";
import { LessonPage } from "./pages/lesson.tsx";
import { LoginPage } from "./pages/login.tsx";
import { ModelsPage } from "./pages/models.tsx";
import { QuestionsPage } from "./pages/questions.tsx";
import { ReviewPage } from "./pages/review.tsx";
import { ReviewsPage } from "./pages/reviews.tsx";
import { UsersPage } from "./pages/users.tsx";
import { ROLE_NAMES } from "./ui.tsx";

// The first section is the start page.
const SECTIONS: Record<Role, { path: string; name: string }[]> = {
  student: [{ path: "/courses", name: "Мои курсы" }],
  teacher: [
    { path: "/courses", name: "Мои курсы" },
    { path: "/reviews", name: "Проверки" },
    { path: "/questions", name: "Вопросы" },
  ],
  admin: [
    { path: "/users", name: "Пользователи" },
    { path: "/courses", name: "Курсы" },
    { path: "/questions", name: "Вопросы" },
    { path: "/models", name: "Модели" },
    { path: "/applications", name: "Заявки" },
  ],
};

/** A page about one object. Another address gives a new page, so nothing is left from the old one. */
function ById({ page: Page }: { page: ComponentType<{ id: string }> }) {
  const { id = "" } = useParams();
  return <Page key={id} id={id} />;
}

function Shell() {
  const { user, logout } = useAuth();
  const { busy, error, run } = useAction();
  const sections = SECTIONS[user.role];
  return (
    <div className="sheet">
      <header className="margin">
        <p className="brand">Куратор</p>
        <nav aria-label="Разделы">
          {sections.map(({ path, name }) => <NavLink key={path} to={path}>{name}</NavLink>)}
        </nav>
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
          <Route path="/courses" element={<CoursesPage />} />
          <Route path="/courses/:id" element={<ById page={CoursePage} />} />
          <Route path="/lessons/:id" element={<ById page={LessonPage} />} />
          {user.role === "student" && <Route path="/courses/:id/chat" element={<ById page={ChatPage} />} />}
          {user.role !== "student" && <Route path="/courses/:id/analytics" element={<ById page={AnalyticsPage} />} />}
          {user.role !== "student" && <Route path="/questions" element={<QuestionsPage />} />}
          {user.role === "admin" && <Route path="/users" element={<UsersPage />} />}
          {user.role === "admin" && <Route path="/models" element={<ModelsPage />} />}
          {user.role === "teacher" && <Route path="/reviews" element={<ReviewsPage />} />}
          {user.role === "teacher" && <Route path="/reviews/:id" element={<ById page={ReviewPage} />} />}
          {user.role === "admin" && <Route path="/applications" element={<ApplicationsPage />} />}
          <Route path="*" element={<Navigate to={sections[0]!.path} replace />} />
        </Routes>
      </main>
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        {/* The only page for people without an account. */}
        <Route path="/apply" element={<ApplyPage />} />
        <Route path="*" element={
          <AuthProvider login={(onLogin, notice) => <LoginPage onLogin={onLogin} notice={notice} />}>
            <Shell />
          </AuthProvider>
        } />
      </Routes>
    </BrowserRouter>
  );
}
