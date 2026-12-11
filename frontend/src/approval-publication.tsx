import { type FormEvent, useCallback, useState } from "react";
import { analyticsLink } from "./analytics-api";
import { ApiError } from "./api";
import {
  ApprovalHistory,
  Economics,
  Facts,
  ProposalSources,
  RequirementFacts,
  RequirementFields,
  requirementsFrom,
} from "./approval-proposal";
import {
  decidePublication,
  loadApproval,
  loadPublicationPackage,
  type Publication,
  type PublicationAction,
  type PublicationPackage,
  publicationLabels,
} from "./approvals-api";
import { showDate } from "./patterns-api";
import { PythonCode } from "./scripts";
import { loadTestRun, testingLink } from "./testing-api";
import { ObservedUsage, RunFacts } from "./testing-detail";
import { CodeDiff } from "./ui";
import { useRemote } from "./use-remote";

const pages = [
  "Overview",
  "Source Scripts",
  "Source Code",
  "Diff",
  "Parameters",
  "Tests",
  "Security",
  "Playground",
  "Economics",
  "Build History",
  "Approval History",
] as const;
type Page = (typeof pages)[number];

const checks: Record<string, string> = {
  publication_gate_unavailable: "Технический шлюз публикации ещё недоступен",
  exact_version: "Точная активная версия черновика",
  package_integrity: "Целостность пакета",
  requirements_approved: "Утверждённые требования",
  current_evidence: "Актуальность доказательств",
  permissions_match: "Совпадение разрешений",
  independent_review: "Независимое ревью",
  mandatory_tests: "Обязательные тесты",
  security_review: "Проверка безопасности",
  dependency_review: "Проверка зависимостей",
  safe_runtime: "Безопасная среда исполнения",
  no_blocking_findings: "Отсутствие блокирующих замечаний",
  live_approval: "Действующее одобрение и источники",
  manifest_validation: "Проверка манифеста",
  verified_oracles: "Подтверждённые эталоны",
};

export function PublicationCard({
  value,
  open,
}: {
  value: Publication;
  open: () => void;
}) {
  return (
    <button type="button" className="pattern-card approval-card" onClick={open}>
      <span className="pattern-group-heading">
        <strong>{value.name}</strong>
        <span className="pattern-tag">
          {publicationLabels[value.status] ?? value.status}
        </span>
      </span>
      <span className="pattern-muted">
        {value.project_slug} · версия {value.version}
      </span>
      {value.blockers.length > 0 && <span>Публикация заблокирована</span>}
    </button>
  );
}

const packagePages = new Set<Page>([
  "Source Code",
  "Diff",
  "Tests",
  "Parameters",
  "Security",
]);

function PackageContents({
  data,
  tab,
}: {
  data: PublicationPackage;
  tab: Page;
}) {
  switch (tab) {
    case "Source Code":
      return <PythonCode source={data.source} />;
    case "Diff":
      if (!data.previous_version) return <p>Предыдущей версии пакета нет.</p>;
      return (
        <section className="pattern-stack">
          <p>Предыдущая версия {data.previous_version}</p>
          {data.diff.length ? (
            <CodeDiff lines={data.diff} />
          ) : (
            <p>Изменений в доступном сравнении нет.</p>
          )}
          {data.diff_truncated && <p>Показана ограниченная часть сравнения.</p>}
        </section>
      );
    case "Tests":
      return (
        <section className="pattern-stack">
          <p>Независимые тесты ещё не запускались.</p>
          {data.test_files.length > 0 && (
            <ul>
              {data.test_files.map((file) => (
                <li key={file}>
                  <code>{file}</code>
                </li>
              ))}
            </ul>
          )}
        </section>
      );
    case "Parameters":
      return (
        <section className="pattern-stack">
          <h3>Входные параметры</h3>
          <pre className="skill-pre">
            {JSON.stringify(data.manifest.input_schema, null, 2)}
          </pre>
          <h3>Выход</h3>
          <pre className="skill-pre">
            {JSON.stringify(data.manifest.output_schema, null, 2)}
          </pre>
          <Facts
            values={[
              ["Обработка null", data.manifest.null_policy],
              ["Валюта", data.manifest.currency],
              ["Округление", data.manifest.rounding],
              [
                "Единицы",
                Object.entries(data.manifest.units)
                  .map(([field, value]) => `${field} · ${value}`)
                  .join(", ") || null,
              ],
            ]}
          />
          {data.manifest.limitations.length > 0 && (
            <ul>
              {data.manifest.limitations.map((value) => (
                <li key={value}>{value}</li>
              ))}
            </ul>
          )}
        </section>
      );
    case "Security":
      return (
        <section className="pattern-stack">
          <h3>Заявленные разрешения и зависимости</h3>
          <Facts
            values={[
              [
                "Разрешения",
                data.manifest.required_permissions.join(", ") || "Не запрошены",
              ],
            ]}
          />
          {data.manifest.dependencies.length ? (
            <ul>
              {data.manifest.dependencies.map((item) => (
                <li key={item.name}>
                  {item.name} · {item.version} · Назначение требует
                  подтверждения
                </li>
              ))}
            </ul>
          ) : (
            <p>Внешние зависимости не заявлены.</p>
          )}
        </section>
      );
    default:
      return null;
  }
}

function PackageTab({ id, tab }: { id: string; tab: Page }) {
  const { state } = useRemote(
    useCallback((signal) => loadPublicationPackage(id, signal), [id]),
  );
  if (state.kind === "loading") return <p role="status">Загружаем пакет…</p>;
  if (state.kind === "error")
    return (
      <p className="feedback error" role="alert">
        Пакет недоступен для этой карточки.
      </p>
    );
  return <PackageContents data={state.value} tab={tab} />;
}

function LinkedProposal({ id, tab }: { id: string; tab: Page }) {
  const { state } = useRemote(
    useCallback((signal) => loadApproval(id, signal), [id]),
  );
  if (state.kind === "loading")
    return <p role="status">Загружаем предложение…</p>;
  if (state.kind === "error")
    return (
      <p className="feedback error" role="alert">
        Предложение недоступно.
      </p>
    );
  if (tab === "Economics")
    return <Economics value={state.value.candidate?.proposal?.economics} />;
  return <ProposalSources proposal={state.value} />;
}

function GateChecks({ value }: { value: Publication }) {
  return (
    <Facts
      values={Object.entries(value.checks).map(([name, passed]) => [
        checks[name] ?? name,
        passed === null ? null : passed ? "Подтверждено" : "Требуется",
      ])}
    />
  );
}

function PublicationTests({ run }: { run: string }) {
  const { state } = useRemote(
    useCallback((signal) => loadTestRun(run, signal), [run]),
  );
  if (state.kind === "loading")
    return <p role="status">Загружаем отчёт Harness…</p>;
  if (state.kind === "error")
    return <p role="alert">Отчёт Harness недоступен.</p>;
  return (
    <section className="pattern-stack">
      <RunFacts value={state.value} />
      <a href={testingLink(state.value.suite_id)}>Открыть отчёт в Testing</a>
    </section>
  );
}

function PublicationForm({
  value,
  action,
  saved,
  cancel,
}: {
  value: Publication;
  action: PublicationAction;
  saved: () => void;
  cancel: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || conflict) return;
    const values = new FormData(event.currentTarget);
    setPending(true);
    setError("");
    try {
      await decidePublication(
        value,
        action,
        String(values.get("reason")),
        String(values.get("comment") ?? "").trim() || null,
        key,
        action === "request_revision" ? requirementsFrom(values) : null,
      );
      saved();
    } catch (issue) {
      if (issue instanceof ApiError && issue.status === 409) {
        setConflict(true);
        setError(
          issue.code === "publication_blocked"
            ? "Публикация заблокирована техническим шлюзом."
            : "Решение заблокировано. Откройте актуальную карточку.",
        );
      } else setError("Не удалось сохранить решение.");
    } finally {
      setPending(false);
    }
  }
  return (
    <form
      className="pattern-card pattern-stack approval-form"
      aria-label="Решение по версии"
      onSubmit={submit}
    >
      <fieldset className="pattern-stack" disabled={pending || conflict}>
        <legend>
          {action === "publish"
            ? "Одобрить публикацию точной версии"
            : action === "reject"
              ? "Отклонить версию"
              : "Запросить доработку версии"}
        </legend>
        <label>
          Причина
          <select name="reason" required defaultValue="">
            <option value="">Выберите причину</option>
            {action === "publish" && (
              <option value="reviewed">Проверки и пакет приняты</option>
            )}
            <option value="requirements_change">
              Требования нужно уточнить
            </option>
            <option value="different_rules">Разные бизнес-правила</option>
            <option value="insufficient_evidence">Недостаточно данных</option>
            <option value="other">Другая причина</option>
          </select>
        </label>
        <label>
          Комментарий
          <textarea name="comment" rows={3} maxLength={1000} />
        </label>
        {action === "request_revision" && (
          <RequirementFields
            value={value.approved_requirements ?? null}
            confirm={false}
          />
        )}
        <button type="submit" className="button primary">
          {pending ? "Сохраняем…" : "Подтвердить решение"}
        </button>
      </fieldset>
      {error && (
        <p className="feedback error" role="alert">
          {error}
        </p>
      )}
      <button
        className="button"
        type="button"
        onClick={cancel}
        disabled={pending}
      >
        Отмена
      </button>
    </form>
  );
}

export function PublicationDetail({
  value,
  writable,
  saved,
}: {
  value: Publication | null;
  writable: boolean;
  saved: () => void;
}) {
  const [tab, select] = useState<Page>("Overview");
  const [action, setAction] = useState<PublicationAction>();
  return (
    <article className="pattern-card pattern-stack approval-detail">
      <header className="pattern-section-header">
        <div>
          <h2>{value?.name ?? "Готовый инструмент"}</h2>
          {value && (
            <p className="pattern-muted">
              {value.project_slug} · {value.tool_id} · {value.version}
            </p>
          )}
        </div>
        {value && (
          <span className="pattern-tag">
            {publicationLabels[value.status] ?? value.status}
          </span>
        )}
      </header>
      <nav className="pattern-tabs" aria-label="Детали версии">
        {pages.map((item) => (
          <button
            type="button"
            className="button"
            aria-pressed={tab === item}
            key={item}
            onClick={() => select(item)}
          >
            {item}
          </button>
        ))}
      </nav>
      {!value ? (
        <p className="feedback">
          Пакет ещё не создан. Запрос ожидает подключения Builder.
        </p>
      ) : (
        <>
          {tab === "Overview" && (
            <section className="pattern-stack">
              <Facts
                values={[
                  ["Идентификатор версии", value.version_id],
                  ["Дайджест пакета", value.package_digest],
                  ["Версия требований", value.requirements_revision],
                  ["Версия доказательств", value.evidence_version],
                ]}
              />
              {value.blockers.length > 0 && (
                <section className="feedback">
                  <h3>Публикация заблокирована</h3>
                  <ul>
                    {value.blockers.map((item) => (
                      <li key={item}>{checks[item] ?? item}</li>
                    ))}
                  </ul>
                </section>
              )}
            </section>
          )}
          {(tab === "Source Scripts" ||
            (tab === "Economics" && !value.pipeline_id)) && (
            <LinkedProposal id={value.proposal_id} tab={tab} />
          )}
          {tab === "Economics" && value.pipeline_id && (
            <section className="pattern-stack">
              <ObservedUsage pipeline={value.pipeline_id} />
              <a
                href={analyticsLink("Build Costs", {
                  pipeline_id: value.pipeline_id,
                  synthetic: "true",
                })}
              >
                Подробный расход разработки
              </a>
            </section>
          )}
          {tab === "Parameters" && value.approved_requirements && (
            <section>
              <h3>Утверждённые требования пакета</h3>
              <RequirementFacts value={value.approved_requirements} />
            </section>
          )}
          {tab === "Security" && <GateChecks value={value} />}
          {tab === "Tests" && value.test_run_id && (
            <PublicationTests run={value.test_run_id} />
          )}
          {packagePages.has(tab) &&
            !(tab === "Tests" && value.test_run_id) &&
            (writable ? (
              <PackageTab id={value.id} tab={tab} />
            ) : (
              <p>Доступ к пакету требуется запросить у администратора.</p>
            ))}
          {tab === "Playground" && (
            <p className="feedback">
              Playground заблокирован. Безопасная среда для нового кода
              недоступна.
            </p>
          )}
          {tab === "Build History" && (
            <Facts
              values={[
                [
                  "Черновик поставлен на рассмотрение",
                  showDate(value.created_at),
                ],
                [
                  "Состояние",
                  publicationLabels[value.status] ?? value.development_status,
                ],
                ["Расход разработки", null],
              ]}
            />
          )}
          {tab === "Approval History" && (
            <ApprovalHistory history={value.history} />
          )}
          {tab === "Build History" && value.revision && (
            <p>
              Доработка ожидает Builder · требования версии{" "}
              {value.revision.requirements_revision}
            </p>
          )}
          {writable && value.status === "pending" && (
            <div className="pattern-actions">
              <button
                type="button"
                className="button"
                disabled={value.blockers.length > 0}
                title={
                  value.blockers.length
                    ? "Не пройдены обязательные проверки"
                    : undefined
                }
                onClick={() => setAction("publish")}
              >
                Опубликовать
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setAction("request_revision")}
              >
                На доработку
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setAction("reject")}
              >
                Отклонить версию
              </button>
            </div>
          )}
          {action && (
            <PublicationForm
              key={action}
              value={value}
              action={action}
              saved={() => {
                setAction(undefined);
                saved();
              }}
              cancel={() => setAction(undefined)}
            />
          )}
        </>
      )}
    </article>
  );
}
