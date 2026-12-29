export type Role = "student" | "teacher" | "admin";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  is_demo: boolean;
  created_at: string;
}

export interface UserPage {
  items: User[];
  total: number;
}

export interface NewUser {
  email: string;
  full_name: string;
  role: Role;
  password: string;
}

export type UserChanges = Partial<Pick<User, "role" | "is_active"> & { password: string }>;

export interface Course {
  id: string;
  title: string;
  description: string;
  is_published: boolean;
  is_demo: boolean;
}

export interface LessonBrief {
  id: string;
  position: number;
  title: string;
  is_published: boolean;
  completed: boolean;
}

export interface CourseDetails extends Course {
  lessons: LessonBrief[];
}

export interface Lesson extends LessonBrief {
  course_id: string;
  course_title: string;
  body_md: string;
}

export interface Material {
  id: string;
  original_name: string;
  kind: "pdf" | "docx" | "markdown";
  size_bytes: number;
  status: "queued" | "processing" | "ready" | "failed";
  error_code: string | null;
  chunk_count: number;
}

export interface Chunk {
  ordinal: number;
  text: string;
  heading_path: string[];
  page_from: number | null;
  page_to: number | null;
}

export interface LlmModel {
  provider: string;
  model: string;
  /** The texts leave the school. */
  is_external: boolean;
  input_price: string | null;
  output_price: string | null;
}

export interface LlmSettings {
  current: LlmModel;
  available: LlmModel[];
  /** The chosen model, if it cannot be used now and another one answers instead. */
  missing: string | null;
  has_key: boolean;
  spent_today_usd: string;
  daily_limit_usd: number;
}

export interface LlmCheck {
  model: string;
  ok: boolean;
  latency_ms: number;
  message: string;
}

export type Person = Pick<User, "id" | "full_name" | "email">;
export type Members = "teachers" | "students";
export type CourseChanges = Partial<Pick<Course, "title" | "description" | "is_published">>;
export type LessonChanges = Partial<Pick<Lesson, "title" | "body_md" | "is_published">>;

interface ErrorBody {
  error?: { code?: string; message?: string; fields?: { field: string; message: string }[] };
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
  }
}

async function toError(response: Response): Promise<ApiError> {
  // When the backend is down, Nginx answers with HTML, so the body may not be JSON.
  const body = (await response.json().catch(() => ({}))) as ErrorBody;
  const fields = Object.fromEntries((body.error?.fields ?? []).map((f) => [f.field, f.message]));
  return new ApiError(
    response.status,
    body.error?.code ?? "unexpected",
    body.error?.message ?? "Сервер не ответил. Попробуйте ещё раз",
    fields,
  );
}

function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (body === undefined) return send(path, { method });
  return send(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

async function send<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(0, "network", "Нет связи с сервером. Проверьте интернет");
  }
  if (!response.ok) throw await toError(response);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  me: () => request<User>("GET", "/auth/me"),
  login: (email: string, password: string) =>
    request<User>("POST", "/auth/login", { email, password }),
  logout: () => request<void>("POST", "/auth/logout"),
  users: (offset: number, limit: number) =>
    request<UserPage>("GET", `/admin/users?offset=${offset}&limit=${limit}`),
  findUsers: (role: Role, q: string, limit: number) =>
    request<UserPage>("GET", `/admin/users?${new URLSearchParams({ role, q, limit: String(limit) })}`),
  createUser: (user: NewUser) => request<User>("POST", "/admin/users", user),
  updateUser: (id: string, changes: UserChanges) =>
    request<User>("PATCH", `/admin/users/${id}`, changes),
  llmSettings: () => request<LlmSettings>("GET", "/admin/settings/llm"),
  chooseModel: ({ provider, model }: LlmModel) =>
    request<LlmSettings>("PUT", "/admin/settings/llm", { provider, model }),
  checkModel: () => request<LlmCheck>("POST", "/admin/settings/llm/check"),

  courses: () => request<{ items: Course[] }>("GET", "/courses"),
  course: (id: string) => request<CourseDetails>("GET", `/courses/${id}`),
  createCourse: (title: string) => request<Course>("POST", "/courses", { title }),
  updateCourse: (id: string, changes: CourseChanges) => request<Course>("PATCH", `/courses/${id}`, changes),
  people: (id: string) => request<Record<Members, Person[]>>("GET", `/courses/${id}/people`),
  addPerson: (id: string, group: Members, userId: string) =>
    request<void>("PUT", `/courses/${id}/${group}/${userId}`),
  removePerson: (id: string, group: Members, userId: string) =>
    request<void>("DELETE", `/courses/${id}/${group}/${userId}`),

  createLesson: (courseId: string, title: string) =>
    request<Lesson>("POST", `/courses/${courseId}/lessons`, { title }),
  lesson: (id: string) => request<Lesson>("GET", `/lessons/${id}`),
  updateLesson: (id: string, changes: LessonChanges) => request<Lesson>("PATCH", `/lessons/${id}`, changes),
  setProgress: (id: string, completed: boolean) =>
    request<void>("PUT", `/lessons/${id}/progress`, { completed }),

  materials: (lessonId: string) => request<{ items: Material[] }>("GET", `/lessons/${lessonId}/materials`),
  material: (id: string) => request<Material & { chunks: Chunk[] }>("GET", `/materials/${id}`),
  // The body is the file itself, its name travels in a header.
  uploadMaterial: (lessonId: string, file: File) =>
    send<Material>(`/lessons/${lessonId}/materials`, {
      method: "POST",
      headers: { "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(file.name)}` },
      body: file,
    }),
  retryMaterial: (id: string) => request<Material>("POST", `/materials/${id}/retry`),
  deleteMaterial: (id: string) => request<void>("DELETE", `/materials/${id}`),
};
