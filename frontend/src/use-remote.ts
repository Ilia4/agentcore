import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

type Load<T> =
  | { kind: "loading" }
  | { kind: "error"; status?: number }
  | { kind: "ready"; value: T; refreshFailed?: boolean };

export const monitorInterval = 20_000;

export function useRemote<T>(
  load: (signal: AbortSignal) => Promise<T>,
  pollMs?: number,
) {
  const [snapshot, setSnapshot] = useState<{
    load: typeof load;
    value: Load<T>;
  }>({
    load,
    value: { kind: "loading" },
  });
  const state: Load<T> =
    snapshot.load === load ? snapshot.value : { kind: "loading" };
  const current = useRef<AbortController | null>(null);
  const timeout = useRef<number | undefined>(undefined);
  const failures = useRef(0);
  const setState = useCallback(
    (value: Load<T>) => setSnapshot({ load, value }),
    [load],
  );
  const execute = useCallback(
    function fetchOnce(background: boolean) {
      window.clearTimeout(timeout.current);
      if (current.current || (background && document.hidden)) return;
      const request = new AbortController();
      current.current = request;
      if (!background) setState({ kind: "loading" });
      void load(request.signal)
        .then(
          (value) => {
            if (request.signal.aborted) return;
            failures.current = 0;
            setState({ kind: "ready", value });
          },
          (error: unknown) => {
            if (request.signal.aborted) return;
            failures.current += 1;
            const status = error instanceof ApiError ? error.status : undefined;
            const recoverable =
              status === undefined || status === 429 || status >= 500;
            setSnapshot((previous) => ({
              load,
              value:
                background &&
                recoverable &&
                previous.load === load &&
                previous.value.kind === "ready"
                  ? { ...previous.value, refreshFailed: true }
                  : { kind: "error", status },
            }));
          },
        )
        .finally(() => {
          if (request.signal.aborted) return;
          current.current = null;
          if (pollMs && !document.hidden) {
            const delay = Math.min(
              120_000,
              pollMs * 2 ** Math.min(failures.current, 3),
            );
            timeout.current = window.setTimeout(() => fetchOnce(true), delay);
          }
        });
    },
    [load, pollMs, setState],
  );
  const reload = useCallback(() => execute(false), [execute]);
  useEffect(() => {
    failures.current = 0;
    reload();
    function updateVisibility() {
      window.clearTimeout(timeout.current);
      if (!document.hidden && pollMs && !current.current) {
        const delay = Math.min(
          120_000,
          pollMs * 2 ** Math.min(failures.current, 3),
        );
        timeout.current = window.setTimeout(() => execute(true), delay);
      }
    }
    if (pollMs) document.addEventListener("visibilitychange", updateVisibility);
    return () => {
      current.current?.abort();
      current.current = null;
      window.clearTimeout(timeout.current);
      document.removeEventListener("visibilitychange", updateVisibility);
    };
  }, [execute, pollMs, reload]);
  return { state, setState, reload };
}
