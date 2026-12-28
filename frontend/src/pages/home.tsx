import type { Role } from "../api.ts";
import { useAuth } from "../auth.tsx";

const EMPTY: Record<Exclude<Role, "admin">, { title: string; text: string }> = {
  student: {
    title: "Мои курсы",
    text: "Курсов пока нет. Когда администратор запишет вас на курс, он появится здесь.",
  },
  teacher: {
    title: "Курсы, которые я веду",
    text: "Курсов пока нет. Когда администратор назначит вас преподавателем, курс появится здесь.",
  },
};

export function HomePage({ role }: { role: Exclude<Role, "admin"> }) {
  const { user } = useAuth();
  const { title, text } = EMPTY[role];
  return (
    <>
      <h1>{title}</h1>
      <p>Здравствуйте, {user.full_name}.</p>
      <p className="empty">{text}</p>
    </>
  );
}
