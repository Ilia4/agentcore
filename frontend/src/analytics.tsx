import { type FormEvent, useState } from "react";
import {
  type AgentDetails,
  type Economics,
  labelOf,
  type Metrics,
  type Page,
  type PipelineCosts,
  reportURL,
  type SeriesEntry,
  type SkillEconomics,
  type SkillOption,
  type UsageLine,
} from "./analytics-api";
import {
  AnalyticsReport,
  amount,
  Coverage,
  DaySeries,
  MeasureCards,
  Series,
  Summary,
} from "./analytics-panels";
import { EconomicsSimulator, PricingPanel } from "./analytics-simulation";
import type { Profile } from "./api";
import "./analytics.css";

const tabs = [
  "Overview",
  "Agents",
  "Models",
  "Purposes",
  "Build Costs",
  "Skill Economics",
  "Data Coverage",
  "Pricing",
  "Usage Explorer",
] as const;
type Tab = (typeof tabs)[number];

function dates(search: URLSearchParams, name: string) {
  return search.get(name)?.slice(0, 10) ?? "";
}

function Filters({
  initial,
  applied,
}: {
  initial: URLSearchParams;
  applied: (search: URLSearchParams) => void;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formData = new FormData(event.currentTarget);
    const params = new URLSearchParams();
    for (const [key, value] of formData) {
      const clean = String(value).trim();
      if (!clean) continue;
      if (key === "date_from" || key === "date_to")
        params.set(key, `${clean}T00:00:00Z`);
      else params.set(key, clean);
    }
    applied(params);
  }
  return (
    <form
      className="pattern-card pattern-stack"
      aria-label="Фильтры аналитики"
      onSubmit={submit}
    >
      <div className="analytics-form">
        <label>
          Проект
          <input
            name="project"
            maxLength={64}
            defaultValue={initial.get("project") ?? ""}
          />
        </label>
        <label>
          Начало, UTC
          <input
            name="date_from"
            type="date"
            defaultValue={dates(initial, "date_from")}
          />
        </label>
        <label>
          Конец, UTC
          <input
            name="date_to"
            type="date"
            defaultValue={dates(initial, "date_to")}
          />
        </label>
        <label>
          Часовой пояс графика
          <select
            name="timezone"
            defaultValue={initial.get("timezone") ?? "UTC"}
          >
            <option>UTC</option>
            <option>Europe/Moscow</option>
            <option>Europe/Berlin</option>
            <option>America/New_York</option>
            <option>Asia/Tokyo</option>
          </select>
        </label>
        <label>
          Группировка
          <select name="bucket" defaultValue={initial.get("bucket") ?? "day"}>
            <option value="hour">Час</option>
            <option value="day">День</option>
            <option value="week">Неделя</option>
            <option value="month">Месяц</option>
          </select>
        </label>
      </div>
      <details>
        <summary>Фильтры модели и источника</summary>
        <div className="analytics-form">
          <label>
            Провайдер
            <input
              name="provider"
              maxLength={128}
              defaultValue={initial.get("provider") ?? ""}
            />
          </label>
          <label>
            Модель
            <input
              name="model"
              maxLength={128}
              defaultValue={initial.get("model") ?? ""}
            />
          </label>
          <label>
            Роль
            <select name="role" defaultValue={initial.get("role") ?? ""}>
              <option value="">Все</option>
              <option>builder</option>
              <option>reviewer</option>
              <option>tester</option>
            </select>
          </label>
          <label>
            Назначение
            <select name="purpose" defaultValue={initial.get("purpose") ?? ""}>
              <option value="">Все</option>
              {[
                "normal",
                "tool_search",
                "tool_selection",
                "parameter_generation",
                "script_generation",
                "result_processing",
                "builder",
                "reviewer",
                "tester",
                "auxiliary",
                "unknown",
              ].map((value) => (
                <option value={value} key={value}>
                  {labelOf(value)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Статус
            <input
              name="status"
              maxLength={40}
              defaultValue={initial.get("status") ?? ""}
            />
          </label>
          <label>
            Источник
            <input
              name="usage_source"
              maxLength={96}
              defaultValue={initial.get("usage_source") ?? ""}
            />
          </label>
          <label>
            Валюта
            <select
              name="currency"
              defaultValue={initial.get("currency") ?? ""}
            >
              <option value="">Все</option>
              <option>USD</option>
              <option>EUR</option>
              <option>RUB</option>
            </select>
          </label>
          <label>
            Версия инструмента
            <input
              name="skill_version"
              maxLength={64}
              defaultValue={initial.get("skill_version") ?? ""}
            />
          </label>
          <label>
            ID агента
            <input
              name="agent_id"
              maxLength={36}
              defaultValue={initial.get("agent_id") ?? ""}
            />
          </label>
          <label>
            ID Bridge
            <input
              name="bridge_id"
              maxLength={36}
              defaultValue={initial.get("bridge_id") ?? ""}
            />
          </label>
        </div>
      </details>
      <div className="pattern-actions">
        <label className="analytics-toggle">
          <input
            name="synthetic"
            type="checkbox"
            value="true"
            defaultChecked={initial.get("synthetic") === "true"}
          />{" "}
          Синтетический контур
        </label>
        <button className="button primary" type="submit">
          Применить фильтры
        </button>
      </div>
    </form>
  );
}

function Breakdown({
  dimension,
  search,
  heading,
  choose,
}: {
  dimension: string;
  search: string;
  heading: string;
  choose?: (key: string) => void;
}) {
  return (
    <AnalyticsReport<{ items: SeriesEntry[] }>
      path={`/tokens/by-${dimension}`}
      search={search}
    >
      {(data) => <Series rows={data.items} heading={heading} choose={choose} />}
    </AnalyticsReport>
  );
}

function AgentPanel({
  search,
  preset,
}: {
  search: string;
  preset: string | null;
}) {
  const [selected, setSelected] = useState(preset);
  return (
    <>
      <Breakdown
        dimension="agent"
        search={search}
        heading="Агенты"
        choose={setSelected}
      />
      {selected && (
        <AnalyticsReport<AgentDetails>
          path={`/agents/${encodeURIComponent(selected)}`}
          search={search}
        >
          {(data) => (
            <section className="pattern-card pattern-stack">
              <h2>{data.label}</h2>
              <p>{data.project ?? "Проект неизвестен"}</p>
              <Summary value={data.usage} />
              <MeasureCards
                rows={[
                  [
                    "Поиски инструмента за период",
                    data.tool_searches_for_period,
                  ],
                  [
                    "Успешные исполнения за период",
                    data.tool_executions_for_period,
                  ],
                  ["Задачи с привязкой", data.usage.known_tasks],
                ]}
              />
              <Series rows={data.models} heading="Модели агента" />
              <DaySeries
                rows={data.series}
                tz={new URLSearchParams(search).get("timezone") ?? "UTC"}
              />
            </section>
          )}
        </AnalyticsReport>
      )}
    </>
  );
}

function BuildPanel({
  search,
  preset,
}: {
  search: string;
  preset: string | null;
}) {
  const [selected, setSelected] = useState(preset);
  return (
    <>
      <AnalyticsReport<Page<PipelineCosts>> path="/pipelines" search={search}>
        {(data) => (
          <section className="pattern-card pattern-stack">
            <h2>Затраты разработки</h2>
            {data.items.length ? (
              <div className="pipeline-scroll">
                <table className="pipeline-table">
                  <thead>
                    <tr>
                      <th>Конвейер</th>
                      <th>Builder</th>
                      <th>Reviewer</th>
                      <th>Tester</th>
                      <th>Итого</th>
                      <th>Статус</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((row) => (
                      <tr key={row.pipeline_id}>
                        <th scope="row">
                          <button
                            className="button"
                            type="button"
                            onClick={() => setSelected(row.pipeline_id)}
                          >
                            {row.title}
                          </button>
                          <small>
                            {row.project} · {row.version ?? "Версия неизвестна"}
                          </small>
                        </th>
                        {["builder", "reviewer", "tester"].map((role) => (
                          <td key={role}>
                            {amount(
                              row.by_role.find((entry) => entry.key === role)
                                ?.total_tokens,
                            )}
                          </td>
                        ))}
                        <td>
                          {amount(row.usage.total_tokens)}
                          <small>Попыток Builder: {row.attempts}</small>
                        </td>
                        <td>
                          {labelOf(row.status)}
                          <small>
                            {row.publication
                              ? labelOf(row.publication)
                              : "Публикации нет"}
                          </small>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p>Нет разработок в выбранном контуре.</p>
            )}
          </section>
        )}
      </AnalyticsReport>
      {selected && (
        <AnalyticsReport<PipelineCosts>
          path={`/pipelines/${encodeURIComponent(selected)}`}
          search={search}
        >
          {(row) => (
            <section className="pattern-card pattern-stack">
              <h2>{row.title}</h2>
              <MeasureCards
                rows={[
                  ["Известные токены", row.usage.total_tokens],
                  ["Стоимость", row.money],
                  ["Лимит токенов", row.current_budget.max_tokens],
                  ["AI Jobs", row.usage.ai_jobs],
                  ["Внутренние вызовы", row.usage.observed_model_calls],
                  ["Причина остановки", row.reason],
                ]}
              />
              <Series rows={row.by_role} heading="Расход по ролям" />
              <section className="pattern-stack">
                <h3>Резервы бюджета</h3>
                {row.reservations.length ? (
                  <ul>
                    {row.reservations.map((item) => (
                      <li key={`${item.status}-${item.currency}`}>
                        {labelOf(item.status)} · {amount(item.reserved_tokens)}{" "}
                        токенов · {item.jobs} AI Jobs
                        {item.estimated_ceiling &&
                          ` · оценочный потолок ${item.estimated_ceiling} ${item.currency}`}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>Резервы за период отсутствуют.</p>
                )}
              </section>
              <section className="pattern-stack">
                <h3>Попытки</h3>
                {row.attempt_usage.map((item) => (
                  <div className="analytics-row" key={item.ai_job_id}>
                    <strong>{labelOf(item.role)}</strong>
                    <span>{labelOf(item.status)}</span>
                    <span>{amount(item.total_tokens)} токенов</span>
                    <span>
                      {amount(item.observed_calls)} внутренних вызовов
                    </span>
                  </div>
                ))}
              </section>
              <MeasureCards
                rows={[
                  ["Тестовых запусков", row.testing.test_runs],
                  ["Фактических стартов", row.testing.started],
                  ["CPU Harness, мс", row.testing.observed_cpu_ms],
                  ["Время, мс", row.testing.observed_wall_ms],
                ]}
              />
            </section>
          )}
        </AnalyticsReport>
      )}
    </>
  );
}

export function EconomicsFacts({ value }: { value: Economics }) {
  return (
    <>
      <p className="feedback">{labelOf(value.state)}</p>
      <MeasureCards
        rows={[
          ["Сопоставимые пары", value.comparable_pairs],
          ["Пары с известными токенами", value.pairs_with_tokens],
          ["Средняя экономия", value.average_tokens_saved],
          ["Валовая экономия", value.gross_tokens],
          ["Чистая экономия", value.net_tokens],
          ["Обслуживание", value.maintenance_tokens],
          ["Прогноз окупаемости", value.break_even],
          ["Окупаемость", labelOf(value.recovery_state)],
          ...Object.entries(value.gross_money_by_currency ?? {}).map(
            ([currency, value]): [string, string] => [
              `Валовая экономия, ${currency}`,
              value,
            ],
          ),
        ]}
      />
    </>
  );
}

function SkillsPanel({
  search,
  preset,
}: {
  search: string;
  preset: string | null;
}) {
  const [selected, setSelected] = useState(preset ?? "");
  const [version, setVersion] = useState("");
  const skillSearch = new URLSearchParams(search);
  if (version) skillSearch.set("skill_version", version);
  return (
    <>
      <section className="pattern-card pattern-stack">
        <h2>Экономика инструмента</h2>
        <AnalyticsReport<Page<SkillOption>> path="/skills" search={search}>
          {(tools) =>
            tools.items.length ? (
              <label>
                Инструмент
                <select
                  value={selected}
                  onChange={(event) => {
                    setSelected(event.target.value);
                    setVersion("");
                  }}
                >
                  <option value="">Выберите инструмент</option>
                  {tools.items.map((item) => (
                    <option value={item.id} key={item.id}>
                      {item.tool_id} · {item.project}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <p>В выбранном контуре нет инструментов.</p>
            )
          }
        </AnalyticsReport>
        {selected && (
          <AnalyticsReport<SkillEconomics>
            path={`/skills/${encodeURIComponent(selected)}/economics`}
            search={skillSearch.toString()}
          >
            {({ costs, economics }) => (
              <section className="pattern-stack">
                <h3>{costs.versions[0]?.name ?? costs.tool_id}</h3>
                {costs.versions[0] && (
                  <MeasureCards
                    rows={[
                      ["Package digest", costs.versions[0].package_digest],
                      [
                        "Дата версии",
                        new Date(
                          costs.versions[0].created_at,
                        ).toLocaleDateString("ru-RU"),
                      ],
                    ]}
                  />
                )}
                <label>
                  Версия
                  <select
                    value={version}
                    onChange={(event) => setVersion(event.target.value)}
                  >
                    <option value="">Все версии</option>
                    {costs.versions.map((item) => (
                      <option key={item.id} value={item.version}>
                        {item.version}
                      </option>
                    ))}
                  </select>
                </label>
                <MeasureCards
                  rows={[
                    ["Затраты семейства", costs.family_usage.total_tokens],
                    [
                      "Точно привязанные затраты",
                      costs.exact_usage.total_tokens,
                    ],
                    [
                      "Расход без точной версии",
                      costs.unallocated_usage.total_tokens,
                    ],
                    ["Подтверждённые исполнения", costs.verified_executions],
                    ["Стоимость", costs.money],
                  ]}
                />
                <Series
                  rows={costs.by_role}
                  heading="Расход разработки по ролям"
                />
                <EconomicsFacts value={economics} />
              </section>
            )}
          </AnalyticsReport>
        )}
      </section>
      <EconomicsSimulator />
    </>
  );
}

function Explorer({ search }: { search: string }) {
  const [page, setPage] = useState(0);
  const query = new URLSearchParams(search);
  query.set("limit", "20");
  query.set("offset", String(page * 20));
  return (
    <AnalyticsReport<Page<UsageLine>> path="/usage" search={query.toString()}>
      {(data) => (
        <section className="pattern-card pattern-stack">
          <h2>Наблюдения usage</h2>
          {data.items.length ? (
            <div className="pipeline-scroll">
              <table className="pipeline-table">
                <thead>
                  <tr>
                    <th>Наблюдение</th>
                    <th>Модель</th>
                    <th>Назначение</th>
                    <th>Total</th>
                    <th>В сумме</th>
                    <th>Стоимость</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr key={row.record_id}>
                      <th scope="row">
                        {labelOf(row.grain)}
                        <small>
                          {new Date(row.occurred_at).toLocaleString("ru-RU")} ·{" "}
                          {row.project ?? "Без проекта"}
                        </small>
                      </th>
                      <td>
                        {row.model ?? "Неизвестно"}
                        <small>{row.provider}</small>
                      </td>
                      <td>
                        {labelOf(row.purpose)}
                        <small>{labelOf(row.provenance)}</small>
                      </td>
                      <td>
                        {amount(row.total_tokens)}
                        <small>{labelOf(row.total_origin)}</small>
                      </td>
                      <td>
                        {amount(row.counted_total_tokens)}
                        <small>{row.overlap && "Пересечение источников"}</small>
                      </td>
                      <td>
                        {row.cost.amount == null
                          ? labelOf(row.cost.status)
                          : `${row.cost.amount} ${row.cost.currency}`}
                        <small>{row.cost.tariff_version}</small>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p>В выбранном интервале нет записей.</p>
          )}
          <nav className="pipeline-pages" aria-label="Страницы usage">
            <button
              className="button"
              type="button"
              disabled={!page}
              onClick={() => setPage(page - 1)}
            >
              Назад
            </button>
            <span>{page + 1}</span>
            <button
              className="button"
              type="button"
              disabled={(page + 1) * 20 >= data.total}
              onClick={() => setPage(page + 1)}
            >
              Дальше
            </button>
          </nav>
        </section>
      )}
    </AnalyticsReport>
  );
}

export function AnalyticsPage({
  query,
  actorRole,
}: {
  query?: string;
  actorRole: Profile["role"];
}) {
  const initial = new URLSearchParams(query);
  const requested = initial.get("tab");
  const [tab, setTab] = useState<Tab>(
    tabs.find(
      (item) =>
        item === requested && (item !== "Pricing" || actorRole === "admin"),
    ) ?? "Overview",
  );
  const [scope, setScope] = useState(() => {
    const params = new URLSearchParams(query);
    params.delete("tab");
    params.delete("pipeline_id");
    params.delete("skill_id");
    return params;
  });
  const search = scope.toString();
  const synthetic = scope.get("synthetic") === "true";
  return (
    <main className="content patterns pipeline pattern-stack analytics">
      <header className="pattern-section-header">
        <div>
          <h1>Token Analytics</h1>
          <a href="#evaluation">Evaluation Lab</a>
          <p>Телеметрия, стоимость и экономика инструментов</p>
        </div>
        {synthetic && (
          <strong className="pipeline-pill analytics-synthetic">
            Синтетический контур
          </strong>
        )}
      </header>
      <Filters initial={initial} applied={setScope} />
      <nav className="pattern-tabs" aria-label="Разделы Token Analytics">
        {tabs
          .filter((item) => item !== "Pricing" || actorRole === "admin")
          .map((item) => (
            <button
              key={item}
              type="button"
              className="button"
              aria-pressed={tab === item}
              onClick={() => setTab(item)}
            >
              {item}
            </button>
          ))}
      </nav>
      {tab === "Overview" && (
        <>
          <AnalyticsReport<Metrics> path="/overview" search={search}>
            {(data) => <Summary value={data} />}
          </AnalyticsReport>
          <AnalyticsReport<{ items: SeriesEntry[] }>
            path="/tokens/timeseries"
            search={search}
          >
            {(data) => (
              <DaySeries
                rows={data.items}
                tz={scope.get("timezone") ?? "UTC"}
              />
            )}
          </AnalyticsReport>
          <Breakdown
            dimension="role"
            heading="Расход по ролям"
            search={search}
          />
          <AnalyticsReport<Economics> path="/economics" search={search}>
            {(value) => (
              <section className="pattern-card pattern-stack">
                <h2>Экономика проекта</h2>
                <EconomicsFacts value={value} />
              </section>
            )}
          </AnalyticsReport>
        </>
      )}
      {tab === "Agents" && (
        <AgentPanel search={search} preset={initial.get("agent_id")} />
      )}
      {tab === "Models" && (
        <Breakdown dimension="model" heading="Модели" search={search} />
      )}
      {tab === "Purposes" && (
        <Breakdown
          dimension="purpose"
          heading="Назначение вызовов"
          search={search}
        />
      )}
      {tab === "Build Costs" && (
        <BuildPanel search={search} preset={initial.get("pipeline_id")} />
      )}
      {tab === "Skill Economics" && (
        <SkillsPanel search={search} preset={initial.get("skill_id")} />
      )}
      {tab === "Data Coverage" && (
        <AnalyticsReport<Metrics> path="/coverage" search={search}>
          {(value) => <Coverage value={value} />}
        </AnalyticsReport>
      )}
      {tab === "Pricing" && actorRole === "admin" && (
        <PricingPanel search={search} />
      )}
      {tab === "Usage Explorer" && <Explorer key={search} search={search} />}
      <footer className="pattern-actions">
        <a href={reportURL("/export/csv", search)}>Экспорт CSV</a>
        <a href={reportURL("/export/json", search)}>Экспорт JSON</a>
      </footer>
    </main>
  );
}
