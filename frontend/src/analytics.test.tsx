import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AnalyticsPage } from "./analytics";
import { EconomicsSimulator } from "./analytics-simulation";

const metric = {
  observations: 3,
  total_tokens: 45,
  known_total_tokens: 1,
  input_tokens: 30,
  output_tokens: 15,
  cached_input_tokens: null,
  reasoning_tokens: null,
  observed_model_calls: 2,
  ai_jobs: 1,
  money: { known: 0, by_currency: {} },
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("marks partial data and sends the selected cohort to backend reports", async () => {
  const fetcher = vi.fn(async (path: string) => {
    if (path.includes("/overview")) return Response.json({ data: metric });
    if (path.includes("/economics"))
      return Response.json({
        data: { state: "not_evaluated", gross_money_by_currency: {} },
      });
    return Response.json({ data: { items: [] } });
  });
  vi.stubGlobal("fetch", fetcher);
  render(<AnalyticsPage actorRole="viewer" />);
  expect(screen.getAllByRole("status").length).toBeGreaterThan(0);
  expect(await screen.findByText("1 из 3 наблюдений")).toBeTruthy();
  expect(screen.getByText("Стоимость неизвестна")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Pricing" })).toBeNull();
  fireEvent.change(screen.getByRole("textbox", { name: "Проект" }), {
    target: { value: "synthetic-pilot" },
  });
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Синтетический контур" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Применить фильтры" }));
  await screen.findByText("1 из 3 наблюдений");
  expect(
    fetcher.mock.calls.some(
      ([path]) =>
        path.includes("synthetic=true") &&
        path.includes("project=synthetic-pilot"),
    ),
  ).toBe(true);
});

it("shows report errors and empty data distinctly", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(null, { status: 503 })),
  );
  const { unmount } = render(
    <AnalyticsPage actorRole="admin" query="tab=Usage+Explorer" />,
  );
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Не удалось загрузить отчёт",
  );
  unmount();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ data: { items: [], total: 0 } })),
  );
  render(<AnalyticsPage actorRole="admin" query="tab=Usage+Explorer" />);
  expect(
    await screen.findByText("В выбранном интервале нет записей."),
  ).toBeTruthy();
});

it("submits the simulation separately and renders negative savings", async () => {
  const post = vi.fn(async (_path: string, _init: RequestInit) =>
    Response.json({
      mode: "simulation",
      state: "not_profitable",
      baseline_total: "240000",
      runtime_total: "270000",
      full_total: "315000",
      gross: "-30000",
      net: "-75000",
      percent_reduction: "-31.25",
      break_even: null,
    }),
  );
  vi.stubGlobal("fetch", post);
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-test",
  );
  render(<EconomicsSimulator />);
  fireEvent.change(
    screen.getByRole("spinbutton", { name: "Через AgentCore за задачу" }),
    { target: { value: "9000" } },
  );
  fireEvent.click(screen.getByRole("button", { name: "Рассчитать" }));
  expect(await screen.findByText("-75000")).toBeTruthy();
  expect(post.mock.calls[0][0]).toBe("/api/v1/analytics/economics/simulation");
  expect(new Headers(post.mock.calls[0][1].headers).get("X-CSRF-Token")).toBe(
    "synthetic-test",
  );
});
