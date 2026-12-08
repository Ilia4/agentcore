import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PlaygroundPage } from "./playground";
import type { Execution } from "./playground-api";
import type { ToolDetail } from "./registry-api";

const tool: ToolDetail = {
  id: "synthetic-tool",
  tool_id: "aggregate_table",
  name: "Synthetic aggregation",
  description: "Synthetic aggregation",
  category: "tables",
  project_slug: "synthetic-playground",
  version: "1.0.0",
  digest: "a".repeat(64),
  available: true,
  enabled: true,
  status: "published",
  created_at: "2026-01-03T10:00:00Z",
  test_result: null,
  call_count: null,
  manifest: {
    purpose: "Group synthetic rows",
    tags: [],
    limitations: ["Up to 300 rows"],
    contraindications: [],
    null_policy: "Unknown",
    units: {},
    currency: null,
    rounding: null,
    required_permissions: [],
    dependencies: [],
    entrypoint: "main:run",
    input_schema: {
      type: "object",
      additionalProperties: false,
      properties: { rows: { type: "array" }, field: { type: "string" } },
      required: ["rows", "field"],
    },
    output_schema: { type: "object" },
    examples: [
      {
        title: "Synthetic rows",
        input: { rows: [{ qty: 2 }], field: "qty" },
        output: {},
      },
    ],
    resource_limits: { cpu_millicores: 500, memory_mib: 64, timeout_ms: 2000 },
  },
};

const execution: Execution = {
  execution_id: "synthetic-execution",
  tool_id: "aggregate_table",
  version: "1.0.0",
  status: "queued",
  result: null,
  error: null,
  created_at: "2026-01-03T10:00:00Z",
  queue_wait_ms: null,
  duration_ms: null,
  total_duration_ms: null,
  cpu_ms: null,
  peak_memory_bytes: null,
  output_validated: null,
  payload_expired: false,
};

const query = "tool=synthetic-tool&version=1.0.0";
const resultPanel = () =>
  screen.getByRole("region", { name: "Результат запуска" });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("shows loading, empty history and an unavailable exact version", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) =>
      Response.json({
        items: path.startsWith("/api/v1/tools") ? [tool] : [],
      }),
    ),
  );
  render(
    <PlaygroundPage
      actorRole="admin"
      query="tool=synthetic-tool&version=9.0.0"
    />,
  );
  expect(screen.getByText("Загружаем инструменты…")).toBeTruthy();
  await screen.findByText("Запрошенная версия недоступна.");
  await screen.findByText("История запусков пока пуста.");
  expect(screen.queryByRole("button", { name: "Запустить" })).toBeNull();
});

it("uses the chosen version and digest, runs editable input, polls and copies JSON", async () => {
  let polls = 0;
  let publishSuccess = false;
  const clipboard = vi.fn(async (_value: string) => {});
  const navigator = window.navigator;
  vi.stubGlobal(
    "navigator",
    Object.create(navigator, {
      clipboard: { value: { writeText: clipboard } },
    }),
  );
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-csrf",
  );
  const fetcher = vi.fn(async (path: string, _init?: RequestInit) => {
    if (path.includes("?status=published"))
      return Response.json({ items: [tool] });
    if (path.includes("?source=playground"))
      return Response.json({
        items: publishSuccess
          ? [
              {
                ...execution,
                status: "succeeded",
                result: { synthetic_total: 5 },
              },
            ]
          : [],
      });
    if (path.endsWith("/execute"))
      return Response.json(execution, { status: 202 });
    if (path.includes("/executions/")) {
      polls += 1;
      if (polls === 1)
        return Response.json({ ...execution, status: "running" });
      publishSuccess = true;
      return Response.json({
        ...execution,
        status: "succeeded",
        result: { synthetic_total: 5 },
        duration_ms: 123,
        cpu_ms: 3,
        output_validated: true,
      });
    }
    return Response.json(tool);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<PlaygroundPage actorRole="admin" query={query} />);
  await screen.findByText("Group synthetic rows");
  fireEvent.click(screen.getByRole("button", { name: "Загрузить пример" }));
  expect((screen.getByLabelText(/^field/) as HTMLInputElement).value).toBe(
    "qty",
  );
  fireEvent.click(screen.getByRole("button", { name: "JSON-редактор" }));
  const editor = screen.getByLabelText("JSON-параметры");
  fireEvent.change(editor, { target: { value: "{broken" } });
  fireEvent.click(screen.getByRole("button", { name: "Запустить" }));
  await screen.findByRole("alert");
  fireEvent.change(editor, {
    target: { value: '{"rows":[{"qty":5}],"field":"qty"}' },
  });
  fireEvent.click(screen.getByRole("button", { name: "Запустить" }));
  await within(resultPanel()).findByText("Выполняется");
  await within(resultPanel()).findByText("Завершено");
  const [path, init] =
    fetcher.mock.calls.find(([url]) => url.endsWith("/execute")) ?? [];
  expect(path).toBe("/api/v1/tools/synthetic-tool/versions/1.0.0/execute");
  expect(new Headers(init?.headers).get("X-CSRF-Token")).toBe("synthetic-csrf");
  expect(JSON.parse(String(init?.body))).toMatchObject({
    expected_digest: tool.digest,
    parameters: { rows: [{ qty: 5 }], field: "qty" },
  });
  expect(within(resultPanel()).getByText("123 мс")).toBeTruthy();
  const copy = within(resultPanel()).getByRole("button", {
    name: "Копировать JSON",
  });
  fireEvent.click(copy);
  await within(resultPanel()).findByText("Скопировано");
  expect(JSON.parse(clipboard.mock.calls[0]?.[0] ?? "{}")).toEqual({
    synthetic_total: 5,
  });
  expect(
    await screen.findByRole("button", { name: /aggregate_table/ }),
  ).toBeTruthy();
});

it("renders queued state and cancels through the protected route", async () => {
  let cancelled = false;
  const fetcher = vi.fn(async (path: string) => {
    if (path.includes("?status=published"))
      return Response.json({ items: [tool] });
    if (path.includes("?source=playground"))
      return Response.json({ items: [execution] });
    if (path.endsWith("/cancel")) cancelled = true;
    if (path.includes("/executions/")) {
      return Response.json({
        ...execution,
        status: cancelled ? "cancelled" : "queued",
      });
    }
    return Response.json(tool);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<PlaygroundPage actorRole="reviewer" query={query} />);
  fireEvent.click(
    await screen.findByRole("button", { name: /aggregate_table/ }),
  );
  expect(within(resultPanel()).getByRole("status").textContent).toBe(
    "В очереди",
  );
  fireEvent.click(
    within(resultPanel()).getByRole("button", { name: "Отменить запуск" }),
  );
  await within(resultPanel()).findByText("Отменено");
  expect(
    fetcher.mock.calls.some(([path]) =>
      path.endsWith("/synthetic-execution/cancel"),
    ),
  ).toBe(true);
});

it.each([
  ["failed", "invalid_output", "Ошибка"],
  ["timed_out", "execution_timeout", "Истекло время"],
] as const)(
  "shows safe error for %s and remains read-only for a viewer",
  async (status, code, label) => {
    const item = {
      ...execution,
      status,
      error: { code, message: "Synthetic safe message" },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) =>
        Response.json(
          path.includes("?status")
            ? { items: [tool] }
            : path.includes("?source")
              ? { items: [item] }
              : item,
        ),
      ),
    );
    render(<PlaygroundPage actorRole="viewer" query={query} />);
    fireEvent.click(
      await screen.findByRole("button", { name: /aggregate_table/ }),
    );
    await within(resultPanel()).findByText(label);
    expect(within(resultPanel()).getByRole("alert").textContent).toContain(
      code,
    );
    expect(screen.queryByRole("button", { name: "Запустить" })).toBeNull();
  },
);
