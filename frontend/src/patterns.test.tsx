import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PatternsPage } from "./patterns";
import type { Analysis, Detail, Overview } from "./patterns-api";

const overview: Overview = {
  eligible_scripts: 2,
  analyzed_scripts: 2,
  errors: 0,
  groups: 1,
  candidates: 1,
  existing_coverage: 0,
  algorithm: "patterns-1",
  last_analysis: null,
};
const stamp = "2026-01-03T10:00:00Z";
const group: Detail = {
  id: "synthetic-group",
  project: "synthetic-patterns",
  name: "Synthetic sum",
  purpose: "Synthetic table aggregation",
  status: "repeated",
  algorithm: "patterns-1",
  created_at: stamp,
  analyzed_at: stamp,
  first_script_at: stamp,
  last_script_at: stamp,
  script_count: 2,
  unique_sources: 2,
  agent_count: 2,
  task_count: 3,
  run_count: 4,
  mean_similarity: 0.9,
  min_similarity: 0.9,
  operations: ["sum"],
  conflicts: [],
  explanation: ["normalized"],
  scripts: ["first", "second"].map((id) => ({
    id,
    name: `Synthetic ${id}`,
    agent_id: id,
    created_at: stamp,
    sha256: "",
    normalized: null,
    structural: "",
    operations: ["sum"],
    libraries: [],
    parameters: ["column_names"],
    nodes: { Call: 1 },
    depth: 4,
    bindings: 1,
  })),
  pairs: [
    {
      left_id: "first",
      right_id: "second",
      score: 0.9,
      components: { structure: 1, io: null },
      available: { structure: true, io: false },
      conflicts: [],
      match: "normalized",
    },
  ],
  history: [
    {
      id: "synthetic-audit",
      action: "pattern.analyzed",
      reason: "batch",
      occurred_at: stamp,
    },
  ],
  candidate: {
    id: "synthetic-candidate",
    status: "ready",
    evidence_version: 1,
    source_ids: ["first", "second"],
    task_count: 3,
    proposal: {
      name: "Synthetic sum tool",
      machine_name: "synthetic_sum",
      category: "tables",
      purpose: "Synthetic sum of rows",
      justification: "Three synthetic observations",
      parameters: ["column_names"],
      limitations: [],
      proposed_output: "Synthetic numeric output",
      examples: [],
      supported_tasks: ["sum"],
      agent_count: 2,
      observed_window_days: 1,
      structural_features: ["sum"],
      conflicts: ["numeric_rules"],
      complexity: "review",
      required_permissions: null,
      potential_benefit: "reuse_observed_operation",
      generalization_reason: "Synthetic purpose is shared",
      related_tools: [],
      proposal_kind: "new",
      economics: {
        observed_model_tokens: null,
        tasks_with_telemetry: null,
        creation_cost: null,
        builder_tokens: null,
        reviewer_tokens: null,
        tester_tokens: null,
        estimated_savings: null,
        estimated_break_even: null,
        estimated: null,
        basis: null,
      },
    },
  },
};
const run: Analysis = {
  id: "synthetic-run",
  project: "synthetic-patterns",
  status: "queued",
  threshold: 0.8,
  min_tasks: 3,
  examined: null,
  failed: null,
  remaining: null,
  created_at: stamp,
  finished_at: null,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("shows loading, empty and API errors", async () => {
  let failing = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.includes("/overview")) return Response.json(overview);
      return failing
        ? Response.json({}, { status: 503 })
        : Response.json({ items: [], total: 0 });
    }),
  );
  render(<PatternsPage actorRole="viewer" />);
  expect(screen.getByText("Загружаем сводку…")).toBeTruthy();
  await screen.findByText("Группы пока не найдены.");
  failing = true;
  fireEvent.change(screen.getByLabelText("Поиск групп"), {
    target: { value: "synthetic" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Применить" }));
  await screen.findByText("Не удалось загрузить группы.");
});

it.each(["succeeded", "failed"] as const)(
  "polls a running job until %s",
  async (status) => {
    let polls = 0;
    const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith("/analyses") && init?.method === "POST")
        return Response.json(run, { status: 202 });
      if (path.endsWith("/synthetic-run")) {
        polls += 1;
        return Response.json({
          ...run,
          status: polls === 1 ? "running" : status,
          examined: 2,
          failed: 0,
          remaining: 0,
        });
      }
      if (path.includes("/overview")) return Response.json(overview);
      return Response.json({ items: [], total: 0 });
    });
    vi.stubGlobal("fetch", fetcher);
    render(<PatternsPage actorRole="admin" />);
    fireEvent.change(screen.getByLabelText("Проект для анализа"), {
      target: { value: "synthetic-patterns" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Запустить" }));
    await screen.findByText(/Выполняется · synthetic-patterns/);
    await screen.findByText(
      new RegExp(
        status === "succeeded"
          ? "Завершён · synthetic-patterns"
          : "Ошибка анализа · synthetic-patterns",
      ),
    );
    const body = fetcher.mock.calls.find(
      ([, init]) => init?.method === "POST",
    )?.[1]?.body;
    expect(JSON.parse(String(body))).toMatchObject({
      project: "synthetic-patterns",
      refresh: false,
    });
  },
);

it("shows evidence, compares real source responses and confirms a split", async () => {
  let changed = false;
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-fixture",
  );
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.includes("/overview")) return Response.json(overview);
    if (path.endsWith("/decisions")) {
      changed = true;
      return Response.json({ id: group.id });
    }
    if (path.endsWith("/synthetic-group")) return Response.json(group);
    if (path.includes("/scripts/"))
      return Response.json({
        code: path.endsWith("first") ? "count = 1" : "quantity = 1",
      });
    if (init?.signal?.aborted) throw new Error("aborted");
    return Response.json({ items: [group], total: 1 });
  });
  vi.stubGlobal("fetch", fetcher);
  render(<PatternsPage actorRole="admin" />);
  fireEvent.click(await screen.findByRole("button", { name: /Synthetic sum/ }));
  await screen.findByRole("heading", { name: "Synthetic sum" });
  expect(screen.getAllByRole("tab")).toHaveLength(8);
  fireEvent.click(screen.getByRole("tab", { name: "Scripts" }));
  await screen.findByText(/Только в этом исходнике · count/);
  expect(screen.getByText("Недостаточно данных")).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Candidate" }));
  await screen.findByText("Готов к рассмотрению");
  expect(
    screen.getByText("Состав доказательств").closest("details"),
  ).toBeTruthy();
  expect(screen.getByText("numeric_rules")).toBeTruthy();
  expect(
    screen.getByText("Токены Builder").nextElementSibling?.textContent,
  ).toBe("Неизвестно");
  fireEvent.click(screen.getByRole("button", { name: "Разделить группу" }));
  const form = screen.getByRole("form", {
    name: "Подтверждение ручного решения",
  });
  fireEvent.click(within(form).getAllByRole("checkbox")[0]);
  fireEvent.change(within(form).getByLabelText("Причина"), {
    target: { value: "different_rules" },
  });
  fireEvent.click(within(form).getByRole("button", { name: "Подтвердить" }));
  await screen.findByRole("heading", { name: "Synthetic sum" });
  expect(changed).toBe(true);
  const post = fetcher.mock.calls.find(([path]) =>
    path.endsWith("/decisions"),
  )?.[1];
  expect(new Headers(post?.headers).get("X-CSRF-Token")).toBe(
    "synthetic-fixture",
  );
  expect(JSON.parse(String(post?.body))).toMatchObject({
    action: "split",
    script_ids: ["first"],
  });
});
