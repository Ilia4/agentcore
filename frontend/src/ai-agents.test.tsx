import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AiAgentsPage } from "./ai-agents";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows unavailable and empty states without inventing agent telemetry", async () => {
  const calls = vi
    .fn()
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(Response.json([]));
  vi.stubGlobal("fetch", calls);
  render(<AiAgentsPage />);
  expect(screen.getByText("Загружаем Bridge…")).toBeTruthy();
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  await screen.findByText("Agent Bridge пока не подключены.");
  expect(calls).toHaveBeenCalledTimes(2);
});
