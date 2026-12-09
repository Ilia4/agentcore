import { type FormEvent, useState } from "react";
import {
  addTariff,
  labelOf,
  type Page,
  type Price,
  runSimulation,
  type Simulation,
} from "./analytics-api";
import { AnalyticsReport, amount, MeasureCards } from "./analytics-panels";
import { ApiError } from "./api";

function SimulationChart({
  input,
  result,
}: {
  input: Record<string, string>;
  result: Simulation;
}) {
  if (result.full_total === null || result.baseline_total === null) return null;
  const uses = Number(input.uses);
  const fixed = Number(input.build) + Number(input.fixed_maintenance);
  const baseline = Number(input.baseline_per_use);
  const reused =
    Number(input.agentcore_per_use) + Number(input.variable_maintenance);
  const ticks = [
    ...new Set([
      0,
      ...[0.25, 0.5, 0.75, 1].map((fraction) => Math.round(uses * fraction)),
    ]),
  ];
  const scale = Math.max(
    1,
    Number(result.baseline_total),
    Number(result.full_total),
  );
  return (
    <figure className="pattern-card pattern-stack analytics-chart">
      <figcaption>Накопленные затраты · Simulation</figcaption>
      <div className="analytics-legend">
        <span>Без AgentCore</span>
        <span>С AgentCore</span>
      </div>
      {ticks.map((tick) => (
        <div className="analytics-chart-row" key={tick}>
          <span>{tick} исп.</span>
          <div>
            <span
              className="analytics-bar baseline"
              style={{ width: `${((tick * baseline) / scale) * 100}%` }}
            />
            <span
              className="analytics-bar"
              style={{ width: `${((fixed + tick * reused) / scale) * 100}%` }}
            />
          </div>
        </div>
      ))}
    </figure>
  );
}

export function EconomicsSimulator() {
  const [unit, setUnit] = useState("tokens");
  const [sim, setSim] = useState<{
    input: Record<string, string>;
    result: Simulation;
  }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = Object.fromEntries(
      [...new FormData(event.currentTarget)].map(([key, value]) => [
        key,
        String(value),
      ]),
    );
    setBusy(true);
    setError(false);
    setSim(undefined);
    try {
      setSim({
        input: data,
        result: await runSimulation({
          ...data,
          unit,
          currency: unit === "money" ? data.currency : null,
          baseline_per_use: data.baseline_per_use || null,
          agentcore_per_use: data.agentcore_per_use || null,
          uses: Number(data.uses),
        }),
      });
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="pattern-stack" aria-label="Калькулятор окупаемости">
      <div className="pattern-card pattern-stack">
        <header className="pattern-section-header">
          <div>
            <h2>Калькулятор окупаемости</h2>
            <p>Ручные параметры для оценки сценария</p>
          </div>
          <span className="pipeline-pill">Simulation</span>
        </header>
        <form className="analytics-form" onSubmit={submit}>
          <label>
            Единица
            <select
              value={unit}
              onChange={(event) => {
                setUnit(event.target.value);
                setSim(undefined);
              }}
            >
              <option value="tokens">Токены</option>
              <option value="money">Валюта</option>
            </select>
          </label>
          {unit === "money" && (
            <label>
              Валюта
              <select name="currency">
                <option>USD</option>
                <option>EUR</option>
                <option>RUB</option>
              </select>
            </label>
          )}
          <label>
            Создание
            <input
              name="build"
              type="number"
              min="0"
              step="any"
              defaultValue="45000"
              required
            />
          </label>
          <label>
            Обычное решение за задачу
            <input
              name="baseline_per_use"
              type="number"
              min="0"
              step="any"
              defaultValue="8000"
            />
          </label>
          <label>
            Через AgentCore за задачу
            <input
              name="agentcore_per_use"
              type="number"
              min="0"
              step="any"
              defaultValue="2000"
            />
          </label>
          <label>
            Использований
            <input
              name="uses"
              type="number"
              min="0"
              max="1000000"
              defaultValue="30"
              required
            />
          </label>
          <label>
            Постоянные расходы
            <input
              name="fixed_maintenance"
              type="number"
              min="0"
              step="any"
              defaultValue="0"
              required
            />
          </label>
          <label>
            Переменные за использование
            <input
              name="variable_maintenance"
              type="number"
              min="0"
              step="any"
              defaultValue="0"
              required
            />
          </label>
          <button className="button primary" type="submit" disabled={busy}>
            {busy ? "Считаем…" : "Рассчитать"}
          </button>
        </form>
        {error && (
          <p className="feedback error" role="alert">
            Не удалось рассчитать сценарий. Проверьте значения.
          </p>
        )}
        {sim && (
          <>
            <p className="feedback" role="status">
              {sim.result.state === "projected"
                ? "Прогноз при постоянной экономии на использовании"
                : labelOf(sim.result.state)}
            </p>
            <MeasureCards
              rows={[
                ["Без AgentCore", sim.result.baseline_total],
                ["Runtime AgentCore", sim.result.runtime_total],
                ["Полный расход AgentCore", sim.result.full_total],
                ["Валовая экономия", sim.result.gross],
                ["Чистая экономия", sim.result.net],
                ["Сокращение, %", sim.result.percent_reduction],
                ["Окупаемость, использований", sim.result.break_even],
              ]}
            />
          </>
        )}
      </div>
      {sim && <SimulationChart input={sim.input} result={sim.result} />}
    </section>
  );
}

export function PricingPanel({ search }: { search: string }) {
  const [epoch, setEpoch] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    setFailed(false);
    const form = event.currentTarget;
    const values = Object.fromEntries(
      [...new FormData(form)].map(([key, value]) => [
        key,
        String(value).trim(),
      ]),
    );
    try {
      await addTariff({
        ...Object.fromEntries(
          Object.entries(values).filter(([, value]) => value),
        ),
        effective_at: new Date(values.effective_at).toISOString(),
        valid_to: values.valid_to
          ? new Date(values.valid_to).toISOString()
          : null,
        verified_at: values.verified_at
          ? new Date(values.verified_at).toISOString()
          : null,
        unit_tokens: Number(values.unit_tokens),
      });
      setMessage("Версия тарифа сохранена.");
      setEpoch((value) => value + 1);
    } catch (issue) {
      setFailed(true);
      setMessage(
        issue instanceof ApiError && issue.status === 409
          ? "Интервал пересекается с действующим тарифом или версия уже существует."
          : "Не удалось сохранить тариф. Проверьте значения.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="pattern-stack" aria-label="Тарифы">
      <div className="pattern-card pattern-stack">
        <h2>История тарифов</h2>
        <AnalyticsReport<Page<Price>>
          key={epoch}
          path="/pricing"
          search={search}
        >
          {(data) =>
            data.items.length ? (
              <div className="pipeline-scroll">
                <table className="pipeline-table">
                  <thead>
                    <tr>
                      <th>Модель</th>
                      <th>Версия тарифа</th>
                      <th>Вход / выход</th>
                      <th>Период</th>
                      <th>Источник</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((row) => (
                      <tr key={row.id}>
                        <th scope="row">
                          {row.model}
                          <small>
                            {row.provider} · {row.model_version ?? "без версии"}
                          </small>
                        </th>
                        <td>
                          {row.version}
                          <small>{row.billing_mode}</small>
                        </td>
                        <td>
                          {row.input_rate} / {row.output_rate} {row.currency}
                          <small>
                            за {amount(row.unit_tokens)} токенов · cache{" "}
                            {amount(row.cached_rate)}
                          </small>
                        </td>
                        <td>
                          {new Date(row.effective_at).toLocaleDateString(
                            "ru-RU",
                          )}{" "}
                          —{" "}
                          {row.valid_to
                            ? new Date(row.valid_to).toLocaleDateString("ru-RU")
                            : "до следующей версии"}
                        </td>
                        <td>{row.source ?? "Источник не указан"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p>Тарифы для выбранных фильтров отсутствуют.</p>
            )
          }
        </AnalyticsReport>
      </div>
      <details className="pattern-card pattern-stack">
        <summary>Добавить версию тарифа</summary>
        <form className="analytics-form" onSubmit={submit}>
          <label>
            Провайдер
            <input name="provider" maxLength={128} required />
          </label>
          <label>
            Модель
            <input name="model" maxLength={128} required />
          </label>
          <label>
            Версия модели
            <input name="model_version" maxLength={80} />
          </label>
          <label>
            Версия тарифа
            <input name="version" maxLength={40} required />
          </label>
          <label>
            Валюта
            <select name="currency">
              <option>USD</option>
              <option>EUR</option>
              <option>RUB</option>
            </select>
          </label>
          <label>
            Единица тарификации
            <select name="unit_tokens" defaultValue="1000000">
              <option value="1">1</option>
              <option value="1000">1 000</option>
              <option value="1000000">1 000 000</option>
            </select>
          </label>
          <label>
            Вход
            <input
              name="input_rate"
              type="number"
              min="0"
              step="any"
              required
            />
          </label>
          <label>
            Выход
            <input
              name="output_rate"
              type="number"
              min="0"
              step="any"
              required
            />
          </label>
          <label>
            Cached input
            <input name="cached_rate" type="number" min="0" step="any" />
          </label>
          <label>
            Cache write
            <input name="cache_write_rate" type="number" min="0" step="any" />
          </label>
          <label>
            Reasoning
            <input name="reasoning_rate" type="number" min="0" step="any" />
          </label>
          <label>
            Cached input в базовом счётчике
            <select name="cached_input_semantics">
              <option value="">Неизвестно</option>
              <option value="included_in_input">Включён</option>
              <option value="additional">Отдельно</option>
            </select>
          </label>
          <label>
            Reasoning в базовом счётчике
            <select name="reasoning_semantics">
              <option value="">Неизвестно</option>
              <option value="included_in_output">Включён</option>
              <option value="additional">Отдельно</option>
            </select>
          </label>
          <label>
            Тарификация
            <select name="billing_mode">
              <option value="metered">По токенам</option>
              <option value="subscription">Подписка</option>
              <option value="local">Локальная</option>
              <option value="free_allowance">Бесплатный лимит</option>
              <option value="unknown">Неизвестно</option>
            </select>
          </label>
          <label>
            С какого времени
            <input type="datetime-local" name="effective_at" required />
          </label>
          <label>
            До какого времени
            <input type="datetime-local" name="valid_to" />
          </label>
          <label>
            Источник
            <input name="source" maxLength={200} required />
          </label>
          <label>
            Дата проверки
            <input name="verified_at" type="datetime-local" />
          </label>
          <button type="submit" className="button primary" disabled={busy}>
            Сохранить тариф
          </button>
        </form>
        {message && (
          <p
            className={failed ? "feedback error" : "feedback"}
            role={failed ? "alert" : "status"}
          >
            {message}
          </p>
        )}
      </details>
    </section>
  );
}
