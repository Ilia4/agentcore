import { csrfToken, request } from "./api";
import type { Requirements } from "./approvals-api";

export type PipelineRole = "builder" | "reviewer" | "tester";
export const roleName: Record<PipelineRole, string> = {
  builder: "Builder",
  reviewer: "Reviewer",
  tester: "Tester",
};

export const pipelineStates = {
  awaiting_builder: "Ожидает Builder",
  queued: "В очереди",
  waiting_for_agent: "Ожидает агента",
  building: "Генерация",
  validating: "Проверка пакета",
  static_analysis: "Статический анализ",
  reviewing: "Ревью",
  revision: "Доработка",
  awaiting_testing: "Ожидает Tester",
  waiting_for_tester: "Ожидает агента Tester",
  generating_tests: "Формируются тесты",
  validating_tests: "Проверяются сценарии",
  awaiting_oracle_confirmation: "Ожидает подтверждения эталонов",
  waiting_for_sandbox: "Ожидает Sandbox",
  testing: "Тестируется",
  tests_failed: "Тесты не пройдены",
  awaiting_publication: "На рассмотрении публикации",
  publication_blocked: "Публикация заблокирована",
  published: "Опубликовано",
  needs_revision: "Требуется доработка",
  requires_reconsideration: "Повторное рассмотрение",
  failed: "Ошибка",
  cancelled: "Отменено",
};

export type PipelineStatus = keyof typeof pipelineStates;
const reasonLabels: Record<string, string> = {
  agent_unavailable: "Назначенный агент недоступен",
  approval_build_blocked: "Требуется повторное одобрение",
  deadline_exceeded: "Время разработки истекло",
  job_limit_exceeded: "Исчерпан лимит заданий",
  call_limit_exceeded: "Исчерпан лимит вызовов",
  token_budget_exceeded: "Исчерпан бюджет токенов",
  monetary_budget_exceeded: "Исчерпан денежный бюджет",
  revision_limit_exceeded: "Исчерпан лимит доработок",
  revision_unchanged: "Содержимое черновика не изменилось",
  static_check_blocked: "Черновик заблокирован статической проверкой",
  usage_unknown: "Исход вызова не установлен",
};

export const pipelineReason = (code: string) => reasonLabels[code] ?? code;
export const terminal = new Set<PipelineStatus>([
  "published",
  "needs_revision",
  "requires_reconsideration",
  "failed",
  "cancelled",
]);

export type PipelineRun = {
  id: string;
  build_request_id: string;
  proposal_id: string;
  project_slug: string;
  title: string;
  category: string;
  purpose: string;
  source_count: number;
  requirements_revision: number;
  evidence_version: number;
  evidence_digest: string;
  status: PipelineStatus;
  next_role: PipelineRole;
  attempts: number;
  error: string | null;
  artifact_id: string | null;
  active_job_id: string | null;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
  deadline: string;
  synthetic: true;
};

export type PipelineSummary = PipelineRun & {
  observed_tokens: number | null;
  charged_tokens: number;
  held_tokens: number;
  max_tokens: number;
  estimated_ceiling: string | null;
  estimated_currency: string | null;
};

export type PipelineAssignment = {
  bridge_id: string;
  role: PipelineRole;
  name: string;
  online: boolean;
  model: string | null;
  last_heartbeat: string;
};

export type PipelineDetail = PipelineRun & {
  assignments: PipelineAssignment[];
  requirements: Requirements;
  feedback: Record<string, unknown>[];
  tester_request: {
    id: string;
    digest: string;
    independent_execution: false;
  } | null;
};

export type PipelineStage = {
  id: string;
  state: PipelineStatus;
  reason: string | null;
  job_id: string | null;
  created_at: string;
};

export type PipelineAttempt = {
  id: string;
  attempt_id: string;
  bridge_id: string;
  role: PipelineRole;
  bridge_name: string;
  status: string;
  error: string | null;
  created_at: string;
  lease_expires_at: string | null;
  finished_at: string | null;
};

type Observation = {
  source: "synthetic" | "unknown";
  model: string | null;
  provider: string | null;
  observed_calls: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_input_tokens: number | null;
  reasoning_tokens: number | null;
  total_tokens: number | null;
  duration_ms: number | null;
};

export type PipelineMeter = {
  job_id: string;
  bridge_id: string;
  role: PipelineRole;
  usage: Observation | null;
  reserved_tokens: number;
  reserved_calls: number;
  budget_status: string;
  price_version: string | null;
  currency: string | null;
  estimated_ceiling: string | null;
  observed_cost: null;
  created_at: string;
};

export type PipelineBudget = {
  limits: {
    max_tokens: number;
    max_jobs: number;
    max_calls: number;
    max_revisions: number;
    max_seconds: number;
    max_money: string | null;
    currency: string | null;
  };
  meters: PipelineMeter[];
  charged_tokens: number;
  held_tokens: number;
  observed_tokens: number | null;
  attempts_with_tokens: number;
  attempted_jobs: number;
  tester_dispatched: boolean;
};

type Finding = {
  category: string;
  severity: string;
  blocker: boolean;
  file: string | null;
  line: number | null;
  description: string;
  correction: string;
  rationale: string;
};

export type PipelineReview = {
  id: string;
  job_id: string;
  artifact_id: string;
  digest: string;
  model: string | null;
  prompt_version: string;
  verdict: string;
  created_at: string;
  details: { summary: string; findings: Finding[]; limitations: string[] };
};

type StaticFinding = {
  code: string;
  file?: string;
  line?: number;
  blocker: boolean;
  analyzer: string;
};

export type PipelinePackage = {
  id: string;
  version_id: string;
  version: string;
  digest: string;
  status: string;
  created_at: string;
};

export type PipelinePackageDetail = PipelinePackage & {
  files: Record<string, string>;
  compare_files: Record<string, string> | null;
  diff: string[];
  diff_truncated: boolean;
  static_reports: {
    id: string;
    digest: string;
    status: string;
    policy_version: string;
    analyzer_version: string;
    duration_ms: number;
    findings: StaticFinding[];
  }[];
};

export type PipelineSource = {
  source_id: string;
  source_sha256: string;
  python: string;
};

const base = "/api/v1/pipelines";
const runPath = (id: string) => `${base}/${encodeURIComponent(id)}`;

function get<T>(path: string, signal: AbortSignal): Promise<T> {
  return request(path, { signal }).then((response) => response.json());
}

function post(path: string, body?: unknown): Promise<PipelineRun> {
  return request(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).then((response) => response.json());
}

export function startPipeline(build_request_id: string) {
  return post(base, { build_request_id, allow_synthetic_transfer: true });
}

export function cancelPipeline(id: string) {
  return post(`${runPath(id)}/cancel`);
}

export function listPipelines(
  query: string,
  offset: number,
  limit: number,
  signal: AbortSignal,
) {
  const params = new URLSearchParams(query);
  params.set("offset", String(offset));
  params.set("limit", String(limit));
  return get<{ items: PipelineSummary[]; total: number }>(
    `${base}?${params}`,
    signal,
  );
}

export async function loadPipeline(id: string, signal: AbortSignal) {
  const path = runPath(id);
  const [detail, stages, attempts, budget, reviews, packages] =
    await Promise.all([
      get<PipelineDetail>(path, signal),
      get<PipelineStage[]>(`${path}/stages`, signal),
      get<PipelineAttempt[]>(`${path}/attempts`, signal),
      get<PipelineBudget>(`${path}/usage`, signal),
      get<PipelineReview[]>(`${path}/reviews`, signal),
      get<PipelinePackage[]>(`${path}/packages`, signal),
    ]);
  return { detail, stages, attempts, budget, reviews, packages };
}

export type PipelineData = Awaited<ReturnType<typeof loadPipeline>>;

export const loadPipelineSources = (id: string, signal: AbortSignal) =>
  get<PipelineSource[]>(`${runPath(id)}/sources`, signal);

export const loadPipelinePackage = (
  id: string,
  artifact: string,
  compare: string,
  signal: AbortSignal,
) =>
  get<PipelinePackageDetail>(
    `${runPath(id)}/packages/${encodeURIComponent(artifact)}${compare ? `?compare=${encodeURIComponent(compare)}` : ""}`,
    signal,
  );

export function pipelineLink(id: string, tab?: string) {
  const params = new URLSearchParams({ run: id });
  if (tab) params.set("tab", tab);
  return `#build-pipeline?${params}`;
}
