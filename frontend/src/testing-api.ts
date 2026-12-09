import { csrfToken, request } from "./api";
import type { PipelineBudget, PipelineDetail } from "./pipeline-api";

const root = "/api/v1/testing";
export type Page<T> = { items: T[]; total: number };

export type SuiteSummary = {
  id: string;
  pipeline_id: string;
  project: string;
  title: string;
  pipeline_status: string;
  digest: string;
  package_digest: string;
  version: number;
  tool_version: string;
  mandatory_count: number;
  unverified_count: number;
  created_at: string;
};

export type TestCase = {
  test_id: string;
  name: string;
  description: string;
  category: string;
  source: string;
  input: Record<string, unknown>;
  assertion: Record<string, unknown>;
  timeout_ms: number;
  mandatory: boolean;
  oracle_method: string;
  oracle_rationale: string;
  oracle_status: "verified" | "unverified";
  oracle_evidence: string | null;
  predecessor: string | null;
};

export type SuiteDetail = SuiteSummary & {
  suite: {
    required_categories: string[];
    requirements_revision: number;
    evidence_digest: string;
    predecessor: string | null;
    cases: TestCase[];
  };
  case_ids: Record<string, string>;
};

export type TestRun = {
  id: string;
  suite_id: string;
  status: string;
  reason: string | null;
  created_at: string;
  started_at: string | null;
  duration_ms: number | null;
  cpu_ms: number | null;
  peak_memory_bytes: number | null;
  line_coverage: number | null;
  branch_coverage: number | null;
  environment: Record<string, unknown> | null;
  passed: number;
  failed: number;
  skipped: number;
  total: number;
  report_digest: string | null;
};

export type CaseResult = {
  test_id: string;
  status: string;
  executed: boolean;
  actual: Record<string, unknown> | null;
  duration_ms: number | null;
  error: string | null;
};

export type SandboxStatus = {
  mode: string;
  available: boolean;
  reason: string;
  unverified_checks: string[];
  queued: number;
  active: number;
  backends: {
    id: string;
    project: string;
    environment: Record<string, unknown>;
    verification: Record<string, unknown> | null;
  }[];
};

async function get<T>(path: string, signal: AbortSignal): Promise<T> {
  return (await request(path, { signal })).json();
}

async function post<T>(path: string, body?: object): Promise<T> {
  return (
    await request(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken(),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  ).json();
}

const id = encodeURIComponent;
export const loadSuites = (query: URLSearchParams, signal: AbortSignal) =>
  get<Page<SuiteSummary>>(`${root}/suites?${query}`, signal);
export const loadSuite = (suite: string, signal: AbortSignal) =>
  get<SuiteDetail>(`${root}/suites/${id(suite)}`, signal);
export const loadTestRuns = (suite: string, signal: AbortSignal) =>
  get<Page<TestRun>>(`${root}/runs?suite_id=${id(suite)}`, signal);
export const loadTestRun = (run: string, signal: AbortSignal) =>
  get<TestRun>(`${root}/runs/${id(run)}`, signal);
export const loadCaseResults = (run: string, signal: AbortSignal) =>
  get<CaseResult[]>(`${root}/runs/${id(run)}/results`, signal);
export const loadSandbox = (signal: AbortSignal) =>
  get<SandboxStatus>("/api/v1/admin/sandbox/backends", signal);
export const loadVerifications = (signal: AbortSignal) =>
  get<{ id: string; digest: string; attestation: Record<string, unknown> }[]>(
    "/api/v1/admin/sandbox/verifications",
    signal,
  );
export const loadTestingPipeline = (pipeline: string, signal: AbortSignal) =>
  get<PipelineDetail>(`/api/v1/pipelines/${id(pipeline)}`, signal);
export const loadTestingUsage = (pipeline: string, signal: AbortSignal) =>
  get<PipelineBudget>(`/api/v1/pipelines/${id(pipeline)}/usage`, signal);

export const queueTestRun = (suite: SuiteSummary, request_key: string) =>
  post<TestRun>(`${root}/runs`, {
    suite_id: suite.id,
    expected_suite_digest: suite.digest,
    request_key,
  });
export const cancelTestRun = (run: string) =>
  post<TestRun>(`${root}/runs/${id(run)}/cancel`);
export const confirmOracle = (
  suite: SuiteDetail,
  caseId: string,
  rationale: string,
) =>
  post<SuiteDetail>(
    `${root}/cases/${id(suite.case_ids[caseId])}/confirm-oracle`,
    {
      expected_suite_digest: suite.digest,
      rationale,
    },
  );
export const addManualCase = (
  suite: SuiteSummary,
  test: unknown,
  visibility: string,
) =>
  post<SuiteDetail>(`${root}/suites/${id(suite.id)}/revisions`, {
    expected_suite_digest: suite.digest,
    case: test,
    visibility,
  });

export const testingLink = (suite: string) => `#testing?suite=${id(suite)}`;

const statuses: Record<string, string> = {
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
  revision: "На доработке",
  needs_revision: "Требует доработки",
  requires_reconsideration: "Требует пересмотра",
  queued: "В очереди",
  running: "Выполняется",
  passed: "Пройдено",
  failed: "Не пройдено",
  cancelled: "Отменено",
  skipped: "Пропущено",
  unverified_oracle: "Эталон не подтверждён",
  sandbox_unavailable: "Sandbox недоступен",
  infrastructure_error: "Ошибка инфраструктуры",
  timeout: "Таймаут",
  resource_limit: "Лимит ресурсов",
  not_run: "Запуска не было",
  execution_disabled: "Исполнение отключено",
  isolated_supervisor_unavailable: "Нет подключённого допущенного Supervisor",
  generated_packages_excluded: "Режим предназначен для доверенных фикстур M04",
  active_admission: "Допуск действует",
};
export const testStatus = (status: string) => statuses[status] ?? status;
