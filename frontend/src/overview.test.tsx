import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { OverviewPage } from "./overview";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("renders observed counts and routes activity within its project", async () => {
  const project = "synthetic-overview";
  const day = 86_400_000;
  const first = Math.floor(Date.now() / day) * day;
  const fetcher = vi.fn(async () =>
    Response.json({
      synthetic: true,
      usage: {
        total_tokens: null,
        known_total_tokens: 0,
        observations: 2,
        money: { known: 0, by_currency: {} },
      },
      series: [4, 1].map((days) => ({
        key: new Date(first - days * day).toISOString(),
        input_tokens: 10,
        output_tokens: null,
        total_tokens: null,
      })),
      agent_series: [],
      job_series: [],
      registered_agents: 4,
      online_agents: 1,
      unknown_agents: 2,
      published_skills: 1,
      scripts: 2,
      script_runs: 3,
      verified_script_runs: 1,
      incorrect_script_runs: 1,
      groups: 1,
      candidates: 1,
      pending_count: 2,
      pending_publications: 1,
      active_pipelines: 1,
      stages: { building: 1 },
      approvals: [],
      top_skills: [],
      activity: [],
      operational_activity: [
        {
          id: "synthetic-entry",
          kind: "experiment.finished",
          target: "experiment",
          identity: "synthetic-experiment",
          project,
          occurred_at: "2026-01-01T10:00:00Z",
          status: "completed",
        },
      ],
      execution_mode: "disabled",
      measured_economy: null,
    }),
  );
  vi.stubGlobal("fetch", fetcher);
  render(<OverviewPage project={project} admin />);
  expect(
    (
      await screen.findByRole("link", { name: /4.*1 в сети.*2 неизвестно/ })
    ).getAttribute("href"),
  ).toBe(`#agents?project=${project}`);
  expect(screen.getByText("Синтетические данные")).toBeTruthy();
  expect(
    within(screen.getByRole("link", { name: /Токены и стоимость/ })).getByText(
      "Не измерено",
    ),
  ).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: "experiment.finished" })
      .getAttribute("href"),
  ).toBe(`#evaluation?experiment=synthetic-experiment&project=${project}`);
  const chart = screen.getByRole("img", { name: "График расхода токенов" });
  const path = chart.querySelector(".input path")?.getAttribute("d");
  expect(path?.match(/M/g)).toHaveLength(2);
  expect(path).not.toContain("L");
  expect(fetcher).toHaveBeenCalledWith(
    expect.stringContaining(`project=${project}&synthetic=true`),
    expect.anything(),
  );
});
