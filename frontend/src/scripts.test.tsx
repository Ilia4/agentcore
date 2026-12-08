import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ScriptsPage } from "./scripts";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("loads, shows an empty catalog, reports errors and retries", async () => {
  const mock = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({ items: [], total: 0, total_runs: 0 }),
    )
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(
      Response.json({ items: [], total: 0, total_runs: 0 }),
    );
  vi.stubGlobal("fetch", mock);
  render(<ScriptsPage />);
  expect(screen.getByRole("status").textContent).toContain("Загружаем каталог");
  await screen.findByText("Скрипты не найдены.");
  fireEvent.change(screen.getByLabelText("Поиск"), {
    target: { value: "сверка" },
  });
  fireEvent.click(screen.getByText("Применить"));
  await screen.findByRole("alert");
  expect(
    new URL(mock.mock.calls[1][0], "http://localhost").searchParams.get("q"),
  ).toBe("сверка");
  fireEvent.click(screen.getByText("Повторить"));
  await screen.findByText("Скрипты не найдены.");
});

it("shows synthetic code and keeps unverified and unknown run values distinct", async () => {
  const sample = {
    id: "synthetic-id",
    name: "Synthetic Python",
    agent_id: "agent-id",
    agent_name: "Synthetic agent",
    project_slug: "synthetic-project",
    source: "synthetic",
    description: "Synthetic fixture",
    language: "python",
    code: "return 42",
    sha256: "a".repeat(64),
    review_status: "passed",
    scanner_version: "test",
    permission: "synthetic",
    provenance_ref: "synthetic-ref",
    created_at: "2026-01-01T10:00:00Z",
    expires_at: "2026-01-15T10:00:00Z",
    run_count: 1,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.includes("/runs?"))
        return Response.json({
          total: 1,
          items: [
            {
              id: "synthetic-run",
              occurred_at: sample.created_at,
              execution_status: "succeeded",
              result_status: "unverified",
              duration_ms: null,
              total_tokens: null,
              task_id: null,
            },
          ],
        });
      if (path.endsWith(sample.id)) return Response.json(sample);
      return Response.json({ items: [sample], total: 1, total_runs: 1 });
    }),
  );
  render(<ScriptsPage />);
  fireEvent.click(
    await screen.findByRole("button", { name: /Synthetic Python/ }),
  );
  await screen.findByText("Синтетические данные");
  expect(screen.getByText("return").className).toBe("syntax-keyword");
  await screen.findByText(/Токены · Неизвестно/);
  expect(screen.getByText(/Результат · Не подтверждён/)).toBeTruthy();
});
