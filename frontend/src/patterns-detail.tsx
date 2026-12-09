import { type FormEvent, useCallback, useState } from "react";
import { ApiError } from "./api";

import {
  type Candidate,
  type Decision,
  type Detail,
  decide,
  groupStatus,
  loadGroup,
  loadSource,
  type Member,
  type Pair,
  showDate,
  showScore,
} from "./patterns-api";
import { PythonCode } from "./scripts";
import { useRemote } from "./use-remote";

const tabs = [
  "Overview",
  "Scripts",
  "Similarity",
  "Structure",
  "Frequency",
  "Existing Tools",
  "Candidate",
  "History",
] as const;
type Tab = (typeof tabs)[number];

const evidenceLabels: Record<string, string> = {
  exact: "Совпадает исходный SHA-256",
  normalized: "Совпадает нормализованный SHA-256",
  similarity: "Совпадение производных признаков",
  structure: "Структура AST",
  operations: "Операции",
  purpose: "Назначение",
  io: "Вход и выход",
  libraries: "Библиотеки",
};
const candidateLabels: Record<string, string> = {
  ready: "Готов к рассмотрению",
  existing_tool: "Возможное покрытие готовым инструментом",
  extension: "Возможное расширение инструмента",
  review: "Требуется ручная проверка",
  stale: "Доказательства устарели",
  rejected: "Отклонён",
};

function showList(items: string[]) {
  return items.length ? items.join(", ") : "Нет наблюдений";
}

export function PairBreakdown({ pair }: { pair: Pair }) {
  return (
    <div className="pattern-breakdown">
      <div className="pattern-section-header">
        <h3>{evidenceLabels[pair.match] ?? pair.match}</h3>
        <span className="pattern-tag">Score {showScore(pair.score)} / 1</span>
      </div>
      <dl className="pattern-facts">
        {Object.entries(pair.components).map(([field, value]) => (
          <div key={field}>
            <dt>{evidenceLabels[field] ?? field}</dt>
            <dd>
              {pair.available[field] ? showScore(value) : "Недостаточно данных"}
            </dd>
          </div>
        ))}
      </dl>
      {pair.conflicts.length > 0 && (
        <p className="feedback error">
          Смысловые различия · {showList(pair.conflicts)}
        </p>
      )}
    </div>
  );
}

function lexicalNames(code: string) {
  const clean = code.replace(
    /"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#[^\n]*/g,
    "",
  );
  const keywords = new Set(
    "def return import from for in if else elif with as and or not pass raise try except None True False".split(
      " ",
    ),
  );
  return new Set(
    (clean.match(/\b[A-Za-z_][A-Za-z0-9_]*\b/g) ?? []).filter(
      (name) => !keywords.has(name),
    ),
  );
}

function SideBySide({
  left,
  right,
  pair,
}: {
  left: Member;
  right: Member;
  pair: Pair | undefined;
}) {
  const state = useRemote(
    useCallback(
      async (signal: AbortSignal) =>
        Promise.all([
          loadSource(left.id, signal),
          loadSource(right.id, signal),
        ]),
      [left.id, right.id],
    ),
  );
  const ready = state.state.kind === "ready" ? state.state.value : null;
  const common = left.operations.filter((value) =>
    right.operations.includes(value),
  );
  const differs = Object.keys({ ...left.nodes, ...right.nodes }).filter(
    (node) => (left.nodes[node] ?? 0) !== (right.nodes[node] ?? 0),
  );
  return (
    <div className="pattern-stack">
      {pair && <PairBreakdown pair={pair} />}
      <dl className="pattern-facts">
        <div>
          <dt>Общие операции</dt>
          <dd>{showList(common)}</dd>
        </div>
        <div>
          <dt>Различия AST</dt>
          <dd>{showList(differs)}</dd>
        </div>
        <div>
          <dt>Локальные имена слева и справа</dt>
          <dd>
            {left.bindings} / {right.bindings}
          </dd>
        </div>
        <div>
          <dt>Потенциальные параметры</dt>
          <dd>
            {showList([...new Set([...left.parameters, ...right.parameters])])}
          </dd>
        </div>
      </dl>
      {state.state.kind === "loading" && (
        <p role="status">Загружаем исходники…</p>
      )}
      {state.state.kind === "error" && (
        <p className="feedback error" role="alert">
          Исходник недоступен или срок хранения истёк.
        </p>
      )}
      {ready && (
        <div className="pattern-source-pair">
          {[left, right].map((item, index) => {
            const names = lexicalNames(ready[index].code);
            const other = lexicalNames(ready[1 - index].code);
            const unique = [...names]
              .filter((name) => !other.has(name))
              .slice(0, 20);
            return (
              <section key={item.id}>
                <h4>{item.name}</h4>
                <p className="pattern-muted">
                  Только в этом исходнике · {showList(unique)}
                </p>
                <PythonCode source={ready[index].code} />
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function ScriptTab({ group }: { group: Detail }) {
  const [a, setA] = useState(group.scripts[0]?.id ?? "");
  const [b, setB] = useState(group.scripts[1]?.id ?? "");
  const left = group.scripts.find((item) => item.id === a);
  const right = group.scripts.find((item) => item.id === b);
  const pair = group.pairs.find(
    ({ left_id, right_id }) =>
      [left_id, right_id].includes(a) && [left_id, right_id].includes(b),
  );
  return (
    <div className="pattern-stack">
      <ul className="pattern-members">
        {group.scripts.map((item) => (
          <li key={item.id}>
            <strong>{item.name}</strong>
            <span>{showDate(item.created_at)}</span>
            <code>{item.id}</code>
          </li>
        ))}
      </ul>
      {group.scripts.length < 2 ? (
        <p>Для сравнения нужны два действующих исходника.</p>
      ) : (
        <>
          <div className="pattern-source-pair">
            <label>
              Исходник слева
              <select value={a} onChange={(event) => setA(event.target.value)}>
                {group.scripts.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} · {item.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Исходник справа
              <select value={b} onChange={(event) => setB(event.target.value)}>
                {group.scripts.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} · {item.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {left && right && a !== b ? (
            <SideBySide
              key={`${a}:${b}`}
              left={left}
              right={right}
              pair={pair}
            />
          ) : (
            <p>Выберите разные исходники.</p>
          )}
        </>
      )}
    </div>
  );
}

function CandidatePanel({ candidate }: { candidate: Candidate | null }) {
  if (!candidate)
    return <p>Пока недостаточно подтверждённых задач для предложения.</p>;
  const proposal = candidate.proposal;
  return (
    <section className="pattern-stack">
      <h3>{candidateLabels[candidate.status] ?? candidate.status}</h3>
      <p className="pattern-muted">
        Версия доказательств {candidate.evidence_version} · Подтверждённые
        задачи {candidate.task_count}
      </p>
      {candidate.status !== "existing_tool" && (
        <a href={`#approvals?candidate=${encodeURIComponent(candidate.id)}`}>
          Открыть в Approvals
        </a>
      )}
      {proposal && (
        <>
          <div>
            <strong>{proposal.name}</strong>
            <p>{proposal.purpose}</p>
            <p>{proposal.justification}</p>
          </div>
          <dl className="pattern-facts">
            <div>
              <dt>Машинное имя</dt>
              <dd>
                <code>{proposal.machine_name}</code>
              </dd>
            </div>
            <div>
              <dt>Тип предложения</dt>
              <dd>{proposal.proposal_kind}</dd>
            </div>
            <div>
              <dt>Параметры</dt>
              <dd>{showList(proposal.parameters)}</dd>
            </div>
            <div>
              <dt>Выход</dt>
              <dd>{proposal.proposed_output}</dd>
            </div>
            <div>
              <dt>Наблюдавшиеся токены</dt>
              <dd>
                {proposal.economics.observed_model_tokens ?? "Неизвестно"}
              </dd>
            </div>
            <div>
              <dt>Сложность</dt>
              <dd>{proposal.complexity}</dd>
            </div>
          </dl>
          <p>{proposal.generalization_reason}</p>
          <ul>
            {[...proposal.examples, ...proposal.limitations].map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
          <details>
            <summary>Состав доказательств</summary>
            <dl className="pattern-facts">
              <div>
                <dt>Категория</dt>
                <dd>{proposal.category}</dd>
              </div>
              <div>
                <dt>Агенты</dt>
                <dd>{proposal.agent_count}</dd>
              </div>
              <div>
                <dt>Дни наблюдения</dt>
                <dd>{proposal.observed_window_days}</dd>
              </div>
              <div>
                <dt>Поддерживаемые задачи</dt>
                <dd>{showList(proposal.supported_tasks)}</dd>
              </div>
              <div>
                <dt>Структурные признаки</dt>
                <dd>{showList(proposal.structural_features)}</dd>
              </div>
              <div>
                <dt>Противоречия</dt>
                <dd>{showList(proposal.conflicts)}</dd>
              </div>
              <div>
                <dt>Разрешения</dt>
                <dd>
                  {proposal.required_permissions === null
                    ? "Неизвестно"
                    : showList(proposal.required_permissions)}
                </dd>
              </div>
              <div>
                <dt>Потенциальная польза</dt>
                <dd>
                  {proposal.potential_benefit === "reuse_observed_operation"
                    ? "Повторное использование операции"
                    : proposal.potential_benefit}
                </dd>
              </div>
            </dl>
            <p>Исходники доказательств</p>
            <ul className="pattern-members">
              {candidate.source_ids.map((id) => (
                <li key={id}>
                  <code>{id}</code>
                </li>
              ))}
            </ul>
          </details>
          <details>
            <summary>Телеметрия и прогнозы</summary>
            <dl className="pattern-facts">
              {(
                [
                  [
                    "Задачи с телеметрией",
                    proposal.economics.tasks_with_telemetry,
                  ],
                  ["Стоимость создания", proposal.economics.creation_cost],
                  ["Токены Builder", proposal.economics.builder_tokens],
                  ["Токены Reviewer", proposal.economics.reviewer_tokens],
                  ["Токены Tester", proposal.economics.tester_tokens],
                  ["Ожидаемая экономия", proposal.economics.estimated_savings],
                  ["Окупаемость", proposal.economics.estimated_break_even],
                  ["Основание расчёта", proposal.economics.basis],
                  [
                    "Расчётная оценка",
                    proposal.economics.estimated === null
                      ? null
                      : proposal.economics.estimated
                        ? "Да"
                        : "Нет",
                  ],
                ] as const
              ).map(([name, value]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{value ?? "Неизвестно"}</dd>
                </div>
              ))}
            </dl>
          </details>
        </>
      )}
    </section>
  );
}

const actions = {
  merge: "Объединить группы",
  split: "Разделить группу",
  exclude: "Исключить скрипты",
} as const;

function DecisionForm({
  group,
  action,
  cancel,
  saved,
}: {
  group: Detail;
  action: Decision["action"];
  cancel: () => void;
  saved: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const ids = data.getAll("script").map(String);
    if (action !== "merge" && ids.length === 0) {
      setError("Выберите исходники.");
      return;
    }
    setPending(true);
    setError("");
    try {
      await decide(group.id, {
        action,
        reason: String(data.get("reason")),
        other_group_id: action === "merge" ? String(data.get("other")) : null,
        script_ids: ids,
      });
      saved();
    } catch (issue) {
      setError(
        issue instanceof ApiError && issue.status === 409
          ? "Группы имеют противоречия или превышают лимит размера."
          : "Решение отклонено. Проверьте проект и выбор исходников.",
      );
    } finally {
      setPending(false);
    }
  }
  return (
    <form
      className="pattern-card pattern-decision"
      aria-label="Подтверждение ручного решения"
      onSubmit={submit}
    >
      <h3>{actions[action]}</h3>
      <fieldset disabled={pending}>
        {action === "merge" ? (
          <label>
            UUID другой группы
            <input name="other" required maxLength={36} />
          </label>
        ) : (
          <fieldset>
            <legend>Исходники</legend>
            {group.scripts.map((item) => (
              <label key={item.id} className="pattern-check">
                <input type="checkbox" name="script" value={item.id} />
                {item.name} · {item.id.slice(0, 8)}
              </label>
            ))}
          </fieldset>
        )}
        <label>
          Причина
          <select name="reason" required defaultValue="">
            <option value="">Выберите причину</option>
            <option value="same_purpose">Общее назначение подтверждено</option>
            <option value="different_rules">Разные правила обработки</option>
            <option value="incorrect_member">Ошибочный участник</option>
            <option value="reviewed_evidence">
              Доказательства проверены вручную
            </option>
          </select>
        </label>
        <div className="pattern-actions">
          <button type="submit" className="button primary">
            Подтвердить
          </button>
          <button type="button" className="button" onClick={cancel}>
            Отмена
          </button>
        </div>
      </fieldset>
      {error && (
        <p className="feedback error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

function Contents({ tab, group }: { tab: Tab; group: Detail }) {
  switch (tab) {
    case "Overview":
      return (
        <div className="pattern-stack">
          <p>
            {group.purpose}. {showList(group.operations)}
          </p>
          <dl className="pattern-facts">
            <div>
              <dt>Код группы</dt>
              <dd>
                <code>{group.id}</code>
              </dd>
            </div>
            <div>
              <dt>Уникальные исходники</dt>
              <dd>{group.unique_sources}</dd>
            </div>
            <div>
              <dt>Минимальный score</dt>
              <dd>{showScore(group.min_similarity)}</dd>
            </div>
            <div>
              <dt>Последний анализ</dt>
              <dd>{showDate(group.analyzed_at)}</dd>
            </div>
          </dl>
          <p>
            Основания ·{" "}
            {showList(
              group.explanation.map((value) => evidenceLabels[value] ?? value),
            )}
          </p>
        </div>
      );
    case "Scripts":
      return <ScriptTab group={group} />;
    case "Similarity":
      return group.pairs.length ? (
        <div className="pattern-pairs">
          {group.pairs.map((pair) => (
            <div key={pair.left_id + pair.right_id}>
              <p className="pattern-muted">
                {pair.left_id.slice(0, 8)} · {pair.right_id.slice(0, 8)}
              </p>
              <PairBreakdown pair={pair} />
            </div>
          ))}
        </div>
      ) : (
        <p>Для сходства нужна пара исходников.</p>
      );
    case "Structure":
      return (
        <div className="pattern-stack">
          {group.scripts.map((item) => (
            <details key={item.id}>
              <summary>
                {item.name} · {item.id.slice(0, 8)}
              </summary>
              <p>
                Глубина {item.depth} · Библиотеки {showList(item.libraries)}
              </p>
              <p>Параметры · {showList(item.parameters)}</p>
              <pre className="skill-pre">
                {JSON.stringify(item.nodes, null, 2)}
              </pre>
            </details>
          ))}
        </div>
      );
    case "Frequency":
      return (
        <dl className="pattern-facts">
          <div>
            <dt>Подтверждённые задачи</dt>
            <dd>{group.task_count}</dd>
          </div>
          <div>
            <dt>Запуски</dt>
            <dd>{group.run_count}</dd>
          </div>
          <div>
            <dt>Агенты</dt>
            <dd>{group.agent_count}</dd>
          </div>
          <div>
            <dt>Даты исходников</dt>
            <dd>
              {showDate(group.first_script_at)} —{" "}
              {showDate(group.last_script_at)}
            </dd>
          </div>
        </dl>
      );
    case "Existing Tools": {
      const tools = group.candidate?.proposal?.related_tools ?? [];
      return tools.length ? (
        <ul className="pattern-members">
          {tools.map((tool) => (
            <li key={tool.id}>
              <strong>
                {tool.name} · {tool.version}
              </strong>
              <p>
                {tool.relation === "reuse"
                  ? "Потенциальное покрытие"
                  : "Возможное расширение"}
              </p>
              <p>
                {tool.reason === "operations_and_schema"
                  ? "Совпадают операции и схема"
                  : "Правила обработки требуют проверки"}
              </p>
              <code>{tool.digest}</code>
              <a href="#skills">Открыть Skills</a>
            </li>
          ))}
        </ul>
      ) : (
        <p>Подходящий инструмент по текущим доказательствам не найден.</p>
      );
    }
    case "Candidate":
      return <CandidatePanel candidate={group.candidate} />;
    case "History":
      return group.history.length ? (
        <ul className="pattern-members">
          {group.history.map((item) => (
            <li key={item.id}>
              <strong>{item.action}</strong>
              <span>{item.reason}</span>
              <time dateTime={item.occurred_at}>
                {showDate(item.occurred_at)}
              </time>
            </li>
          ))}
        </ul>
      ) : (
        <p>Записей пока нет.</p>
      );
  }
}

export function GroupPanel({
  id,
  writable,
  close,
  changed,
}: {
  id: string;
  writable: boolean;
  close: () => void;
  changed: () => void;
}) {
  const { state, reload } = useRemote(
    useCallback((signal) => loadGroup(id, signal), [id]),
  );
  const [tab, setTab] = useState<Tab>("Overview");
  const [action, setAction] = useState<Decision["action"]>();
  return (
    <article className="pattern-card pattern-detail">
      <button type="button" className="button" onClick={close}>
        К списку групп
      </button>
      {state.kind === "loading" && <p role="status">Загружаем группу…</p>}
      {state.kind === "error" && (
        <div className="feedback error" role="alert">
          <p>Группа недоступна.</p>
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          <header className="pattern-section-header">
            <div>
              <h2>{state.value.name}</h2>
              <p className="pattern-muted">
                {state.value.project} · {state.value.algorithm}
              </p>
            </div>
            <span className="pattern-tag">
              {groupStatus[state.value.status]}
            </span>
          </header>
          {writable && (
            <div className="pattern-actions">
              {(Object.keys(actions) as Decision["action"][]).map((value) => (
                <button
                  type="button"
                  className="button"
                  key={value}
                  onClick={() => setAction(value)}
                  disabled={value === "split" && state.value.scripts.length < 2}
                >
                  {actions[value]}
                </button>
              ))}
            </div>
          )}
          {action && (
            <DecisionForm
              key={action}
              group={state.value}
              action={action}
              cancel={() => setAction(undefined)}
              saved={() => {
                setAction(undefined);
                reload();
                changed();
              }}
            />
          )}
          <div
            className="pattern-tabs"
            role="tablist"
            aria-label="Доказательства группы"
          >
            {tabs.map((value, index) => (
              <button
                type="button"
                role="tab"
                key={value}
                id={`pattern-tab-${index}`}
                aria-controls="pattern-panel"
                aria-selected={value === tab}
                tabIndex={value === tab ? 0 : -1}
                onClick={() => setTab(value)}
                onKeyDown={(event) => {
                  const next =
                    event.key === "ArrowRight"
                      ? (index + 1) % tabs.length
                      : event.key === "ArrowLeft"
                        ? (index + tabs.length - 1) % tabs.length
                        : null;
                  if (next === null) return;
                  event.preventDefault();
                  setTab(tabs[next]);
                  document.getElementById(`pattern-tab-${next}`)?.focus();
                }}
              >
                {value}
              </button>
            ))}
          </div>
          <div
            id="pattern-panel"
            role="tabpanel"
            aria-labelledby={`pattern-tab-${tabs.indexOf(tab)}`}
          >
            <Contents key={tab} group={state.value} tab={tab} />
          </div>
        </>
      )}
    </article>
  );
}
