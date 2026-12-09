import { type ReactNode, useCallback } from "react";
import {
  getReport,
  labelOf,
  type Metrics,
  type Money,
  type Scalar,
  type SeriesEntry,
} from "./analytics-api";
import { useRemote } from "./use-remote";

export function amount(value: Scalar) {
  return value == null
    ? "Неизвестно"
    : typeof value === "number"
      ? value.toLocaleString("ru-RU")
      : value;
}

export function MoneyValues({
  money,
  partial,
}: {
  money?: Money;
  partial?: boolean;
}) {
  const currencies = Object.entries(money?.by_currency ?? {});
  if (!currencies.length) return <span>Стоимость неизвестна</span>;
  return (
    <div className="analytics-money">
      {currencies.map(([currency, values]) => (
        <div key={currency}>
          {Object.entries(values).map(([source, value]) => (
            <span key={source}>
              {value} {currency} · {labelOf(source)}
            </span>
          ))}{" "}
        </div>
      ))}
      {partial && <small>Частичная денежная оценка</small>}
    </div>
  );
}

export function AnalyticsReport<T>({
  path,
  search,
  children,
}: {
  path: string;
  search: string;
  children: (value: T) => ReactNode;
}) {
  const { state, reload } = useRemote(
    useCallback((signal) => getReport<T>(path, search, signal), [path, search]),
  );
  if (state.kind === "loading")
    return (
      <p className="feedback" role="status">
        Загружаем отчёт…
      </p>
    );
  if (state.kind === "error")
    return (
      <div className="feedback error" role="alert">
        <p>Не удалось загрузить отчёт.</p>
        <button className="button" type="button" onClick={reload}>
          Повторить
        </button>
      </div>
    );
  return <>{children(state.value)}</>;
}

export function MeasureCards({ rows }: { rows: [string, Scalar, string?][] }) {
  return (
    <dl className="analytics-measures">
      {rows.map(([title, value, note]) => (
        <div key={title}>
          <dt>{title}</dt>
          <dd>{amount(value)}</dd>
          {note && <small>{note}</small>}
        </div>
      ))}
    </dl>
  );
}

export function Summary({ value }: { value: Metrics }) {
  if (!value.observations)
    return <p className="feedback">За выбранный период нет наблюдений.</p>;
  return (
    <>
      <MeasureCards
        rows={[
          [
            "Известный расход",
            value.total_tokens,
            `${value.known_total_tokens} из ${value.observations} наблюдений`,
          ],
          ["Входные токены", value.input_tokens],
          ["Выходные токены", value.output_tokens],
          ["Cached input", value.cached_input_tokens],
          ["Reasoning", value.reasoning_tokens],
          ["Модельные вызовы", value.observed_model_calls],
          ["AI Jobs", value.ai_jobs],
        ]}
      />
      <div className="pattern-card">
        <h3>Денежный расход</h3>
        <MoneyValues
          money={value.money}
          partial={value.money_truncated || Boolean(value.unknown_cost)}
        />
      </div>
    </>
  );
}

export function Coverage({ value }: { value: Metrics }) {
  return (
    <section className="pattern-card pattern-stack">
      <h2>Покрытие полученных записей</h2>
      <MeasureCards
        rows={[
          ["Наблюдений", value.observations],
          ["С известным total", value.known_total_tokens],
          ["Без total", value.observations - value.known_total_tokens],
          ["Неоднозначные пересечения", value.ambiguous],
          ["Отдельные вызовы", value.model_call_records],
          ["Вызовы с известными токенами", value.model_calls_with_tokens],
          ["Вызовы с денежными квитанциями", value.model_calls_with_receipt],
          ["С денежной суммой или оценкой", value.money?.known ?? null],
          ["Задачи в полученных записях", value.known_tasks],
          ["Задачи с полным покрытием", null],
          ["Агенты с известным расходом", value.agents_with_usage],
          ["Снимки сессий", value.snapshots],
          ["Глобальное покрытие", null],
        ]}
      />
    </section>
  );
}

export function Series({
  rows,
  heading,
  keyLabel = (row) => row.label ?? labelOf(row.key),
  choose,
}: {
  rows: SeriesEntry[];
  heading: string;
  keyLabel?: (row: SeriesEntry) => string;
  choose?: (key: string) => void;
}) {
  const biggest = Math.max(1, ...rows.map((entry) => entry.total_tokens ?? 0));
  const showMoney = rows.some((row) => Boolean(row.money?.known));
  return (
    <section className="pattern-card pattern-stack">
      <h2>{heading}</h2>
      {!rows.length ? (
        <p>Нет наблюдений для выбранного среза.</p>
      ) : (
        <div className="pipeline-scroll">
          <table className="pipeline-table analytics-table">
            <thead>
              <tr>
                <th>Группа</th>
                <th>Известный расход</th>
                <th>Вход</th>
                <th>Выход</th>
                <th>Наблюдения</th>
                {showMoney && <th>Стоимость</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.key ?? "unknown"}>
                  <th scope="row">
                    {choose && row.key ? (
                      <button
                        className="button"
                        type="button"
                        onClick={() => choose(row.key ?? "")}
                      >
                        {keyLabel(row)}
                      </button>
                    ) : (
                      keyLabel(row)
                    )}
                  </th>
                  <td>
                    <span>{amount(row.total_tokens)}</span>
                    {row.total_tokens !== null && (
                      <span
                        className="analytics-bar"
                        aria-hidden="true"
                        style={{
                          width: `${(row.total_tokens / biggest) * 100}%`,
                        }}
                      />
                    )}
                  </td>
                  <td>{amount(row.input_tokens)}</td>
                  <td>{amount(row.output_tokens)}</td>
                  <td>
                    {row.known_total_tokens} / {row.observations}
                  </td>
                  {showMoney && (
                    <td>
                      <MoneyValues
                        money={row.money}
                        partial={row.money_truncated}
                      />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function DaySeries({ rows, tz }: { rows: SeriesEntry[]; tz: string }) {
  return (
    <div className="pattern-stack">
      <Series
        rows={rows}
        heading="Расход по времени"
        keyLabel={(row) =>
          row.key
            ? new Date(row.key).toLocaleString("ru-RU", {
                timeZone: tz,
                month: "short",
                day: "numeric",
                hour: "2-digit",
                minute: "2-digit",
              })
            : "Неизвестно"
        }
      />
      {rows.some((row) => Boolean(row.money?.known)) && (
        <section className="pattern-card pattern-stack">
          <h2>Денежный расход по времени</h2>
          {rows.map((row) => (
            <div key={row.key ?? "unknown"}>
              <strong>
                {row.key
                  ? new Date(row.key).toLocaleDateString("ru-RU", {
                      timeZone: tz,
                    })
                  : "Неизвестно"}
              </strong>
              <MoneyValues money={row.money} partial={row.money_truncated} />
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
