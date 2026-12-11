import { useCallback, useState } from "react";
import { getReport, type Metrics, type SeriesEntry } from "./analytics-api";
import { request } from "./api";
import { useText } from "./locale";
import { Button, Card, EmptyState, Select, Skeleton, Table, Toast } from "./ui";
import { useRemote } from "./use-remote";

type Count = { day: string; metric: string; count: number };
type Mode = {
  planned: number;
  terminal: number;
  evaluated: number;
  correctness: number | null;
  errors: number;
  total_tokens: number | null;
  known_token_runs: number;
  mean_wall_ms: number | null;
};
type Trend = {
  counts: Count[];
  evaluation_truncated: boolean;
  evaluations: {
    provenance: string;
    experiments: number;
    evaluated_tasks: number;
    modes: Record<"A" | "B", Mode>;
  }[];
};
const metrics = {
  scripts: ["Новые скрипты", "New scripts"],
  executions: ["Проверенные исполнения", "Validated executions"],
  searches: ["Наблюдаемые поиски", "Observed searches"],
  search_hits: ["Поиски с результатом", "Search hits"],
  search_misses: ["Поиски без результата", "Search misses"],
  candidates: ["Новые кандидаты", "New candidates"],
  publications: ["Публикации", "Publications"],
  fixtures_published: [
    "Публикации доверенных фикстур",
    "Trusted fixture publications",
  ],
  disabled_tools: ["Отключения инструментов", "Tool disables"],
  revoked_versions: ["Отозванные версии", "Revoked versions"],
} as const;
const provenance = {
  fake: ["Fake", "Fake"],
  hermes_loopback: ["Hermes loopback", "Hermes loopback"],
  model_synthetic_input: [
    "Модель, синтетические данные",
    "Model on synthetic data",
  ],
  model_approved_input: [
    "Модель, согласованные данные",
    "Model on approved data",
  ],
} as const;
const dayStamp = (value: string) => value.slice(0, 10);
const measure = (value: number | null) =>
  value?.toLocaleString(document.documentElement.lang || "ru", {
    maximumFractionDigits: 2,
  }) ?? "—";

function Plot({
  title,
  points,
}: {
  title: string;
  points: { day: string; value: string | null }[];
}) {
  const t = useText();
  const [picked, setPicked] = useState("");
  const selected =
    points.find((point) => point.day === picked) ?? points.at(-1);
  const values = points.map((point) =>
    point.value === null ? null : Number(point.value),
  );
  const max = Math.max(1, ...values.map((value) => value ?? 0));
  if (!selected || !values.some((value) => value !== null))
    return (
      <EmptyState>
        {t(["За этот период данных нет.", "No data in this period."])}
      </EmptyState>
    );
  return (
    <>
      <svg
        className="overview-chart"
        viewBox="0 0 612 116"
        role="img"
        aria-label={title}
      >
        <line x1="20" y1="102" x2="592" y2="102" className="chart-grid" />
        {points.map(({ day, value }, index) => {
          if (value === null || Number(value) === 0) return null;
          const height = (Number(value) / max) * 92;
          const step = 572 / points.length;
          return (
            <rect
              key={day}
              x={20 + index * step}
              y={102 - Math.max(height, 1)}
              width={Math.min(24, step * 0.75)}
              height={Math.max(height, 1)}
              className="overview-trend-bar"
            >
              <title>
                {day} · {value}
              </title>
            </rect>
          );
        })}
      </svg>
      <label className="overview-chart-controls">
        {t(["Дата", "Date"])}
        <Select
          value={selected.day}
          onChange={(event) => setPicked(event.target.value)}
        >
          {points.map(({ day }) => (
            <option key={day}>{day}</option>
          ))}
        </Select>
        <output>{selected.value ?? "—"}</output>
      </label>
    </>
  );
}

function amounts(money: Metrics["money"]) {
  return Object.entries(money?.by_currency ?? {}).flatMap(([currency, bases]) =>
    Object.entries(bases).map(
      ([basis, value]) => [`${currency} · ${basis}`, value] as const,
    ),
  );
}

function Trends({ scope, project }: { scope: string; project?: string }) {
  const t = useText();
  const [metric, setMetric] = useState<keyof typeof metrics>("scripts");
  const [moneySeries, setMoneySeries] = useState("");
  const parameters = new URLSearchParams(scope);
  parameters.set("bucket", "day");
  const seriesScope = parameters.toString();
  const load = useCallback(
    async (signal: AbortSignal) =>
      Promise.all([
        request(`/api/v1/workspace/trends?${scope}`, { signal }).then(
          (response) => response.json() as Promise<Trend>,
        ),
        getReport<{ items: SeriesEntry[] }>(
          "/tokens/timeseries",
          seriesScope,
          signal,
        ),
        getReport<{ items: SeriesEntry[] }>(
          "/tokens/by-model",
          seriesScope,
          signal,
        ),
      ]),
    [scope, seriesScope],
  );
  const { state, reload } = useRemote(load);
  if (state.kind === "loading")
    return <Skeleton label={t(["Загрузка динамики", "Loading trends"])} />;
  if (state.kind === "error")
    return (
      <Toast error>
        {t(["Не удалось загрузить динамику.", "Could not load trends."])}
        <Button onClick={reload}>{t(["Повторить", "Retry"])}</Button>
      </Toast>
    );
  const [trend, costs, models] = state.value;
  const currencies: string[] = [
    ...new Set(
      costs.items.flatMap((row) => amounts(row.money).map(([label]) => label)),
    ),
  ];
  const series = currencies.includes(moneySeries) ? moneySeries : currencies[0];
  const match = trend.counts.filter((row) => row.metric === metric);
  const from = dayStamp(parameters.get("date_from") ?? "");
  const to = dayStamp(parameters.get("date_to") ?? "");
  const days = new Map(match.map((row) => [dayStamp(row.day), row.count]));
  const counts = [];
  for (
    let date = Date.parse(from);
    date <= Date.parse(to);
    date += 86_400_000
  ) {
    const day = dayStamp(new Date(date).toISOString());
    counts.push({
      day,
      value: match.length ? String(days.get(day) ?? 0) : null,
    });
  }
  return (
    <div className="overview-grid">
      <Card>
        <header>
          <h2>{t(["Динамика инструментов", "Tool activity"])}</h2>
        </header>
        <Select
          aria-label={t(["Показатель", "Metric"])}
          value={metric}
          onChange={(event) =>
            setMetric(event.target.value as keyof typeof metrics)
          }
        >
          {Object.entries(metrics).map(([key, label]) => (
            <option key={key} value={key}>
              {t(label)}
            </option>
          ))}
        </Select>
        <Plot key={metric} title={t(metrics[metric])} points={counts} />
      </Card>
      <Card>
        <header>
          <h2>{t(["Стоимость по дням", "Daily cost"])}</h2>
          <a href={`#token-analytics?${scope}`}>
            {t(["Детализация", "Details"])}
          </a>
        </header>
        {currencies.length > 0 && (
          <Select
            aria-label={t(["Валюта и основание", "Currency and basis"])}
            value={series}
            onChange={(event) => setMoneySeries(event.target.value)}
          >
            {currencies.map((label) => (
              <option key={label}>{label}</option>
            ))}
          </Select>
        )}
        <Plot
          key={series}
          title={t(["Стоимость по дням", "Daily cost"])}
          points={costs.items.flatMap((row) =>
            row.key
              ? [
                  {
                    day: dayStamp(row.key),
                    value:
                      amounts(row.money).find(
                        ([name]) => name === series,
                      )?.[1] ?? null,
                  },
                ]
              : [],
          )}
        />
        <Table>
          <thead>
            <tr>
              <th>{t(["Модель", "Model"])}</th>
              <th>{t(["Токены", "Tokens"])}</th>
              <th>{t(["Стоимость", "Cost"])}</th>
            </tr>
          </thead>
          <tbody>
            {models.items.slice(0, 6).map((row) => (
              <tr key={row.key ?? "unknown"}>
                <td>{row.key ?? "—"}</td>
                <td>{measure(row.total_tokens)}</td>
                <td>
                  {amounts(row.money)
                    .map(([label, amount]) => `${amount} ${label}`)
                    .join(" · ") || "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
        {costs.items.some((row) => row.money_truncated) && (
          <Toast>
            {t([
              "Стоимость рассчитана по части записей.",
              "Cost covers only part of the records.",
            ])}
          </Toast>
        )}
      </Card>
      <Card>
        <header>
          <h2>{t(["Качество A/B", "A/B quality"])}</h2>
          <a
            href={`#evaluation${project ? `?${new URLSearchParams({ project })}` : ""}`}
          >
            Evaluation Lab
          </a>
        </header>
        {trend.evaluation_truncated && (
          <Toast>
            {t([
              "Показаны 100 последних экспериментов.",
              "Showing the 100 most recent experiments.",
            ])}
          </Toast>
        )}
        {trend.evaluations.length ? (
          trend.evaluations.map((group) => (
            <section key={group.provenance} className="pattern-stack">
              <h3>
                {t(provenance[group.provenance as keyof typeof provenance])}
              </h3>
              <p>
                {group.experiments} · {t(["Эксперименты", "Experiments"])} /{" "}
                {group.evaluated_tasks} ·{" "}
                {t(["Проверенные задачи", "Evaluated tasks"])}
              </p>
              <Table>
                <thead>
                  <tr>
                    <th>A/B</th>
                    <th>{t(["Корректность", "Correctness"])}</th>
                    <th>{t(["Ошибки", "Errors"])}</th>
                    <th>{t(["Токены", "Tokens"])}</th>
                    <th>{t(["Покрытие", "Coverage"])}</th>
                    <th>ms</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(group.modes).map(([mode, value]) => (
                    <tr key={mode}>
                      <th scope="row">{mode}</th>
                      <td>
                        {value.correctness === null
                          ? "—"
                          : `${measure(value.correctness * 100)} %`}
                      </td>
                      <td>
                        {value.terminal
                          ? `${value.errors} / ${value.terminal}`
                          : "—"}
                      </td>
                      <td>{measure(value.total_tokens)}</td>
                      <td>
                        {value.known_token_runs} / {value.planned}
                      </td>
                      <td>{measure(value.mean_wall_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            </section>
          ))
        ) : (
          <EmptyState>
            {t([
              "Нет экспериментов для этого контура и периода.",
              "No experiments for this cohort and period.",
            ])}
          </EmptyState>
        )}
      </Card>
    </div>
  );
}

export function OverviewTrends(props: { scope: string; project?: string }) {
  const t = useText();
  const [open, setOpen] = useState(false);
  return (
    <details
      className="ui-card"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>{t(["Динамика и качество", "Trends and quality"])}</summary>
      {open && <Trends {...props} />}
    </details>
  );
}
