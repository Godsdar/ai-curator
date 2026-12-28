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

export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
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
  createUser: (user: NewUser) => request<User>("POST", "/admin/users", user),
  updateUser: (id: string, changes: UserChanges) =>
    request<User>("PATCH", `/admin/users/${id}`, changes),
};
