import { type FormEvent, useCallback, useEffect, useState } from "react";
import { analyticsLink } from "./analytics-api";
import { ApiError } from "./api";
import { Facts } from "./approval-proposal";
import { pipelineLink } from "./pipeline-api";
import {
  addManualCase,
  type CaseResult,
  cancelTestRun,
  confirmOracle,
  loadCaseResults,
  loadSuite,
  loadTestingPipeline,
  loadTestingUsage,
  loadTestRuns,
  queueTestRun,
  type SuiteDetail,
  type TestCase,
  type TestRun,
  testingLink,
  testStatus,
} from "./testing-api";
import { useRemote } from "./use-remote";

const tabs = [
  "Overview",
  "Test Cases",
  "Test Runs",
  "Expected / Actual",
  "Coverage",
  "Regression",
  "Sandbox",
  "Token Usage",
  "History",
] as const;
type Tab = (typeof tabs)[number];

export function TestBadge({ value }: { value: string }) {
  return (
    <span className="pipeline-status" data-status={value}>
      {testStatus(value)}
    </span>
  );
}

export function RunFacts({ value }: { value: TestRun }) {
  return (
    <Facts
      values={[
        ["Состояние", testStatus(value.status)],
        ["Причина", value.reason ? testStatus(value.reason) : null],
        ["Пройдено", `${value.passed} / ${value.total}`],
        ["Ошибки", value.failed],
        ["Пропущено", value.skipped],
        [
          "Фактический старт",
          value.started_at
            ? new Date(value.started_at).toLocaleString("ru-RU")
            : null,
        ],
        ["Длительность, мс", value.duration_ms],
        ["CPU, мс", value.cpu_ms],
        ["Пиковая RAM, байт", value.peak_memory_bytes],
      ]}
    />
  );
}

export function ObservedUsage({ pipeline }: { pipeline: string }) {
  const { state } = useRemote(
    useCallback((signal) => loadTestingUsage(pipeline, signal), [pipeline]),
  );
  if (state.kind === "loading") return <p role="status">Загружаем расходы…</p>;
  if (state.kind === "error")
    return <p role="alert">История расходов недоступна.</p>;
  return (
    <section className="pattern-stack">
      <Facts
        values={[
          ["Наблюдавшиеся токены", state.value.observed_tokens],
          ["Попыток с токенами", state.value.attempts_with_tokens],
        ]}
      />
      {state.value.meters.length === 0 && <p>Нет наблюдений использования.</p>}
      {state.value.meters.map((meter) => (
        <Facts
          key={meter.job_id}
          values={[
            ["Роль", meter.role],
            [
              "Источник",
              meter.usage?.source === "synthetic"
                ? "Синтетический"
                : "Неизвестно",
            ],
            ["Модель", meter.usage?.model ?? null],
            ["Токены", meter.usage?.total_tokens ?? null],
            ["Токены кэша", meter.usage?.cached_input_tokens ?? null],
            ["Reasoning tokens", meter.usage?.reasoning_tokens ?? null],
            ["Стоимость", meter.observed_cost],
          ]}
        />
      ))}
    </section>
  );
}

function JsonValue({ caption, value }: { caption: string; value: unknown }) {
  return (
    <section className="testing-json">
      <h4>{caption}</h4>
      {value === null || value === undefined ? (
        <p>Нет наблюдения</p>
      ) : (
        <pre className="skill-pre">{JSON.stringify(value, null, 2)}</pre>
      )}
    </section>
  );
}

function Scenario({
  item,
  observation,
  confirm,
  busy,
}: {
  item: TestCase;
  observation?: CaseResult;
  confirm?: (text: string) => Promise<void>;
  busy: boolean;
}) {
  return (
    <article className="pattern-card pattern-stack">
      <header className="pattern-section-header">
        <div>
          <h3>{item.name}</h3>
          <p>{item.description}</p>
        </div>
        <TestBadge
          value={
            observation?.status ??
            (item.oracle_status === "unverified"
              ? "unverified_oracle"
              : "not_run")
          }
        />
      </header>
      <Facts
        values={[
          ["Категория", item.category],
          ["Источник", item.source],
          ["Обязательный", item.mandatory ? "Да" : "Нет"],
          ["Таймаут, мс", item.timeout_ms],
          ["Происхождение эталона", item.oracle_method],
          ["Обоснование", item.oracle_rationale],
          [
            "Подтверждение",
            item.oracle_status === "verified"
              ? item.oracle_evidence
              : "Требуется",
          ],
          ["Время, мс", observation?.duration_ms ?? null],
          ["Код ошибки", observation?.error ?? null],
        ]}
      />
      <div className="testing-comparison">
        <JsonValue caption="Вход" value={item.input} />
        <JsonValue
          caption="Ожидаемое и допустимая погрешность"
          value={item.assertion}
        />
        <JsonValue caption="Фактическое" value={observation?.actual} />
      </div>
      {confirm &&
        item.oracle_status === "unverified" &&
        item.source !== "builder" && (
          <form
            className="pattern-stack"
            onSubmit={(event) => {
              event.preventDefault();
              void confirm(
                String(
                  new FormData(event.currentTarget).get("rationale") ?? "",
                ).trim(),
              );
            }}
          >
            <label>
              Как вы проверили эталон
              <textarea required name="rationale" maxLength={600} rows={2} />
            </label>
            <button className="button" type="submit" disabled={busy}>
              Подтвердить эталон
            </button>
          </form>
        )}
    </article>
  );
}

function SuiteWorkspace({
  suite,
  writable,
}: {
  suite: SuiteDetail;
  writable: boolean;
}) {
  const [tab, setTab] = useState<Tab>("Overview");
  const [runId, setRunId] = useState<string>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [requestKey, setRequestKey] = useState(() => crypto.randomUUID());
  const { state: pipeline } = useRemote(
    useCallback(
      (signal) => loadTestingPipeline(suite.pipeline_id, signal),
      [suite.pipeline_id],
    ),
  );
  const { state: runs, reload } = useRemote(
    useCallback((signal) => loadTestRuns(suite.id, signal), [suite.id]),
  );
  const entries = runs.kind === "ready" ? runs.value.items : [];
  const selected = entries.find((item) => item.id === runId) ?? entries[0];
  const active =
    selected?.status === "running" || selected?.status === "queued";
  const reportId = selected?.report_digest ? selected.id : undefined;
  const { state: outcomes } = useRemote(
    useCallback(
      (signal) =>
        reportId ? loadCaseResults(reportId, signal) : Promise.resolve([]),
      [reportId],
    ),
  );
  useEffect(() => {
    if (!active) return;
    const timer = setTimeout(reload, 2400);
    return () => clearTimeout(timer);
  }, [active, reload]);

  async function mutate<T>(
    action: () => Promise<T>,
    succeeded: (value: T) => void,
  ) {
    setPending(true);
    setError("");
    try {
      succeeded(await action());
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? testStatus(failure.code)
          : "Проверьте данные и повторите запрос.",
      );
    } finally {
      setPending(false);
    }
  }
  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void mutate(
      async () =>
        addManualCase(
          suite,
          JSON.parse(String(data.get("case"))),
          String(data.get("visibility")),
        ),
      (value) => {
        location.hash = testingLink(value.id);
      },
    );
  }

  return (
    <article className="pattern-card pattern-stack testing-detail">
      <header className="pattern-section-header">
        <div>
          <h1>{suite.title}</h1>
          <p>
            {suite.project} · {suite.tool_version}
          </p>
        </div>
        <TestBadge value={suite.pipeline_status} />
      </header>
      <nav className="pattern-tabs" aria-label="Разделы тестирования">
        {tabs.map((name) => (
          <button
            className="button"
            type="button"
            aria-pressed={tab === name}
            key={name}
            onClick={() => setTab(name)}
          >
            {name}
          </button>
        ))}
      </nav>
      {error && (
        <p className="feedback error" role="alert">
          {error}
        </p>
      )}
      {tab === "Overview" && (
        <Facts
          values={[
            ["Версия набора", suite.version],
            ["Дайджест набора", suite.digest],
            ["Дайджест пакета", suite.package_digest],
            ["Обязательные проверки", suite.mandatory_count],
            ["Без подтверждённого эталона", suite.unverified_count],
            [
              "Tester",
              pipeline.kind === "ready"
                ? (pipeline.value.assignments.find(
                    (item) => item.role === "tester",
                  )?.name ?? null)
                : null,
            ],
            [
              "Модель",
              pipeline.kind === "ready"
                ? (pipeline.value.assignments.find(
                    (item) => item.role === "tester",
                  )?.model ?? null)
                : null,
            ],
            ["Последний запуск", selected ? testStatus(selected.status) : null],
            ["Причина", selected?.reason ? testStatus(selected.reason) : null],
          ]}
        />
      )}
      {tab === "Test Runs" && (
        <section className="pattern-stack">
          {runs.kind === "loading" && <p role="status">Загружаем запуски…</p>}
          {runs.kind === "error" && (
            <p role="alert">
              Запуски недоступны.{" "}
              <button className="button" type="button" onClick={reload}>
                Повторить
              </button>
            </p>
          )}
          {runs.kind === "ready" && !entries.length && (
            <p>Запуски этой версии отсутствуют.</p>
          )}
          {entries.length > 0 && (
            <label>
              Запуск
              <select
                value={selected?.id}
                onChange={(event) => setRunId(event.target.value)}
              >
                {entries.map((item) => (
                  <option value={item.id} key={item.id}>
                    {new Date(item.created_at).toLocaleString("ru-RU")} ·{" "}
                    {testStatus(item.status)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {selected && <RunFacts value={selected} />}
          {writable && (
            <div className="pattern-actions">
              <button
                type="button"
                className="button primary"
                disabled={pending || active || runs.kind !== "ready"}
                onClick={() =>
                  void mutate(
                    () => queueTestRun(suite, requestKey),
                    (value) => {
                      setRequestKey(crypto.randomUUID());
                      setRunId(value.id);
                      reload();
                    },
                  )
                }
              >
                Запросить тестирование
              </button>
              {active && selected && (
                <button
                  className="button"
                  type="button"
                  disabled={pending}
                  onClick={() =>
                    void mutate(() => cancelTestRun(selected.id), reload)
                  }
                >
                  Отменить запуск
                </button>
              )}
            </div>
          )}
        </section>
      )}
      {(tab === "Test Cases" ||
        tab === "Expected / Actual" ||
        tab === "Regression") && (
        <section className="pattern-stack">
          {tab === "Expected / Actual" && outcomes.kind === "error" && (
            <p role="alert">Результаты сценариев недоступны.</p>
          )}
          {tab === "Expected / Actual" && !reportId && (
            <p>Фактических результатов для выбранного запуска нет.</p>
          )}
          {tab === "Regression" &&
            !suite.suite.cases.some((item) => item.source === "regression") && (
              <p>Перенесённых регрессионных сценариев нет.</p>
            )}
          {suite.suite.cases
            .filter((item) =>
              tab === "Regression"
                ? item.source === "regression"
                : item.source !== "builder",
            )
            .map((item) => (
              <Scenario
                key={item.test_id}
                item={item}
                busy={pending}
                observation={
                  outcomes.kind === "ready"
                    ? outcomes.value.find((row) => row.test_id === item.test_id)
                    : undefined
                }
                confirm={
                  writable && tab === "Test Cases"
                    ? (text) =>
                        mutate(
                          () => confirmOracle(suite, item.test_id, text),
                          (value) => {
                            location.hash = testingLink(value.id);
                          },
                        )
                    : undefined
                }
              />
            ))}
          {tab === "Test Cases" &&
            suite.suite.cases.some((item) => item.source === "builder") && (
              <section className="pattern-stack">
                <h3>Сценарии Builder</h3>
                {suite.suite.cases
                  .filter((item) => item.source === "builder")
                  .map((item) => (
                    <Scenario key={item.test_id} item={item} busy={pending} />
                  ))}
              </section>
            )}
          {writable && tab === "Test Cases" && (
            <details>
              <summary>Добавить ручной сценарий</summary>
              <form className="pattern-stack" onSubmit={add}>
                <label>
                  Сценарий JSON
                  <textarea name="case" maxLength={8192} rows={6} required />
                </label>
                <label>
                  Видимость
                  <select name="visibility">
                    <option value="control">Закрытый</option>
                    <option value="diagnostic">Диагностический</option>
                  </select>
                </label>
                <button className="button" disabled={pending} type="submit">
                  Создать новую версию набора
                </button>
              </form>
            </details>
          )}
        </section>
      )}
      {tab === "Coverage" && (
        <Facts
          values={[
            ["Покрытие строк", selected?.line_coverage ?? null],
            ["Покрытие ветвей", selected?.branch_coverage ?? null],
          ]}
        />
      )}
      {tab === "Sandbox" && (
        <section className="pattern-stack">
          <JsonValue
            caption="Среда выбранного запуска"
            value={selected?.environment}
          />
          <a href="#sandbox">Управление Sandbox</a>
        </section>
      )}
      {tab === "Token Usage" && <ObservedUsage pipeline={suite.pipeline_id} />}
      {tab === "History" && (
        <Facts
          values={[
            ["Текущая версия", suite.version],
            ["Предыдущий дайджест", suite.suite.predecessor],
            ["Доказательства", suite.suite.evidence_digest],
            ["Последний отчёт", selected?.report_digest ?? null],
          ]}
        />
      )}
      <footer className="pattern-actions">
        <a href={pipelineLink(suite.pipeline_id)}>Перейти к Build Pipeline</a>
        <a
          href={analyticsLink("Build Costs", {
            pipeline_id: suite.pipeline_id,
            synthetic: "true",
          })}
        >
          Расход Tester и разработки
        </a>
        {writable && pipeline.kind === "ready" && (
          <a
            href={`#approvals?candidate=${encodeURIComponent(pipeline.value.proposal_id)}`}
          >
            Запросить доработку в Approvals
          </a>
        )}
      </footer>
    </article>
  );
}

export function TestingDetail({
  id,
  writable,
}: {
  id: string;
  writable: boolean;
}) {
  const { state, reload } = useRemote(
    useCallback((signal) => loadSuite(id, signal), [id]),
  );
  if (state.kind === "loading")
    return <p role="status">Загружаем Test Suite…</p>;
  if (state.kind === "error")
    return (
      <section className="feedback error" role="alert">
        Набор недоступен.{" "}
        <button type="button" className="button" onClick={reload}>
          Повторить
        </button>
      </section>
    );
  return (
    <SuiteWorkspace
      key={state.value.id}
      suite={state.value}
      writable={writable}
    />
  );
}
