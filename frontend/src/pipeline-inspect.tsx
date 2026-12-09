import { useCallback, useState } from "react";
import { showDate } from "./patterns-api";
import {
  loadPipelinePackage,
  loadPipelineSources,
  type PipelinePackage,
  type PipelineReview,
} from "./pipeline-api";
import { PythonCode } from "./scripts";
import { useRemote } from "./use-remote";

function FileText({ path, value }: { path: string; value: string }) {
  return path.endsWith(".py") ? (
    <PythonCode source={value} />
  ) : (
    <pre className="script-code">
      <code>{value}</code>
    </pre>
  );
}

function CodePair({
  name,
  current,
  previous,
}: {
  name: string;
  current: string;
  previous?: string;
}) {
  if (previous === undefined) return <FileText path={name} value={current} />;
  return (
    <div className="pipeline-pair">
      <section>
        <h3>Версия для сравнения</h3>
        <FileText path={name} value={previous} />
      </section>
      <section>
        <h3>Выбранная версия</h3>
        <FileText path={name} value={current} />
      </section>
    </div>
  );
}

export function Sources({ id }: { id: string }) {
  const load = useCallback(
    (signal: AbortSignal) => loadPipelineSources(id, signal),
    [id],
  );
  const { state, reload } = useRemote(load);
  if (state.kind === "loading")
    return <p role="status">Загружаем допустимые исходники…</p>;
  if (state.kind === "error")
    return (
      <div role="alert" className="feedback error">
        <p>
          Исходники недоступны. Проверьте актуальность одобрения и разрешения на
          передачу.
        </p>
        <button className="button" type="button" onClick={reload}>
          Повторить
        </button>
      </div>
    );
  if (!state.value.length) return <p>Доступных исходников пока нет.</p>;
  return (
    <div className="pattern-stack">
      <p className="pattern-muted">
        Очищенные копии для Bridge. SHA-256 относится к записи Collector.
      </p>
      {state.value.map((source, index) => (
        <details
          className="pipeline-section"
          key={source.source_id}
          open={index === 0}
        >
          <summary>Исходник {index + 1}</summary>
          <p className="pipeline-digest">{source.source_sha256}</p>
          <PythonCode source={source.python} />
        </details>
      ))}
    </div>
  );
}

export function PackagePanel({
  id,
  packages,
  current,
  tab,
  reviews,
}: {
  id: string;
  packages: PipelinePackage[];
  current: string;
  tab: "code" | "diff" | "static";
  reviews: PipelineReview[];
}) {
  const [picked, setPicked] = useState(current);
  const [against, setAgainst] = useState(
    () => packages.filter((item) => item.id !== current).at(-1)?.id ?? "",
  );
  const compare = tab === "diff" && against !== picked ? against : "";
  const load = useCallback(
    (signal: AbortSignal) => loadPipelinePackage(id, picked, compare, signal),
    [id, picked, compare],
  );
  const { state, reload } = useRemote(load);
  const [choice, setChoice] = useState("main.py");
  const latestReview = reviews
    .filter((row) => row.artifact_id === picked)
    .at(-1);
  const previousReview = compare
    ? reviews.filter((row) => row.artifact_id === compare).at(-1)
    : undefined;
  return (
    <section className="pattern-stack">
      <div className="pattern-main-filters">
        <label>
          Версия черновика
          <select
            aria-label="Версия черновика"
            value={picked}
            onChange={(event) => setPicked(event.target.value)}
          >
            {[...packages].reverse().map((item) => (
              <option key={item.id} value={item.id}>
                {item.version} · {item.digest.slice(0, 12)}
              </option>
            ))}
          </select>
        </label>
        {tab === "diff" && (
          <label>
            Сравнить с
            <select
              value={against}
              onChange={(event) => setAgainst(event.target.value)}
            >
              <option value="">Выберите версию</option>
              {[...packages]
                .reverse()
                .filter((item) => item.id !== picked)
                .map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.version} · {item.digest.slice(0, 12)}
                  </option>
                ))}
            </select>
          </label>
        )}
      </div>
      {state.kind === "loading" && <p role="status">Загружаем версию…</p>}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          <p>Не удалось загрузить пакет.</p>
          <button className="button" type="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          <p className="pipeline-digest">SHA-256 {state.value.digest}</p>
          {tab === "static" ? (
            state.value.static_reports.length ? (
              state.value.static_reports.map((report) => (
                <article className="pipeline-section" key={report.id}>
                  <h3>
                    {{
                      clear: "Статика пройдена",
                      blocked: "Пакет заблокирован",
                      unavailable: "Анализатор недоступен",
                    }[report.status] ?? report.status}
                  </h3>
                  <p className="pattern-muted">
                    {report.policy_version} · {report.analyzer_version} ·{" "}
                    {report.duration_ms} мс
                  </p>
                  {report.findings.length > 0 && (
                    <ul>
                      {report.findings.map((item) => (
                        <li key={JSON.stringify(item)}>
                          <strong>{item.code}</strong> · {item.file ?? "Пакет"}{" "}
                          {item.line ?? ""} ·{" "}
                          {item.blocker ? "Блокирует" : "Предупреждение"}
                        </li>
                      ))}
                    </ul>
                  )}
                </article>
              ))
            ) : (
              <p>Отчётов для этой версии пока нет.</p>
            )
          ) : (
            <>
              <label>
                Файл
                <select
                  value={choice}
                  onChange={(event) => setChoice(event.target.value)}
                >
                  {Object.keys(state.value.files).map((file) => (
                    <option key={file}>{file}</option>
                  ))}
                </select>
              </label>
              <CodePair
                name={choice}
                current={
                  state.value.files[choice] ?? "Файл отсутствует в этой версии"
                }
                previous={
                  state.value.compare_files
                    ? (state.value.compare_files[choice] ??
                      "Файл отсутствует в этой версии")
                    : undefined
                }
              />
              {tab === "diff" && compare && (
                <>
                  <h3>Изменения main.py</h3>
                  {state.value.diff.length ? (
                    <pre className="script-code pipeline-diff">
                      <code>
                        {state.value.diff.map((line, index) => (
                          <span
                            className={
                              line.startsWith("+")
                                ? "line-add"
                                : line.startsWith("-")
                                  ? "line-remove"
                                  : undefined
                            }
                            // biome-ignore lint/suspicious/noArrayIndexKey: line position is part of an immutable diff
                            key={`${index}-${line}`}
                          >
                            {line}
                            {"\n"}
                          </span>
                        ))}
                      </code>
                    </pre>
                  ) : (
                    <p>Изменений в main.py нет.</p>
                  )}
                  {state.value.diff_truncated && (
                    <p>Вывод изменений ограничен размером.</p>
                  )}
                  <h3>Замечания по сравниваемым версиям</h3>
                  <div className="pipeline-pair">
                    <ReviewEntry value={previousReview} />
                    <ReviewEntry value={latestReview} />
                  </div>
                  {previousReview && latestReview && (
                    <FindingChanges
                      before={previousReview}
                      after={latestReview}
                    />
                  )}
                </>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

const verdicts: Record<string, string> = {
  passed: "Ревью пройдено",
  changes_required: "Требуются исправления",
  rejected: "Отклонено",
  inconclusive: "Недостаточно данных",
};

function FindingChanges({
  before,
  after,
}: {
  before: PipelineReview;
  after: PipelineReview;
}) {
  if (!before.details.findings.length) return null;
  return (
    <ul className="pattern-members">
      {before.details.findings.map((finding) => {
        const remains = after.details.findings.some(
          (current) =>
            current.category === finding.category &&
            current.file === finding.file &&
            current.description === finding.description,
        );
        return (
          <li key={JSON.stringify(finding)}>
            <strong>{finding.description}</strong>
            <span>
              {remains
                ? "Повторено в отчёте выбранной версии"
                : after.verdict === "passed"
                  ? "Reviewer принял исправленную версию"
                  : "Отсутствует в новом отчёте"}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function ReviewEntry({ value }: { value?: PipelineReview }) {
  if (!value) return <p>Для этой версии отчёта пока нет.</p>;
  return (
    <article className="pipeline-section pattern-stack">
      <header className="pattern-section-header">
        <h3>{verdicts[value.verdict] ?? value.verdict}</h3>
        <span className="pattern-muted">{showDate(value.created_at)}</span>
      </header>
      <p className="pipeline-digest">{value.digest}</p>
      <p>{value.details.summary}</p>
      <p className="pattern-muted">
        {value.prompt_version} · {value.model ?? "Модель неизвестна"}
      </p>
      {value.details.findings.map((item) => (
        <div className="pipeline-finding" key={JSON.stringify(item)}>
          <strong>{item.description}</strong>
          <span>
            {item.severity} · {item.file ?? "Пакет"} {item.line ?? ""}
            {item.blocker ? " · блокирует" : ""}
          </span>
          <p>{item.rationale}</p>
          <p>{item.correction}</p>
        </div>
      ))}
      {value.details.limitations.length > 0 && (
        <p className="pattern-muted">{value.details.limitations.join(" · ")}</p>
      )}
    </article>
  );
}
