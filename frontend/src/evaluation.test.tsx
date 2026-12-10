import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EvaluationPage } from "./evaluation";

const empty = {
  experiments: 0,
  active_experiments: 0,
  completed_runs: 0,
  evaluated_runs: 0,
  correctness: null,
  observed_token_saving: null,
};
const suite = {
  id: "synthetic-suite",
  name: "Synthetic arithmetic",
  project_slug: "synthetic-evaluation",
  source: "synthetic",
  purpose: "holdout",
  status: "frozen",
  task_count: 24,
  version: 1,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function api(path: string) {
  if (path.endsWith("/summary")) return { approved: empty, synthetic: empty };
  if (path.endsWith("/suites")) return { items: [suite] };
  if (path.endsWith("/options")) return { profile: null, tools: [] };
  if (path.endsWith("/experiments/preflight"))
    return {
      ready: false,
      blockers: ["evaluation_adapter_unavailable"],
      tasks: 1,
      pairs: 1,
      runs: 2,
      max_model_calls: null,
      reserved_tokens: null,
      provenance: null,
    };
  return [];
}

describe("Evaluation Lab", () => {
  it("keeps empty measured metrics unknown", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path) => Response.json(api(path))),
    );
    render(<EvaluationPage admin={false} />);
    expect(
      screen.getByRole("status", { name: "Загрузка Evaluation Lab" }),
    ).toBeTruthy();
    expect(
      await screen.findByText("Наблюдаемая экономия токенов"),
    ).toBeTruthy();
    expect(screen.getByText(/Пока нет прогона/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Experiments" }));
    expect(screen.queryByText("Новый эксперимент")).toBeNull();
  });

  it("shows server blockers and prevents creating a blocked experiment", async () => {
    const fetch = vi.fn(async (path) => Response.json(api(path)));
    vi.stubGlobal("fetch", fetch);
    render(<EvaluationPage admin />);
    await screen.findByText(/Пока нет прогона/);
    fireEvent.click(screen.getByRole("button", { name: "Experiments" }));
    fireEvent.click(screen.getByRole("button", { name: "Настроить A/B" }));
    fireEvent.change(screen.getByLabelText("Название"), {
      target: { value: "Synthetic run" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Проверить конфигурацию" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "допущенный тестовый контур",
      ),
    );
    expect(
      screen.getByRole<HTMLButtonElement>("button", {
        name: "Сохранить эксперимент",
      }).disabled,
    ).toBe(true);
    expect(
      fetch.mock.calls.filter(([url]) => url.endsWith("/preflight")),
    ).toHaveLength(1);
  });

  it("allows retry after an API error", async () => {
    const fetch = vi.fn(async (path) => Response.json(api(path)));
    fetch.mockResolvedValueOnce(
      Response.json({ code: "unavailable" }, { status: 503 }),
    );
    vi.stubGlobal("fetch", fetch);
    render(<EvaluationPage admin={false} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText(/Пока нет прогона/)).toBeTruthy();
  });
});
