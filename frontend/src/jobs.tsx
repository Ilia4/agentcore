import { useCallback } from "react";
import { request } from "./api";
import { useText } from "./locale";
import { EmptyState, PageHeader, Skeleton, Table, Toast } from "./ui";
import { useRemote } from "./use-remote";

type JobLink = {
  id: string;
  kind: string;
  status: string;
  created_at: string;
  project_slug: string;
};

export function JobsPage({
  project,
  identity,
}: {
  project?: string;
  identity?: string;
}) {
  const t = useText();
  const load = useCallback(
    async (signal: AbortSignal): Promise<{ items: JobLink[] }> => {
      const params = new URLSearchParams();
      if (project) params.set("project", project);
      if (identity) params.set("identity", identity);
      return (
        await request(`/api/v1/workspace/job-index?${params}`, { signal })
      ).json();
    },
    [project, identity],
  );
  const { state, reload } = useRemote(load);
  return (
    <main className="content pattern-stack">
      <PageHeader title={t(["Задания и активность", "Jobs & Activity"])}>
        {identity && <a href="#jobs">{t(["Все задания", "All jobs"])}</a>}
      </PageHeader>
      {state.kind === "loading" && (
        <Skeleton label={t(["Загрузка заданий", "Loading jobs"])} />
      )}
      {state.kind === "error" && (
        <Toast error>
          {t(["Не удалось загрузить задания.", "Could not load jobs."])}
          <button type="button" className="button" onClick={reload}>
            {t(["Повторить", "Retry"])}
          </button>
        </Toast>
      )}
      {state.kind === "ready" &&
        (state.value.items.length ? (
          <Table>
            <thead>
              <tr>
                <th>ID</th>
                <th>{t(["Тип", "Type"])}</th>
                <th>{t(["Проект", "Project"])}</th>
                <th>{t(["Статус", "Status"])}</th>
                <th>{t(["Создано", "Created"])}</th>
              </tr>
            </thead>
            <tbody>
              {state.value.items.map((job) => (
                <tr key={job.id}>
                  <td>
                    <a
                      href={`#jobs?${new URLSearchParams({ job: job.id, project: job.project_slug })}`}
                    >
                      {job.id}
                    </a>
                  </td>
                  <td>{job.kind}</td>
                  <td>{job.project_slug}</td>
                  <td>{job.status}</td>
                  <td>
                    <time dateTime={job.created_at}>
                      {new Date(job.created_at).toLocaleString(
                        document.documentElement.lang,
                      )}
                    </time>
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <EmptyState>
            {t(["Нет доступных заданий.", "No jobs available."])}
          </EmptyState>
        ))}
    </main>
  );
}
