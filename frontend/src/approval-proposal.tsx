import { type FormEvent, useCallback, useState } from "react";
import { ApiError } from "./api";
import {
  type Approval,
  type ApprovalDecision,
  decideApproval,
  evidenceLabels,
  type ProposalAction,
  proposalLabels,
  type Requirements,
  requirementLabels,
} from "./approvals-api";
import {
  type Candidate,
  loadGroup,
  loadSource,
  showDate,
} from "./patterns-api";
import { ScriptTab } from "./patterns-detail";
import { pipelineLink, startPipeline } from "./pipeline-api";
import { PythonCode } from "./scripts";
import { useRemote } from "./use-remote";
import "./patterns.css";
import "./approvals.css";

const unknown = "Неизвестно";
const actions: Record<ProposalAction, string> = {
  approve: "Одобрить создание",
  reject: "Отклонить",
  defer: "Отложить",
  request_changes: "Запросить доработку",
  restore: "Вернуть к рассмотрению",
  merge: "Объединить предложения",
};
const reasons = {
  reviewed: "Доказательства рассмотрены",
  different_rules: "Разные бизнес-правила",
  insufficient_evidence: "Недостаточно данных",
  existing_tool: "Есть подходящий инструмент",
  later: "Вернуться позднее",
  requirements_change: "Требования нужно уточнить",
  same_purpose: "Общее назначение",
  new_evidence: "Новые доказательства",
  other: "Другая причина",
};
const showList = (values: string[]) =>
  values.length ? values.join(", ") : unknown;

function StartSyntheticPipeline({ id }: { id: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!new FormData(event.currentTarget).has("consent")) return;
    setBusy(true);
    setError("");
    try {
      const pipeline = await startPipeline(id);
      location.hash = pipelineLink(pipeline.id);
    } catch (issue) {
      setError(issue instanceof ApiError ? issue.code : "Запрос не выполнен");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="pattern-stack feedback" onSubmit={submit}>
      <label className="approval-check">
        <input type="checkbox" name="consent" required />
        Разрешаю передать утверждённые синтетические исходники в тестовый Hermes
      </label>
      <div>
        <button className="button primary" type="submit" disabled={busy}>
          Начать синтетическую разработку
        </button>
      </div>
      {error && (
        <p role="alert" className="feedback error">
          Разработка не началась · {error}
        </p>
      )}
    </form>
  );
}

export function Facts({
  values,
}: {
  values: [string, string | number | null][];
}) {
  return (
    <dl className="pattern-facts">
      {values.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value ?? unknown}</dd>
        </div>
      ))}
    </dl>
  );
}

export function ProposalCard({
  proposal,
  open,
}: {
  proposal: Approval;
  open: () => void;
}) {
  const value = proposal.candidate?.proposal;
  return (
    <button type="button" className="pattern-card approval-card" onClick={open}>
      <span className="pattern-group-heading">
        <strong>{value?.name ?? "Предложение по инструменту"}</strong>
        <span className="pattern-tag">{proposalLabels[proposal.status]}</span>
      </span>
      <span className="pattern-muted">
        {proposal.project_slug} · {value?.category ?? unknown}
      </span>
      <span>{value?.purpose ?? "Доказательства недоступны"}</span>
      <span className="pattern-group-facts">
        <span>Скрипты {proposal.candidate?.source_ids.length ?? unknown}</span>
        <span>Задачи {proposal.candidate?.task_count ?? unknown}</span>
        <span>Агенты {value?.agent_count ?? unknown}</span>
        <span>
          Окно наблюдений{" "}
          {value ? `${value.observed_window_days} дн.` : unknown}
        </span>
      </span>
      <span className="pattern-muted">
        Доказательства · {evidenceLabels[proposal.evidence_status]} · Сложность{" "}
        {value?.complexity ?? unknown}
      </span>
      <span className="pattern-muted">
        Стоимость · {value?.economics.creation_cost ?? unknown} · Экономия ·{" "}
        {value?.economics.estimated_savings ?? unknown}
      </span>
    </button>
  );
}

function SingleSource({ id }: { id: string }) {
  const { state } = useRemote(
    useCallback((signal) => loadSource(id, signal), [id]),
  );
  if (state.kind === "loading") return <p role="status">Загружаем исходник…</p>;
  if (state.kind === "error")
    return (
      <p className="feedback error" role="alert">
        Исходник недоступен.
      </p>
    );
  return <PythonCode source={state.value.code} />;
}

export function ProposalSources({ proposal }: { proposal: Approval }) {
  const id = proposal.group_id;
  const { state } = useRemote(
    useCallback(
      (signal) => (id ? loadGroup(id, signal) : Promise.resolve(null)),
      [id],
    ),
  );
  if (state.kind === "loading")
    return <p role="status">Загружаем доказательства…</p>;
  if (state.kind === "error" || !state.value)
    return <p className="feedback">Действующие исходники недоступны.</p>;
  const group = state.value;
  return (
    <section className="pattern-stack">
      <Facts
        values={[
          ["Сгенерированные скрипты", group.script_count],
          ["Отдельные наблюдавшиеся задачи", group.task_count],
          ["Заявленные исполнения", group.run_count],
          ["Независимо проверенные результаты", null],
          ["Причины группировки", showList(group.explanation)],
          ["Смысловые различия", showList(group.conflicts)],
        ]}
      />
      {group.scripts.length === 1 ? (
        <SingleSource id={group.scripts[0].id} />
      ) : (
        <ScriptTab group={group} />
      )}
    </section>
  );
}

export function Economics({
  value,
}: {
  value?: NonNullable<Candidate["proposal"]>["economics"];
}) {
  return (
    <Facts
      values={[
        ["Наблюдавшиеся токены", value?.observed_model_tokens ?? null],
        ["Задачи с телеметрией", value?.tasks_with_telemetry ?? null],
        ["Токены Builder", value?.builder_tokens ?? null],
        ["Токены Reviewer", value?.reviewer_tokens ?? null],
        ["Токены Tester", value?.tester_tokens ?? null],
        ["Стоимость создания", value?.creation_cost ?? null],
        ["Предполагаемая экономия", value?.estimated_savings ?? null],
        ["Точка окупаемости", value?.estimated_break_even ?? null],
        ["Основание оценки", value?.basis ?? null],
      ]}
    />
  );
}

export function ApprovalHistory({
  history,
}: {
  history: ApprovalDecision[] | null;
}) {
  if (!history?.length) return <p>Решений пока нет.</p>;
  return (
    <ol className="pattern-members">
      {history.map((item) => (
        <li key={item.id}>
          <strong>
            {actions[item.action as ProposalAction] ?? item.action}
          </strong>
          <span>
            {proposalLabels[item.previous_status] ?? item.previous_status} →{" "}
            {proposalLabels[item.new_status] ?? item.new_status}
          </span>
          <span>
            {reasons[item.reason as keyof typeof reasons] ?? item.reason}
          </span>
          {item.comment && <span>{item.comment}</span>}
          <span>
            {item.actor_role} · доказательства {item.evidence_version} ·{" "}
            {showDate(item.created_at)}
          </span>
        </li>
      ))}
    </ol>
  );
}

export function RequirementFields({
  value,
  confirm,
}: {
  value: Requirements | null;
  confirm: boolean;
}) {
  return (
    <fieldset className="approval-fields">
      <legend>Требования к инструменту</legend>
      {Object.entries(requirementLabels).map(([field, label]) => (
        <label key={field}>
          {label}
          <textarea
            name={field}
            rows={2}
            maxLength={400}
            defaultValue={
              value?.[field as keyof typeof requirementLabels] ?? ""
            }
          />
        </label>
      ))}
      {confirm && (
        <label className="approval-check">
          <input type="checkbox" name="rules_reviewed" required />Я проверил
          бизнес-правила в исходниках и требованиях
        </label>
      )}
    </fieldset>
  );
}

export function RequirementFacts({ value }: { value: Requirements }) {
  return (
    <Facts
      values={[
        ...Object.entries(requirementLabels).map(
          ([field, label]): [string, string | null] => [
            label,
            value[field as keyof typeof requirementLabels] ?? null,
          ],
        ),
        ...(value.operator_comment
          ? [
              ["Комментарий к требованиям", value.operator_comment] as [
                string,
                string,
              ],
            ]
          : []),
      ]}
    />
  );
}

export function requirementsFrom(form: FormData): Requirements {
  const data: Requirements = { rules_reviewed: form.has("rules_reviewed") };
  for (const field of Object.keys(
    requirementLabels,
  ) as (keyof typeof requirementLabels)[]) {
    data[field] = String(form.get(field) ?? "").trim() || null;
  }
  return data;
}

function ActionForm({
  proposal,
  action,
  saved,
  reload,
  close,
}: {
  proposal: Approval;
  action: ProposalAction;
  saved: () => void;
  reload: () => void;
  close: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [key, setKey] = useState(() => crypto.randomUUID());
  const include = action === "approve" || action === "request_changes";
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || conflict) return;
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await decideApproval(
        proposal,
        action,
        String(data.get("reason")),
        String(data.get("comment") ?? "").trim() || null,
        include ? requirementsFrom(data) : null,
        key,
        action === "merge" ? String(data.get("target")).trim() : undefined,
      );
      saved();
    } catch (issue) {
      if (issue instanceof ApiError && issue.status === 409) {
        setConflict(true);
        setError(
          "Решение заблокировано. Проверьте актуальные доказательства и состояние карточки.",
        );
      } else {
        if (issue instanceof ApiError) setKey(crypto.randomUUID());
        setError("Не удалось сохранить решение. Проверьте введённые данные.");
      }
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="pattern-card pattern-stack approval-form"
      aria-label="Решение по предложению"
      onSubmit={submit}
    >
      <h3>{actions[action]}</h3>
      <fieldset disabled={busy || conflict} className="pattern-stack">
        <label>
          Причина
          <select name="reason" required defaultValue="">
            <option value="">Выберите причину</option>
            {Object.entries(reasons).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Комментарий
          <textarea name="comment" rows={3} maxLength={1000} />
        </label>
        {include && (
          <RequirementFields
            value={proposal.requirements}
            confirm={action === "approve"}
          />
        )}
        {action === "merge" && (
          <label>
            UUID целевого предложения
            <input name="target" maxLength={36} required />
          </label>
        )}
        <button type="submit" className="button primary">
          {busy ? "Сохраняем…" : "Подтвердить решение"}
        </button>
      </fieldset>
      {error && (
        <p className="feedback error" role="alert">
          {error}
        </p>
      )}
      <div className="pattern-actions">
        {conflict && (
          <button className="button" type="button" onClick={reload}>
            Обновить карточку
          </button>
        )}
        <button
          className="button"
          type="button"
          disabled={busy}
          onClick={close}
        >
          Отмена
        </button>
      </div>
    </form>
  );
}

export function ProposalDetail({
  proposal,
  writable,
  saved,
  reload,
}: {
  proposal: Approval;
  writable: boolean;
  saved: () => void;
  reload: () => void;
}) {
  const [action, setAction] = useState<ProposalAction>();
  const [tab, setTab] = useState("Overview");
  const value = proposal.candidate?.proposal;
  const fresh =
    proposal.evidence_status !== "stale" &&
    proposal.candidate?.status !== "existing_tool";
  const canDecide = ["pending", "changes_requested"].includes(proposal.status);
  const available: ProposalAction[] = [];
  if (canDecide) {
    if (
      fresh &&
      !value?.conflicts.length &&
      (!proposal.approval_mode || proposal.approval_mode === "manual")
    ) {
      available.push("approve");
    }
    available.push("reject", "defer", "request_changes");
    if (fresh) available.push("merge");
  } else if (proposal.status === "approved") {
    available.push("request_changes");
    if (proposal.build?.requires_reconsideration) available.push("restore");
  } else if (["rejected", "deferred"].includes(proposal.status)) {
    available.push("restore");
  }
  return (
    <article className="pattern-card pattern-stack approval-detail">
      <header className="pattern-section-header">
        <div>
          <h2>{value?.name ?? "Предложение по инструменту"}</h2>
          <p className="pattern-muted">
            {proposal.project_slug} · {proposal.id}
          </p>
        </div>
        <span className="pattern-tag">{proposalLabels[proposal.status]}</span>
      </header>
      {proposal.build?.requires_reconsideration && (
        <p className="feedback">Запрос требует повторного рассмотрения.</p>
      )}
      {proposal.status === "approved" &&
        proposal.build?.status === "awaiting_builder" && (
          <p>Запрос ожидает подключения Builder.</p>
        )}
      {writable &&
        proposal.status === "approved" &&
        proposal.build?.status === "awaiting_builder" &&
        !proposal.build.requires_reconsideration &&
        proposal.project_slug.startsWith("synthetic-") && (
          <StartSyntheticPipeline id={proposal.build.id} />
        )}
      {proposal.evidence_status === "stale" && (
        <p className="feedback">
          Доказательства устарели. Запустите анализ повторно.
        </p>
      )}
      {proposal.approval_mode === "observation" && (
        <p className="feedback">
          Проект в режиме наблюдения. Одобрение разработки недоступно.
        </p>
      )}
      {proposal.status === "changes_requested" && proposal.revision && (
        <p>
          Доработка ожидает Builder · требования версии{" "}
          {proposal.revision.requirements_revision}
        </p>
      )}
      {writable && (
        <div className="pattern-actions">
          {available.map((item) => (
            <button
              className="button"
              type="button"
              key={item}
              onClick={() => setAction(item)}
            >
              {actions[item]}
            </button>
          ))}
        </div>
      )}
      {action && (
        <ActionForm
          key={action}
          proposal={proposal}
          action={action}
          saved={() => {
            setAction(undefined);
            saved();
          }}
          reload={() => {
            setAction(undefined);
            reload();
          }}
          close={() => setAction(undefined)}
        />
      )}
      <nav className="pattern-tabs" aria-label="Детали предложения">
        {["Overview", "Source Scripts", "Economics", "Approval History"].map(
          (item) => (
            <button
              type="button"
              className="button"
              aria-pressed={tab === item}
              key={item}
              onClick={() => setTab(item)}
            >
              {item}
            </button>
          ),
        )}
      </nav>
      {tab === "Overview" && (
        <section className="pattern-stack">
          {value && (
            <>
              <p>{value.purpose}</p>
              <p>{value.justification}</p>
              <Facts
                values={[
                  ["Категория", value.category],
                  [
                    "Частота",
                    `${proposal.candidate?.task_count ?? unknown} задач за ${value.observed_window_days} дн.`,
                  ],
                  ["Задачи", showList(value.supported_tasks)],
                  ["Параметры", showList(value.parameters)],
                  ["Результат", value.proposed_output],
                  [
                    "Разрешения",
                    value.required_permissions &&
                      showList(value.required_permissions),
                  ],
                  ["Сложность", value.complexity],
                  ["Смысловые различия", showList(value.conflicts)],
                ]}
              />
              <p>{value.generalization_reason}</p>
              <ul>
                {[...value.examples, ...value.limitations].map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
              <h3>Инструменты Registry</h3>
              {value.related_tools.length ? (
                <ul>
                  {value.related_tools.map((tool) => (
                    <li key={tool.id}>
                      {tool.name} · {tool.version} ·{" "}
                      {tool.relation === "reuse"
                        ? "Потенциальное покрытие"
                        : "Возможное расширение"}
                    </li>
                  ))}
                </ul>
              ) : (
                <p>
                  Подходящий инструмент по текущим доказательствам не найден.
                </p>
              )}
            </>
          )}
          <p className="feedback">
            Одинаковая структура не гарантирует совпадения бизнес-правил.
            Проверьте фиксированные условия, валюты, округление и обработку
            пустых значений.
          </p>
          {proposal.requirements && (
            <RequirementFacts value={proposal.requirements} />
          )}
        </section>
      )}
      {tab === "Source Scripts" && <ProposalSources proposal={proposal} />}
      {tab === "Economics" && <Economics value={value?.economics} />}
      {tab === "Approval History" && (
        <ApprovalHistory history={proposal.history} />
      )}
    </article>
  );
}
