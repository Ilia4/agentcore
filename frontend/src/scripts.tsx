import { type FormEvent, type ReactNode, useCallback, useState } from "react";
import { ApiError, csrfToken, request } from "./api";
import "./scripts.css";
import { Badge, Button, Table } from "./ui";
import { useRemote } from "./use-remote";

const API = "/api/v1/scripts";
const PAGE = 10;
const RUN_PAGE = 10;

type Summary = {
  id: string;
  name: string;
  description: string;
  agent_name: string;
  agent_id: string;
  project_slug: string;
  source: string;
  created_at: string;
  run_count: number;
  review_status?: string;
};
type Detail = Summary & {
  code: string;
  language: string;
  sha256: string;
  scanner_version: string;
  review_status: string;
  permission: string;
  provenance_ref: string;
  expires_at: string;
};
type Run = {
  id: string;
  occurred_at: string;
  execution_status: string;
  result_status: string;
  duration_ms: number | null;
  total_tokens: number | null;
  task_id: string | null;
  model: string | null;
  model_call_id: string | null;
  usage_status: string | null;
  error_code: string | null;
};
type Catalog = { items: Summary[]; total: number; total_runs: number };
type Runs = { items: Run[]; total: number };

const sourceNames: Record<string, string> = {
  synthetic: "Синтетический",
  manual: "Ручная отправка",
  wrapper: "Обёртка",
  hook: "Hook",
};
const resultNames: Record<string, string> = {
  unverified: "Не подтверждён",
  verified: "Подтверждён",
  incorrect: "Некорректен",
};
const executionNames: Record<string, string> = {
  succeeded: "Завершён",
  failed: "Ошибка",
};

function presentDate(value: string) {
  return new Date(value).toLocaleString("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

function Paging({
  page,
  total,
  size,
  change,
}: {
  page: number;
  total: number;
  size: number;
  change: (page: number) => void;
}) {
  if (total <= size && page === 0) return null;
  return (
    <div className="script-paging">
      <button
        className="button"
        type="button"
        disabled={page === 0}
        onClick={() => change(page - 1)}
      >
        Назад
      </button>
      <span>
        {page + 1} / {Math.max(1, Math.ceil(total / size))}
      </span>
      <button
        className="button"
        type="button"
        disabled={(page + 1) * size >= total}
        onClick={() => change(page + 1)}
      >
        Далее
      </button>
    </div>
  );
}

export function PythonCode({ source }: { source: string }) {
  const syntax =
    /(?<comment>#[^\n]*)|(?<string>"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(?<keyword>\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|not|or|pass|raise|return|True|try|while|with|yield)\b)|(?<number>\b\d+(?:\.\d+)?\b)/g;
  const fragments: ReactNode[] = [];
  let last = 0;
  for (const token of source.matchAll(syntax)) {
    fragments.push(source.slice(last, token.index));
    const category = Object.keys(token.groups ?? {}).find(
      (key) => token.groups?.[key],
    );
    fragments.push(
      <span key={token.index} className={`syntax-${category}`}>
        {token[0]}
      </span>,
    );
    last = token.index + token[0].length;
  }
  fragments.push(source.slice(last));
  return (
    <pre className="script-code">
      <code>{fragments}</code>
    </pre>
  );
}

function RunHistory({ id }: { id: string }) {
  const [page, setPage] = useState(0);
  const load = useCallback(
    async (signal: AbortSignal): Promise<Runs> =>
      (
        await request(
          `${API}/${id}/runs?limit=${RUN_PAGE}&offset=${page * RUN_PAGE}`,
          { signal },
        )
      ).json(),
    [id, page],
  );
  const { state, reload } = useRemote(load);
  return (
    <section aria-label="История запусков">
      <h3>История запусков</h3>
      {state.kind === "loading" && <p role="status">Загружаем запуски…</p>}
      {state.kind === "error" && (
        <div className="feedback error" role="alert">
          <p>Не удалось загрузить запуски.</p>
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          {state.value.total === 0 && (
            <p className="feedback">Запусков пока нет.</p>
          )}
          <div className="script-runs">
            {state.value.items.map((run) => (
              <article key={run.id} className="script-run">
                <strong>
                  {executionNames[run.execution_status] ?? run.execution_status}
                </strong>
                <time dateTime={run.occurred_at}>
                  {presentDate(run.occurred_at)}
                </time>
                <span>Результат · {resultNames[run.result_status]}</span>
                <span>
                  Длительность ·{" "}
                  {run.duration_ms === null
                    ? "Неизвестно"
                    : `${run.duration_ms} мс`}
                </span>
                <span>
                  Токены · {run.total_tokens ?? "Неизвестно"}
                  {run.total_tokens !== null &&
                    run.usage_status === "estimated" &&
                    " (оценка)"}
                </span>
                {run.model && <span>Модель · {run.model}</span>}
                {run.task_id && (
                  <span>
                    Задача · <code>{run.task_id}</code>
                  </span>
                )}
                {run.model_call_id && (
                  <span>
                    Вызов модели · <code>{run.model_call_id}</code>
                  </span>
                )}
                {run.error_code && (
                  <span>
                    Код ошибки · <code>{run.error_code}</code>
                  </span>
                )}
              </article>
            ))}
          </div>
          <Paging
            page={page}
            size={RUN_PAGE}
            total={state.value.total}
            change={setPage}
          />
        </>
      )}
    </section>
  );
}

function ScriptCard({ id, removed }: { id: string; removed?: () => void }) {
  const load = useCallback(
    async (signal: AbortSignal): Promise<Detail> =>
      (await request(`${API}/${id}`, { signal })).json(),
    [id],
  );
  const { state, reload } = useRemote(load);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");

  async function erase() {
    if (
      deleting ||
      !window.confirm(
        "Удалить сохранённый код и историю его запусков из AgentCore?",
      )
    )
      return;
    setDeleting(true);
    setDeleteError("");
    try {
      await request(`${API}/${encodeURIComponent(id)}`, {
        method: "DELETE",
        headers: { "X-CSRF-Token": csrfToken() },
      });
      removed?.();
    } catch (error) {
      setDeleteError(
        error instanceof ApiError && error.status === 409
          ? "Скрипт связан с активными записями."
          : "Удаление не выполнено.",
      );
    } finally {
      setDeleting(false);
    }
  }
  if (state.kind === "loading")
    return (
      <p className="feedback" role="status">
        Загружаем скрипт…
      </p>
    );
  if (state.kind === "error")
    return (
      <div className="feedback error" role="alert">
        <p>Не удалось открыть скрипт.</p>
        <button type="button" className="button" onClick={reload}>
          Повторить
        </button>
      </div>
    );
  const script = state.value;
  return (
    <article className="script-card" aria-label="Карточка скрипта">
      <div className="script-card-heading">
        <h2>{script.name}</h2>
        {script.source === "synthetic" && (
          <span className="script-chip">Синтетические данные</span>
        )}
        {removed && (
          <Button disabled={deleting} onClick={() => void erase()}>
            Удалить скрипт
          </Button>
        )}
      </div>
      {deleteError && (
        <p className="feedback error" role="alert">
          {deleteError}
        </p>
      )}
      <p>{script.description}</p>
      <dl className="script-meta">
        <div>
          <dt>Источник</dt>
          <dd>{sourceNames[script.source]}</dd>
        </div>
        <div>
          <dt>Проект</dt>
          <dd>{script.project_slug}</dd>
        </div>
        <div>
          <dt>Язык</dt>
          <dd>{script.language}</dd>
        </div>
        <div>
          <dt>Санитарная проверка</dt>
          <dd>
            {script.review_status === "passed" ? "Пройдена" : "Ожидает"} ·{" "}
            {script.scanner_version}
          </dd>
        </div>
        <div>
          <dt>Разрешение</dt>
          <dd>
            {script.permission === "synthetic"
              ? "Учебный набор"
              : "Заявлено владельцем"}
          </dd>
        </div>
        <div>
          <dt>Хранение до</dt>
          <dd>{presentDate(script.expires_at)}</dd>
        </div>
        <div className="script-digest">
          <dt>SHA-256</dt>
          <dd>
            <code>{script.sha256}</code>
          </dd>
        </div>
        <div className="script-digest">
          <dt>Ссылка на происхождение</dt>
          <dd>
            <code>{script.provenance_ref}</code>
          </dd>
        </div>
      </dl>
      <section aria-label="Исходный код">
        <h3>Исходный код</h3>
        <PythonCode source={script.code} />
      </section>
      <RunHistory key={script.id} id={script.id} />
    </article>
  );
}

export function ScriptsPage({
  selection,
  project,
  dateFrom,
  dateTo,
  writable,
}: {
  selection?: string;
  project?: string;
  dateFrom?: string;
  dateTo?: string;
  writable?: boolean;
} = {}) {
  const [filter, setFilter] = useState(() => {
    const params = new URLSearchParams();
    if (project) params.set("project", project);
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    return params.toString();
  });
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState(selection);
  const load = useCallback(
    async (signal: AbortSignal): Promise<Catalog> =>
      (
        await request(
          `${API}?limit=${PAGE}&offset=${page * PAGE}${filter ? `&${filter}` : ""}`,
          { signal },
        )
      ).json(),
    [filter, page],
  );
  const { state, reload } = useRemote(load);

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(event.currentTarget)) {
      if (typeof value === "string" && value.trim())
        params.set(key, value.trim());
    }
    const query = params.toString();
    if (query === filter && page === 0) reload();
    setFilter(query);
    setPage(0);
    setSelected(undefined);
  }

  return (
    <main className="content scripts-page" id="scripts">
      <header className="page-heading">
        <h1>Scripts</h1>
      </header>
      <form className="scripts-filters" onSubmit={apply}>
        <label className="script-search">
          Поиск
          <input
            name="q"
            maxLength={100}
            placeholder="Название или назначение"
          />
        </label>
        <label>
          Проект
          <input
            name="project"
            maxLength={64}
            defaultValue={project}
            placeholder="Название проекта"
          />
        </label>
        <label>
          Агент
          <input
            name="agent_id"
            list="catalog-agents"
            placeholder="UUID агента"
            maxLength={36}
          />
        </label>
        <datalist id="catalog-agents">
          {state.kind === "ready" &&
            [
              ...new Map(
                state.value.items.map((item) => [
                  item.agent_id,
                  item.agent_name,
                ]),
              ),
            ].map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
        </datalist>
        <label>
          Язык
          <select name="language">
            <option value="">Любой</option>
            <option value="python">Python</option>
          </select>
        </label>
        <label>
          Статус запуска
          <select name="execution_status">
            <option value="">Любой</option>
            <option value="succeeded">Завершён</option>
            <option value="failed">Ошибка</option>
            <option value="none">Запусков нет</option>
          </select>
        </label>
        <label>
          Источник
          <select name="source">
            <option value="">Любой</option>
            <option value="synthetic">Синтетический</option>
            <option value="manual">Ручная отправка</option>
            <option value="wrapper">Обёртка</option>
          </select>
        </label>
        <label>
          Добавлен с
          <input type="date" name="date_from" defaultValue={dateFrom} />
        </label>
        <label>
          Добавлен по
          <input type="date" name="date_to" defaultValue={dateTo} />
        </label>
        <label>
          Сортировка
          <select name="sort">
            <option value="newest">Сначала новые</option>
            <option value="oldest">Сначала старые</option>
            <option value="name">По названию</option>
            <option value="runs">По числу запусков</option>
          </select>
        </label>
        <button type="submit" className="button primary">
          Применить
        </button>
      </form>
      {state.kind === "loading" && (
        <p role="status" className="feedback">
          Загружаем каталог…
        </p>
      )}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          <p>Не удалось загрузить каталог. Проверьте параметры поиска.</p>
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          <dl className="script-totals">
            <div>
              <dt>Уникальные скрипты</dt>
              <dd>{state.value.total}</dd>
            </div>
            <div>
              <dt>Запуски</dt>
              <dd>{state.value.total_runs}</dd>
            </div>
          </dl>
          {state.value.total === 0 && (
            <p className="feedback">Скрипты не найдены.</p>
          )}
          <div
            className={selected ? "scripts-grid" : "scripts-grid is-catalog"}
          >
            <div>
              {state.value.items.length > 0 && (
                <Table>
                  <thead>
                    <tr>
                      <th>Скрипт</th>
                      <th>Проект и агент</th>
                      <th>Источник</th>
                      <th>Проверка</th>
                      <th>Запуски</th>
                    </tr>
                  </thead>
                  <tbody>
                    {state.value.items.map((item) => (
                      <tr key={item.id}>
                        <th scope="row">
                          <Button
                            variant="quiet"
                            type="button"
                            aria-pressed={selected === item.id}
                            onClick={() => setSelected(item.id)}
                          >
                            <strong>{item.name}</strong>
                          </Button>
                        </th>
                        <td>
                          {item.project_slug} · {item.agent_name}
                        </td>
                        <td>{sourceNames[item.source] ?? item.source}</td>
                        <td>
                          <Badge
                            tone={
                              item.review_status === "passed"
                                ? "positive"
                                : "neutral"
                            }
                          >
                            {item.review_status === "passed"
                              ? "Пройдена"
                              : item.review_status === "pending"
                                ? "Ожидает"
                                : "—"}
                          </Badge>
                        </td>
                        <td>{item.run_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
              <Paging
                page={page}
                size={PAGE}
                total={state.value.total}
                change={(next) => {
                  setSelected(undefined);
                  setPage(next);
                }}
              />
            </div>
            {selected && (
              <ScriptCard
                key={selected}
                id={selected}
                removed={
                  writable
                    ? () => {
                        setSelected(undefined);
                        reload();
                      }
                    : undefined
                }
              />
            )}
          </div>
        </>
      )}
    </main>
  );
}
