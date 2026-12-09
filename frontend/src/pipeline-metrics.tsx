import { showDate } from "./patterns-api";
import {
  type PipelineAttempt,
  type PipelineBudget,
  type PipelineMeter,
  roleName,
} from "./pipeline-api";

const formatter = new Intl.NumberFormat("ru-RU");
export const showAmount = (value: number | null | undefined) =>
  value === null || value === undefined
    ? "Неизвестно"
    : formatter.format(value);

type LabeledMeter = PipelineMeter & { name: string; attempt: string };

function totals(rows: LabeledMeter[], label: (row: LabeledMeter) => string) {
  const result = new Map<string, number | null>();
  for (const row of rows) {
    const key = label(row);
    const value = row.usage?.total_tokens;
    if (value !== null && value !== undefined)
      result.set(key, (result.get(key) ?? 0) + value);
    else if (!result.has(key)) result.set(key, null);
  }
  return [...result.entries()];
}

function Bars({
  title,
  rows,
}: {
  title: string;
  rows: [string, number | null][];
}) {
  const peak = Math.max(1, ...rows.map(([, value]) => value ?? 0));
  return (
    <section className="pipeline-section pipeline-chart" aria-label={title}>
      <h3>{title}</h3>
      {rows.length ? (
        rows.map(([name, value]) => (
          <div className="pipeline-bar" key={name}>
            <div>
              <span>{name}</span>
              <strong>{showAmount(value)}</strong>
            </div>
            {value !== null && (
              <meter aria-label={`Токены · ${name}`} value={value} max={peak} />
            )}
          </div>
        ))
      ) : (
        <p className="pattern-muted">Наблюдений пока нет.</p>
      )}
    </section>
  );
}

export function BudgetSummary({ budget }: { budget: PipelineBudget }) {
  const { limits } = budget;
  const available = Math.max(0, limits.max_tokens - budget.charged_tokens);
  return (
    <div className="pattern-stack">
      <dl className="pipeline-stats">
        <div>
          <dt>Лимит токенов</dt>
          <dd>{showAmount(limits.max_tokens)}</dd>
        </div>
        <div>
          <dt>Доступный остаток</dt>
          <dd>{showAmount(available)}</dd>
        </div>
        <div>
          <dt>Зарезервировано и удержано</dt>
          <dd>{showAmount(budget.held_tokens)}</dd>
        </div>
        <div>
          <dt>Зачтено в лимит</dt>
          <dd>{showAmount(budget.charged_tokens)}</dd>
        </div>
      </dl>
      <div className="pipeline-section">
        <h3>Использование токенового бюджета</h3>
        <progress
          aria-label="Использование токенового бюджета"
          max={limits.max_tokens}
          value={Math.min(limits.max_tokens, budget.charged_tokens)}
        />
        <dl className="pattern-facts">
          <div>
            <dt>Задания</dt>
            <dd>
              {budget.meters.length} / {limits.max_jobs}
            </dd>
          </div>
          <div>
            <dt>Вызовы</dt>
            <dd>До {limits.max_calls}</dd>
          </div>
          <div>
            <dt>Доработки</dt>
            <dd>До {limits.max_revisions}</dd>
          </div>
          <div>
            <dt>Время</dt>
            <dd>{limits.max_seconds} сек.</dd>
          </div>
          <div>
            <dt>Денежный потолок</dt>
            <dd>
              {limits.max_money === null
                ? "Не задан"
                : `${limits.max_money} ${limits.currency ?? ""}`}
            </dd>
          </div>
        </dl>
      </div>
    </div>
  );
}

function CostHistory({ rows }: { rows: LabeledMeter[] }) {
  const priced = rows.filter(
    (item) => item.estimated_ceiling !== null && item.currency !== null,
  );
  if (!priced.length)
    return (
      <p className="feedback">Денежная оценка недоступна. Тариф не применён.</p>
    );
  return (
    <div className="pattern-stack">
      <h3>Динамика потолка по тарифам</h3>
      {[...new Set(priced.map((item) => item.currency))].map((currency) => {
        const values = priced.filter((item) => item.currency === currency);
        const maximum = Math.max(
          Number.EPSILON,
          ...values.map((item) => Number(item.estimated_ceiling)),
        );
        return (
          <section className="pipeline-section pattern-stack" key={currency}>
            <h3>{currency}</h3>
            {values.map((item) => (
              <div className="pipeline-bar" key={item.job_id}>
                <div>
                  <span>
                    {showDate(item.created_at)} · {item.attempt}
                  </span>
                  <strong>
                    {item.estimated_ceiling} · {item.price_version}
                  </strong>
                </div>
                <meter
                  value={Number(item.estimated_ceiling)}
                  max={maximum}
                  aria-label={item.attempt}
                />
              </div>
            ))}
          </section>
        );
      })}
    </div>
  );
}

export function TokenUsage({
  budget,
  attempts,
}: {
  budget: PipelineBudget;
  attempts: PipelineAttempt[];
}) {
  const rows = budget.meters.map((meter, index) => ({
    ...meter,
    name: `${attempts.find((item) => item.id === meter.job_id)?.bridge_name ?? "Bridge"} · ${meter.bridge_id.slice(0, 8)}`,
    attempt: `${roleName[meter.role]} · ${index + 1}`,
  }));
  const coverage = budget.attempts_with_tokens;
  const roles = totals(rows, (item) => roleName[item.role]);
  return (
    <div className="pattern-stack">
      <dl className="pipeline-stats">
        <div>
          <dt>Наблюдалось</dt>
          <dd>{showAmount(budget.observed_tokens)}</dd>
        </div>
        <div>
          <dt>Снимки с токенами</dt>
          <dd>
            {coverage} / {budget.attempted_jobs}
          </dd>
        </div>
        <div>
          <dt>Попытки без телеметрии</dt>
          <dd>{Math.max(0, budget.attempted_jobs - coverage)}</dd>
        </div>
        <div>
          <dt>Зарезервировано и удержано</dt>
          <dd>{showAmount(budget.held_tokens)}</dd>
        </div>
      </dl>
      <p className="pattern-muted">
        Синтетические наблюдения. Tester не запускался. По вспомогательным
        вызовам отдельных наблюдений нет.
      </p>
      <div className="pipeline-pair">
        <Bars title="По ролям" rows={roles} />
        <Bars title="По агентам" rows={totals(rows, (item) => item.name)} />
        <Bars title="По попыткам" rows={totals(rows, (item) => item.attempt)} />
        <Bars
          title="По моделям"
          rows={totals(
            rows,
            (item) => item.usage?.model ?? "Неизвестная модель",
          )}
        />
      </div>
      <BudgetSummary budget={budget} />
      {rows.length > 0 && (
        <div className="pipeline-scroll">
          <table className="pipeline-table">
            <caption>Наблюдения Bridge</caption>
            <thead>
              <tr>
                <th>Попытка</th>
                <th>Модель</th>
                <th>Вызовы</th>
                <th>Вход</th>
                <th>Выход</th>
                <th>Кэш</th>
                <th>Рассуждение</th>
                <th>Всего</th>
                <th>Резерв</th>
                <th>Статус резерва</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => (
                <tr key={item.job_id}>
                  <th scope="row">{item.attempt}</th>
                  <td>{item.usage?.model ?? "Неизвестно"}</td>
                  <td>{showAmount(item.usage?.observed_calls)}</td>
                  <td>{showAmount(item.usage?.input_tokens)}</td>
                  <td>{showAmount(item.usage?.output_tokens)}</td>
                  <td>{showAmount(item.usage?.cached_input_tokens)}</td>
                  <td>{showAmount(item.usage?.reasoning_tokens)}</td>
                  <td>{showAmount(item.usage?.total_tokens)}</td>
                  <td>{showAmount(item.reserved_tokens)}</td>
                  <td>{item.budget_status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <CostHistory rows={rows} />
      <p className="pattern-muted">
        Фактическая стоимость и оценка неизвестных токенов недоступны.
      </p>
    </div>
  );
}
