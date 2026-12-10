import { type FormEvent, useCallback, useState } from "react";
import type { Profile } from "./api";
import { ProjectMode } from "./approval-mode";
import {
  ApprovalHistory,
  ProposalCard,
  ProposalDetail,
} from "./approval-proposal";
import { PublicationCard, PublicationDetail } from "./approval-publication";
import {
  type Approval,
  type ApprovalDecision,
  loadApproval,
  loadApprovalHistory,
  loadPendingApprovals,
  loadProposals,
  loadPublication,
  loadPublications,
  type Publication,
} from "./approvals-api";
import { useRemote } from "./use-remote";
import { projectQuery } from "./workspace-scope";

const tabs = [
  ["pending", "Предложения"],
  ["publication", "На публикацию"],
  ["changes_requested", "На доработке"],
  ["approved", "Одобрено"],
  ["rejected", "Отклонено"],
  ["deferred", "Отложено"],
  ["history", "История"],
] as const;
type Tab = (typeof tabs)[number][0];
const pageSize = 12;

export function ApprovalsBadge() {
  const { state } = useRemote(loadPendingApprovals);
  if (state.kind !== "ready") return null;
  return (
    <span className="approval-badge" title="Ожидают решения">
      {state.value}
    </span>
  );
}

function FilterSelect({
  name,
  label,
  options,
}: {
  name: string;
  label: string;
  options: [string, string][];
}) {
  return (
    <label>
      {label}
      <select name={name}>
        <option value="">Любой</option>
        {options.map(([value, name]) => (
          <option value={value} key={value}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}

function Filters({
  tab,
  apply,
  project,
}: {
  tab: Tab;
  apply: (params: string) => void;
  project?: string;
}) {
  const proposal = !["publication", "history"].includes(tab);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams();
    for (const [key, field] of new FormData(event.currentTarget).entries()) {
      const value = String(field).trim();
      if (value)
        params.set(key, key === "since" ? `${value}T00:00:00Z` : value);
    }
    apply(params.toString());
  }
  return (
    <form
      className="pattern-card approval-filters"
      aria-label="Фильтры Approvals"
      onSubmit={submit}
      onReset={() => apply("")}
    >
      <div className="pattern-main-filters">
        {proposal && (
          <label>
            Поиск предложений
            <input name="q" maxLength={120} />
          </label>
        )}
        <label>
          Проект
          <input name="project" defaultValue={project} maxLength={64} />
        </label>
        <label>
          Дата от
          <input name="since" type="date" />
        </label>
        {proposal && (
          <FilterSelect
            name="sort"
            label="Сортировка"
            options={[
              ["newest", "По дате"],
              ["tasks", "По количеству задач"],
              ["savings", "По предполагаемой экономии"],
              ["cost", "По стоимости создания"],
            ]}
          />
        )}
        <button className="button" type="submit">
          Применить
        </button>
      </div>
      {proposal && (
        <details>
          <summary>Дополнительные фильтры</summary>
          <div className="pattern-filter-grid">
            <label>
              UUID агента
              <input name="agent" maxLength={36} />
            </label>
            <label>
              Категория
              <input name="category" maxLength={64} />
            </label>
            <label>
              Минимум задач
              <input name="min_tasks" type="number" step={1} min={0} />
            </label>
            <FilterSelect
              name="complexity"
              label="Сложность"
              options={[
                ["moderate", "Умеренная"],
                ["review", "Требует проверки"],
              ]}
            />
            <FilterSelect
              name="priority"
              label="Приоритет"
              options={[
                ["high", "Высокий · от 5 задач"],
                ["normal", "Обычный"],
                ["unknown", "Без оценки"],
              ]}
            />
            <FilterSelect
              name="has_tool"
              label="Аналог в Registry"
              options={[
                ["true", "Есть"],
                ["false", "Нет"],
              ]}
            />
            {tab === "pending" && (
              <FilterSelect
                name="status"
                label="Статус"
                options={[
                  ["pending", "Ожидает решения"],
                  ["stale", "Устаревшие доказательства"],
                  ["merged", "Объединено"],
                ]}
              />
            )}
          </div>
        </details>
      )}
      <button className="button" type="reset">
        Сбросить фильтры
      </button>
    </form>
  );
}

type Queues = {
  proposals: Approval[];
  publications: Publication[];
  history: ApprovalDecision[];
  total: number;
};

async function queue(
  tab: Tab,
  query: string,
  offset: number,
  signal: AbortSignal,
): Promise<Queues> {
  const params = new URLSearchParams(query);
  params.set("limit", String(pageSize));
  params.set("offset", String(offset));
  if (tab === "history") {
    const response = await loadApprovalHistory(params, signal);
    return {
      proposals: [],
      publications: [],
      history: response.items,
      total: response.total,
    };
  }
  if (tab === "publication") {
    params.set("status", "pending");
    const result = await loadPublications(params, signal);
    return {
      proposals: [],
      publications: result.items,
      history: [],
      total: result.total,
    };
  }
  params.set("status", params.get("status") || tab);
  const primary = loadProposals(params, signal);
  if (tab !== "changes_requested") {
    const result = await primary;
    return {
      proposals: result.items,
      publications: [],
      history: [],
      total: result.total,
    };
  }
  const secondary = new URLSearchParams({
    status: "revision_requested",
    limit: String(pageSize),
    offset: String(offset),
  });
  for (const key of ["project", "since"]) {
    const value = params.get(key);
    if (value) secondary.set(key, value);
  }
  const [proposals, publications] = await Promise.all([
    primary,
    loadPublications(secondary, signal),
  ]);
  return {
    proposals: proposals.items,
    publications: publications.items,
    history: [],
    total: Math.max(proposals.total, publications.total),
  };
}

type Selection =
  | { kind: "proposal"; id: string }
  | { kind: "publication"; id: string };

function Details({
  selected,
  writable,
  changed,
  close,
}: {
  selected: Selection;
  writable: boolean;
  changed: () => void;
  close: () => void;
}) {
  const { state, reload } = useRemote(
    useCallback(
      async (
        signal,
      ): Promise<{ proposal?: Approval; publication?: Publication }> => {
        if (selected.kind === "proposal")
          return { proposal: await loadApproval(selected.id, signal) };
        if (selected.kind === "publication")
          return { publication: await loadPublication(selected.id, signal) };
        return {};
      },
      [selected],
    ),
  );
  const [showUnbuilt, setShowUnbuilt] = useState(false);
  const saved = () => {
    changed();
    reload();
  };
  return (
    <section className="pattern-stack">
      <div className="pattern-actions">
        <button className="button" type="button" onClick={close}>
          К списку Approvals
        </button>
        {state.kind === "ready" &&
          state.value.proposal?.build?.status === "awaiting_builder" && (
            <button
              className="button"
              type="button"
              onClick={() => setShowUnbuilt(!showUnbuilt)}
            >
              {showUnbuilt ? "К предложению" : "Карточка будущего пакета"}
            </button>
          )}
      </div>
      {state.kind === "loading" && <p role="status">Загружаем карточку…</p>}
      {state.kind === "error" && (
        <p className="feedback error" role="alert">
          Не удалось загрузить карточку.
        </p>
      )}
      {state.kind === "ready" &&
        (showUnbuilt || state.value.publication ? (
          <PublicationDetail
            value={state.value.publication ?? null}
            writable={writable}
            saved={saved}
          />
        ) : state.value.proposal ? (
          <ProposalDetail
            key={`${state.value.proposal.evidence_digest}:${state.value.proposal.last_decision_id}`}
            proposal={state.value.proposal}
            writable={writable}
            saved={saved}
            reload={reload}
          />
        ) : null)}
    </section>
  );
}

export function ApprovalsPage({
  actorRole,
  candidateId,
  publicationId,
  changed,
  project,
}: {
  actorRole: Profile["role"];
  candidateId?: string;
  publicationId?: string;
  changed: () => void;
  project?: string;
}) {
  const [tab, setTab] = useState<Tab>(
    publicationId ? "publication" : "pending",
  );
  const [params, setParams] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Selection | null>(
    publicationId
      ? { kind: "publication", id: publicationId }
      : candidateId
        ? { kind: "proposal", id: candidateId }
        : null,
  );
  const { state, reload } = useRemote(
    useCallback(
      (signal) => queue(tab, projectQuery(project, params), offset, signal),
      [tab, params, offset, project],
    ),
  );
  const choose = (value: Tab) => {
    setSelected(null);
    setParams("");
    setOffset(0);
    setTab(value);
  };
  return (
    <main className="content patterns approvals" id="approvals">
      <header className="page-heading">
        <h1>Approvals</h1>
      </header>
      <nav
        className="pattern-tabs approval-tabs"
        aria-label="Очереди Approvals"
      >
        {tabs.map(([value, title]) => (
          <button
            key={value}
            className="button"
            type="button"
            aria-pressed={tab === value}
            onClick={() => choose(value)}
          >
            {title}
          </button>
        ))}
      </nav>
      {selected ? (
        <Details
          key={`${selected.kind}:${selected.id}`}
          selected={selected}
          writable={actorRole !== "viewer"}
          changed={() => {
            changed();
            reload();
          }}
          close={() => setSelected(null)}
        />
      ) : (
        <>
          <Filters
            key={tab}
            tab={tab}
            project={project}
            apply={(query) => {
              setParams(query);
              setOffset(0);
            }}
          />
          {actorRole === "admin" && (
            <ProjectMode
              changed={() => {
                changed();
                reload();
              }}
            />
          )}
          {state.kind === "loading" && (
            <p role="status" className="feedback">
              Загружаем очередь…
            </p>
          )}
          {state.kind === "error" && (
            <div role="alert" className="feedback error">
              <p>Не удалось загрузить очередь Approvals.</p>
              <button type="button" className="button" onClick={reload}>
                Повторить
              </button>
            </div>
          )}
          {state.kind === "ready" && (
            <>
              {state.value.total === 0 && (
                <p className="feedback">В этой очереди пока нет записей.</p>
              )}
              <div className="pattern-group-list">
                {state.value.proposals.map((item) => (
                  <ProposalCard
                    key={item.id}
                    proposal={item}
                    open={() => setSelected({ kind: "proposal", id: item.id })}
                  />
                ))}
                {state.value.publications.map((item) => (
                  <PublicationCard
                    key={item.id}
                    value={item}
                    open={() =>
                      setSelected({ kind: "publication", id: item.id })
                    }
                  />
                ))}
              </div>
              {state.value.history.length > 0 && (
                <div className="pattern-card pattern-stack">
                  <ApprovalHistory history={state.value.history} />
                </div>
              )}
              {state.value.total > pageSize && (
                <nav
                  className="pattern-actions approval-pagination"
                  aria-label="Страницы Approvals"
                >
                  <button
                    type="button"
                    className="button"
                    disabled={offset === 0}
                    onClick={() => setOffset(offset - pageSize)}
                  >
                    Назад
                  </button>
                  <span>Страница {offset / pageSize + 1}</span>
                  <button
                    type="button"
                    className="button"
                    disabled={offset + pageSize >= state.value.total}
                    onClick={() => setOffset(offset + pageSize)}
                  >
                    Далее
                  </button>
                </nav>
              )}
            </>
          )}
        </>
      )}
    </main>
  );
}
