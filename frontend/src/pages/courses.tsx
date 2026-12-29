import { Link, useNavigate } from "react-router";
import { api, type Role } from "../api.ts";
import { useAuth } from "../auth.tsx";
import { useLoad } from "../load.ts";
import { Telegram } from "../telegram.tsx";
import { Loaded, PageTitle, TitleForm } from "../ui.tsx";

const EMPTY: Record<Role, string> = {
  student: "Курсов пока нет. Когда администратор запишет вас на курс, он появится здесь.",
  teacher: "Курсов пока нет. Когда администратор назначит вас преподавателем, курс появится здесь.",
  admin: "Курсов пока нет. Создайте первый.",
};

export function CoursesPage() {
  const { user } = useAuth();
  const courses = useLoad(api.courses);
  const navigate = useNavigate();
  return (
    <>
      <PageTitle>{user.role === "admin" ? "Курсы" : "Мои курсы"}</PageTitle>
      <Loaded from={courses}>
        {({ items }) => items.length === 0 ? <p className="empty">{EMPTY[user.role]}</p> : (
          <ul className="rows">
            {items.map((course) => (
              <li key={course.id} className="course">
                <Link className="title" to={`/courses/${course.id}`}>{course.title}</Link>
                {course.description && <p>{course.description}</p>}
                {!course.is_published && <p className="note">Черновик, ученики его не видят</p>}
              </li>
            ))}
          </ul>
        )}
      </Loaded>
      {user.role === "student" && <Telegram />}
      {user.role === "admin" && (
        <section>
          <h2>Новый курс</h2>
          <TitleForm label="Название" button="Создать курс"
            hint="Сначала появится черновик. Уроки и людей добавите на странице курса."
            create={async (title) => void navigate(`/courses/${(await api.createCourse(title)).id}`)} />
        </section>
      )}
    </>
  );
}
