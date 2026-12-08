import { useCallback, useEffect, useRef, useState } from "react";

type Load<T> =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; value: T };

export function useRemote<T>(load: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState<Load<T>>({ kind: "loading" });
  const current = useRef<AbortController | null>(null);
  const reload = useCallback(() => {
    current.current?.abort();
    const request = new AbortController();
    current.current = request;
    setState({ kind: "loading" });
    load(request.signal).then(
      (value) => {
        if (!request.signal.aborted) setState({ kind: "ready", value });
      },
      () => {
        if (!request.signal.aborted) setState({ kind: "error" });
      },
    );
  }, [load]);
  useEffect(() => {
    reload();
    return () => current.current?.abort();
  }, [reload]);
  return { state, setState, reload };
}
