import { type ComponentProps, type ReactNode, useEffect, useId } from "react";
import type { Role } from "./api.ts";

export const ROLE_NAMES: Record<Role, string> = {
  student: "Ученик",
  teacher: "Преподаватель",
  admin: "Администратор",
};

export function RoleOptions() {
  return Object.entries(ROLE_NAMES).map(([value, name]) => (
    <option key={value} value={value}>{name}</option>
  ));
}

export function PageTitle({ children }: { children: string }) {
  useEffect(() => {
    document.title = `${children} | Куратор`;
  }, [children]);
  return <h1>{children}</h1>;
}

interface FieldProps extends ComponentProps<"input"> {
  label: string;
  hint?: string;
  error?: string;
}

export function Field({ label, hint, error, ...input }: FieldProps) {
  const id = useId();
  const note = error ?? hint;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={note ? `${id}-note` : undefined}
        {...input}
      />
      {note && <p id={`${id}-note`} className={error ? "note note-error" : "note"}>{note}</p>}
    </div>
  );
}

export function Alert({ children }: { children: ReactNode }) {
  return children ? <p className="alert" role="alert">{children}</p> : null;
}
