import { useCallback, useState } from "react";
import { analyticsLink } from "./analytics-api";
import type { Profile } from "./api";
import { RequirementFacts } from "./approval-proposal";
import { showDate } from "./patterns-api";
import {
  cancelPipeline,
  loadPipeline,
  type PipelineData,
  type PipelineStatus,
  pipelineLink,
  pipelineStates,
  roleName,
} from "./pipeline-api";
import { PackagePanel, ReviewEntry, Sources } from "./pipeline-inspect";
import { BudgetSummary, showAmount, TokenUsage } from "./pipeline-metrics";
import { useRemote } from "./use-remote";

const tabLabels = {
  overview: "Overview",
  timeline: "Timeline",
  requirements: "Requirements",
  sources: "Source Scripts",
  code: "Generated Code",
  diff: "Diff",
  static: "Static Analysis",
  reviews: "Reviewer Findings",
  usage: "Token Usage",
  budget: "Budget",
  attempts: "Attempts",
  history: "History",
};

type Tab = keyof typeof tabLabels;
const finalStates = new Set([
  "failed",
  "cancelled",
  "needs_revision",
  "requires_reconsideration",
]);
const successfulStages = [
  "awaiting_builder",
  "building",
  "validating",
  "static_analysis",
  "reviewing",
  "awaiting_testing",
] as const;

export { showAmount };

export function Status({ status }: { status: PipelineStatus }) {
  return (
    <span className="pipeline-status" data-status={status}>
      {pipelineStates[status] ?? status}
    </span>
  );
}

function duration(start: string, end: string | null) {
  if (!end) return "В процессе";
  const seconds = Math.max(
    0,
    Math.round((Date.parse(end) - Date.parse(start)) / 1000),
  );
  return seconds < 60
    ? `${seconds} сек.`
    : `${Math.floor(seconds / 60)} мин. ${seconds % 60} сек.`;
}

function Overview({ value }: { value: PipelineData }) {
  const { detail, stages, budget, packages } = value;
  const digest = packages.find(
    (item) => item.id === detail.artifact_id,
  )?.digest;
  return (
    <div className="pattern-stack">
      <dl className="pipeline-stats">
        <div>
          <dt>Одобрено исходников</dt>
          <dd>{detail.source_count}</dd>
        </div>
        <div>
          <dt>Попытки Builder</dt>
          <dd>{detail.attempts}</dd>
        </div>
        <div>
          <dt>Наблюдалось токенов</dt>
          <dd>{showAmount(budget.observed_tokens)}</dd>
        </div>
        <div>
          <dt>Длительность</dt>
          <dd>
            {duration(
              detail.created_at,
              detail.finished_at ?? detail.updated_at,
            )}
          </dd>
        </div>
      </dl>
      <div className="pipeline-section">
        <h3>Этапы разработки</h3>
        <ul className="pipeline-milestones">
          {successfulStages.map((stage) => (
            <li
              key={stage}
              data-reached={stages.some((row) => row.state === stage)}
            >
              {stage === "awaiting_builder"
                ? "Требования получены"
                : pipelineStates[stage]}
            </li>
          ))}
        </ul>
      </div>
      <div className="pipeline-section">
        <h3>Назначенные агенты</h3>
        {detail.assignments.length ? (
          <ul className="pattern-members">
            {detail.assignments.map((agent) => (
              <li key={agent.role}>
                <strong>
                  {roleName[agent.role]} · {agent.name}
                </strong>
                <span>
                  {agent.model ?? "Модель неизвестна"} ·{" "}
                  {agent.online ? "На связи" : "Недоступен"}
                </span>
                <small>
                  {agent.bridge_id} · {showDate(agent.last_heartbeat)}
                </small>
              </li>
            ))}
          </ul>
        ) : (
          <p>Агенты пока не назначены.</p>
        )}
      </div>
      {digest && <p className="pipeline-digest">SHA-256 {digest}</p>}
      {detail.tester_request && (
        <p className="feedback">
          Черновик зафиксирован для Tester. Независимые тесты ожидают запуска.
        </p>
      )}
      {detail.error && (
        <p className="feedback">
          Причина остановки или ожидания · <code>{detail.error}</code>
        </p>
      )}
      {detail.feedback.length > 0 && (
        <div className="pipeline-section">
          <h3>Замечания к разработке</h3>
          <ul>
            {detail.feedback.map((item) => (
              <li key={JSON.stringify(item)}>
                {String(
                  item.description ??
                    item.question ??
                    item.code ??
                    "См. отчёт проверки",
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      <BudgetSummary budget={budget} />
    </div>
  );
}

function Timeline({
  value,
  history,
}: {
  value: PipelineData;
  history: boolean;
}) {
  const rows = value.stages;
  if (!rows.length) return <p>История этапов пока пуста.</p>;
  return (
    <ol className="pipeline-timeline">
      {rows.map((stage, index) => {
        const job = value.attempts.find((row) => row.id === stage.job_id);
        const meter = value.budget.meters.find(
          (row) => row.job_id === stage.job_id,
        );
        const end = rows[index + 1]?.created_at ?? value.detail.finished_at;
        return (
          <li key={stage.id}>
            <article className="pipeline-section">
              <header className="pattern-section-header">
                {stage.state === "queued" && job ? (
                  <strong>Назначен {roleName[job.role]}</strong>
                ) : (
                  <Status status={stage.state} />
                )}
                <time dateTime={stage.created_at}>
                  {showDate(stage.created_at)}
                </time>
              </header>
              {stage.reason && (
                <p>
                  <code>{stage.reason}</code>
                </p>
              )}
              <dl className="pattern-facts">
                <div>
                  <dt>Окончание</dt>
                  <dd>{end ? showDate(end) : "В процессе"}</dd>
                </div>
                <div>
                  <dt>Длительность</dt>
                  <dd>{duration(stage.created_at, end)}</dd>
                </div>
                {job && (
                  <>
                    <div>
                      <dt>Агент</dt>
                      <dd>{job.bridge_name}</dd>
                    </div>
                    <div>
                      <dt>Попытка</dt>
                      <dd>{value.attempts.indexOf(job) + 1}</dd>
                    </div>
                    <div>
                      <dt>Модель</dt>
                      <dd>{meter?.usage?.model ?? "Неизвестно"}</dd>
                    </div>
                    <div>
                      <dt>Токены задания</dt>
                      <dd>{showAmount(meter?.usage?.total_tokens)}</dd>
                    </div>
                  </>
                )}
                {history && job && (
                  <div>
                    <dt>Attempt ID</dt>
                    <dd className="pipeline-digest">{job.attempt_id}</dd>
                  </div>
                )}
              </dl>
            </article>
          </li>
        );
      })}
    </ol>
  );
}

function Attempts({ value }: { value: PipelineData }) {
  if (!value.attempts.length) return <p>Попыток пока нет.</p>;
  return (
    <div className="pipeline-scroll">
      <table className="pipeline-table">
        <thead>
          <tr>
            <th>Попытка</th>
            <th>Bridge</th>
            <th>Статус</th>
            <th>Создано</th>
            <th>Окончание</th>
            <th>Результат</th>
          </tr>
        </thead>
        <tbody>
          {value.attempts.map((job, index) => (
            <tr key={job.id}>
              <th scope="row">
                {index + 1} · {roleName[job.role]}
                <small>{job.attempt_id}</small>
              </th>
              <td>{job.bridge_name}</td>
              <td>{job.status}</td>
              <td>{showDate(job.created_at)}</td>
              <td>
                {job.finished_at ? showDate(job.finished_at) : "В процессе"}
              </td>
              <td>{job.error ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Panel({ tab, value }: { tab: Tab; value: PipelineData }) {
  switch (tab) {
    case "overview":
      return <Overview value={value} />;
    case "timeline":
      return <Timeline value={value} history={false} />;
    case "history":
      return <Timeline value={value} history />;
    case "requirements":
      return (
        <div className="pattern-stack">
          <p>
            Версия требований {value.detail.requirements_revision} ·
            Доказательства {value.detail.evidence_version}
          </p>
          <p className="pipeline-digest">
            SHA-256 {value.detail.evidence_digest}
          </p>
          <RequirementFacts value={value.detail.requirements} />
        </div>
      );
    case "sources":
      return <Sources id={value.detail.id} />;
    case "usage":
      return <TokenUsage budget={value.budget} attempts={value.attempts} />;
    case "budget":
      return <BudgetSummary budget={value.budget} />;
    case "attempts":
      return <Attempts value={value} />;
    case "reviews":
      return value.reviews.length ? (
        <div className="pattern-stack">
          {[...value.reviews].reverse().map((review) => (
            <ReviewEntry key={review.id} value={review} />
          ))}
        </div>
      ) : (
        <p>Отчётов Reviewer пока нет.</p>
      );
    case "code":
    case "diff":
    case "static": {
      const current = value.detail.artifact_id ?? value.packages.at(-1)?.id;
      return current ? (
        <PackagePanel
          key={tab}
          id={value.detail.id}
          packages={value.packages}
          current={current}
          tab={tab}
          reviews={value.reviews}
        />
      ) : (
        <p>Версий черновика пока нет.</p>
      );
    }
  }
}

export function PipelineWorkspace({
  id,
  tab,
  actorRole,
}: {
  id: string;
  tab: string | null;
  actorRole: Profile["role"];
}) {
  const load = useCallback(
    (signal: AbortSignal) => loadPipeline(id, signal),
    [id],
  );
  const { state, reload } = useRemote(load);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const activeTab =
    tab && Object.hasOwn(tabLabels, tab) ? (tab as Tab) : "overview";
  async function cancel() {
    setBusy(true);
    setError(false);
    try {
      await cancelPipeline(id);
      setConfirm(false);
      reload();
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="content patterns pipeline" id="build-pipeline">
      <header className="pipeline-breadcrumb">
        <a href="#build-pipeline">Build Pipeline</a>
        {state.kind === "ready" && (
          <span> / {state.value.detail.project_slug}</span>
        )}
      </header>
      {state.kind === "loading" && (
        <p role="status" className="feedback">
          Загружаем карточку…
        </p>
      )}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          <p>Не удалось загрузить карточку разработки.</p>
          <button className="button" type="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          <header className="page-heading pipeline-heading">
            <div>
              <h1>{state.value.detail.title}</h1>
              <p className="pattern-muted">{state.value.detail.purpose}</p>
            </div>
            <div className="pattern-actions">
              <span className="pipeline-pill">Синтетический контур</span>
              <Status status={state.value.detail.status} />
            </div>
          </header>
          <div className="pattern-actions pipeline-controls">
            <a
              className="button"
              href={analyticsLink("Build Costs", {
                pipeline_id: id,
                synthetic: "true",
              })}
            >
              Затраты разработки
            </a>
            <a
              className="button"
              href={`#approvals?candidate=${encodeURIComponent(state.value.detail.proposal_id)}`}
            >
              {actorRole !== "viewer" &&
              finalStates.has(state.value.detail.status)
                ? "Запросить доработку в Approvals"
                : "Открыть в Approvals"}
            </a>
            {actorRole === "admin" && (
              <a className="button" href="#ai-agents">
                AI Agents
              </a>
            )}
            <button className="button" type="button" onClick={reload}>
              Обновить
            </button>
            {actorRole !== "viewer" &&
              !finalStates.has(state.value.detail.status) && (
                <button
                  className="button"
                  type="button"
                  onClick={() => setConfirm(true)}
                >
                  Отменить разработку
                </button>
              )}
          </div>
          {confirm && (
            <section className="feedback" aria-label="Подтверждение отмены">
              <p>
                Отменить активную разработку и отозвать передачу по этому
                запросу?
              </p>
              <div className="pattern-actions">
                <button
                  className="button primary"
                  type="button"
                  disabled={busy}
                  onClick={() => void cancel()}
                >
                  Подтвердить отмену
                </button>
                <button
                  className="button"
                  type="button"
                  disabled={busy}
                  onClick={() => setConfirm(false)}
                >
                  Продолжить разработку
                </button>
              </div>
            </section>
          )}
          {error && (
            <p role="alert" className="feedback error">
              Не удалось отменить разработку.
            </p>
          )}
          <article className="pattern-card pipeline-workspace">
            <nav className="pipeline-tabs" aria-label="Разделы разработки">
              {Object.entries(tabLabels).map(([key, title]) => (
                <a
                  key={key}
                  href={pipelineLink(id, key)}
                  aria-current={activeTab === key ? "page" : undefined}
                >
                  {title}
                </a>
              ))}
            </nav>
            <section
              className="pipeline-panel"
              aria-label={tabLabels[activeTab]}
            >
              <Panel tab={activeTab} value={state.value} />
            </section>
          </article>
        </>
      )}
    </main>
  );
}
