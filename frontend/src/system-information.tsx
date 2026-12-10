import { request } from "./api";
import { Badge, Button, Card, Skeleton, Toast } from "./ui";
import { useRemote } from "./use-remote";

export type ServiceState = "healthy" | "stale" | "unknown" | "disabled";
type Information = {
  app_version: string;
  commit: string | null;
  deployed_at: string | null;
  database_version: string;
  migrations: string[];
  services: Record<string, ServiceState>;
  execution_mode: string;
};

async function loadInformation(signal: AbortSignal): Promise<Information> {
  return (await request("/api/v1/workspace/system", { signal })).json();
}

const labels = {
  healthy: "Доступен",
  stale: "Нет свежего сигнала",
  unknown: "Не измерено",
  disabled: "Отключён",
};

export function ServiceBadge({ state = "unknown" }: { state?: ServiceState }) {
  const tone =
    state === "healthy"
      ? "positive"
      : state === "stale"
        ? "attention"
        : "neutral";
  return <Badge tone={tone}>{labels[state]}</Badge>;
}

export function SystemInformation() {
  const { state, reload } = useRemote(loadInformation);
  const data = state.kind === "ready" ? state.value : undefined;
  return (
    <Card className="pattern-stack">
      <header className="page-heading">
        <h2>System Information</h2>
        <Button onClick={reload}>Обновить</Button>
      </header>
      {state.kind === "loading" && <Skeleton label="Проверка системы" />}
      {state.kind === "error" && (
        <Toast error>Не удалось получить сведения о системе.</Toast>
      )}
      {data && (
        <dl className="overview-system">
          <div>
            <dt>Версия приложения</dt>
            <dd>{data.app_version}</dd>
          </div>
          <div>
            <dt>Git commit</dt>
            <dd>
              <code className="system-commit">
                {data.commit ?? "Неизвестен"}
              </code>
            </dd>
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
          ].map(([key, name]) => (
            <div key={key}>
              <dt>{name}</dt>
              <dd>
                <ServiceBadge state={data.services[key]} />
              </dd>
            </div>
          ))}
          <div>
            <dt>Sandbox</dt>
            <dd>
              {data.execution_mode === "disabled"
                ? "Исполнение отключено"
                : data.execution_mode}
            </dd>
          </div>
        </dl>
      )}
    </Card>
  );
}
