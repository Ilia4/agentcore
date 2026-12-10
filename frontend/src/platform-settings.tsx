import { type FormEvent, type ReactNode, useCallback, useState } from "react";
import { analyticsLink } from "./analytics-api";
import { csrfToken, request } from "./api";
import { ProjectMode } from "./approval-mode";
import { useText } from "./locale";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Input,
  PageHeader,
  Skeleton,
  Toast,
} from "./ui";
import { useRemote } from "./use-remote";

type Settings = {
  environment: string;
  project: string | null;
  retention: {
    scripts_hours: number;
    artifacts_hours: number;
    execution_payload_hours: number;
    artifact_cleanup_grace_hours: number;
    session_seconds: number;
    gateway_telemetry_hours: null;
    jobs_hours: null;
  };
  execution: {
    mode: string;
    policy_version: string;
    sandbox_adapter_available: boolean;
    final_approval_required: boolean;
    parallel_limit: number;
    agent_queue_limit: number;
    project_queue_limit: number;
  };
  budgets: Record<string, number | string | null> | null;
  budget_status: {
    day_utc: string;
    tokens_reserved: number;
    tokens_held: number;
    tokens_observed: number | null;
    unknown_jobs: number;
    available_daily_tokens: number | null;
  } | null;
  budget_editable: boolean;
  experiments: {
    id: string;
    limits: {
      token_budget: number;
      call_budget: number;
      duration_seconds: number;
    };
  }[];
  evaluation_available: boolean;
  telegram_configured: boolean;
};

const sections = {
  general: ["Общие", "General"],
  appearance: ["Оформление", "Appearance"],
  access: ["Пользователи и доступ", "Users & access"],
  connection: ["Подключения агентов", "Agent connections"],
  roles: ["Роли ИИ", "AI roles"],
  budgets: ["Бюджеты", "Budgets"],
  pricing: ["Тарифы", "Pricing"],
  approvals: ["Режим согласования", "Approval modes"],
  retention: ["Хранение данных", "Data retention"],
  execution: ["Политика исполнения", "Execution policy"],
  notifications: ["Уведомления", "Notifications"],
  system: ["Сведения о системе", "System information"],
} as const;
type Section = keyof typeof sections;
const budgetFields = [
  ["daily_tokens", "Токены в день", "Daily tokens", 1, 100000000],
  ["monthly_tokens", "Токены в месяц", "Monthly tokens", 1, 100000000],
  ["max_tokens", "Токены на разработку", "Tokens per pipeline", 1, 100000000],
  ["max_calls", "Вызовы на разработку", "Calls per pipeline", 1, 100000000],
  ["max_jobs", "Задания на разработку", "Jobs per pipeline", 1, 100000000],
  ["max_revisions", "Число доработок", "Revisions", 0, 4],
  ["max_seconds", "Время разработки, с", "Pipeline time, s", 15, 1800],
] as const;

function FactList({ facts }: { facts: [string, ReactNode][] }) {
  return (
    <dl className="connect-monitor-facts">
      {facts.map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>{value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

function BudgetSettings({
  data,
  changed,
}: {
  data: Settings;
  changed: () => void;
}) {
  const t = useText();
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ error: boolean; text: string }>();
  const limits = data.budgets;
  const summary = data.budget_status;
  if (!limits || !summary)
    return (
      <EmptyState>
        {t([
          "Выберите проект в верхней панели.",
          "Select a project in the header.",
        ])}
      </EmptyState>
    );

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || !data.budget_editable) return;
    const form = new FormData(event.currentTarget);
    if (
      !window.confirm(
        t([
          "Применить лимиты к следующим заданиям проекта? Текущие резервы сохранятся.",
          "Apply the limits to future project jobs? Current reservations will remain.",
        ]),
      )
    )
      return;
    const next = { ...limits };
    for (const [field] of budgetFields) next[field] = Number(form.get(field));
    setSaving(true);
    setMessage(undefined);
    try {
      await request("/api/v1/admin/ai/budgets", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken(),
        },
        body: JSON.stringify({ project: data.project, limits: next }),
      });
      setMessage({
        error: false,
        text: t(["Лимиты сохранены.", "Limits saved."]),
      });
      changed();
    } catch {
      setMessage({
        error: true,
        text: t(["Лимиты не изменены.", "Limits were not changed."]),
      });
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="pattern-stack">
      <FactList
        facts={[
          [t(["День UTC", "UTC day"]), summary.day_utc.slice(0, 10)],
          [t(["Зарезервировано", "Reserved"]), summary.tokens_reserved],
          [t(["Удерживается", "Held"]), summary.tokens_held],
          [
            t(["Наблюдавшийся расход", "Observed usage"]),
            summary.tokens_observed,
          ],
          [
            t(["Задания с неизвестным расходом", "Jobs with unknown usage"]),
            summary.unknown_jobs,
          ],
          [
            t(["Известный дневной остаток", "Known daily headroom"]),
            summary.available_daily_tokens,
          ],
        ]}
      />
      {message && <Toast error={message.error}>{message.text}</Toast>}
      <form className="pattern-stack" onSubmit={submit}>
        <fieldset
          className="scripts-filters"
          disabled={saving || !data.budget_editable}
        >
          <legend>{t(["Лимиты разработки", "Development limits"])}</legend>
          {budgetFields.map(([key, ru, en, min, max]) => (
            <label key={key} htmlFor={`budget-${key}`}>
              {t([ru, en])}
              <Input
                id={`budget-${key}`}
                name={key}
                type="number"
                defaultValue={limits[key] ?? undefined}
                min={min}
                max={max}
                required
              />
            </label>
          ))}
          <Button type="submit" variant="primary">
            {t(["Сохранить лимиты", "Save limits"])}
          </Button>
        </fieldset>
      </form>
      {!data.budget_editable && (
        <p>
          {t([
            "Изменение доступно только в допущенном синтетическом контуре.",
            "Editing is available in the enabled synthetic cohort.",
          ])}
        </p>
      )}
      <details>
        <summary>
          {t(["Все действующие лимиты", "All effective limits"])}
        </summary>
        <FactList facts={Object.entries(limits)} />
      </details>
      <h3>{t(["Лимиты экспериментов", "Experiment limits"])}</h3>
      {data.experiments.length ? (
        <ul>
          {data.experiments.map(({ id, limits: entry }) => (
            <li key={id}>
              <a
                href={`#evaluation?${new URLSearchParams({ experiment: id, project: data.project ?? "" })}`}
              >
                {id.slice(0, 8)}
              </a>
              {" · "}
              {entry.token_budget} {t(["токенов", "tokens"])} ·{" "}
              {entry.call_budget} {t(["вызовов", "calls"])} ·{" "}
              {entry.duration_seconds} s
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState>
          {t(["Нет настроенных экспериментов.", "No configured experiments."])}
        </EmptyState>
      )}
    </div>
  );
}

async function loadNoticePreference(
  signal: AbortSignal,
): Promise<{ telegram: boolean }> {
  return (
    await request("/api/v1/workspace/notifications/preferences", { signal })
  ).json();
}

function NotificationSettings({ configured }: { configured: boolean }) {
  const t = useText();
  const { state, setState, reload } = useRemote(loadNoticePreference);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  async function change(telegram: boolean) {
    if (busy) return;
    setBusy(true);
    setError(false);
    try {
      const response = await request(
        "/api/v1/workspace/notifications/preferences",
        {
          method: "PUT",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken(),
          },
          body: JSON.stringify({ telegram }),
        },
      );
      setState({ kind: "ready", value: await response.json() });
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  if (state.kind === "loading")
    return (
      <Skeleton label={t(["Загрузка доставки", "Loading delivery settings"])} />
    );
  if (state.kind === "error")
    return (
      <Toast error>
        {t([
          "Настройки доставки недоступны.",
          "Delivery settings unavailable.",
        ])}{" "}
        <Button onClick={reload}>{t(["Повторить", "Retry"])}</Button>
      </Toast>
    );
  return (
    <>
      <label>
        <input
          type="checkbox"
          checked={state.value.telegram}
          disabled={busy || (!configured && !state.value.telegram)}
          onChange={(event) => void change(event.target.checked)}
        />
        {t([
          "Отправлять сводку в связанный Telegram-чат",
          "Deliver digests to the linked Telegram chat",
        ])}
      </label>
      {!configured && (
        <p>
          {t([
            "Telegram-воркер выключен в конфигурации.",
            "Telegram worker is disabled in deployment configuration.",
          ])}
        </p>
      )}
      {error && (
        <Toast error>
          {t(["Настройка не сохранена.", "Setting was not saved."])}
        </Toast>
      )}
    </>
  );
}

export function PlatformSettings({
  project,
  admin,
  owner,
  appearance,
  changed,
  section,
}: {
  project?: string;
  admin: boolean;
  owner: boolean;
  appearance: ReactNode;
  changed: () => void;
  section?: string;
}) {
  const t = useText();
  const allowed = (key: string) =>
    admin || ["general", "appearance", "system"].includes(key);
  const [tab, select] = useState<Section>(() =>
    section && Object.hasOwn(sections, section) && allowed(section)
      ? (section as Section)
      : "general",
  );
  const load = useCallback(
    async (signal: AbortSignal): Promise<Settings | null> => {
      if (!admin) return null;
      const query = project ? `?${new URLSearchParams({ project })}` : "";
      return (
        await request(`/api/v1/admin/settings${query}`, { signal })
      ).json();
    },
    [admin, project],
  );
  const { state, reload } = useRemote(load);
  const data = state.kind === "ready" ? state.value : undefined;
  const link = (path: string) =>
    project ? `${path}?${new URLSearchParams({ project })}` : path;
  return (
    <main className="content pattern-stack">
      <PageHeader title={t(["Настройки", "Settings"])} />
      <nav
        className="pattern-tabs"
        aria-label={t(["Разделы настроек", "Settings sections"])}
      >
        {Object.entries(sections)
          .filter(([id]) => allowed(id))
          .map(([id, name]) => (
            <Button
              key={id}
              variant={id === tab ? "primary" : "quiet"}
              aria-pressed={id === tab}
              onClick={() => select(id as Section)}
            >
              {t(name)}
            </Button>
          ))}
      </nav>
      {admin && state.kind === "loading" && (
        <Skeleton label={t(["Загрузка настроек", "Loading settings"])} />
      )}
      {admin && state.kind === "error" && (
        <Toast error>
          {t(["Настройки недоступны.", "Settings unavailable."])}{" "}
          <Button onClick={reload}>{t(["Повторить", "Retry"])}</Button>
        </Toast>
      )}
      <Card className="pattern-stack">
        <h2>{t(sections[tab])}</h2>
        {tab === "general" && (
          <>
            <a href="#account">{t(["Личный кабинет", "Account"])}</a>
            {data && (
              <FactList
                facts={[
                  [t(["Окружение", "Environment"]), data.environment],
                  [t(["Проект", "Project"]), data.project],
                ]}
              />
            )}
          </>
        )}
        {tab === "appearance" && (
          <div className="pattern-actions">{appearance}</div>
        )}
        {tab === "access" &&
          (owner ? (
            <a href={link("#users-access")}>
              {t(["Управление пользователями", "Manage users"])}
            </a>
          ) : (
            <EmptyState>
              {t([
                "Доступно владельцу платформы.",
                "Platform owner access required.",
              ])}
            </EmptyState>
          ))}
        {tab === "connection" && (
          <a href={link("#connect-agent")}>
            {t(["Управление подключениями", "Manage connections"])}
          </a>
        )}
        {tab === "roles" && (
          <>
            <a href={link("#ai-agents")}>Builder · Reviewer · Tester</a>
            <a href={link("#evaluation")}>Evaluation Lab</a>
            {data && (
              <Badge>
                {data.evaluation_available
                  ? t([
                      "Профиль оценки доступен",
                      "Evaluation profile available",
                    ])
                  : t([
                      "Совместимый профиль оценки отсутствует",
                      "No compatible evaluation profile",
                    ])}
              </Badge>
            )}
          </>
        )}
        {tab === "budgets" && data && (
          <BudgetSettings data={data} changed={reload} />
        )}
        {tab === "pricing" && (
          <a href={analyticsLink("Pricing", project ? { project } : {})}>
            {t(["Версии тарифов", "Tariff versions"])}
          </a>
        )}
        {tab === "approvals" && (
          <>
            <ProjectMode changed={changed} project={project} />
            <Badge>
              {t([
                "Финальное одобрение обязательно",
                "Final approval required",
              ])}
            </Badge>
          </>
        )}
        {tab === "retention" && data && (
          <>
            <FactList
              facts={[
                [t(["Скрипты, ч", "Scripts, h"]), data.retention.scripts_hours],
                [
                  t(["Артефакты, ч", "Artifacts, h"]),
                  data.retention.artifacts_hours,
                ],
                [
                  t(["Данные исполнения, ч", "Execution payloads, h"]),
                  data.retention.execution_payload_hours,
                ],
                [
                  t([
                    "Период до очистки временных артефактов, ч",
                    "Temporary artifacts cleanup grace, h",
                  ]),
                  data.retention.artifact_cleanup_grace_hours,
                ],
                [
                  t(["Срок сессии, с", "Session lifetime, s"]),
                  data.retention.session_seconds,
                ],
                [
                  t(["Телеметрия Gateway", "Gateway telemetry"]),
                  data.retention.gateway_telemetry_hours,
                ],
                [
                  t(["История заданий", "Job history"]),
                  data.retention.jobs_hours,
                ],
              ]}
            />
            <p>
              {t([
                "Сроки задаются конфигурацией развёртывания. Сокращение срока может привести к удалению данных при очистке.",
                "Retention is set in deployment configuration. Reducing a limit may remove data during cleanup.",
              ])}
            </p>
          </>
        )}
        {tab === "execution" && data && (
          <>
            <FactList
              facts={[
                [t(["Текущий режим", "Current mode"]), data.execution.mode],
                [t(["Политика", "Policy"]), data.execution.policy_version],
                [
                  t(["Параллельное исполнение", "Parallel executions"]),
                  data.execution.parallel_limit,
                ],
                [
                  t(["Очередь агента", "Agent queue"]),
                  data.execution.agent_queue_limit,
                ],
                [
                  t(["Очередь проекта", "Project queue"]),
                  data.execution.project_queue_limit,
                ],
                [
                  "Sandbox Supervisor",
                  data.execution.sandbox_adapter_available
                    ? t(["Настроен", "Configured"])
                    : t(["Источник недоступен", "Unavailable"]),
                ],
              ]}
            />
            <a href={link("#sandbox")}>
              {t(["Проверки изоляции", "Sandbox verification"])}
            </a>
            <p>
              {t([
                "Для нового кода требуются допуск изолированного вычислителя и ручное одобрение публикации.",
                "New code requires an admitted isolated runner and manual publication approval.",
              ])}
            </p>
          </>
        )}
        {tab === "notifications" &&
          (owner && data ? (
            <NotificationSettings configured={data.telegram_configured} />
          ) : (
            <EmptyState>
              {t([
                "Доступно владельцу платформы.",
                "Platform owner access required.",
              ])}
            </EmptyState>
          ))}
        {tab === "system" && (
          <a href={link("#system-status")}>
            {t(["Состояние системы", "System status"])}
          </a>
        )}
      </Card>
    </main>
  );
}
