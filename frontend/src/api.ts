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

export interface NewStudent {
  email: string;
  full_name: string;
}

export interface StudentsAdded {
  /** The passwords come only once, the server does not keep them. */
  created: (NewStudent & { password: string })[];
  enrolled: Person[];
  refused: Person[];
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

export type HandoffStatus = "open" | "answered" | "closed";

export interface Citation {
  /** The number in the text of the answer: [1]. */
  marker: number;
  lesson_id: string;
  lesson_title: string;
  quote: string;
  heading_path: string[];
  page_from: number | null;
  page_to: number | null;
}

export interface Message {
  id: string;
  author: "student" | "assistant" | "teacher";
  status: "streaming" | "complete" | "refused" | "interrupted" | "failed";
  content: string;
  reply_to_id: string | null;
  created_at: string;
  citations: Citation[];
  handoff: HandoffStatus | null;
}

export interface Thread {
  id: string;
  course_id: string;
  created_at: string;
  title: string;
}

/** What the curator sends while answering. */
export type AnswerEvent =
  | { name: "meta"; data: { question_id: string; answer_id: string } }
  | { name: "delta"; data: { text: string } }
  | { name: "citation"; data: Citation }
  | { name: "refusal"; data: { reason: string; text: string } }
  | { name: "done"; data: { text: string } }
  | { name: "error"; data: { message: string } };

export interface Handoff {
  id: string;
  status: HandoffStatus;
  reason: "no_material" | "no_answer" | "no_citation" | "student_asked";
  created_at: string;
  course_id: string;
  course_title: string;
  student_name: string;
  question: string;
  curator_answer: string | null;
  teacher_answer: string | null;
}

export interface CriterionValues {
  title: string;
  description: string;
  max_score: number;
}

export interface Criterion extends CriterionValues {
  id: string;
}

export interface AssignmentValues {
  title: string;
  instructions_md: string;
  due_at: string | null;
  max_attempts: number;
  is_published: boolean;
}

export interface Assignment extends AssignmentValues {
  id: string;
  criteria: Criterion[];
  criteria_locked: boolean;
}

/** What a student knows about a work. There is nothing about a draft here, and the server sends nothing. */
export interface Submission {
  id: string;
  attempt_no: number;
  submitted_at: string;
  status: "under_review" | "reviewed";
}

export interface Result {
  summary: string;
  published_at: string;
  total: number;
  max_total: number;
  items: { title: string; max_score: number; score: number; quote: string; comment: string }[];
}

export type SubmissionDetails = Submission & { text: string; result: Result | null };

export interface QueueItem {
  submission_id: string;
  course_title: string;
  lesson_title: string;
  assignment_title: string;
  student_name: string;
  attempt_no: number;
  submitted_at: string;
  due_at: string | null;
  status: "submitted" | "drafting" | "draft_ready" | "draft_failed" | "published";
}

export interface Review extends QueueItem {
  text: string;
  instructions_md: string;
  criteria: Criterion[];
  draft: {
    id: string;
    injection_suspected: boolean;
    items: { criterion_id: string; score: number; quote: string; quote_found: boolean; comment: string }[];
  } | null;
  result: Result | null;
}

export interface Decision {
  /** The draft that was on the screen: this is how its quality is measured later. */
  draft_id: string | null;
  summary: string;
  items: { criterion_id: string; score: number; quote: string; comment: string }[];
}

export type OpenCourse = Pick<Course, "id" | "title" | "description">;

export interface NewApplication {
  course_id: string;
  full_name: string;
  email: string;
  phone: string;
  consent: boolean;
  /** The same key means the same form: the server saves it once. */
  idempotency_key: string;
}

export type CrmStatus = "waiting" | "not_connected" | "sent" | "failed";

export interface Application {
  id: string;
  course_title: string;
  full_name: string;
  email: string;
  phone: string;
  /** From a repeated form. */
  other_phone: string | null;
  created_at: string;
  crm_status: CrmStatus;
  crm_deal_id: string | null;
  crm_error: string | null;
}

export interface ApplicationPage {
  items: Application[];
  total: number;
  /** Of the whole list, not of this page. */
  failed: number;
}

export interface CrmSettings {
  pipeline_id: number | null;
  stage_id: string | null;
  responsible_id: number | null;
}

export interface CourseAnalytics {
  days: number;
  students: number;
  questions: {
    total: number;
    students: number;
    by_curator: number;
    handed_over: Partial<Record<Handoff["reason"], number>>;
    unanswered: number;
    waiting: number;
    teacher_median_minutes: number | null;
  };
  homework: {
    submitted: number;
    waiting: number;
    reviewed: number;
    without_draft: number;
    scores: number;
    scores_kept: number;
    mean_correction_percent: number | null;
    median_minutes: number | null;
  };
  lessons: { id: string; position: number; title: string; completed: number; cited: number }[];
}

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
  const response = await open(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

async function open(path: string, init: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(0, "network", "Нет связи с сервером. Проверьте интернет");
  }
  if (!response.ok) throw await toError(response);
  return response;
}

/** Server-sent events. EventSource cannot send a POST, so the stream is read by hand. */
async function* events(response: Response): AsyncGenerator<AnswerEvent> {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) return;
    text += value;
    const blocks = text.split("\n\n");
    // The last one may still be on its way.
    text = blocks.pop()!;
    for (const block of blocks) {
      const [event, data] = block.split("\n");
      yield { name: event!.slice("event: ".length), data: JSON.parse(data!.slice("data: ".length)) } as AnswerEvent;
    }
  }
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
  addStudents: (courseId: string, students: NewStudent[]) =>
    request<StudentsAdded>("POST", `/courses/${courseId}/students`, { students }),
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

  analytics: (id: string, days: number) =>
    request<CourseAnalytics>("GET", `/courses/${id}/analytics?days=${days}`),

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

  threads: (courseId: string) => request<{ items: Thread[] }>("GET", `/courses/${courseId}/threads`),
  createThread: (courseId: string) => request<Thread>("POST", `/courses/${courseId}/threads`),
  thread: (id: string) => request<Thread & { messages: Message[] }>("GET", `/threads/${id}`),
  // The page makes the id: the same question sent twice stays one question.
  ask: async (threadId: string, text: string, signal: AbortSignal) =>
    events(await open(`/threads/${threadId}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, client_message_id: crypto.randomUUID() }),
      signal,
    })),
  askTeacher: (questionId: string) => request<void>("POST", `/messages/${questionId}/handoff`),
  handoffs: (status: HandoffStatus) =>
    request<{ items: Handoff[]; open: number }>("GET", `/handoffs?status=${status}`),
  answerHandoff: (id: string, text: string) => request<void>("POST", `/handoffs/${id}/answer`, { text }),
  closeHandoff: (id: string) => request<void>("POST", `/handoffs/${id}/close`),
  assignments: (lessonId: string) => request<{ items: Assignment[] }>("GET", `/lessons/${lessonId}/assignments`),
  createAssignment: (lessonId: string, values: AssignmentValues & { criteria: CriterionValues[] }) =>
    request<Assignment>("POST", `/lessons/${lessonId}/assignments`, values),
  updateAssignment: (id: string, changes: Partial<AssignmentValues & { criteria: CriterionValues[] }>) =>
    request<Assignment>("PATCH", `/assignments/${id}`, changes),
  assignment: (id: string) => request<Assignment & { submissions: Submission[] }>("GET", `/assignments/${id}`),
  submitWork: (assignmentId: string, text: string) =>
    request<Submission>("POST", `/assignments/${assignmentId}/submissions`, { text }),
  submission: (id: string) => request<SubmissionDetails>("GET", `/me/submissions/${id}`),
  reviewQueue: () => request<{ items: QueueItem[]; waiting: number }>("GET", "/reviews/queue"),
  review: (id: string) => request<Review>("GET", `/reviews/${id}`),
  publishReview: (id: string, decision: Decision) => request<Review>("POST", `/reviews/${id}/publish`, decision),
  openCourses: () => request<{ items: OpenCourse[] }>("GET", "/applications/courses"),
  apply: (application: NewApplication) => request<void>("POST", "/applications", application),
  applications: (status: CrmStatus | "", offset: number, limit: number) =>
    request<ApplicationPage>("GET", `/admin/applications?${new URLSearchParams({
      ...(status && { status }), offset: String(offset), limit: String(limit),
    })}`),
  retryApplication: (id: string) => request<Application>("POST", `/admin/applications/${id}/retry`),
  crmSettings: () => request<CrmSettings & { connected: boolean }>("GET", "/admin/settings/crm"),
  saveCrmSettings: (settings: CrmSettings) =>
    request<CrmSettings & { connected: boolean }>("PUT", "/admin/settings/crm", settings),

  telegram: () => request<{ available: boolean; connected: boolean }>("GET", "/me/telegram"),
  telegramLink: () => request<{ url: string; expires_in: number }>("POST", "/me/telegram/link"),
  disconnectTelegram: () => request<void>("DELETE", "/me/telegram"),
};
