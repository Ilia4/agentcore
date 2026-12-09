import { csrfToken, request } from "./api";

const root = "/api/v1/analytics";
export type Scalar = string | number | null | undefined;
export type Money = {
  known: number;
  by_currency: Record<string, { billed?: string; estimated?: string }>;
};
export type Metrics = {
  observations: number;
  ambiguous: number;
  model_call_records: number;
  observed_model_calls: number | null;
  model_calls_with_tokens: number;
  model_calls_with_receipt: number;
  ai_jobs: number;
  snapshots: number;
  known_tasks: number;
  agents_with_usage: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  cached_input_tokens: number | null;
  reasoning_tokens: number | null;
  cache_write_tokens: number | null;
  known_total_tokens: number;
  unknown_total_tokens?: number;
  money?: Money;
  money_truncated?: boolean;
  unknown_cost?: number;
};
export type SeriesEntry = Metrics & {
  key: string | null;
  label?: string | null;
};
export type Page<T> = { items: T[]; total: number };
export type PipelineCosts = {
  pipeline_id: string;
  project: string;
  title: string;
  version: string | null;
  allocation: string;
  status: string;
  publication: string | null;
  attempts: number;
  reason: string | null;
  usage: Metrics;
  by_role: SeriesEntry[];
  attempt_usage: {
    ai_job_id: string;
    role: string;
    status: string;
    total_tokens: number | null;
    observed_calls: number | null;
    duration_ms: number | null;
  }[];
  reservations: {
    status: string;
    currency: string | null;
    jobs: number;
    reserved_tokens: string | null;
    reserved_calls: string | null;
    estimated_ceiling: string | null;
  }[];
  current_budget: { max_tokens: number; max_jobs: number };
  money: null;
  testing: {
    test_runs: number;
    started: number;
    observed_wall_ms: Scalar;
    observed_cpu_ms: Scalar;
    observed_peak_memory_bytes: Scalar;
  };
};
export type Economics = {
  mode: string;
  state: string;
  recovery_state: string;
  comparable_pairs: number;
  pairs_with_tokens: number;
  known_gross_tokens: number | null;
  gross_tokens: number | null;
  net_tokens: number | null;
  maintenance_tokens: number | null;
  last_observed_at: string | null;
  average_tokens_saved: string | null;
  gross_money_by_currency: Record<string, string>;
  break_even: number | null;
  development_by_allocation?: SeriesEntry[];
};
export type SkillOption = {
  id: string;
  tool_id: string;
  project: string;
  enabled: boolean;
};
export type SkillEconomics = {
  costs: {
    tool_id: string;
    project: string;
    versions: {
      id: string;
      name: string | null;
      version: string;
      status: string;
      package_digest: string;
      created_at: string;
    }[];
    verified_executions: number | null;
    family_usage: Metrics;
    exact_usage: Metrics;
    unallocated_usage: Metrics;
    by_role: SeriesEntry[];
    money: null;
  };
  economics: Economics;
};
export type UsageLine = {
  record_id: string;
  occurred_at: string;
  grain: string;
  project: string | null;
  provider: string | null;
  model: string | null;
  purpose: string;
  role: string | null;
  status: string | null;
  provenance: string;
  total_tokens: number | null;
  counted_total_tokens: number | null;
  total_origin: string;
  overlap: string | null;
  cost: {
    status: string;
    amount: string | null;
    currency: string | null;
    tariff_version: string | null;
  };
};
export type Price = {
  id: string;
  provider: string;
  model: string;
  model_version: string | null;
  version: string;
  currency: string;
  input_rate: string;
  output_rate: string;
  cached_rate: string | null;
  effective_at: string;
  valid_to: string | null;
  unit_tokens: number;
  billing_mode: string;
  source: string | null;
  verified_at: string | null;
};
export type Simulation = {
  mode: "simulation";
  state: string;
  baseline_total: string | null;
  runtime_total: string | null;
  full_total: string | null;
  gross: string | null;
  net: string | null;
  percent_reduction: string | null;
  break_even: number | null;
};
export type AgentDetails = {
  label: string;
  project: string;
  usage: Metrics;
  models: SeriesEntry[];
  series: SeriesEntry[];
  tool_searches_for_period: number | null;
  tool_executions_for_period: number | null;
};

export function reportURL(path: string, search: string) {
  return `${root}${path}${search ? `?${search}` : ""}`;
}

export async function getReport<T>(
  path: string,
  search: string,
  signal: AbortSignal,
): Promise<T> {
  const response = await request(reportURL(path, search), { signal });
  return (await response.json()).data;
}

async function submit<T>(path: string, body: object): Promise<T> {
  return (
    await request(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken(),
      },
      body: JSON.stringify(body),
    })
  ).json();
}

export const runSimulation = (body: object) =>
  submit<Simulation>(`${root}/economics/simulation`, body);
export const addTariff = (body: object) =>
  submit<Price>("/api/v1/admin/ai/prices", body);
export const analyticsLink = (
  tab: string,
  params: Record<string, string> = {},
) => `#token-analytics?${new URLSearchParams({ tab, ...params })}`;

export const labels: Record<string, string> = {
  builder: "Builder",
  reviewer: "Reviewer",
  tester: "Tester",
  auxiliary: "Вспомогательный вызов",
  unknown: "Неизвестно",
  normal: "Обычная работа",
  tool_search: "Поиск инструмента",
  tool_selection: "Выбор инструмента",
  parameter_generation: "Формирование параметров",
  script_generation: "Генерация скрипта",
  result_processing: "Обработка результата",
  synthetic: "Синтетическое",
  observed: "Наблюдавшееся",
  estimated: "Расчётное",
  billed: "Подтверждённое",
  not_evaluated: "Оценка ещё не проводилась",
  insufficient_data: "Недостаточно данных",
  recovered: "Затраты покрыты",
  not_yet_recovered: "Затраты пока не покрыты",
  not_profitable: "Окупаемость не ожидается",
  model_call: "Вызов модели",
  session_snapshot: "Снимок сессии",
  ai_job: "AI Job",
  reserved: "Зарезервировано",
  released: "Освобождено",
  held: "Удерживается",
  settled: "Сверено",
  published_development: "Создание опубликованных",
  unpublished_development: "Создание непубликованных",
  maintenance: "Обслуживание",
  inconsistent: "Противоречивый total",
  session_delta: "Дельта снимка",
  reported: "Полученный total",
  derived: "Вычисленный total",
};
export const labelOf = (value: string | null | undefined) =>
  value ? (labels[value] ?? value) : "Неизвестно";
