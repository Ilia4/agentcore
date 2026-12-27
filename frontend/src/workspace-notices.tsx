import { useCallback } from "react";
import { request } from "./api";
import { useText } from "./locale";
import { Badge } from "./ui";
import { useRemote } from "./use-remote";

const notices = {
  candidate_review: {
    label: ["Кандидаты на согласовании", "Candidate reviews"],
    path: "#approvals",
  },
  native_approval: {
    label: ["Навыки на согласовании", "Skill approvals"],
    path: "#exchange",
  },
  publication_review: {
    label: ["Заявки на публикацию", "Publication reviews"],
    path: "#approvals",
    tab: "publication",
  },
  pipeline_stopped: {
    label: ["Остановленные разработки", "Stopped pipelines"],
    path: "#build-pipeline",
  },
  budget_exhausted: {
    label: ["Ограничения бюджета", "Budget limits"],
    path: "#settings",
    tab: "budgets",
  },
  bridge_unavailable: {
    label: ["Bridge без подключения", "Unavailable Bridges"],
    path: "#ai-agents",
  },
  experiment_finished: {
    label: ["Завершённые эксперименты", "Finished experiments"],
    path: "#evaluation",
  },
  component_stale: {
    label: ["Устаревший сигнал службы", "Stale service heartbeat"],
    path: "#system-status",
  },
} as const;

export function WorkspaceNotices({ project }: { project?: string }) {
  const t = useText();
  const load = useCallback(
    async (
      signal: AbortSignal,
    ): Promise<{ items: { kind: keyof typeof notices; count: number }[] }> => {
      const query = project ? `?${new URLSearchParams({ project })}` : "";
      return (
        await request(`/api/v1/workspace/notifications${query}`, { signal })
      ).json();
    },
    [project],
  );
  const { state } = useRemote(load);
  if (state.kind === "loading")
    return (
      <p role="status">
        {t(["Загружаем уведомления…", "Loading notifications…"])}
      </p>
    );
  if (state.kind === "error")
    return (
      <p role="alert">
        {t(["Уведомления недоступны.", "Notifications unavailable."])}
      </p>
    );
  return state.value.items.map(({ kind, count }) => {
    const params = new URLSearchParams();
    if (project) params.set("project", project);
    const entry = notices[kind];
    if ("tab" in entry) params.set("tab", entry.tab);
    return (
      <a key={kind} href={params.size ? `${entry.path}?${params}` : entry.path}>
        {t(entry.label)} <Badge>{count}</Badge>
      </a>
    );
  });
}
