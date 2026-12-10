import { Activity, Bot, Code2, Layers3, Repeat2, Shield } from "lucide-react";
import { type FormEvent, type ReactNode, useCallback, useState } from "react";
import { request } from "./api";
import { ServiceBadge, type ServiceState } from "./system-information";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  PageHeader,
  Skeleton,
  Table,
  Toast,
} from "./ui";
import { useRemote } from "./use-remote";
import "./overview.css";

type Usage = {
  key: string;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
};
type Overview = {
  synthetic: boolean;
  usage: Usage & {
    observations: number;
    known_total_tokens: number;
    money: {
      known: number;
      by_currency: Record<string, Record<string, string>>;
    };
  };
  series: Usage[];
  agent_series: Usage[];
  job_series: Usage[];
  agents: number;
  published_skills: number;
  scripts: number;
  pending_count: number;
  stages: Record<string, number>;
  approvals: {
    id: string;
    name: string | null;
    purpose: string | null;
    tasks: number | null;
    updated_at: string;
  }[];
  top_skills: {
    id: string;
    name: string;
    category: string | null;
    version: string;
    status: string;
    executions: number;
  }[];
  activity: {
    id: string;
    agent_id: string;
    agent: string;
    task_id: string | null;
    event_type: string;
    occurred_at: string;
    status: string | null;
    total_tokens: number | null;
    duration_ms: number | null;
  }[];
  execution_mode: string;
  services?: Record<string, ServiceState>;
};
type Range = { from: string; to: string };
const fmt = new Intl.NumberFormat("ru-RU");
const shortFmt = new Intl.NumberFormat("ru-RU", {
  notation: "compact",
  maximumFractionDigits: 1,
});
const display = (value: number | null | undefined) =>
  value == null ? "—" : fmt.format(value);
const stamp = (value: string) =>
  new Date(value).toLocaleString("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  });
const stages = [
  ["candidate", "Кандидаты"],
  ["building", "Разработка"],
  ["review", "Ревью"],
  ["testing", "Тесты"],
  ["approval", "Согласование"],
  ["published", "Опубликовано"],
] as const;
const seriesStyle = [
  ["total_tokens", "Всего", "total"],
  ["input_tokens", "Вход", "input"],
  ["output_tokens", "Выход", "output"],
] as const;

function makeRange(days: number): Range {
  const end = Date.now();
  return {
    from: new Date(end - days * 86_400_000).toISOString(),
    to: new Date(end).toISOString(),
  };
}

function MetricLink({
  title,
  icon,
  value,
  note,
  href,
}: {
  title: string;
  icon: ReactNode;
  value: ReactNode;
  note: string;
  href: string;
}) {
  return (
    <a className="overview-metric" href={href}>
      <span className="overview-metric-icon">{icon}</span>
      <span>{title}</span>
      <strong>{value}</strong>
      <small>{note}</small>
    </a>
  );
}

function TokenChart({ result }: { result: Overview }) {
  const [cohort, setCohort] = useState<
    "series" | "agent_series" | "job_series"
  >("series");
  const [point, setPoint] = useState("");
  const data = result[cohort];
  const selected = data.find((row) => row.key === point) ?? data.at(-1);
  const max = Math.max(
    1,
    ...data.flatMap((row) => seriesStyle.map(([field]) => row[field] ?? 0)),
  );
  const x = (index: number) =>
    48 + (data.length < 2 ? 270 : (540 * index) / (data.length - 1));
  const y = (value: number) => 154 - (value / max) * 132;
  return (
    <>
      <div className="overview-chart-controls">
        <label>
          Источник
          <select
            aria-label="Источник"
            value={cohort}
            onChange={(event) => {
              setCohort(event.target.value as typeof cohort);
              setPoint("");
            }}
          >
            <option value="series">Все наблюдения</option>
            <option value="agent_series">Внешние агенты</option>
            <option value="job_series">Внутренние AI Jobs</option>
          </select>
        </label>
      </div>
      {data.some((row) => seriesStyle.some(([field]) => row[field] !== null)) &&
      selected ? (
        <>
          <svg
            className="overview-chart"
            viewBox="0 0 612 178"
            role="img"
            aria-label="График расхода токенов"
          >
            {[0, 0.25, 0.5, 0.75, 1].map((fraction) => (
              <g key={fraction}>
                <line
                  x1="46"
                  x2="592"
                  y1={y(max * fraction)}
                  y2={y(max * fraction)}
                  className="chart-grid"
                />
                <text x="40" y={y(max * fraction) + 4} textAnchor="end">
                  {shortFmt.format(max * fraction)}
                </text>
              </g>
            ))}
            {seriesStyle.map(([field, , style]) => {
              const path: string[] = [];
              let connected = false;
              for (const [index, row] of data.entries()) {
                if (row[field] === null) connected = false;
                else {
                  path.push(
                    `${connected ? "L" : "M"}${x(index)} ${y(row[field])}`,
                  );
                  connected = true;
                }
              }
              return (
                <g key={field} className={`chart-series ${style}`}>
                  <path d={path.join(" ")} fill="none" strokeWidth="2" />
                  {data.map(
                    (row, index) =>
                      row[field] !== null && (
                        <circle
                          key={row.key}
                          cx={x(index)}
                          cy={y(row[field])}
                          r={selected.key === row.key ? "4" : "2.2"}
                        />
                      ),
                  )}
                </g>
              );
            })}
          </svg>
          <div className="overview-chart-values">
            <label>
              Интервал
              <select
                value={selected.key}
                onChange={(event) => setPoint(event.target.value)}
              >
                {data.map((row) => (
                  <option key={row.key} value={row.key}>
                    {stamp(row.key)}
                  </option>
                ))}
              </select>
            </label>
            {seriesStyle.map(([field, title, style]) => (
              <span className={style} key={field}>
                {title} <strong>{display(selected[field])}</strong>
              </span>
            ))}
          </div>
        </>
      ) : (
        <EmptyState>За этот период расход токенов не измерен.</EmptyState>
      )}
    </>
  );
}

export function OverviewPage({
  project,
  admin,
}: {
  project?: string;
  admin: boolean;
}) {
  const [period, setPeriod] = useState("7");
  const [range, setRange] = useState(() => makeRange(7));
  const [dateError, setDateError] = useState(false);
  const [eventFilter, setEventFilter] = useState("");
  const load = useCallback(
    async (signal: AbortSignal): Promise<Overview> => {
      const query = new URLSearchParams({
        date_from: range.from,
        date_to: range.to,
      });
      if (project) {
        query.set("project", project);
        if (project.startsWith("synthetic-")) query.set("synthetic", "true");
      }
      return (
        await request(`/api/v1/workspace/overview?${query}`, { signal })
      ).json();
    },
    [project, range],
  );
  const { state, reload } = useRemote(load);
  const data = state.kind === "ready" ? state.value : null;
  const params = new URLSearchParams();
  if (project) params.set("project", project);
  if (data?.synthetic) params.set("synthetic", "true");
  const analytics = `#token-analytics?${params}`;
  const stageLink = (stage: string) => {
    const query = new URLSearchParams({
      stage,
      since: range.from,
      before: range.to,
    });
    if (project) query.set("project", project);
    query.set("synthetic", String(data?.synthetic ?? false));
    return `#build-pipeline?${query}`;
  };
  const money =
    data &&
    Object.entries(data.usage.money.by_currency).flatMap(
      ([currency, amounts]) =>
        Object.entries(amounts).map(
          ([basis, value]) =>
            `${value} ${currency}${basis === "estimated" ? " · оценка" : ""}`,
        ),
    );
  const activity =
    data?.activity.filter(
      (item) => !eventFilter || item.event_type === eventFilter,
    ) ?? [];
  function customDates(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const from = new Date(`${values.get("from")}T00:00:00Z`);
    const to = new Date(`${values.get("to")}T00:00:00Z`);
    to.setUTCDate(to.getUTCDate() + 1);
    const length = (to.valueOf() - from.valueOf()) / 86_400_000;
    setDateError(!(length > 0 && length <= 93));
    if (length > 0 && length <= 93)
      setRange({ from: from.toISOString(), to: to.toISOString() });
  }
  return (
    <main className="content overview">
      <PageHeader title="Overview">
        <div className="overview-heading-controls">
          <Badge>Private Beta</Badge>
          {data?.synthetic && (
            <Badge tone="attention">Синтетические данные</Badge>
          )}
          <label>
            Период
            <select
              value={period}
              onChange={(event) => {
                setPeriod(event.target.value);
                setDateError(false);
                if (event.target.value !== "custom")
                  setRange(makeRange(Number(event.target.value)));
              }}
            >
              <option value="1">24 часа</option>
              <option value="7">7 дней</option>
              <option value="30">30 дней</option>
              <option value="90">90 дней</option>
              <option value="custom">Свой период</option>
            </select>
          </label>
        </div>
      </PageHeader>
      {period === "custom" && (
        <form onSubmit={customDates} className="overview-custom-range">
          <label>
            С <input name="from" type="date" required />
          </label>
          <label>
            По <input name="to" type="date" required />
          </label>
          <Button type="submit">Применить</Button>
          {dateError && <Toast error>Выберите период от 1 до 93 дней.</Toast>}
        </form>
      )}
      {state.kind === "loading" && <Skeleton label="Загрузка обзора" />}
      {state.kind === "error" && (
        <Card className="pattern-stack">
          <Toast error>Не удалось загрузить Overview.</Toast>
          <Button onClick={reload}>Повторить</Button>
        </Card>
      )}
      {data && (
        <>
          <div className="overview-metrics">
            <MetricLink
              title="Connected Agents"
              icon={<Bot />}
              value={display(data.agents)}
              note="Активные подключения"
              href={admin ? "#agents" : analytics}
            />
            <MetricLink
              title="Published Skills"
              icon={<Layers3 />}
              value={display(data.published_skills)}
              note="Действующие версии"
              href="#skills"
            />
            <MetricLink
              title="Script Submissions"
              icon={<Code2 />}
              value={display(data.scripts)}
              note="Уникальные скрипты за период"
              href="#scripts"
            />
            <MetricLink
              title="Token Usage / Cost"
              icon={<Activity />}
              value={
                money?.length
                  ? money.join(" / ")
                  : display(data.usage.total_tokens)
              }
              note={
                data.usage.total_tokens === null
                  ? "Не измерено"
                  : `${display(data.usage.known_total_tokens)} из ${display(data.usage.observations)} наблюдений`
              }
              href={analytics}
            />
            <MetricLink
              title="Reuse Rate"
              icon={<Repeat2 />}
              value="—"
              note="Нет подтверждённой корреляции"
              href={analytics}
            />
            <MetricLink
              title="Pending Approvals"
              icon={<Shield />}
              value={display(data.pending_count)}
              note="Ожидают рассмотрения"
              href="#approvals"
            />
          </div>
          <div className="overview-grid">
            <Card className="overview-token">
              <header>
                <h2>Token Consumption</h2>
                <a href={analytics}>Аналитика</a>
              </header>
              <TokenChart result={data} />
            </Card>
            <Card>
              <header>
                <h2>Build Pipeline</h2>
                <a href="#build-pipeline">Все разработки</a>
              </header>
              <ol className="overview-stages">
                {stages.map(([id, name]) => (
                  <li key={id}>
                    <a href={id === "candidate" ? "#approvals" : stageLink(id)}>
                      <strong>{display(data.stages[id])}</strong>
                      {name}
                    </a>
                  </li>
                ))}
              </ol>
              <div className="overview-stage-exceptions">
                {[
                  ["blocked", "Заблокировано"],
                  ["failed", "Ошибки"],
                  ["cancelled", "Отменено"],
                ].map(([id, name]) => (
                  <a key={id} href={stageLink(id)}>
                    {name} <Badge>{display(data.stages[id])}</Badge>
                  </a>
                ))}
              </div>
            </Card>
            <Card>
              <header>
                <h2>Top Skills</h2>
                <a href="#skills">Все инструменты</a>
              </header>
              {data.top_skills.length ? (
                <Table>
                  <thead>
                    <tr>
                      <th>Инструмент</th>
                      <th>Категория</th>
                      <th>Запуски</th>
                      <th>Статус</th>
                      <th>Версия</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.top_skills.map((item) => (
                      <tr key={`${item.id}/${item.version}`}>
                        <th scope="row">
                          <a href={`#skills?skill=${item.id}`}>{item.name}</a>
                        </th>
                        <td>{item.category ?? "—"}</td>
                        <td>{display(item.executions)}</td>
                        <td>{item.status}</td>
                        <td>{item.version}</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              ) : (
                <EmptyState>
                  За этот период нет подтверждённых запусков.
                </EmptyState>
              )}
            </Card>
            <Card>
              <header>
                <h2>Pending Approvals</h2>
                <a href="#approvals">Все заявки</a>
              </header>
              {data.approvals.length ? (
                <ul className="overview-approvals">
                  {data.approvals.map((item) => (
                    <li key={item.id}>
                      <div>
                        <strong>{item.name ?? "Предложение"}</strong>
                        {item.purpose && <p>{item.purpose}</p>}
                        <small>
                          {display(item.tasks)} задач · {stamp(item.updated_at)}
                        </small>
                      </div>
                      <a
                        className="button"
                        href={`#approvals?candidate=${item.id}`}
                      >
                        Review
                      </a>
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState>Нет предложений на рассмотрении.</EmptyState>
              )}
            </Card>
            <Card>
              <header>
                <h2>Recent Agent Activity</h2>
                <a href={admin ? "#agents" : analytics}>История</a>
              </header>
              {data.activity.length > 0 && (
                <label className="overview-event-filter">
                  Тип события
                  <select
                    value={eventFilter}
                    onChange={(event) => setEventFilter(event.target.value)}
                  >
                    <option value="">Все события</option>
                    {[
                      ...new Set(data.activity.map((item) => item.event_type)),
                    ].map((type) => (
                      <option key={type}>{type}</option>
                    ))}
                  </select>
                </label>
              )}
              {activity.length ? (
                <Table>
                  <thead>
                    <tr>
                      <th>Время</th>
                      <th>Агент</th>
                      <th>Событие</th>
                      <th>Задача</th>
                      <th>Токены</th>
                      <th>мс</th>
                      <th>Статус агента</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activity.map((item) => (
                      <tr key={item.id}>
                        <td>{stamp(item.occurred_at)}</td>
                        <td>
                          {admin ? (
                            <a href={`#agents?agent=${item.agent_id}`}>
                              {item.agent}
                            </a>
                          ) : (
                            item.agent
                          )}
                        </td>
                        <td>{item.event_type}</td>
                        <td title={item.task_id ?? undefined}>
                          {item.task_id?.slice(0, 8) ?? "—"}
                        </td>
                        <td>{display(item.total_tokens)}</td>
                        <td>{display(item.duration_ms)}</td>
                        <td>{item.status ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              ) : (
                <EmptyState>Событий для этого фильтра нет.</EmptyState>
              )}
            </Card>
            <Card>
              <header>
                <h2>System Status</h2>
                <a href="#system-status">Проверить</a>
              </header>
              <dl className="overview-system">
                <div>
                  <dt>API</dt>
                  <dd>
                    <Badge tone="positive">Доступен</Badge>
                  </dd>
                </div>
                <div>
                  <dt>Database</dt>
                  <dd>
                    <Badge tone="positive">Доступна</Badge>
                  </dd>
                </div>
                {[
                  ["worker", "Worker"],
                  ["telegram", "Telegram Bot"],
                  ["bridge", "Agent Bridge"],
                ].map(([key, label]) => (
                  <div key={key}>
                    <dt>{label}</dt>
                    <dd>
                      <ServiceBadge state={data.services?.[key]} />
                    </dd>
                  </div>
                ))}
                <div>
                  <dt>Sandbox</dt>
                  <dd>
                    <Badge tone="attention">
                      {data.execution_mode === "disabled"
                        ? "Исполнение отключено"
                        : data.execution_mode}
                    </Badge>
                  </dd>
                </div>
              </dl>
            </Card>
          </div>
        </>
      )}
    </main>
  );
}
