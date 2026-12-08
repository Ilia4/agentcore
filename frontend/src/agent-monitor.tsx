import { useCallback } from "react";
import { monitoring } from "./connector-admin-api";
import { useRemote } from "./use-remote";

const modes = {
  disabled: "Выключен",
  manual: "Ручной, по разрешению",
  wrapper: "Обёртка",
  hook: "Hook",
};
const keyStatus = {
  active: "Действует",
  revoked: "Отозван",
  expired: "Истёк",
  missing: "Ключей нет",
};

function showDate(value: string | null) {
  return value ? new Date(value).toLocaleString("ru-RU") : "Неизвестно";
}

export function AgentMonitor({ id }: { id: string }) {
  const load = useCallback(
    (signal: AbortSignal) => monitoring(id, signal),
    [id],
  );
  const { state, reload } = useRemote(load);
  if (state.kind === "loading")
    return <p role="status">Загружаем данные Connector…</p>;
  if (state.kind === "error")
    return (
      <div className="feedback error" role="alert">
        <p>Не удалось загрузить данные Connector.</p>
        <button className="button" type="button" onClick={reload}>
          Повторить мониторинг
        </button>
      </div>
    );
  const data = state.value;
  const telemetry =
    data.telemetry_enabled === null
      ? "Не заявлено"
      : data.telemetry_enabled
        ? "Включено по данным Connector"
        : "Выключено";
  let observed = "Данных пока нет";
  if (data.observed_calls > 0)
    observed = `Счётчики у ${data.known_calls} из ${data.observed_calls} наблюдавшихся вызовов`;
  else if (data.session_snapshots > 0)
    observed = "Доступны только снимки сессии";
  return (
    <section className="connect-monitor" aria-label="Мониторинг Connector">
      <h3>Мониторинг Connector</h3>
      <dl className="connect-monitor-facts">
        <div>
          <dt>Версия Connector</dt>
          <dd>{data.connector_version ?? "Неизвестно"}</dd>
        </div>
        <div>
          <dt>Режим сбора скриптов</dt>
          <dd>
            {data.collection_mode ? modes[data.collection_mode] : "Неизвестно"}
          </dd>
        </div>
        <div>
          <dt>Последнее событие</dt>
          <dd>{showDate(data.last_event_at)}</dd>
        </div>
        <div>
          <dt>Состояние ключа</dt>
          <dd>{keyStatus[data.key_status]}</dd>
        </div>
        <div>
          <dt>Активные scopes</dt>
          <dd>
            <code>{data.scopes.join(", ") || "Нет"}</code>
          </dd>
        </div>
        <div>
          <dt>Принятые скрипты</dt>
          <dd>{data.scripts_accepted}</dd>
        </div>
        <div>
          <dt>Подтверждённые исполнения</dt>
          <dd>{data.confirmed_executions}</dd>
        </div>
        <div>
          <dt>Телеметрия</dt>
          <dd>
            {telemetry} · {observed}
          </dd>
        </div>
        <div>
          <dt>Снимки сессий</dt>
          <dd>{data.session_snapshots}</dd>
        </div>
        <div>
          <dt>Покрытие всех вызовов</dt>
          <dd>
            {data.telemetry_coverage === null
              ? "Неизвестно"
              : `${(data.telemetry_coverage * 100).toLocaleString("ru-RU")}%`}
          </dd>
        </div>
        <div>
          <dt>Последняя ошибка подключения</dt>
          <dd>
            {data.last_connection_error ? (
              <>
                <code>{data.last_connection_error}</code> ·{" "}
                {showDate(data.last_connection_error_at)}
              </>
            ) : (
              "События об ошибке не получены"
            )}
          </dd>
        </div>
      </dl>
    </section>
  );
}
