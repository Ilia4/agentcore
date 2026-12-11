import { useCallback, useState } from "react";
import { type AgentDetails, analyticsLink, getReport } from "./analytics-api";
import { request } from "./api";
import { useText } from "./locale";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  PageHeader,
  Pagination,
  Select,
  Skeleton,
  Table,
  Toast,
} from "./ui";
import { monitorInterval, useRemote } from "./use-remote";

type Agent = {
  id: string;
  name: string;
  runtime: string;
  runtime_version: string | null;
  model_name: string | null;
  provider: string | null;
  project_slug: string | null;
  state: keyof typeof states;
  connector_version: string | null;
  collection_mode: string | null;
  roles: string[];
  key_state: string;
  last_activity_at: string | null;
  last_heartbeat_at: string | null;
  last_error: string | null;
  tasks: number;
  total_tokens: number | null;
  known_token_rows: number;
  usage_rows: number;
  active_job: string | null;
};
type AgentEvent = {
  id: string;
  kind: string;
  occurred_at: string;
  task_id: string | null;
  run_id: string | null;
  code: string | null;
};
type RecordLink = { id: string; label: string; occurred_at: string };
type Detail = {
  agent: Agent;
  connection: {
    scopes: string[];
    reported_at: string | null;
    last_event_at: string | null;
    telemetry_enabled: boolean | null;
  };
  bridge_enabled: boolean | null;
  bridge_heartbeat: string | null;
  bridge_verified: string[];
  events: AgentEvent[];
  scripts: RecordLink[];
  history: RecordLink[];
  tools: {
    id: string;
    tool: string;
    executions: number;
    failures: number;
    mean_duration_ms: number | null;
    last_version: string | null;
  }[];
};
const states = {
  online: ["В сети", "Online"],
  stale: ["Heartbeat устарел", "Stale heartbeat"],
  unknown: ["Статус неизвестен", "Connection unknown"],
  disabled: ["Отключён", "Disabled"],
  revoked: ["Отозван", "Revoked"],
} as const;
const labels = {
  overview: ["Обзор", "Overview"],
  activity: ["Активность", "Activity"],
  tasks: ["Задачи", "Tasks"],
  scripts: ["Скрипты", "Scripts"],
  tools: ["Использование инструментов", "Tool usage"],
  tokens: ["Расход токенов", "Token usage"],
  errors: ["Ошибки", "Errors"],
  connection: ["Подключение", "Connection"],
  permissions: ["Разрешения", "Permissions"],
  history: ["История", "History"],
} as const;
type Tab = keyof typeof labels;
const pageSize = 25;

function stamp(value: string | null) {
  return value
    ? new Date(value).toLocaleString(document.documentElement.lang || "ru")
    : "—";
}

function url(
  path: string,
  project?: string | null,
  fields: Record<string, string> = {},
) {
  const query = new URLSearchParams(fields);
  if (project) query.set("project", project);
  return query.size ? `${path}?${query}` : path;
}

function StateBadge({ value }: { value: Agent["state"] }) {
  const t = useText();
  return (
    <Badge
      tone={
        value === "online"
          ? "positive"
          : value === "stale"
            ? "attention"
            : "neutral"
      }
    >
      {t(states[value])}
    </Badge>
  );
}

function Facts({ agent }: { agent: Agent }) {
  const t = useText();
  return (
    <dl className="connect-monitor-facts">
      <div>
        <dt>Runtime</dt>
        <dd>
          {agent.runtime} {agent.runtime_version ?? "—"}
        </dd>
      </div>
      <div>
        <dt>{t(["Модель", "Model"])}</dt>
        <dd>
          {agent.model_name ?? "—"} · {agent.provider ?? "—"}
        </dd>
      </div>
      <div>
        <dt>{t(["Проект", "Project"])}</dt>
        <dd>{agent.project_slug ?? "—"}</dd>
      </div>
      <div>
        <dt>{t(["Назначенные роли", "Assigned roles"])}</dt>
        <dd>{agent.roles.join(", ") || "—"}</dd>
      </div>
      <div>
        <dt>{t(["Состояние ключа", "Key state"])}</dt>
        <dd>{agent.key_state}</dd>
      </div>
      <div>
        <dt>Connector</dt>
        <dd>
          {agent.connector_version ?? "—"} · {agent.collection_mode ?? "—"}
        </dd>
      </div>
      <div>
        <dt>Heartbeat</dt>
        <dd>{stamp(agent.last_heartbeat_at)}</dd>
      </div>
      <div>
        <dt>{t(["Активность", "Activity"])}</dt>
        <dd>
          {agent.last_activity_at
            ? stamp(agent.last_activity_at)
            : t(["Активность неизвестна", "Activity unknown"])}
        </dd>
      </div>
      <div>
        <dt>{t(["Задачи за период", "Tasks in period"])}</dt>
        <dd>{agent.tasks}</dd>
      </div>
      <div>
        <dt>{t(["Известные токены", "Known tokens"])}</dt>
        <dd>
          {agent.total_tokens ?? "—"} · {agent.known_token_rows} /{" "}
          {agent.usage_rows}
        </dd>
      </div>
      <div>
        <dt>{t(["Последняя ошибка", "Last error"])}</dt>
        <dd>{agent.last_error ?? "—"}</dd>
      </div>
      {agent.active_job && (
        <div>
          <dt>AI Job</dt>
          <dd>
            <a
              href={url("#jobs", agent.project_slug, { job: agent.active_job })}
            >
              {t(["Выполняется", "Running"])}
            </a>
          </dd>
        </div>
      )}
    </dl>
  );
}

function EventList({
  events,
  highlighted,
}: {
  events: AgentEvent[];
  highlighted?: string;
}) {
  const t = useText();
  if (!events.length)
    return (
      <EmptyState>
        {t(["Нет наблюдаемых событий.", "No observed events."])}
      </EmptyState>
    );
  return (
    <Table>
      <thead>
        <tr>
          <th>{t(["Время", "Time"])}</th>
          <th>{t(["Событие", "Event"])}</th>
          <th>Task ID</th>
          <th>Run ID</th>
          <th>{t(["Код", "Code"])}</th>
        </tr>
      </thead>
      <tbody>
        {events.map((event) => (
          <tr
            key={event.id}
            aria-current={event.id === highlighted ? "true" : undefined}
          >
            <td>{stamp(event.occurred_at)}</td>
            <td>{event.kind}</td>
            <td>
              <code title={event.task_id ?? undefined}>
                {event.task_id?.slice(0, 8) ?? "—"}
              </code>
            </td>
            <td>
              <code title={event.run_id ?? undefined}>
                {event.run_id?.slice(0, 16) ?? "—"}
              </code>
            </td>
            <td>{event.code ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function AgentTokens({ agent, scope }: { agent: Agent; scope: string }) {
  const t = useText();
  const load = useCallback(
    (signal: AbortSignal) =>
      getReport<AgentDetails>(`/agents/${agent.id}`, scope, signal),
    [agent.id, scope],
  );
  const { state, reload } = useRemote(load);
  const params = new URLSearchParams(scope);
  params.set("agent_id", agent.id);
  return (
    <div className="pattern-stack">
      <a href={analyticsLink("Agents", Object.fromEntries(params))}>
        {t(["Аналитика токенов", "Token analytics"])}
      </a>
      {state.kind === "loading" && (
        <Skeleton label={t(["Загрузка расхода", "Loading usage"])} />
      )}
      {state.kind === "error" && (
        <Toast error>
          {t(["Расход недоступен.", "Usage unavailable."])}{" "}
          <Button onClick={reload}>{t(["Повторить", "Retry"])}</Button>
        </Toast>
      )}
      {state.kind === "ready" && (
        <dl className="connect-monitor-facts">
          <div>
            <dt>Input</dt>
            <dd>{state.value.usage.input_tokens ?? "—"}</dd>
          </div>
          <div>
            <dt>Output</dt>
            <dd>{state.value.usage.output_tokens ?? "—"}</dd>
          </div>
          <div>
            <dt>Total</dt>
            <dd>{state.value.usage.total_tokens ?? "—"}</dd>
          </div>
          <div>
            <dt>Cached</dt>
            <dd>{state.value.usage.cached_input_tokens ?? "—"}</dd>
          </div>
          <div>
            <dt>{t(["Покрытие", "Coverage"])}</dt>
            <dd>
              {state.value.usage.known_total_tokens} /{" "}
              {state.value.usage.observations}
            </dd>
          </div>
        </dl>
      )}
    </div>
  );
}

function AgentCard({
  detail,
  scope,
  event,
}: {
  detail: Detail;
  scope: string;
  event?: string;
}) {
  const t = useText();
  const [tab, setTab] = useState<Tab>(event ? "activity" : "overview");
  const { agent, connection, events, scripts, tools, history } = detail;
  return (
    <Card className="pattern-stack">
      <div className="pattern-section-header">
        <h2>{agent.name}</h2>
        <StateBadge value={agent.state} />
        <a
          href={url("#connect-agent", agent.project_slug, { agent: agent.id })}
        >
          {t(["Управление подключением", "Manage connection"])}
        </a>
      </div>
      <nav
        className="pattern-tabs"
        aria-label={t(["Карточка агента", "Agent details"])}
      >
        {Object.entries(labels).map(([id, label]) => (
          <Button
            key={id}
            variant={id === tab ? "primary" : "quiet"}
            aria-pressed={id === tab}
            onClick={() => setTab(id as Tab)}
          >
            {t(label)}
          </Button>
        ))}
      </nav>
      {tab === "overview" && <Facts agent={agent} />}
      {tab === "activity" && <EventList events={events} highlighted={event} />}
      {tab === "tasks" && (
        <EventList
          events={events.filter(
            (row) => row.task_id && row.kind.startsWith("task."),
          )}
        />
      )}
      {tab === "errors" && (
        <EventList events={events.filter((row) => row.code)} />
      )}
      {tab === "tokens" && <AgentTokens agent={agent} scope={scope} />}
      {tab === "scripts" &&
        (scripts.length ? (
          <ul>
            {scripts.map((script) => (
              <li key={script.id}>
                <a
                  href={url("#scripts", agent.project_slug, {
                    script: script.id,
                  })}
                >
                  {script.label}
                </a>{" "}
                · {stamp(script.occurred_at)}
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState>
            {t([
              "Нет доступных скриптов за период.",
              "No retained scripts in this period.",
            ])}
          </EmptyState>
        ))}
      {tab === "tools" &&
        (tools.length ? (
          <Table>
            <thead>
              <tr>
                <th>{t(["Инструмент", "Tool"])}</th>
                <th>{t(["Исполнения", "Executions"])}</th>
                <th>{t(["Ошибки", "Failures"])}</th>
                <th>{t(["Среднее, мс", "Mean, ms"])}</th>
                <th>{t(["Последняя версия", "Latest version"])}</th>
              </tr>
            </thead>
            <tbody>
              {tools.map((row) => (
                <tr key={row.id}>
                  <td>
                    <a
                      href={url("#skills", agent.project_slug, {
                        skill: row.id,
                      })}
                    >
                      {row.tool}
                    </a>
                  </td>
                  <td>{row.executions}</td>
                  <td>
                    {row.failures} / {row.executions + row.failures}
                  </td>
                  <td>{row.mean_duration_ms?.toFixed(1) ?? "—"}</td>
                  <td>{row.last_version ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <EmptyState>
            {t([
              "В этот период исполнения не наблюдались.",
              "No executions observed in this period.",
            ])}
          </EmptyState>
        ))}
      {tab === "connection" && (
        <dl className="connect-monitor-facts">
          <div>
            <dt>Connector</dt>
            <dd>
              {agent.connector_version ?? "—"} · {agent.collection_mode ?? "—"}
            </dd>
          </div>
          <div>
            <dt>
              {t(["Последнее событие Connector", "Last Connector event"])}
            </dt>
            <dd>{stamp(connection.last_event_at)}</dd>
          </div>
          <div>
            <dt>{t(["Метаданные получены", "Metadata received"])}</dt>
            <dd>{stamp(connection.reported_at)}</dd>
          </div>
          <div>
            <dt>Bridge</dt>
            <dd>
              {detail.bridge_enabled === null
                ? "—"
                : detail.bridge_enabled
                  ? t(["Включён", "Enabled"])
                  : t(["Отключён", "Disabled"])}{" "}
              · {stamp(detail.bridge_heartbeat)}
            </dd>
          </div>
          <div>
            <dt>{t(["Проверенные возможности", "Verified capabilities"])}</dt>
            <dd>{detail.bridge_verified.join(", ") || "—"}</dd>
          </div>
          <div>
            <dt>{t(["Локальный буфер", "Local buffer"])}</dt>
            <dd>
              {t([
                "Данные доступны в локальной диагностике",
                "Available from local diagnostics",
              ])}
            </dd>
          </div>
        </dl>
      )}
      {tab === "permissions" && (
        <div>
          <p>{t(["Действующие scopes", "Active scopes"])}</p>
          <code>{connection.scopes.join(", ") || "—"}</code>
        </div>
      )}
      {tab === "history" &&
        (history.length ? (
          <ul>
            {history.map((row) => (
              <li key={row.id}>
                {stamp(row.occurred_at)} · {row.label}
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState>
            {t(["Записи аудита отсутствуют.", "No audit records."])}
          </EmptyState>
        ))}
    </Card>
  );
}

export function AgentCatalog({
  project,
  identity,
  event,
}: {
  project?: string;
  identity?: string;
  event?: string;
}) {
  const t = useText();
  const [mode, setMode] = useState<"table" | "cards">("table");
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState("");
  const [synthetic, setSynthetic] = useState(false);
  const [days, setDays] = useState(7);
  const [end] = useState(Date.now);
  const scope = new URLSearchParams({
    date_from: new Date(end - days * 86_400_000).toISOString(),
    date_to: new Date(end).toISOString(),
    synthetic: String(project ? project.startsWith("synthetic-") : synthetic),
  });
  if (project) scope.set("project", project);
  const scopeQuery = scope.toString();
  const load = useCallback(
    async (
      signal: AbortSignal,
    ): Promise<Detail | { items: Agent[]; total: number }> => {
      const query = new URLSearchParams(scopeQuery);
      const observedAt = Date.now();
      query.set(
        "date_from",
        new Date(observedAt - days * 86_400_000).toISOString(),
      );
      query.set("date_to", new Date(observedAt).toISOString());
      if (identity && event) query.set("event_id", event);
      if (!identity) {
        query.set("offset", String(page * pageSize));
        query.set("limit", String(pageSize));
        if (filter) query.set("state", filter);
      }
      const path = identity ? `/${encodeURIComponent(identity)}` : "";
      return (
        await request(`/api/v1/workspace/agents${path}?${query}`, { signal })
      ).json();
    },
    [scopeQuery, filter, identity, page, event, days],
  );
  const { state, reload } = useRemote(load, monitorInterval);
  const data = state.kind === "ready" ? state.value : undefined;
  const listing = data && "items" in data ? data : undefined;
  const details = data && "agent" in data ? data : undefined;
  const agentLink = (agent: Agent) =>
    url("#agents", agent.project_slug, { agent: agent.id });
  return (
    <main className="content pattern-stack">
      <PageHeader title={t(["Агенты", "Agents"])}>
        {identity && (
          <a href={url("#agents", project)}>
            {t(["Все агенты", "All agents"])}
          </a>
        )}
        <a href={url("#connect-agent", project)}>
          {t(["Подключить агента", "Connect agent"])}
        </a>
        <Button onClick={reload}>{t(["Обновить список", "Refresh"])}</Button>
      </PageHeader>
      <div className="pattern-actions">
        <Select
          aria-label={t(["Период", "Period"])}
          value={days}
          onChange={(change) => {
            setDays(Number(change.target.value));
            setPage(0);
          }}
        >
          {[1, 7, 30, 90].map((size) => (
            <option key={size} value={size}>
              {size} {t(["дн.", "days"])}
            </option>
          ))}
        </Select>
        {!project && !identity && (
          <label>
            <input
              type="checkbox"
              checked={synthetic}
              onChange={(change) => {
                setSynthetic(change.target.checked);
                setPage(0);
              }}
            />
            {t(["Синтетический контур", "Synthetic cohort"])}
          </label>
        )}
        {!identity && (
          <>
            <Select
              aria-label={t(["Состояние", "State"])}
              value={filter}
              onChange={(change) => {
                setFilter(change.target.value);
                setPage(0);
              }}
            >
              <option value="">{t(["Все состояния", "All states"])}</option>
              {Object.entries(states).map(([state, label]) => (
                <option key={state} value={state}>
                  {t(label)}
                </option>
              ))}
            </Select>
            <Button
              aria-pressed={mode === "table"}
              onClick={() => setMode("table")}
            >
              {t(["Таблица", "Table"])}
            </Button>
            <Button
              aria-pressed={mode === "cards"}
              onClick={() => setMode("cards")}
            >
              {t(["Карточки", "Cards"])}
            </Button>
          </>
        )}
      </div>
      {state.kind === "loading" && (
        <Skeleton label={t(["Загружаем агентов…", "Loading agents…"])} />
      )}
      {state.kind === "error" && (
        <Toast error>
          {state.status === 403
            ? t(["Раздел недоступен.", "Access denied."])
            : state.status === 404
              ? t([
                  "Агент отсутствует в этом проекте.",
                  "Agent unavailable in this project.",
                ])
              : t([
                  "Не удалось получить список агентов.",
                  "Could not load agents.",
                ])}
        </Toast>
      )}
      {state.kind === "ready" && state.refreshFailed && (
        <Toast>
          {t([
            "Показано последнее наблюдение. Обновление недоступно.",
            "Showing the last observation. Refresh unavailable.",
          ])}
        </Toast>
      )}
      {details && (
        <AgentCard detail={details} scope={scopeQuery} event={event} />
      )}
      {listing &&
        (!listing.items.length ? (
          <EmptyState>
            {t([
              "Агенты пока не зарегистрированы.",
              "No agents in this scope.",
            ])}
          </EmptyState>
        ) : mode === "cards" ? (
          <div className="overview-grid">
            {listing.items.map((agent) => (
              <Card className="pattern-stack" key={agent.id}>
                <h2>
                  <a href={agentLink(agent)}>{agent.name}</a>{" "}
                  <StateBadge value={agent.state} />
                </h2>
                <Facts agent={agent} />
              </Card>
            ))}
          </div>
        ) : (
          <Table>
            <thead>
              <tr>
                <th>{t(["Агент", "Agent"])}</th>
                <th>{t(["Подключение", "Connection"])}</th>
                <th>{t(["Задачи", "Tasks"])}</th>
                <th>{t(["Токены", "Tokens"])}</th>
                <th>{t(["Последние наблюдения", "Last observations"])}</th>
              </tr>
            </thead>
            <tbody>
              {listing.items.map((agent) => (
                <tr key={agent.id}>
                  <th scope="row">
                    <a href={agentLink(agent)}>{agent.name}</a>
                    <br />
                    <small>
                      {agent.project_slug ?? "—"} · {agent.runtime}{" "}
                      {agent.runtime_version ?? ""}
                    </small>
                  </th>
                  <td>
                    <StateBadge value={agent.state} />
                    <br />
                    <small>
                      {agent.collection_mode ?? "—"} · {agent.key_state}
                    </small>
                  </td>
                  <td>{agent.tasks}</td>
                  <td>
                    {agent.total_tokens ?? "—"}
                    <br />
                    <small>
                      {agent.known_token_rows} / {agent.usage_rows}
                    </small>
                  </td>
                  <td>
                    <small>
                      Heartbeat {stamp(agent.last_heartbeat_at)}
                      <br />
                      {agent.last_activity_at
                        ? stamp(agent.last_activity_at)
                        : t(["Активность неизвестна", "Activity unknown"])}
                      <br />
                      {agent.last_error}
                    </small>
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        ))}
      {listing && listing.total > pageSize && (
        <Pagination
          page={page}
          pages={Math.ceil(listing.total / pageSize)}
          changed={setPage}
        />
      )}
    </main>
  );
}
