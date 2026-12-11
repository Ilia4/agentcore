import { type FormEvent, useCallback, useState } from "react";
import { request } from "./api";
import { useText } from "./locale";
import {
  Badge,
  Button,
  Card,
  CopyId,
  EmptyState,
  Input,
  PageHeader,
  Pagination,
  Select,
  Skeleton,
  Table,
  Toast,
} from "./ui";
import { monitorInterval, useRemote } from "./use-remote";

type Job = {
  id: string;
  kind: string;
  status: string;
  source: string;
  reference_id: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  project_slug: string;
  agent_id: string | null;
  duration_ms: number | null;
  attempts: number | null;
  max_attempts: number | null;
  deadline_at: string | null;
  error: string | null;
  bridge_id: string | null;
  lease_state: string | null;
  cancel_requested: boolean;
};
type Details = {
  job: Job;
  observations: { state: string; observed_at: string; reason: string | null }[];
  wait_reason: string | null;
};
type JobPage = { items: Job[]; total: number };
const size = 25;
const known = (value: string | number | null) => value ?? "—";
const time = (value: string | null) =>
  value
    ? new Date(value).toLocaleString(document.documentElement.lang || "ru")
    : "—";

function destination(job: Job) {
  const sources: Record<string, [string, string]> = {
    analysis: ["#patterns", "analysis"],
    execution: ["#playground", "execution"],
    bridge: ["#build-pipeline", "run"],
    pipeline: ["#build-pipeline", "run"],
    test: ["#testing", "suite"],
    evaluation: ["#evaluation", "experiment"],
  };
  const entry = sources[job.source];
  if (!entry) return undefined;
  const [path, key] = entry;
  return `${path}?${new URLSearchParams({ [key]: job.reference_id, project: job.project_slug })}`;
}

function JobDetails({ record }: { record: Details }) {
  const t = useText();
  const { job } = record;
  const related = destination(job);
  return (
    <Card className="pattern-stack">
      <div className="pattern-actions">
        <h2>{job.kind}</h2>
        <Badge>{job.status}</Badge>
        {job.project_slug.startsWith("synthetic-") && (
          <Badge>{t(["Синтетическое", "Synthetic"])}</Badge>
        )}
        {related && (
          <a className="button" href={related}>
            {t(["Исходная запись", "Source record"])}
          </a>
        )}
      </div>
      <dl className="connect-monitor-facts">
        <div>
          <dt>Job ID</dt>
          <dd>
            <CopyId value={job.id} />
          </dd>
        </div>
        <div>
          <dt>{t(["Источник", "Source"])}</dt>
          <dd>
            {job.source} · {job.reference_id}
          </dd>
        </div>
        <div>
          <dt>{t(["Проект", "Project"])}</dt>
          <dd>{job.project_slug}</dd>
        </div>
        <div>
          <dt>{t(["Агент", "Agent"])}</dt>
          <dd>{known(job.agent_id)}</dd>
        </div>
        <div>
          <dt>Bridge</dt>
          <dd>{known(job.bridge_id)}</dd>
        </div>
        <div>
          <dt>{t(["Создано", "Created"])}</dt>
          <dd>{time(job.created_at)}</dd>
        </div>
        <div>
          <dt>{t(["Начато", "Started"])}</dt>
          <dd>{time(job.started_at)}</dd>
        </div>
        <div>
          <dt>{t(["Завершено", "Finished"])}</dt>
          <dd>{time(job.finished_at)}</dd>
        </div>
        <div>
          <dt>{t(["Длительность, мс", "Duration, ms"])}</dt>
          <dd>{known(job.duration_ms)}</dd>
        </div>
        <div>
          <dt>{t(["Попытки", "Attempts"])}</dt>
          <dd>
            {known(job.attempts)} / {known(job.max_attempts)}
          </dd>
        </div>
        <div>
          <dt>Deadline</dt>
          <dd>{time(job.deadline_at)}</dd>
        </div>
        <div>
          <dt>Lease</dt>
          <dd>{known(job.lease_state)}</dd>
        </div>
        <div>
          <dt>{t(["Причина ожидания", "Wait reason"])}</dt>
          <dd>{known(record.wait_reason)}</dd>
        </div>
        <div>
          <dt>{t(["Код остановки", "Stop code"])}</dt>
          <dd>{known(job.error)}</dd>
        </div>
      </dl>
      {job.cancel_requested && (
        <p>{t(["Запрошена отмена", "Cancellation requested"])}</p>
      )}
      <h3>{t(["Подтверждённые переходы", "Observed transitions"])}</h3>
      <ol>
        {record.observations.map((item) => (
          <li key={`${item.observed_at}:${item.state}:${item.reason}`}>
            {time(item.observed_at)} · {item.state}
            {item.reason ? ` · ${item.reason}` : ""}
          </li>
        ))}
      </ol>
    </Card>
  );
}

export function JobsPage({
  project,
  identity,
}: {
  project?: string;
  identity?: string;
}) {
  const t = useText();
  const [filters, setFilters] = useState("");
  const [page, setPage] = useState(0);
  const load = useCallback(
    async (signal: AbortSignal): Promise<Details | JobPage> => {
      const params = new URLSearchParams(identity ? "" : filters);
      if (project) params.set("project", project);
      if (!identity) params.set("offset", String(page * size));
      const path = identity ? `/${encodeURIComponent(identity)}` : "";
      return (
        await request(`/api/v1/jobs${path}?${params}`, { signal })
      ).json();
    },
    [project, identity, filters, page],
  );
  const { state, reload } = useRemote(load, monitorInterval);
  const ready = state.kind === "ready" ? state.value : undefined;
  const list = ready && "items" in ready ? ready : undefined;
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(event.currentTarget)) {
      if (typeof value !== "string" || !value.trim()) continue;
      params.set(key, key === "since" ? `${value}T00:00:00Z` : value.trim());
    }
    const query = params.toString();
    if (query === filters && page === 0) reload();
    setFilters(query);
    setPage(0);
  }
  return (
    <main className="content pattern-stack">
      <PageHeader title={t(["Задания и активность", "Jobs & Activity"])}>
        {identity && (
          <a
            href={
              project ? `#jobs?${new URLSearchParams({ project })}` : "#jobs"
            }
          >
            {t(["Все задания", "All jobs"])}
          </a>
        )}
        <Button onClick={reload}>{t(["Обновить", "Refresh"])}</Button>
      </PageHeader>
      {!identity && (
        <form className="scripts-filters" onSubmit={apply}>
          <label htmlFor="jobs-kind">
            {t(["Тип", "Type"])}{" "}
            <Input id="jobs-kind" name="kind" maxLength={64} />
          </label>
          <label htmlFor="jobs-status">
            {t(["Статус", "Status"])}
            <Select id="jobs-status" name="status">
              <option value="">{t(["Все статусы", "All statuses"])}</option>
              {[
                "queued",
                "running",
                "completed",
                "succeeded",
                "correct",
                "incorrect",
                "failed",
                "cancelled",
                "timed_out",
                "unknown",
              ].map((item) => (
                <option key={item}>{item}</option>
              ))}
            </Select>
          </label>
          <label htmlFor="jobs-cohort">
            {t(["Контур", "Cohort"])}{" "}
            <Select
              id="jobs-cohort"
              name="synthetic"
              defaultValue={
                project ? String(project.startsWith("synthetic-")) : ""
              }
              disabled={Boolean(project)}
            >
              <option value="">{t(["Все", "All"])}</option>
              <option value="false">{t(["Обычный", "Regular"])}</option>
              <option value="true">{t(["Синтетический", "Synthetic"])}</option>
            </Select>
          </label>
          <label htmlFor="jobs-agent">
            {t(["Агент", "Agent"])}{" "}
            <Input id="jobs-agent" name="agent_id" maxLength={36} />
          </label>
          <label htmlFor="jobs-since">
            {t(["Дата от", "Since"])}{" "}
            <Input id="jobs-since" name="since" type="date" />
          </label>
          <label htmlFor="jobs-sort">
            {t(["Сортировка", "Sort"])}{" "}
            <Select id="jobs-sort" name="sort">
              <option value="newest">
                {t(["Сначала новые", "Newest first"])}
              </option>
              <option value="oldest">
                {t(["Сначала старые", "Oldest first"])}
              </option>
            </Select>
          </label>
          <Button variant="primary" type="submit">
            {t(["Применить", "Apply"])}
          </Button>
        </form>
      )}
      {state.kind === "loading" && (
        <Skeleton label={t(["Загрузка заданий", "Loading jobs"])} />
      )}
      {state.kind === "error" && (
        <Toast error>
          {state.status === 403
            ? t(["Раздел недоступен.", "Access denied."])
            : state.status === 404
              ? t([
                  "Задание отсутствует в этом проекте.",
                  "Job unavailable in this project.",
                ])
              : t(["Не удалось загрузить задания.", "Could not load jobs."])}
        </Toast>
      )}
      {state.kind === "ready" && state.refreshFailed && (
        <Toast>
          {t([
            "Показано последнее наблюдение. Обновление недоступно.",
            "Showing the last observation. Refresh unavailable.",
          ])}
        </Toast>
      )}
      {ready && "job" in ready && <JobDetails record={ready} />}
      {list &&
        (list.items.length ? (
          <Table>
            <thead>
              <tr>
                <th>ID</th>
                <th>{t(["Тип", "Type"])}</th>
                <th>{t(["Проект", "Project"])}</th>
                <th>{t(["Статус", "Status"])}</th>
                <th>{t(["Создано", "Created"])}</th>
                <th>{t(["Попытки", "Attempts"])}</th>
                <th>{t(["Код", "Code"])}</th>
              </tr>
            </thead>
            <tbody>
              {list.items.map((row) => (
                <tr key={row.id}>
                  <td>
                    <a
                      title={row.id}
                      href={`#jobs?${new URLSearchParams({ job: row.id, project: row.project_slug })}`}
                    >
                      {row.id.slice(0, 8)}
                    </a>
                  </td>
                  <td>{row.kind}</td>
                  <td>{row.project_slug}</td>
                  <td>{row.status}</td>
                  <td>{time(row.created_at)}</td>
                  <td>
                    {known(row.attempts)} / {known(row.max_attempts)}
                  </td>
                  <td>{known(row.error)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <EmptyState>
            {t(["Нет доступных заданий.", "No jobs available."])}
          </EmptyState>
        ))}
      {list && list.total > size && (
        <Pagination
          page={page}
          pages={Math.ceil(list.total / size)}
          changed={setPage}
        />
      )}
    </main>
  );
}
