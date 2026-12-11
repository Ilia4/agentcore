import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useRemote } from "./use-remote";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("polls only when visible, waits for completion, and backs off after a failure", async () => {
  vi.useFakeTimers();
  let visible = true;
  const load = vi.fn<(signal: AbortSignal) => Promise<string>>();
  load.mockResolvedValueOnce("synthetic original");
  let fail: (reason: Error) => void = () => {};
  load.mockImplementationOnce(
    () =>
      new Promise((_, reject) => {
        fail = reject;
      }),
  );
  load.mockResolvedValue("synthetic refreshed");
  vi.spyOn(document, "hidden", "get").mockImplementation(() => !visible);
  const view = renderHook(() => useRemote(load, 20_000));
  await act(async () => {});
  expect(view.result.current.state).toMatchObject({
    kind: "ready",
    value: "synthetic original",
  });
  visible = false;
  document.dispatchEvent(new Event("visibilitychange"));
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(load).toHaveBeenCalledTimes(1);
  visible = true;
  document.dispatchEvent(new Event("visibilitychange"));
  await act(async () => vi.advanceTimersByTimeAsync(20_000));
  expect(load).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(load).toHaveBeenCalledTimes(2);
  await act(async () => fail(new Error("synthetic network outage")));
  expect(view.result.current.state).toMatchObject({
    kind: "ready",
    refreshFailed: true,
  });
  await act(async () => vi.advanceTimersByTimeAsync(39_999));
  expect(load).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(view.result.current.state).toEqual({
    kind: "ready",
    value: "synthetic refreshed",
  });
  view.unmount();
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(load).toHaveBeenCalledTimes(3);
});

it("discards a late response from the previous project", async () => {
  let release: (value: string) => void = () => {};
  const abandoned = vi.fn(
    (_signal: AbortSignal) =>
      new Promise<string>((resolve) => {
        release = resolve;
      }),
  );
  const current = async (_signal: AbortSignal) => "synthetic second project";
  const view = renderHook(({ load }) => useRemote(load), {
    initialProps: { load: abandoned as typeof current },
  });
  view.rerender({ load: current });
  expect(abandoned.mock.calls[0][0].aborted).toBe(true);
  await act(async () => release("synthetic first project"));
  expect(view.result.current.state).toEqual({
    kind: "ready",
    value: "synthetic second project",
  });
});
