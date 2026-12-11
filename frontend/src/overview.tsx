import { Activity, Bot, Code2, Layers3, Shield, Workflow } from "lucide-react";
import {
  type FormEvent,
  lazy,
  type ReactNode,
  Suspense,
  useCallback,
  useState,
} from "react";
import type { Economics } from "./analytics-api";
import { request } from "./api";
import { useText } from "./locale";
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
  ["candidate", ["Кандидаты", "Candidates"]],
  ["building", ["Разработка", "Building"]],
  ["review", ["Ревью", "Review"]],
  ["testing", ["Тесты", "Testing"]],
  ["approval", ["Согласование", "Approval"]],
  ["published", ["Публикация", "Published"]],
] as const;
const seriesStyle = [
  ["total_tokens", ["Всего", "Total"], "total"],
  ["input_tokens", ["Вход", "Input"], "input"],
  ["output_tokens", ["Выход", "Output"], "output"],
  ["cached_input_tokens", ["Кэш", "Cached"], "cached"],
] as const;
const OverviewTrends = lazy(async () => ({
  default: (await import("./overview-trends")).OverviewTrends,
}));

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

function TokenChart({ result, range }: { result: Overview; range: Range }) {
  const t = useText();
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
  const hour = 3_600_000;
  const duration = Date.parse(range.to) - Date.parse(range.from);
  const bucket = duration <= 24 * hour + 60_000 ? hour : 24 * hour;
  const first = Math.floor(Date.parse(range.from) / bucket) * bucket;
  const last = Math.floor((Date.parse(range.to) - 1) / bucket) * bucket;
  const x = (key: string) =>
    48 +
    (last > first ? (540 * (Date.parse(key) - first)) / (last - first) : 270);
  const y = (value: number) => 154 - (value / max) * 132;
  return (
    <>
      <div className="overview-chart-controls">
        <label>
          {t(["Источник", "Source"])}
          <select
            aria-label={t(["Источник", "Source"])}
            value={cohort}
            onChange={(event) => {
              setCohort(event.target.value as typeof cohort);
              setPoint("");
            }}
          >
            <option value="series">
              {t(["Все наблюдения", "All observations"])}
            </option>
            <option value="agent_series">
              {t(["Подключённые агенты", "Connected agents"])}
            </option>
            <option value="job_series">
              {t(["Внутренние AI Jobs", "Internal AI jobs"])}
            </option>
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
            {t(title)}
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
            aria-label={t([
              "График расхода токенов",
              "Token consumption chart",
            ])}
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
              let previous: number | undefined;
              for (const row of data) {
                if (row[field] == null) previous = undefined;
                else {
                  const at = Date.parse(row.key);
                  path.push(
                    `${previous !== undefined && at - previous === bucket ? "L" : "M"}${x(row.key)} ${y(row[field])}`,
                  );
                  previous = at;
                }
              }
              return (
                <g key={field} className={`chart-series ${style}`}>
                  <path d={path.join(" ")} fill="none" strokeWidth="2" />
                  {data.map(
                    (row) =>
                      row[field] != null && (
                        <circle
                          key={row.key}
                          cx={x(row.key)}
                          cy={y(row[field])}
                          r={selected.key === row.key ? "4" : "2.2"}
                        >
                          <title>
                            {stamp(row.key)} · {t(title)} {display(row[field])}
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
              {t(["Интервал", "Interval"])}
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
                {t(title)} <strong>{display(selected[field])}</strong>
              </span>
            ))}
          </div>
          <small>
            {t([
              "Пропуск означает отсутствие известного значения.",
              "A gap indicates a missing measurement.",
            ])}
          </small>
        </>
      ) : (
        <EmptyState>
          {t([
            "За этот период расход токенов не измерен.",
            "Token usage was not measured in this period.",
          ])}
        </EmptyState>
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
  const [period, setPeriod] = useState(savedPeriod);
  const [range, setRange] = useState(() => makeRange(Number(period)));
  const [synthetic, setSynthetic] = useState(false);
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
      }
      if (project ? project.startsWith("synthetic-") : synthetic)
        query.set("synthetic", "true");
      return (
        await request(`/api/v1/workspace/overview?${query}`, { signal })
      ).json();
    },
    [project, range, synthetic],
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
          {!project && (
            <label>
              <input
                type="checkbox"
                checked={synthetic}
                onChange={(event) => {
                  setSynthetic(event.target.checked);
                  setEventFilter("");
                }}
              />
              {t(["Синтетический контур", "Synthetic cohort"])}
            </label>
          )}
          {data?.synthetic && (
            <Badge tone="attention">
              {t(["Синтетические данные", "Synthetic data"])}
            </Badge>
          )}
          <label>
            {t(["Период", "Period"])}
            <select
              value={period}
              onChange={(event) => {
                setPeriod(event.target.value);
                setDateError(false);
                if (event.target.value !== "custom") {
                  localStorage.setItem(
                    "agentcore-overview-period",
                    event.target.value,
                  );
                  setRange(makeRange(Number(event.target.value)));
                }
              }}
            >
              <option value="1">{t(["24 часа", "24 hours"])}</option>
              <option value="7">{t(["7 дней", "7 days"])}</option>
              <option value="30">{t(["30 дней", "30 days"])}</option>
              <option value="90">{t(["90 дней", "90 days"])}</option>
              <option value="custom">
                {t(["Свой период", "Custom range"])}
              </option>
            </select>
          </label>
          <Button
            onClick={() =>
              period === "custom"
                ? reload()
                : setRange(makeRange(Number(period)))
            }
          >
            {t(["Обновить", "Refresh"])}
          </Button>
        </div>
      </PageHeader>
      {period === "custom" && (
        <form onSubmit={customDates} className="overview-custom-range">
          <label>
            {t(["С", "From"])} <input name="from" type="date" required />
          </label>
          <label>
            {t(["По", "To"])} <input name="to" type="date" required />
          </label>
          <Button type="submit">{t(["Применить", "Apply"])}</Button>
          {dateError && (
            <Toast error>
              {t([
                "Выберите период от 1 до 93 дней.",
                "Select a period of 1 to 93 days.",
              ])}
            </Toast>
          )}
        </form>
      )}
      {state.kind === "loading" && (
        <Skeleton label={t(["Загрузка обзора", "Loading overview"])} />
      )}
      {state.kind === "error" && (
        <Card className="pattern-stack">
          <Toast error>
            {t(["Не удалось загрузить обзор.", "Could not load the overview."])}
          </Toast>
          <Button onClick={reload}>{t(["Повторить", "Retry"])}</Button>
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
                  ? t(["Не измерено", "Unmeasured"])
                  : t([
                      `${display(data.usage.known_total_tokens)} из ${display(data.usage.observations)} наблюдений`,
                      `${display(data.usage.known_total_tokens)} of ${display(data.usage.observations)} observations`,
                    ])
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
          <div className="overview-grid">
            <Card className="overview-token">
              <header>
                <h2>{t(["Расход токенов", "Token consumption"])}</h2>
                <a href={analytics}>{t(["Аналитика", "Analytics"])}</a>
              </header>
              <TokenChart result={data} range={range} />
            </Card>
            <Card>
              <header>
                <h2>{t(["Конвейер разработки", "Build pipeline"])}</h2>
                <a
                  href={link("#build-pipeline", {
                    since: range.from,
                    before: range.to,
                    synthetic: String(data.synthetic),
                  })}
                >
                  {display(data.active_pipelines)} {t(["в работе", "active"])}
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
                      {t(name)}
                    </a>
                  </li>
                ))}
              </ol>
              <div className="overview-stage-exceptions">
                {(
                  [
                    ["blocked", ["Заблокировано", "Blocked"]],
                    ["failed", ["Ошибки", "Failed"]],
                    ["cancelled", ["Отменено", "Cancelled"]],
                    ["waiting", ["Ожидают агента", "Waiting for agent"]],
                    ["revision", ["На доработке", "Needs revision"]],
                  ] as const
                ).map(([id, name]) => (
                  <a key={id} href={stageLink(id)}>
                    {t(name)} <Badge>{display(data.stages[id])}</Badge>
                  </a>
                ))}
              </div>
            </Card>
            <Card>
              <header>
                <h2>{t(["Популярные инструменты", "Top skills"])}</h2>
                <a href={link("#skills")}>
                  {t(["Все инструменты", "All skills"])}
                </a>
              </header>
              {data.top_skills.length ? (
                <Table>
                  <thead>
                    <tr>
                      <th>{t(["Инструмент", "Tool"])}</th>
                      <th>{t(["Категория", "Category"])}</th>
                      <th>{t(["Запуски", "Executions"])}</th>
                      <th>{t(["Статус", "Status"])}</th>
                      <th>{t(["Версия", "Version"])}</th>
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
                  {t([
                    "За этот период нет подтверждённых запусков.",
                    "No confirmed executions in this period.",
                  ])}
                </EmptyState>
              )}
            </Card>
            <Card>
              <header>
                <h2>{t(["Ожидают согласования", "Pending approvals"])}</h2>
                <a href={link("#approvals")}>
                  {t(["Все заявки", "All requests"])}
                </a>
              </header>
              {data.approvals.length ? (
                <ul className="overview-approvals">
                  {data.approvals.map((item) => (
                    <li key={item.id}>
                      <div>
                        <strong>
                          {item.name ?? t(["Предложение", "Proposal"])}
                        </strong>
                        {item.purpose && <p>{item.purpose}</p>}
                        <small>
                          {display(item.tasks)} {t(["задач", "tasks"])} ·{" "}
                          {stamp(item.updated_at)}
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
                        {t(["Открыть", "Review"])}
                      </a>
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState>
                  {t([
                    "Нет предложений на рассмотрении.",
                    "No proposals awaiting review.",
                  ])}
                </EmptyState>
              )}
            </Card>
            <Card className="overview-activity">
              <header>
                <h2>{t(["Последняя активность", "Recent activity"])}</h2>
                <a href={link("#jobs")}>{t(["Задания", "Jobs"])}</a>
              </header>
              {activity.length > 0 && (
                <label className="overview-event-filter">
                  {t(["Тип события", "Event type"])}
                  <select
                    value={eventFilter}
                    onChange={(event) => setEventFilter(event.target.value)}
                  >
                    <option value="">{t(["Все события", "All events"])}</option>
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
                      <th>{t(["Время", "Time"])}</th>
                      <th>{t(["Агент", "Agent"])}</th>
                      <th>{t(["Событие", "Event"])}</th>
                      <th>{t(["Задача", "Task"])}</th>
                      <th>{t(["Токены", "Tokens"])}</th>
                      <th>{t(["мс", "ms"])}</th>
                      <th>{t(["Статус", "Status"])}</th>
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
                <EmptyState>
                  {t([
                    "Событий для этого фильтра нет.",
                    "No activity for the selected filter.",
                  ])}
                </EmptyState>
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
                    <dt>{t(["Пары A/B", "A/B pairs"])}</dt>
                    <dd>{display(economy.comparable_pairs)}</dd>
                  </div>
                  <div>
                    <dt>
                      {t(["Валовая экономия токенов", "Gross token savings"])}
                    </dt>
                    <dd>{display(economy.gross_tokens)}</dd>
                  </div>
                  <div>
                    <dt>
                      {t(["Чистая экономия токенов", "Net token savings"])}
                    </dt>
                    <dd>{display(economy.net_tokens)}</dd>
                  </div>
                  <div>
                    <dt>{t(["Точка окупаемости", "Break-even point"])}</dt>
                    <dd>{display(economy.break_even)}</dd>
                  </div>
                  {Object.entries(economy.gross_money_by_currency).map(
                    ([currency, amount]) => (
                      <div key={currency}>
                        <dt>
                          {t(["Экономия", "Savings"])} {currency}
                        </dt>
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
                <h2>{t(["Состояние системы", "System status"])}</h2>
                <a href="#system-status">{t(["Проверить", "Check"])}</a>
              </header>
              <dl className="overview-system">
                <div>
                  <dt>API</dt>
                  <dd>
                    <Badge tone="positive">{t(["Доступен", "Healthy"])}</Badge>
                  </dd>
                </div>
                <div>
                  <dt>PostgreSQL</dt>
                  <dd>
                    <Badge tone="positive">{t(["Доступна", "Healthy"])}</Badge>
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
                        ? t(["Исполнение отключено", "Execution disabled"])
                        : data.execution_mode}
                    </Badge>
                  </dd>
                </div>
              </dl>
            </Card>
          </div>
          <Suspense
            fallback={
              <Skeleton label={t(["Загрузка динамики", "Loading trends"])} />
            }
          >
            <OverviewTrends
              key={params.toString()}
              scope={params.toString()}
              project={project}
            />
          </Suspense>
        </>
      )}
    </main>
  );
}
function savedPeriod() {
  const saved = localStorage.getItem("agentcore-overview-period") ?? "7";
  return ["1", "7", "30", "90"].includes(saved) ? saved : "7";
}
