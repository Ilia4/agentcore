import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ToolDetail, ToolSummary } from "./registry-api";
import { SkillsPage } from "./skills";

const fixture: ToolDetail = {
  id: "synthetic-tool-id",
  tool_id: "aggregate_table",
  name: "Synthetic aggregation",
  description: "Group synthetic rows",
  category: "tables",
  project_slug: "synthetic-catalog",
  version: "2.0.0",
  status: "published",
  available: true,
  enabled: true,
  created_at: "2026-01-03T10:00:00Z",
  digest: "a".repeat(64),
  test_result: null,
  call_count: null,
  manifest: {
    purpose: "Aggregate values by a supplied column",
    tags: ["aggregate"],
    input_schema: { type: "object" },
    output_schema: { type: "object" },
    examples: [
      {
        title: "Synthetic example",
        input: { rows: [] },
        output: { groups: [] },
      },
    ],
    limitations: ["Up to 300 rows"],
    contraindications: ["No text numbers"],
    null_policy: "Null values are unknown",
    units: {},
    currency: null,
    rounding: null,
    required_permissions: [],
    resource_limits: { cpu_millicores: 500, memory_mib: 64, timeout_ms: 2000 },
    dependencies: [],
    entrypoint: "main:run",
  },
};
const older: ToolSummary = {
  ...fixture,
  version: "1.0.0",
  created_at: "2026-01-01T10:00:00Z",
  available: false,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("shows loading, empty and error and retries the applied filters", async () => {
  const mock = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ items: [], total: 0 }))
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ items: [], total: 0 }));
  vi.stubGlobal("fetch", mock);
  render(<SkillsPage actorRole="viewer" />);
  expect(screen.getByRole("status").textContent).toContain(
    "Загружаем инструменты",
  );
  await screen.findByText("Инструменты не найдены.");
  fireEvent.change(screen.getByLabelText("Поиск"), {
    target: { value: "сверка" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Применить" }));
  await screen.findByRole("alert");
  expect(
    new URL(mock.mock.calls[1][0], "http://localhost").searchParams.get("q"),
  ).toBe("сверка");
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  await screen.findByText("Инструменты не найдены.");
});

it("shows versions, source, schemas and unknown usage, then rolls back with CSRF", async () => {
  let current = fixture;
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-fixture",
  );
  const mock = vi.fn(async (path: string) => {
    if (path.includes("/rollback")) {
      current = { ...fixture, ...older, available: true };
      return new Response(null, { status: 204 });
    }
    if (path.endsWith("/source"))
      return Response.json({ text: "def run(parameters):\n    return {}" });
    if (path.endsWith("/documentation"))
      return Response.json({ text: "# Synthetic README" });
    if (path.endsWith("/tests"))
      return Response.json({ files: ["tests/test_main.py"], result: null });
    if (path.includes("/versions?"))
      return Response.json({ items: [fixture, older], total: 2 });
    if (path.endsWith(current.id)) return Response.json(current);
    return Response.json({ items: [current], total: 1 });
  });
  vi.stubGlobal("fetch", mock);
  render(<SkillsPage actorRole="admin" />);
  fireEvent.click(
    await screen.findByRole("button", { name: /Synthetic aggregation/ }),
  );
  await screen.findByText("Aggregate values by a supplied column");
  const open = (name: string) =>
    fireEvent.click(screen.getByRole("tab", { name }));
  open("Parameters");
  expect(screen.getByText("Пустые значения")).toBeTruthy();
  open("Source Code");
  expect((await screen.findByText("def")).className).toBe("syntax-keyword");
  open("Documentation");
  await screen.findByText("# Synthetic README");
  open("Tests");
  await screen.findByText("tests/test_main.py");
  open("Permissions");
  expect(screen.getByText(/500 mCPU/)).toBeTruthy();
  open("Usage");
  expect(screen.getByText(/Подтверждённые вызовы · Неизвестно/)).toBeTruthy();
  open("Versions");
  fireEvent.click(
    await screen.findByRole("button", { name: "Откат к v1.0.0" }),
  );
  const confirmation = screen.getByRole("dialog");
  expect(confirmation.textContent).toContain("Откатить к версии 1.0.0?");
  fireEvent.click(
    within(confirmation).getByRole("button", { name: "Подтвердить" }),
  );
  await within(await screen.findByLabelText("Версия инструмента")).findByText(
    "v1.0.0",
  );
  const mutation = mock.mock.calls.find(([path]) => path.endsWith("/rollback"));
  expect(mutation).toBeTruthy();
  const options = (mutation as unknown as [string, RequestInit])[1];
  expect(options.method).toBe("POST");
  expect(new Headers(options.headers).get("X-CSRF-Token")).toBe(
    "synthetic-fixture",
  );
  expect(JSON.parse(String(options.body))).toEqual({ version: "1.0.0" });
});

it("requires confirmation before disabling a tool", async () => {
  const mock = vi.fn(async (path: string) => {
    if (path.endsWith(fixture.id)) return Response.json(fixture);
    return Response.json({ items: [fixture], total: 1 });
  });
  vi.stubGlobal("fetch", mock);
  render(<SkillsPage actorRole="admin" />);
  fireEvent.click(
    await screen.findByRole("button", { name: /Synthetic aggregation/ }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Отключить" }));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "Отмена" }),
  );
  expect(mock.mock.calls.some(([path]) => path.endsWith("/disable"))).toBe(
    false,
  );
});
