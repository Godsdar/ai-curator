import type { Role } from "../api.ts";
import { useAuth } from "../auth.tsx";
import { PageTitle } from "../ui.tsx";

const EMPTY: Record<Exclude<Role, "admin">, string> = {
  student: "Курсов пока нет. Когда администратор запишет вас на курс, он появится здесь.",
  teacher: "Курсов пока нет. Когда администратор назначит вас преподавателем, курс появится здесь.",
};

export function HomePage({ role }: { role: Exclude<Role, "admin"> }) {
  const { user } = useAuth();
  return (
    <>
      <PageTitle>Мои курсы</PageTitle>
      <p>Здравствуйте, {user.full_name}.</p>
      <p className="empty">{EMPTY[role]}</p>
    </>
  );
}
