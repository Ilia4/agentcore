import { type FormEvent, useCallback, useEffect, useState } from "react";
import type { Profile } from "./api";
import {
  type Analysis,
  type Group,
  groupStatus,
  loadAnalysis,
  loadGroups,
  loadOverview,
  showDate,
  showScore,
  startAnalysis,
} from "./patterns-api";
import { GroupPanel } from "./patterns-detail";
import { useRemote } from "./use-remote";
import "./patterns.css";

const runStatus = {
  queued: "В очереди",
  running: "Выполняется",
  succeeded: "Завершён",
  failed: "Ошибка анализа",
  timed_out: "Истекло время",
  cancelled: "Отменён",
};
const size = 10;

function isRunning(run: Analysis) {
  return run.status === "queued" || run.status === "running";
}

function AnalysisPanel({
  latest,
  writable,
  done,
}: {
  latest: Analysis | null;
  writable: boolean;
  done: () => void;
}) {
  const [submitted, setSubmitted] = useState<Analysis>();
  const [tracked, setTracked] = useState("");
  const [project, setProject] = useState(latest?.project ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const run = submitted ?? latest;
  const id = tracked || (latest && isRunning(latest) ? latest.id : "");

  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await loadAnalysis(id, controller.signal);
        if (controller.signal.aborted) return;
        setSubmitted(response);
        setError(false);
        if (isRunning(response)) timer = setTimeout(poll, 800);
        else {
          setTracked("");
          done();
        }
      } catch {
        if (controller.signal.aborted) return;
        setError(true);
        setTracked("");
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id, done]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const refresh =
      (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") ===
      "refresh";
    setBusy(true);
    setError(false);
    try {
      const queued = await startAnalysis(project, refresh);
      setSubmitted(queued);
      setTracked(queued.id);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="pattern-card pattern-run" aria-label="Запуск анализа">
      <div>
        <h2>Анализ скриптов</h2>
        {run ? (
          <>
            <p role="status">
              {runStatus[run.status]} · {run.project}
            </p>
            <p className="pattern-muted">
              {showDate(run.finished_at ?? run.created_at)}
              {run.examined !== null &&
                ` · Проверено ${run.examined} · Ошибок ${run.failed} · Осталось ${run.remaining}`}
            </p>
            <p className="pattern-muted">
              Порог {showScore(run.threshold)} · Минимум задач {run.min_tasks}
            </p>
            {isRunning(run) && !tracked && error && (
              <button
                type="button"
                className="button"
                onClick={() => setTracked(run.id)}
              >
                Проверить состояние
              </button>
            )}
          </>
        ) : (
          <p className="pattern-muted">Анализ ещё не запускался.</p>
        )}
      </div>
      {writable && (
        <form onSubmit={submit}>
          <label>
            Проект для анализа
            <input
              required
              maxLength={64}
              pattern="[a-z][a-z0-9\-]*"
              placeholder="synthetic-patterns"
              value={project}
              onChange={(event) => setProject(event.target.value)}
            />
          </label>
          <div className="pattern-actions">
            <button
              type="submit"
              className="button primary"
              disabled={busy || Boolean(run && isRunning(run))}
            >
              Запустить
            </button>
            <button
              type="submit"
              className="button"
              value="refresh"
              disabled={busy || Boolean(run && isRunning(run))}
            >
              Повторить анализ
            </button>
          </div>
        </form>
      )}
      {error && (
        <p className="feedback error" role="alert">
          Не удалось запустить анализ или получить его состояние.
        </p>
      )}
    </section>
  );
}

const extraFields = [
  ["project", "Проект", "text"],
  ["agent", "UUID агента", "text"],
  ["operation", "Операция", "text"],
  ["min_tasks", "Минимум задач", "number"],
  ["since", "Исходники с даты", "date"],
  ["similarity", "Минимальный score", "number"],
] as const;
const selectors = {
  status: { label: "Статус", options: groupStatus },
  has_candidate: { label: "Кандидат", options: { true: "Есть", false: "Нет" } },
  has_tool: {
    label: "Инструмент Registry",
    options: { true: "Есть", false: "Нет" },
  },
} as const;

function Filters({ apply }: { apply: (query: string) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const query = new URLSearchParams();
    for (const [field, value] of new FormData(event.currentTarget).entries()) {
      if (typeof value !== "string" || !value.trim()) continue;
      query.set(field, field === "since" ? `${value}T00:00:00Z` : value.trim());
    }
    apply(query.toString());
  }
  return (
    <form
      className="pattern-card pattern-filters"
      aria-label="Фильтры групп"
      onSubmit={submit}
    >
      <div className="pattern-main-filters">
        <label>
          Поиск групп
          <input
            name="q"
            maxLength={120}
            placeholder="Название, скрипт или проект"
          />
        </label>
        <label>
          Сортировка
          <select name="sort">
            <option value="newest">По новизне</option>
            <option value="tasks">По числу задач</option>
            <option value="similarity">По сходству</option>
          </select>
        </label>
        <button type="submit" className="button">
          Применить
        </button>
      </div>
      <details>
        <summary>Дополнительные фильтры</summary>
        <div className="pattern-filter-grid">
          {extraFields.map(([key, title, type]) => (
            <label key={key}>
              {title}
              <input
                name={key}
                type={type}
                maxLength={key === "project" ? 64 : undefined}
                min={type === "number" ? 0 : undefined}
                max={key === "similarity" ? 1 : undefined}
                step={key === "similarity" ? 0.01 : undefined}
              />
            </label>
          ))}
          {Object.entries(selectors).map(([key, selector]) => (
            <label key={key}>
              {selector.label}
              <select name={key}>
                <option value="">Любой</option>
                {Object.entries(selector.options).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      </details>
    </form>
  );
}

function GroupCards({
  groups,
  open,
}: {
  groups: Group[];
  open: (id: string) => void;
}) {
  return (
    <ul className="pattern-group-list">
      {groups.map((item) => (
        <li key={item.id}>
          <button
            type="button"
            className="pattern-card pattern-group"
            onClick={() => open(item.id)}
          >
            <div className="pattern-group-heading">
              <strong>{item.name}</strong>
              <span className="pattern-tag">{groupStatus[item.status]}</span>
            </div>
            <span className="pattern-muted">
              {item.project} · {item.purpose}
            </span>
            <span className="pattern-group-facts">
              <span>
                Скрипты <strong>{item.script_count}</strong>
              </span>
              <span>
                Задачи <strong>{item.task_count}</strong>
              </span>
              <span>
                Агенты <strong>{item.agent_count}</strong>
              </span>
              <span>
                Score <strong>{showScore(item.mean_similarity)}</strong>
              </span>
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function PatternsPage({
  actorRole,
  project,
}: {
  actorRole: Profile["role"];
  project?: string;
}) {
  const [filter, setFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState("");
  const summary = useRemote(
    useCallback((signal) => loadOverview(signal, project), [project]),
  );
  const groups = useRemote(
    useCallback(
      (signal: AbortSignal) => {
        const params = new URLSearchParams(filter);
        if (project) params.set("project", project);
        params.set("limit", String(size));
        params.set("offset", String(offset));
        return loadGroups(params.toString(), signal);
      },
      [filter, offset, project],
    ),
  );
  const reloadOverview = summary.reload;
  const reloadGroups = groups.reload;
  const done = useCallback(() => {
    reloadOverview();
    reloadGroups();
  }, [reloadOverview, reloadGroups]);
  const overview = summary.state.kind === "ready" ? summary.state.value : null;
  const writable = actorRole !== "viewer";

  return (
    <main className="content patterns">
      <header className="page-heading">
        <div>
          <h1>Patterns</h1>
          <p className="pattern-muted">
            Повторяемые задачи, сходство скриптов и кандидаты для Registry.
          </p>
        </div>
        {overview && <span className="pattern-tag">{overview.algorithm}</span>}
      </header>
      {summary.state.kind === "loading" && (
        <p role="status">Загружаем сводку…</p>
      )}
      {summary.state.kind === "error" && (
        <p className="feedback error" role="alert">
          Не удалось загрузить сводку.
        </p>
      )}
      {overview && (
        <dl className="pattern-metrics">
          {[
            ["Доступно", overview.eligible_scripts],
            ["Проанализировано", overview.analyzed_scripts],
            ["Ошибки", overview.errors],
            ["Группы", overview.groups],
            ["Кандидаты", overview.candidates],
            ["Покрытие Registry", overview.existing_coverage],
          ].map(([label, count]) => (
            <div key={label} className="pattern-card">
              <dt>{label}</dt>
              <dd>{count}</dd>
            </div>
          ))}
        </dl>
      )}
      <AnalysisPanel
        latest={overview?.last_analysis ?? null}
        writable={writable}
        done={done}
      />
      {selected ? (
        <GroupPanel
          id={selected}
          writable={writable}
          key={selected}
          close={() => setSelected("")}
          changed={done}
        />
      ) : (
        <>
          <Filters
            apply={(query) => {
              setOffset(0);
              setFilter(query);
              if (query === filter && offset === 0) reloadGroups();
            }}
          />
          {groups.state.kind === "loading" && (
            <p role="status">Загружаем группы…</p>
          )}
          {groups.state.kind === "error" && (
            <div role="alert" className="feedback error">
              <p>Не удалось загрузить группы.</p>
              <button className="button" type="button" onClick={reloadGroups}>
                Повторить
              </button>
            </div>
          )}
          {groups.state.kind === "ready" &&
            (groups.state.value.items.length > 0 ? (
              <>
                <GroupCards
                  groups={groups.state.value.items}
                  open={setSelected}
                />
                <div className="pattern-actions">
                  <button
                    type="button"
                    className="button"
                    disabled={offset === 0}
                    onClick={() => setOffset(offset - size)}
                  >
                    Назад
                  </button>
                  <span>Всего {groups.state.value.total}</span>
                  <button
                    type="button"
                    className="button"
                    disabled={offset + size >= groups.state.value.total}
                    onClick={() => setOffset(offset + size)}
                  >
                    Далее
                  </button>
                </div>
              </>
            ) : (
              <p className="feedback">Группы пока не найдены.</p>
            ))}
        </>
      )}
    </main>
  );
}
