import { type FormEvent, useCallback, useState } from "react";
import type { Profile } from "./api";
import { registryRead, TOOLS, type ToolPage } from "./registry-api";
import { formattedDate, SkillDetailPanel, toolStatus } from "./skills-detail";
import "./skills.css";
import { useRemote } from "./use-remote";

const PAGE_SIZE = 12;

export function SkillsPage({
  actorRole,
  selection,
  project,
  status,
}: {
  actorRole: Profile["role"];
  selection?: string;
  project?: string;
  status?: string;
}) {
  const [filter, setFilter] = useState(() => {
    const params = new URLSearchParams();
    if (project) params.set("project", project);
    if (status) params.set("status", status);
    return params.toString();
  });
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(selection);
  const load = useCallback(
    (signal: AbortSignal) =>
      registryRead<ToolPage>(
        `${TOOLS}?limit=${PAGE_SIZE}&offset=${offset}&${filter}`,
        signal,
      ),
    [filter, offset],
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
    if (query === filter && offset === 0) reload();
    setFilter(query);
    setOffset(0);
    setSelected(undefined);
  }

  return (
    <main className="content skill-page" id="skills">
      <header className="page-heading">
        <h1>Skills</h1>
      </header>
      <form className="scripts-filters skill-filters" onSubmit={apply}>
        <label>
          Поиск
          <input
            name="q"
            maxLength={160}
            placeholder="Название или назначение"
          />
        </label>
        <label>
          Категория
          <input name="category" maxLength={64} placeholder="Любая категория" />
        </label>
        <label>
          Проект
          <input
            name="project"
            defaultValue={project}
            maxLength={64}
            placeholder="Любой проект"
          />
        </label>
        <label>
          Статус
          <select name="status" defaultValue={status}>
            <option value="">Любой</option>
            <option value="published">Опубликован</option>
            <option value="draft">Черновик</option>
            <option value="deprecated">Устарел</option>
            <option value="disabled">Отключён</option>
            <option value="revoked">Отозван</option>
          </select>
        </label>
        <label>
          Сортировка
          <select name="sort">
            <option value="newest">Сначала новые</option>
            <option value="oldest">Сначала старые</option>
            <option value="name">По названию</option>
          </select>
        </label>
        <button type="submit" className="button primary">
          Применить
        </button>
      </form>
      {state.kind === "loading" && (
        <p role="status" className="feedback">
          Загружаем инструменты…
        </p>
      )}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          <p>Не удалось загрузить Skills.</p>
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      <div
        className={
          selected
            ? "skill-workspace skill-workspace-detail"
            : "skill-workspace"
        }
      >
        <div>
          {state.kind === "ready" && (
            <>
              <p className="skill-total" aria-live="polite">
                Инструменты · {state.value.total}
              </p>
              {state.value.total === 0 && (
                <p className="feedback">Инструменты не найдены.</p>
              )}
              <ul className="skill-list">
                {state.value.items.map((item) => (
                  <li key={item.id}>
                    <button
                      className="skill-select"
                      type="button"
                      aria-pressed={selected === item.id}
                      onClick={() => setSelected(item.id)}
                    >
                      <span className="skill-id">{item.tool_id}</span>
                      <strong>{item.name}</strong>
                      <span>{item.description}</span>
                      <span className="skill-labels">
                        <span className="script-chip">v{item.version}</span>
                        <span className="script-chip">{toolStatus(item)}</span>
                        {item.project_slug.startsWith("synthetic-") && (
                          <span className="script-chip">Учебный</span>
                        )}
                      </span>
                      <span>
                        {item.category} · {formattedDate(item.created_at)}
                      </span>
                      <span>
                        {item.available
                          ? "Доступен агентам"
                          : "Недоступен агентам"}
                      </span>
                      <span>
                        Тесты · {item.test_result ?? "Неизвестно"} · Вызовы ·{" "}
                        {item.call_count ?? "Неизвестно"}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {state.value.total > PAGE_SIZE && (
                <div className="skill-paging">
                  <button
                    type="button"
                    className="button"
                    disabled={offset === 0}
                    onClick={() => {
                      setOffset(offset - PAGE_SIZE);
                      setSelected(undefined);
                    }}
                  >
                    Назад
                  </button>
                  <span>
                    {Math.floor(offset / PAGE_SIZE) + 1} /{" "}
                    {Math.ceil(state.value.total / PAGE_SIZE)}
                  </span>
                  <button
                    type="button"
                    className="button"
                    disabled={offset + PAGE_SIZE >= state.value.total}
                    onClick={() => {
                      setOffset(offset + PAGE_SIZE);
                      setSelected(undefined);
                    }}
                  >
                    Далее
                  </button>
                </div>
              )}
            </>
          )}
        </div>
        {selected && (
          <SkillDetailPanel
            key={selected}
            id={selected}
            role={actorRole}
            saved={reload}
          />
        )}
      </div>
    </main>
  );
}
