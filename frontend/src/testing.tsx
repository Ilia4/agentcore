import { useCallback, useState } from "react";
import { Facts } from "./approval-proposal";
import { listPipelines, pipelineLink } from "./pipeline-api";
import {
  loadSandbox,
  loadSuites,
  loadVerifications,
  testingLink,
  testStatus,
} from "./testing-api";
import { TestBadge, TestingDetail } from "./testing-detail";
import "./testing.css";
import { useRemote } from "./use-remote";

const PAGE = 15;
const waitingStates = [
  "awaiting_testing",
  "waiting_for_tester",
  "generating_tests",
];

function WaitingForTester() {
  const load = useCallback(
    (signal: AbortSignal) =>
      Promise.all(
        waitingStates.map((status) =>
          listPipelines(`status=${status}`, 0, 10, signal),
        ),
      ),
    [],
  );
  const { state } = useRemote(load);
  if (state.kind === "loading")
    return <p role="status">Проверяем очередь Tester…</p>;
  if (state.kind === "error")
    return <p role="alert">Очередь Tester недоступна.</p>;
  const pending = state.value.flatMap((page) => page.items);
  if (pending.length === 0) return null;
  return (
    <section className="pattern-card pattern-stack">
      <h2>Очередь Tester</h2>
      {pending.map((run) => (
        <div className="pattern-section-header" key={run.id}>
          <a href={pipelineLink(run.id)}>{run.title}</a>
          <TestBadge value={run.status} />
        </div>
      ))}
    </section>
  );
}

function SuiteList({ project }: { project?: string }) {
  const [filters, setFilters] = useState({
    search: "",
    project: project ?? "",
    status: "",
    sort: "newest",
    page: 0,
  });
  const { state, reload } = useRemote(
    useCallback(
      (signal) =>
        loadSuites(
          new URLSearchParams({
            search: filters.search,
            project: filters.project,
            status: filters.status,
            sort: filters.sort,
            limit: String(PAGE),
            offset: String(filters.page * PAGE),
          }),
          signal,
        ),
      [filters],
    ),
  );
  return (
    <>
      <header className="pattern-section-header">
        <div>
          <h1>Testing</h1>
          <p>Независимые проверки инструментов</p>
        </div>
      </header>
      <form
        className="pattern-card testing-filters"
        onSubmit={(event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          setFilters({
            search: String(data.get("search")).trim(),
            project: String(data.get("project")).trim(),
            status: String(data.get("status")),
            sort: String(data.get("sort")),
            page: 0,
          });
        }}
        aria-label="Фильтры Testing"
      >
        <label>
          Инструмент
          <input name="search" type="search" maxLength={128} />
        </label>
        <label>
          Проект
          <input name="project" defaultValue={project} maxLength={64} />
        </label>
        <label>
          Состояние
          <select name="status">
            <option value="">Все</option>
            {[
              "awaiting_oracle_confirmation",
              "waiting_for_sandbox",
              "testing",
              "awaiting_publication",
              "publication_blocked",
              "revision",
              "published",
            ].map((status) => (
              <option value={status} key={status}>
                {testStatus(status)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Сортировка
          <select name="sort">
            <option value="newest">Сначала новые</option>
            <option value="oldest">Сначала старые</option>
          </select>
        </label>
        <button className="button" type="submit">
          Применить
        </button>
      </form>
      {state.kind === "loading" && <p role="status">Загружаем наборы…</p>}
      {state.kind === "error" && (
        <section className="feedback error" role="alert">
          Не удалось загрузить наборы.{" "}
          <button className="button" type="button" onClick={reload}>
            Повторить
          </button>
        </section>
      )}
      {state.kind === "ready" && (
        <section className="pattern-card pattern-stack">
          <h2>Наборы проверок</h2>
          {state.value.items.length === 0 ? (
            <p>Нет наборов для выбранных фильтров.</p>
          ) : (
            <div className="pipeline-scroll">
              <table className="pipeline-table">
                <thead>
                  <tr>
                    <th>Инструмент</th>
                    <th>Состояние</th>
                    <th>Обязательные</th>
                    <th>Эталоны к проверке</th>
                  </tr>
                </thead>
                <tbody>
                  {state.value.items.map((suite) => (
                    <tr key={suite.id}>
                      <th scope="row">
                        <a href={testingLink(suite.id)}>{suite.title}</a>
                        <small>
                          {suite.project} · {suite.tool_version} · набор{" "}
                          {suite.version}
                        </small>
                      </th>
                      <td>
                        <TestBadge value={suite.pipeline_status} />
                      </td>
                      <td>{suite.mandatory_count}</td>
                      <td>{suite.unverified_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {(state.value.total > PAGE || filters.page > 0) && (
            <nav className="pipeline-pages" aria-label="Страницы наборов">
              <button
                type="button"
                className="button"
                disabled={filters.page === 0}
                onClick={() =>
                  setFilters({ ...filters, page: filters.page - 1 })
                }
              >
                Назад
              </button>
              <span>Страница {filters.page + 1}</span>
              <button
                type="button"
                className="button"
                disabled={state.value.total <= (filters.page + 1) * PAGE}
                onClick={() =>
                  setFilters({ ...filters, page: filters.page + 1 })
                }
              >
                Дальше
              </button>
            </nav>
          )}
        </section>
      )}
      <WaitingForTester />
    </>
  );
}

export function TestingPage({
  query,
  writable,
  admin,
}: {
  query?: string;
  writable: boolean;
  admin: boolean;
}) {
  const scope = new URLSearchParams(query);
  const suite = scope.get("suite");
  return (
    <main className="content patterns pipeline pattern-stack testing">
      {(suite || admin) && (
        <nav className="pattern-actions" aria-label="Навигация Testing">
          {suite && <a href="#testing">К списку тестов</a>}
          {admin && <a href="#sandbox">Управление Sandbox</a>}
        </nav>
      )}
      {suite ? (
        <TestingDetail id={suite} writable={writable} />
      ) : (
        <SuiteList project={scope.get("project") ?? undefined} />
      )}
    </main>
  );
}

export function SandboxPage() {
  const load = useCallback(
    (signal: AbortSignal) =>
      Promise.all([loadSandbox(signal), loadVerifications(signal)]),
    [],
  );
  const { state, reload } = useRemote(load);
  return (
    <main className="content patterns pipeline pattern-stack testing">
      <header className="pattern-section-header">
        <div>
          <h1>Sandbox</h1>
          <p>Состояние вычислительной среды</p>
        </div>
        <a href="#testing">Testing</a>
      </header>
      {state.kind === "loading" && <p role="status">Проверяем Sandbox…</p>}
      {state.kind === "error" && (
        <section className="feedback error" role="alert">
          Состояние Sandbox недоступно.{" "}
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </section>
      )}
      {state.kind === "ready" && (
        <>
          <section className="pattern-card pattern-stack">
            <h2>Допуск исполнения</h2>
            <Facts
              values={[
                ["Режим", state.value[0].mode],
                [
                  "Доступность",
                  state.value[0].available ? "Допущен" : "Заблокирован",
                ],
                ["Причина", testStatus(state.value[0].reason)],
                ["В очереди", state.value[0].queued],
                ["Активные тестирования", state.value[0].active],
              ]}
            />
          </section>
          <section className="pattern-card pattern-stack">
            <h2>Вычислители</h2>
            {state.value[0].backends.length === 0 && (
              <p>Нет зарегистрированных вычислителей для новых пакетов.</p>
            )}
            {state.value[0].backends.map((backend) => (
              <details key={backend.id}>
                <summary>{backend.project}</summary>
                <pre className="skill-pre">
                  {JSON.stringify(
                    {
                      environment: backend.environment,
                      verification: backend.verification,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
            ))}
            <h3>Неподтверждённые проверки</h3>
            <ul className="testing-checks">
              {state.value[0].unverified_checks.map((check) => (
                <li key={check}>
                  <code>{check}</code>
                </li>
              ))}
            </ul>
          </section>
          <section className="pattern-card pattern-stack">
            <h2>Протоколы проверки</h2>
            {state.value[1].length === 0 && (
              <p>Фактические проверки среды ещё не проводились.</p>
            )}
            {state.value[1].map((row) => (
              <details key={row.id}>
                <summary>{row.digest}</summary>
                <pre className="skill-pre">
                  {JSON.stringify(row.attestation, null, 2)}
                </pre>
              </details>
            ))}
          </section>
        </>
      )}
    </main>
  );
}
