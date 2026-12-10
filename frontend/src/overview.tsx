import { Activity, Bot, Code2, Layers3, Shield, Workflow } from "lucide-react";
import { type FormEvent, type ReactNode, useCallback, useState } from "react";
import type { Economics } from "./analytics-api";
import { request } from "./api";
import { useText } from "./locale";
import { OverviewTrends } from "./overview-trends";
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
  cached_input_tokens?: number | null;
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
  registered_agents: number;
  online_agents: number;
  unknown_agents: number;
  published_skills: number;
  scripts: number;
  script_runs: number;
  verified_script_runs: number;
  incorrect_script_runs: number;
  groups: number;
  candidates: number;
  pending_count: number;
  pending_publications: number;
  active_pipelines: number;
  measured_economy: Economics | null;
  stages: Record<string, number>;
  approvals: {
    id: string;
    name: string | null;
    purpose: string | null;
    tasks: number | null;
    updated_at: string;
    project?: string;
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
    project?: string;
    task_id: string | null;
    event_type: string;
    occurred_at: string;
    status: string | null;
    total_tokens: number | null;
    duration_ms: number | null;
  }[];
  operational_activity: {
    id: string;
    kind: string;
    target: string;
    identity: string;
    project: string | null;
    occurred_at: string;
    status: string | null;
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
  ["published", "Публикация"],
] as const;
const seriesStyle = [
  ["total_tokens", "Всего", "total"],
  ["input_tokens", "Вход", "input"],
  ["output_tokens", "Выход", "output"],
  ["cached_input_tokens", "Кэш", "cached"],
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
  const [hidden, setHidden] = useState<string[]>([]);
  const visible = seriesStyle.filter(([field]) => !hidden.includes(field));
  const data = result[cohort];
  const selected = data.find((row) => row.key === point) ?? data.at(-1);
  const max = Math.max(
    1,
    ...data.flatMap((row) => visible.map(([field]) => row[field] ?? 0)),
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
        {seriesStyle.map(([field, title]) => (
          <label key={field}>
            <input
              type="checkbox"
              checked={!hidden.includes(field)}
              onChange={() =>
                setHidden((values) =>
                  values.includes(field)
                    ? values.filter((value) => value !== field)
                    : [...values, field],
                )
              }
            />
            {title}
          </label>
        ))}
      </div>
      {data.some((row) => visible.some(([field]) => row[field] != null)) &&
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
            {visible.map(([field, title, style]) => {
              const path: string[] = [];
              let connected = false;
              for (const [index, row] of data.entries()) {
                if (row[field] == null) connected = false;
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
                      row[field] != null && (
                        <circle
                          key={row.key}
                          cx={x(index)}
                          cy={y(row[field])}
                          r={selected.key === row.key ? "4" : "2.2"}
                        >
                          <title>
                            {stamp(row.key)} · {title} {display(row[field])}
                          </title>
                        </circle>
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
            {visible.map(([field, title, style]) => (
              <span className={style} key={field}>
                {title} <strong>{display(selected[field])}</strong>
              </span>
            ))}
          </div>
          <small>Пропуск означает отсутствие известного значения.</small>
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
  const t = useText();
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
  const params = new URLSearchParams({
    date_from: range.from,
    date_to: range.to,
  });
  if (project) params.set("project", project);
  if (data?.synthetic) params.set("synthetic", "true");
  const analytics = `#token-analytics?${params}`;
  function link(
    path: string,
    values: Record<string, string> = {},
    itemProject = project,
  ) {
    const query = new URLSearchParams(values);
    if (itemProject) query.set("project", itemProject);
    return query.size ? `${path}?${query}` : path;
  }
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
  const targets: Record<string, [string, string]> = {
    agent: ["#agents", "agent"],
    script: ["#scripts", "script"],
    candidate: ["#approvals", "candidate"],
    pipeline: ["#build-pipeline", "run"],
    suite: ["#testing", "suite"],
    job: ["#jobs", "job"],
    experiment: ["#evaluation", "experiment"],
  };
  const activity = [
    ...(data?.activity ?? []).map((item) => ({
      ...item,
      href: admin
        ? link(
            "#agents",
            { agent: item.agent_id, event: item.id },
            item.project,
          )
        : undefined,
    })),
    ...(data?.operational_activity ?? []).map((item) => {
      const [path, key] =
        item.target === "approval"
          ? [
              "#approvals",
              item.status === "publication" ? "publication" : "candidate",
            ]
          : targets[item.target];
      return {
        id: item.id,
        agent: null,
        event_type: item.kind,
        occurred_at: item.occurred_at,
        task_id: null,
        status: item.status,
        total_tokens: null,
        duration_ms: null,
        href: link(path, { [key]: item.identity }, item.project ?? undefined),
      };
    }),
  ].sort((a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at));
  const recent = activity
    .filter((item) => !eventFilter || item.event_type === eventFilter)
    .slice(0, 15);
  const economy = data?.measured_economy;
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
      <PageHeader title={t(["Обзор", "Overview"])}>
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
              title={t(["Агенты", "Agents"])}
              icon={<Bot />}
              value={display(data.registered_agents)}
              note={t([
                `${display(data.online_agents)} в сети · ${display(data.unknown_agents)} неизвестно`,
                `${display(data.online_agents)} online · ${display(data.unknown_agents)} unknown`,
              ])}
              href={admin ? link("#agents") : analytics}
            />
            <MetricLink
              title={t(["Опубликованные инструменты", "Published skills"])}
              icon={<Layers3 />}
              value={display(data.published_skills)}
              note={t(["Действующие версии", "Active versions"])}
              href={link("#skills", { status: "published" })}
            />
            <MetricLink
              title={t(["Скрипты", "Scripts"])}
              icon={<Code2 />}
              value={display(data.scripts)}
              note={t([
                `${display(data.script_runs)} запусков за период`,
                `${display(data.script_runs)} runs in period`,
              ])}
              href={link("#scripts", {
                date_from: range.from.slice(0, 10),
                date_to: new Date(Date.parse(range.to) - 1)
                  .toISOString()
                  .slice(0, 10),
              })}
            />
            <MetricLink
              title={t(["Токены и стоимость", "Token usage and cost"])}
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
              title={t(["Группы и кандидаты", "Groups and candidates"])}
              icon={<Workflow />}
              value={display(data.groups)}
              note={t([
                `${display(data.candidates)} кандидатов за период`,
                `${display(data.candidates)} candidates in period`,
              ])}
              href={link("#patterns")}
            />
            <MetricLink
              title={t(["Ожидают решения", "Awaiting decision"])}
              icon={<Shield />}
              value={display(data.pending_count + data.pending_publications)}
              note={t([
                `${display(data.pending_publications)} на публикацию`,
                `${display(data.pending_publications)} for publication`,
              ])}
              href={link("#approvals")}
            />
          </div>
          <OverviewTrends
            key={params.toString()}
            scope={params.toString()}
            project={project}
          />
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
                <a
                  href={link("#build-pipeline", {
                    since: range.from,
                    before: range.to,
                    synthetic: String(data.synthetic),
                  })}
                >
                  {display(data.active_pipelines)} в работе
                </a>
              </header>
              <ol className="overview-stages">
                {stages.map(([id, name]) => (
                  <li key={id}>
                    <a
                      href={
                        id === "candidate" ? link("#patterns") : stageLink(id)
                      }
                    >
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
                  ["waiting", "Ожидают агента"],
                  ["revision", "На доработке"],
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
                <a href={link("#skills")}>Все инструменты</a>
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
                <a href={link("#approvals")}>Все заявки</a>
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
                        href={link(
                          "#approvals",
                          { candidate: item.id },
                          item.project,
                        )}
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
                <h2>{t(["Последняя активность", "Recent activity"])}</h2>
                <a href={link("#jobs")}>{t(["Задания", "Jobs"])}</a>
              </header>
              {activity.length > 0 && (
                <label className="overview-event-filter">
                  Тип события
                  <select
                    value={eventFilter}
                    onChange={(event) => setEventFilter(event.target.value)}
                  >
                    <option value="">Все события</option>
                    {[...new Set(activity.map((item) => item.event_type))].map(
                      (type) => (
                        <option key={type}>{type}</option>
                      ),
                    )}
                  </select>
                </label>
              )}
              {recent.length ? (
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
                    {recent.map((item) => (
                      <tr key={`${item.id}:${item.event_type}`}>
                        <td>{stamp(item.occurred_at)}</td>
                        <td>{item.agent ?? "—"}</td>
                        <td>
                          {item.href ? (
                            <a href={item.href}>{item.event_type}</a>
                          ) : (
                            item.event_type
                          )}
                        </td>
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
                <h2>
                  {t([
                    "Подтверждённая эффективность",
                    "Measured effectiveness",
                  ])}
                </h2>
                <a href={link("#evaluation")}>
                  {t(["Эксперименты", "Experiments"])}
                </a>
              </header>
              {economy?.comparable_pairs ? (
                <dl className="overview-system">
                  <div>
                    <dt>Пары A/B</dt>
                    <dd>{display(economy.comparable_pairs)}</dd>
                  </div>
                  <div>
                    <dt>Gross token saving</dt>
                    <dd>{display(economy.gross_tokens)}</dd>
                  </div>
                  <div>
                    <dt>Net token saving</dt>
                    <dd>{display(economy.net_tokens)}</dd>
                  </div>
                  <div>
                    <dt>Точка окупаемости</dt>
                    <dd>{display(economy.break_even)}</dd>
                  </div>
                  {Object.entries(economy.gross_money_by_currency).map(
                    ([currency, amount]) => (
                      <div key={currency}>
                        <dt>Экономия {currency}</dt>
                        <dd>{amount}</dd>
                      </div>
                    ),
                  )}
                </dl>
              ) : (
                <EmptyState>
                  {t([
                    "Нет сопоставимых измерений обычного контура.",
                    "No comparable measurements in the regular cohort.",
                  ])}
                </EmptyState>
              )}
              <p>
                {t([
                  "Проверенные результаты запусков скриптов",
                  "Verified script run outcomes",
                ])}{" "}
                {display(data.verified_script_runs)} /{" "}
                {display(
                  data.verified_script_runs + data.incorrect_script_runs,
                )}
              </p>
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
