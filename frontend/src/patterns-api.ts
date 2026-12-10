import { csrfToken, request } from "./api";

const root = "/api/v1/patterns";
const groupPath = (id: string) => `${root}/groups/${encodeURIComponent(id)}`;

export type Analysis = {
  id: string;
  project: string;
  status:
    | "queued"
    | "running"
    | "succeeded"
    | "failed"
    | "timed_out"
    | "cancelled";
  threshold: number;
  min_tasks: number;
  examined: number | null;
  failed: number | null;
  remaining: number | null;
  created_at: string;
  finished_at: string | null;
};
export type Overview = {
  eligible_scripts: number;
  analyzed_scripts: number;
  errors: number;
  groups: number;
  candidates: number;
  existing_coverage: number;
  algorithm: string;
  last_analysis: Analysis | null;
};
export type Group = {
  id: string;
  project: string;
  name: string;
  purpose: string;
  status: "observed" | "repeated" | "review";
  algorithm: string;
  created_at: string;
  analyzed_at: string;
  first_script_at: string;
  last_script_at: string;
  script_count: number;
  unique_sources: number;
  agent_count: number;
  task_count: number;
  run_count: number;
  mean_similarity: number | null;
  min_similarity: number | null;
  operations: string[];
  conflicts: string[];
  explanation: string[];
};
export type Member = {
  id: string;
  name: string;
  agent_id: string;
  created_at: string;
  sha256: string;
  normalized: string | null;
  structural: string;
  operations: string[];
  libraries: string[];
  parameters: string[];
  nodes: Record<string, number>;
  depth: number;
  bindings: number;
};
export type Pair = {
  left_id: string;
  right_id: string;
  score: number;
  components: Record<string, number | null>;
  available: Record<string, boolean>;
  conflicts: string[];
  match: string;
};
export type Related = {
  id: string;
  tool_id: string;
  version: string;
  name: string;
  digest: string;
  relation: string;
  reason: string;
};
export type Candidate = {
  id: string;
  status: string;
  evidence_version: number;
  source_ids: string[];
  task_count: number;
  proposal: {
    name: string;
    machine_name: string;
    category: string;
    purpose: string;
    justification: string;
    parameters: string[];
    limitations: string[];
    proposed_output: string;
    examples: string[];
    supported_tasks: string[];
    agent_count: number;
    observed_window_days: number;
    structural_features: string[];
    conflicts: string[];
    complexity: string;
    required_permissions: string[] | null;
    potential_benefit: string;
    generalization_reason: string;
    related_tools: Related[];
    proposal_kind: string;
    economics: {
      observed_model_tokens: number | null;
      tasks_with_telemetry: number | null;
      creation_cost: string | null;
      builder_tokens: number | null;
      reviewer_tokens: number | null;
      tester_tokens: number | null;
      estimated_savings: string | null;
      estimated_break_even: string | null;
      estimated: boolean | null;
      basis: string | null;
    };
  } | null;
};
export type Detail = Group & {
  scripts: Member[];
  pairs: Pair[];
  history: {
    id: string;
    action: string;
    reason: string;
    occurred_at: string;
  }[];
  candidate: Candidate | null;
};
export type Decision = {
  action: "merge" | "split" | "exclude";
  reason: string;
  other_group_id: string | null;
  script_ids: string[];
};

async function read<T>(path: string, signal?: AbortSignal): Promise<T> {
  return (await request(path, { signal })).json();
}
async function mutate<T>(path: string, payload: unknown): Promise<T> {
  return (
    await request(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken(),
      },
      body: JSON.stringify(payload),
    })
  ).json();
}

export const loadOverview = (signal: AbortSignal, project?: string) =>
  read<Overview>(
    project
      ? `${root}/overview?${new URLSearchParams({ project })}`
      : `${root}/overview`,
    signal,
  );
export const loadGroups = (query: string, signal: AbortSignal) =>
  read<{ items: Group[]; total: number }>(`${root}/groups?${query}`, signal);
export const loadGroup = (id: string, signal: AbortSignal) =>
  read<Detail>(groupPath(id), signal);
export const loadSource = (id: string, signal: AbortSignal) =>
  read<{ code: string }>(`/api/v1/scripts/${encodeURIComponent(id)}`, signal);
export const loadAnalysis = (id: string, signal: AbortSignal) =>
  read<Analysis>(`${root}/analyses/${encodeURIComponent(id)}`, signal);
export const startAnalysis = (project: string, refresh: boolean) =>
  mutate<Analysis>(`${root}/analyses`, {
    project,
    refresh,
    idempotency_key: crypto.randomUUID(),
  });
export const decide = (id: string, decision: Decision) =>
  mutate<{ id: string }>(`${groupPath(id)}/decisions`, decision);

export const groupStatus = {
  observed: "Наблюдение",
  repeated: "Повторяемая",
  review: "Ручная проверка",
};
export function showScore(value: number | null) {
  return value === null
    ? "Неизвестно"
    : value.toLocaleString("ru-RU", { maximumFractionDigits: 3 });
}

export function showDate(value: string) {
  return new Date(value).toLocaleString("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  });
}
