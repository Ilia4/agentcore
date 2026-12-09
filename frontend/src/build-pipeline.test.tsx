import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BuildPipelinePage } from "./build-pipeline";
import type {
  PipelineDetail,
  PipelineStatus,
  PipelineSummary,
} from "./pipeline-api";

const detail: PipelineDetail = {
  id: "synthetic-run",
  build_request_id: "synthetic-build",
  proposal_id: "synthetic-proposal",
  project_slug: "synthetic-median",
  title: "Синтетическая медиана",
  category: "tables",
  purpose: "Медиана числовой колонки",
  source_count: 2,
  requirements_revision: 1,
  evidence_version: 1,
  evidence_digest: "a".repeat(64),
  status: "awaiting_testing",
  next_role: "reviewer",
  attempts: 2,
  error: null,
  artifact_id: null,
  active_job_id: null,
  created_at: "2026-01-03T08:00:00Z",
  updated_at: "2026-01-03T08:01:00Z",
  finished_at: "2026-01-03T08:01:00Z",
  deadline: "2026-01-03T08:05:00Z",
  synthetic: true,
  assignments: [],
  requirements: { rules_reviewed: true },
  feedback: [],
  tester_request: {
    id: "synthetic-tester",
    digest: "a".repeat(64),
    independent_execution: false,
  },
};

const budget = {
  limits: {
    max_tokens: 50000,
    max_jobs: 6,
    max_calls: 6,
    max_revisions: 2,
    max_seconds: 900,
    max_money: null,
    currency: null,
  },
  meters: [],
  charged_tokens: 8000,
  held_tokens: 8000,
  observed_tokens: null,
  attempts_with_tokens: 0,
  attempted_jobs: 1,
  tester_dispatched: false,
};

const endpoint = "/api/v1/pipelines";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows loading, error, empty results and sends the selected filters", async () => {
  const calls = vi
    .fn()
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ items: [], total: 0 }));
  vi.stubGlobal("fetch", calls);
  render(<BuildPipelinePage actorRole="admin" />);
  expect(screen.getByRole("status").textContent).toContain("Загружаем");
  await screen.findByRole("alert");
  fireEvent.change(screen.getByLabelText("Поиск"), {
    target: { value: "медиана" },
  });
  fireEvent.change(screen.getByLabelText("Статус"), {
    target: { value: "queued" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Применить" }));
  await screen.findByText("Разработок в этой выборке пока нет.");
  const params = new URLSearchParams(
    String(calls.mock.calls.at(-1)?.[0]).split("?")[1],
  );
  expect(params.get("search")).toBe("медиана");
  expect(params.get("status")).toBe("queued");
});

it("renders recorded states and preserves unknown observed tokens in the list", async () => {
  const records = new Map<PipelineStatus, string>([
    ["queued", "В очереди"],
    ["building", "Генерация"],
    ["waiting_for_agent", "Ожидает агента"],
    ["failed", "Ошибка"],
    ["cancelled", "Отменено"],
    ["awaiting_testing", "Ожидает Tester"],
  ]);
  const items: PipelineSummary[] = [...records.keys()].map((status) => ({
    ...detail,
    id: status,
    status,
    observed_tokens: null,
    charged_tokens: 8000,
    max_tokens: 50000,
    held_tokens: 8000,
    estimated_ceiling: null,
    estimated_currency: null,
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ items, total: items.length })),
  );
  render(<BuildPipelinePage actorRole="viewer" />);
  const table = await screen.findByRole("table");
  for (const [status, caption] of records) {
    const row = within(table).getByText(caption).closest("tr");
    expect(row?.querySelector("a")?.getAttribute("href")).toContain(status);
    expect(row?.textContent).toContain("Неизвестно");
  }
});

it("opens token usage and keeps reservations distinct from missing observations", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path === `${endpoint}/${detail.id}`) return Response.json(detail);
      if (path.endsWith("/usage")) return Response.json(budget);
      return Response.json([]);
    }),
  );
  render(
    <BuildPipelinePage
      query={`run=${detail.id}&tab=usage`}
      actorRole="viewer"
    />,
  );
  expect(screen.getByRole("status").textContent).toContain("карточку");
  await screen.findByRole("heading", { name: detail.title });
  expect(screen.getByText("Ожидает Tester")).toBeTruthy();
  expect(screen.getByText("Неизвестно")).toBeTruthy();
  expect(screen.getByText("0 / 1")).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: "Token Usage" })
      .getAttribute("aria-current"),
  ).toBe("page");
  expect(
    screen.queryByRole("button", { name: "Отменить разработку" }),
  ).toBeNull();
});

it("asks before cancellation and reloads the actual resulting state", async () => {
  let cancelled = false;
  const calls = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/cancel") && init?.method === "POST") {
      cancelled = true;
      return Response.json({ ...detail, status: "cancelled" });
    }
    if (path === `${endpoint}/${detail.id}`) {
      return Response.json({
        ...detail,
        status: cancelled ? "cancelled" : "waiting_for_agent",
      });
    }
    if (path.endsWith("/usage")) return Response.json(budget);
    return Response.json([]);
  });
  vi.stubGlobal("fetch", calls);
  render(<BuildPipelinePage query={`run=${detail.id}`} actorRole="reviewer" />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Отменить разработку" }),
  );
  expect(cancelled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить отмену" }));
  await screen.findByText("Отменено");
  expect(
    screen.getByRole("link", { name: "Запросить доработку в Approvals" }),
  ).toBeTruthy();
});
