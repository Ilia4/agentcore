import { request } from "./api";
import { useText } from "./locale";
import { Badge, Button, Card, CopyId, Skeleton, Toast } from "./ui";
import { monitorInterval, useRemote } from "./use-remote";

export type ServiceState = "healthy" | "stale" | "unknown" | "disabled";
type Information = {
  app_version: string;
  commit: string | null;
  deployed_at: string | null;
  database_version: string;
  migrations: string[];
  services: Record<string, ServiceState>;
  observations: Record<
    string,
    {
      status: ServiceState;
      observed_at: string | null;
      source: "live" | "heartbeat" | "configuration" | "unavailable";
    }
  >;
  resources: {
    cpu_percent: number | null;
    memory_used_bytes: number | null;
    memory_available_bytes: number | null;
    disk_available_bytes: number | null;
    artifacts_bytes: number | null;
    database_bytes: number | null;
    queued: number;
    running: number;
  };
  execution_mode: string;
};

async function loadInformation(signal: AbortSignal): Promise<Information> {
  return (await request("/api/v1/workspace/system", { signal })).json();
}

const labels = {
  healthy: ["Доступен", "Healthy"],
  stale: ["Нет свежего сигнала", "Stale observation"],
  unknown: ["Не измерено", "Unknown"],
  disabled: ["Отключён", "Disabled"],
} as const;

export function ServiceBadge({ state = "unknown" }: { state?: ServiceState }) {
  const t = useText();
  const tone =
    state === "healthy"
      ? "positive"
      : state === "stale"
        ? "attention"
        : "neutral";
  return <Badge tone={tone}>{t(labels[state])}</Badge>;
}

export function SystemInformation() {
  const t = useText();
  const { state, reload } = useRemote(loadInformation, monitorInterval);
  const data = state.kind === "ready" ? state.value : undefined;
  return (
    <Card className="pattern-stack">
      <header className="page-heading">
        <h2>{t(["Сведения о системе", "System information"])}</h2>
        <Button onClick={reload}>{t(["Обновить", "Refresh"])}</Button>
      </header>
      {state.kind === "loading" && <Skeleton label="Проверка системы" />}
      {state.kind === "error" && (
        <Toast error>Не удалось получить сведения о системе.</Toast>
      )}
      {state.kind === "ready" && state.refreshFailed && (
        <Toast>
          {t([
            "Показано последнее наблюдение. Обновление недоступно.",
            "Showing the last observation. Refresh unavailable.",
          ])}
        </Toast>
      )}
      {data && (
        <dl className="overview-system">
          <div>
            <dt>Версия приложения</dt>
            <dd>{data.app_version}</dd>
          </div>
          <div>
            <dt>Git commit</dt>
            <dd>{data.commit ? <CopyId value={data.commit} /> : "—"}</dd>
          </div>
          <div>
            <dt>Развёртывание</dt>
            <dd>
              {data.deployed_at
                ? new Date(data.deployed_at).toLocaleString("ru-RU")
                : "Неизвестно"}
            </dd>
          </div>
          <div>
            <dt>PostgreSQL</dt>
            <dd>{data.database_version}</dd>
          </div>
          <div>
            <dt>Миграция</dt>
            <dd>{data.migrations.join(", ") || "Неизвестна"}</dd>
          </div>
          {[
            ["api", "API"],
            ["database", "Database"],
            ["worker", "Worker"],
            ["telegram", "Telegram Bot"],
            ["frontend", "Frontend"],
            ["bridge", "Agent Bridge"],
            ["sandbox", "Sandbox"],
          ].map(([key, name]) => (
            <div key={key}>
              <dt>{name}</dt>
              <dd>
                <ServiceBadge
                  state={data.observations?.[key]?.status ?? data.services[key]}
                />
                {data.observations?.[key]?.observed_at && (
                  <small>
                    {new Date(
                      data.observations[key].observed_at,
                    ).toLocaleString(document.documentElement.lang || "ru")}
                    {" · "}
                    {data.observations[key].source === "live"
                      ? t(["Текущая проверка", "Live check"])
                      : data.observations[key].source === "configuration"
                        ? t(["Конфигурация", "Configuration"])
                        : "Heartbeat"}
                  </small>
                )}
              </dd>
            </div>
          ))}
          <div>
            <dt>{t(["Режим исполнения", "Execution mode"])}</dt>
            <dd>
              {data.execution_mode === "disabled"
                ? "Исполнение отключено"
                : data.execution_mode}
            </dd>
          </div>
          {data.resources &&
            (
              [
                [
                  "База, байт",
                  "Database, bytes",
                  data.resources.database_bytes,
                ],
                [
                  "Артефакты, байт",
                  "Artifacts, bytes",
                  data.resources.artifacts_bytes,
                ],
                ["CPU, %", "CPU, %", data.resources.cpu_percent],
                [
                  "RAM занято, байт",
                  "RAM used, bytes",
                  data.resources.memory_used_bytes,
                ],
                [
                  "RAM свободно, байт",
                  "RAM available, bytes",
                  data.resources.memory_available_bytes,
                ],
                [
                  "Диск свободен, байт",
                  "Disk available, bytes",
                  data.resources.disk_available_bytes,
                ],
                ["В очереди", "Queued", data.resources.queued],
                ["Выполняются", "Running", data.resources.running],
              ] as const
            ).map(([ru, en, value]) => (
              <div key={en}>
                <dt>{t([ru, en])}</dt>
                <dd>
                  {value?.toLocaleString(
                    document.documentElement.lang || "ru",
                  ) ?? "—"}
                </dd>
              </div>
            ))}
        </dl>
      )}
    </Card>
  );
}
