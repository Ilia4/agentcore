import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SandboxPage, TestingPage } from "./testing";

const empty = { items: [], total: 0 };
const summary = {
  id: "synthetic-suite",
  pipeline_id: "synthetic-pipeline",
  project: "synthetic-project",
  title: "Synthetic median",
  pipeline_status: "awaiting_oracle_confirmation",
  digest: "b".repeat(64),
  package_digest: "a".repeat(64),
  version: 1,
  tool_version: "1.0.0",
  mandatory_count: 1,
  unverified_count: 1,
  created_at: "2026-01-03T10:00:00Z",
};
const testCase = {
  test_id: "boundary",
  name: "Even synthetic values",
  description: "Two central values",
  category: "boundary",
  source: "tester",
  mandatory: true,
  timeout_ms: 1000,
  input: { rows: [2, 4] },
  assertion: { comparison: "exact", expected: { median: 3 } },
  oracle_method: "manual",
  oracle_rationale: "The average of 2 and 4 is 3.",
  oracle_status: "unverified",
  oracle_evidence: null,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows loading and empty states, then applies real query parameters", async () => {
  const fetcher = vi.fn(async (_path: string) => Response.json(empty));
  vi.stubGlobal("fetch", fetcher);
  render(<TestingPage writable admin />);
  expect(screen.getByText("Загружаем наборы…")).toBeTruthy();
  expect(
    await screen.findByText("Нет наборов для выбранных фильтров."),
  ).toBeTruthy();
  fireEvent.change(screen.getByRole("searchbox", { name: "Инструмент" }), {
    target: { value: "median" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Применить" }));
  await screen.findByText("Нет наборов для выбранных фильтров.");
  expect(
    fetcher.mock.calls.some((args) =>
      String(args[0]).includes("search=median"),
    ),
  ).toBe(true);
});

it("shows unverified examples and denies non-authorized controls in the workspace", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.includes("/suites/"))
        return Response.json({
          ...summary,
          case_ids: { boundary: "synthetic-case" },
          suite: {
            cases: [testCase],
            predecessor: null,
            required_categories: ["boundary"],
            evidence_digest: "c".repeat(64),
          },
        });
      if (path.includes("/pipelines/"))
        return Response.json({ assignments: [] });
      return Response.json(empty);
    }),
  );
  render(
    <TestingPage
      query="suite=synthetic-suite"
      writable={false}
      admin={false}
    />,
  );
  await screen.findByText("Synthetic median");
  fireEvent.click(screen.getByRole("button", { name: "Test Cases" }));
  expect(screen.getByText("Эталон не подтверждён")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Подтвердить эталон" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Test Runs" }));
  expect(
    await screen.findByText("Запуски этой версии отсутствуют."),
  ).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Запросить тестирование" }),
  ).toBeNull();
});

it("shows a Sandbox request error and never labels it admitted", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 503 })),
  );
  render(<SandboxPage />);
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Состояние Sandbox недоступно",
  );
  expect(screen.queryByText("Допущен")).toBeNull();
});
