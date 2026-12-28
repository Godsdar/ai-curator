import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api.ts";
import { useAuth } from "./auth.tsx";

export interface Loading<T> {
  data: T | null;
  error: string;
  /** There is no such object, or it belongs to someone else: the server does not say which. */
  isMissing: boolean;
  reload: () => void;
  setData: (data: T) => void;
}

/** Loads data when the page opens. For another object give the component another key. */
export function useLoad<T>(load: () => Promise<T>): Loading<T> {
  const { explain } = useAuth();
  const loader = useRef(load);
  loader.current = load;
  // A new number asks for a reload.
  const [request, setRequest] = useState(0);
  const [state, setState] = useState<Pick<Loading<T>, "data" | "error" | "isMissing">>(
    { data: null, error: "", isMissing: false },
  );

  useEffect(() => {
    let current = true;
    loader.current().then(
      (data) => current && setState({ data, error: "", isMissing: false }),
      (e: unknown) => {
        if (!current) return;
        const error = explain(e);
        const isMissing = e instanceof ApiError && e.status === 404;
        // What has been loaded before stays on the screen.
        setState((s) => ({ ...s, error, isMissing }));
      },
    );
    return () => void (current = false);
  }, [request, explain]);

  const reload = useCallback(() => setRequest((n) => n + 1), []);
  const setData = useCallback((data: T) => setState({ data, error: "", isMissing: false }), []);
  return { ...state, reload, setData };
}
