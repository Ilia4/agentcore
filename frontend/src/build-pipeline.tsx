import { type FormEvent, useCallback, useState } from "react";
import type { Profile } from "./api";
import { showDate } from "./patterns-api";
import {
  listPipelines,
  type PipelineSummary,
  pipelineLink,
  pipelineReason,
  pipelineStates,
  roleName,
} from "./pipeline-api";
import { PipelineWorkspace, Status, showAmount } from "./pipeline-detail";
import { useRemote } from "./use-remote";
import "./patterns.css";
import "./pipeline.css";

const size = 12;

function PipelineFilters({ apply }: { apply: (query: string) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams();
    for (const [name, raw] of new FormData(event.currentTarget).entries()) {
      const field = String(raw).trim();
      if (!field) continue;
      const date = new Date(`${field}T00:00:00Z`);
      if (name === "before") date.setUTCDate(date.getUTCDate() + 1);
      params.set(
        name,
        ["since", "before"].includes(name) ? date.toISOString() : field,
      );
    }
    apply(params.toString());
  }
  return (
    <form
      className="pattern-card pipeline-filters"
      aria-label="Фильтры разработок"
      onSubmit={submit}
      onReset={() => apply("")}
    >
      <div className="pipeline-filter-primary">
        <label>
          Поиск
          <input
            name="search"
            placeholder="Название или назначение"
            maxLength={100}
          />
        </label>
        <label>
          Проект
          <input name="project" placeholder="Все проекты" maxLength={64} />
        </label>
        <label>
          Статус
          <select name="status">
            <option value="">Все статусы</option>
            {Object.entries(pipelineStates).map(([name, label]) => (
              <option key={name} value={name}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Сортировка
          <select name="sort">
            <option value="newest">Сначала новые</option>
            <option value="oldest">Сначала старые</option>
            <option value="tokens">По токенам</option>
            <option value="attempts">По попыткам</option>
          </select>
        </label>
      </div>
      <details>
        <summary>Дополнительные фильтры</summary>
        <div className="pattern-filter-grid">
          <label>
            Bridge ID
            <input
              name="bridge_id"
              maxLength={36}
              pattern="[0-9a-fA-F\-]{36}"
            />
          </label>
          <label>
            Роль
            <select name="role">
              <option value="">Все роли</option>
              {Object.entries(roleName).map(([name, label]) => (
                <option key={name} value={name}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Модель
            <input name="model" maxLength={128} />
          </label>
          <label>
            Категория
            <input name="category" maxLength={64} />
          </label>
          <label>
            Дата с<input name="since" type="date" />
          </label>
          <label>
            Дата по
            <input name="before" type="date" />
          </label>
          <label>
            Минимум токенов
            <input name="min_tokens" type="number" min={0} />
          </label>
          <label>
            Минимум попыток
            <input name="min_attempts" type="number" min={0} />
          </label>
        </div>
      </details>
      <div className="pattern-actions">
        <button className="button primary" type="submit">
          Применить
        </button>
        <button className="button" type="reset">
          Сбросить
        </button>
      </div>
    </form>
  );
}

function RunRow({ run }: { run: PipelineSummary }) {
  return (
    <tr>
      <th scope="row">
        <a href={pipelineLink(run.id)}>{run.title}</a>
        <small>
          {run.project_slug} · {run.category}
        </small>
      </th>
      <td>
        <Status status={run.status} />
        {run.error && run.error !== "cancelled" && (
          <small title={run.error}>{pipelineReason(run.error)}</small>
        )}
      </td>
      <td>{run.attempts}</td>
      <td>{showAmount(run.observed_tokens)}</td>
      <td>
        {showAmount(Math.max(0, run.max_tokens - run.charged_tokens))}
        <small>{showAmount(run.held_tokens)} в резерве</small>
      </td>
      <td>
        {run.estimated_ceiling === null
          ? "Неизвестно"
          : `${run.estimated_ceiling} ${run.estimated_currency ?? ""}`}
      </td>
      <td>{showDate(run.updated_at)}</td>
    </tr>
  );
}

export function BuildPipelinePage({
  query,
  actorRole,
}: {
  query?: string;
  actorRole: Profile["role"];
}) {
  const [filter, setFilter] = useState(() => {
    const params = new URLSearchParams(query);
    params.delete("run");
    params.delete("tab");
    return { query: params.toString(), page: 0 };
  });
  const selected = new URLSearchParams(query).get("run");
  const tab = new URLSearchParams(query).get("tab");
  const load = useCallback(
    (signal: AbortSignal) =>
      listPipelines(filter.query, filter.page * size, size, signal),
    [filter],
  );
  const { state, reload } = useRemote(load);
  if (selected) {
    return (
      <PipelineWorkspace
        key={selected}
        id={selected}
        tab={tab}
        actorRole={actorRole}
      />
    );
  }
  return (
    <main className="content patterns pipeline" id="build-pipeline">
      <header className="page-heading pipeline-heading">
        <div>
          <h1>Build Pipeline</h1>
          <p className="pattern-muted">
            Разработка инструментов по одобренным предложениям
          </p>
        </div>
        <div className="pattern-actions">
          {new URLSearchParams(filter.query).get("synthetic") === "true" && (
            <span className="pipeline-pill">Синтетический контур</span>
          )}
          <button type="button" className="button" onClick={reload}>
            Обновить
          </button>
        </div>
      </header>
      <PipelineFilters apply={(query) => setFilter({ query, page: 0 })} />
      {state.kind === "loading" && (
        <p role="status" className="feedback">
          Загружаем разработки…
        </p>
      )}
      {state.kind === "error" && (
        <p role="alert" className="feedback error">
          Не удалось загрузить разработки.
        </p>
      )}
      {state.kind === "ready" &&
        (state.value.items.length ? (
          <section
            className="pattern-card pipeline-results"
            aria-label="Разработки"
          >
            <header className="pattern-section-header">
              <h2>Разработки</h2>
              <span className="pattern-muted">
                {showAmount(state.value.total)} в выборке
              </span>
            </header>
            <div className="pipeline-scroll">
              <table className="pipeline-table">
                <thead>
                  <tr>
                    <th>Инструмент и проект</th>
                    <th>Статус</th>
                    <th>Попытки</th>
                    <th>Токены</th>
                    <th>Доступный бюджет</th>
                    <th>Оценка потолка</th>
                    <th>Обновлено</th>
                  </tr>
                </thead>
                <tbody>
                  {state.value.items.map((run) => (
                    <RunRow key={run.id} run={run} />
                  ))}
                </tbody>
              </table>
            </div>
            <div className="pipeline-pages">
              <button
                type="button"
                className="button"
                disabled={filter.page === 0}
                onClick={() => setFilter({ ...filter, page: filter.page - 1 })}
              >
                Назад
              </button>
              <span>
                {filter.page + 1} / {Math.ceil(state.value.total / size)}
              </span>
              <button
                type="button"
                className="button"
                disabled={(filter.page + 1) * size >= state.value.total}
                onClick={() => setFilter({ ...filter, page: filter.page + 1 })}
              >
                Далее
              </button>
            </div>
          </section>
        ) : (
          <p className="feedback">Разработок в этой выборке пока нет.</p>
        ))}
    </main>
  );
}
