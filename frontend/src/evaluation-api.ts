import { csrfToken, request } from "./api";

export const EVALUATION_API = "/api/v1/evaluation";

export type Suite = {
  id: string;
  name: string;
  project_slug: string;
  source: string;
  purpose: string;
  status: string;
  task_count: number;
  version: number;
  digest: string;
};

export type Experiment = {
  id: string;
  name: string;
  suite_id: string;
  status: string;
  provenance: string;
  reason: string | null;
  fingerprint: string;
};

export type EvaluationOverview = {
  experiments: number;
  active_experiments: number;
  completed_runs: number;
  evaluated_runs: number;
  correctness: number | null;
  observed_token_saving: number | null;
};

export type Preflight = {
  ready: boolean;
  blockers: string[];
  tasks: number;
  pairs: number;
  runs: number;
  max_model_calls: number | null;
  reserved_tokens: number | null;
  provenance: string | null;
};

export type EvaluationOptions = {
  profile: {
    agent_id: string | null;
    runtime: string;
    model: string | null;
  } | null;
  tools: { tool: string; version: string; digest: string }[];
};

export type Measurement = {
  total: number | null;
  known: number;
  missing: number;
  median: number | null;
  p95: number | null;
};
export type Summary = {
  planned: number;
  terminal: number;
  evaluated: number;
  correctness: number | null;
  success_rate: number | null;
  statuses: Record<string, number>;
  total_tokens: Measurement;
  input_tokens: Measurement;
  output_tokens: Measurement;
  observed_calls: Measurement;
  wall_ms: Measurement;
  cost: number | null;
  tool_calls: number | null;
};

type Observation = {
  id: string;
  status: string;
  total_tokens: number | null;
  wall_ms: number | null;
};

export type Report = {
  provenance: string;
  configuration: {
    profile: { model: string | null };
    limits: { token_budget: number };
  };
  modes: { A: Summary; B: Summary };
  pairs_total: number;
  both_correct: number;
  correct_pairs_with_tokens: number;
  correct_pair_token_delta: number | null;
  categories: Record<string, { A: Summary; B: Summary }>;
  pairs: {
    id: string;
    category: string;
    task_id: string;
    repetition: number;
    A: Observation;
    B: Observation;
    difference: { total_tokens: number | null; wall_ms: number | null };
  }[];
};

export type Task = {
  id: string;
  name: string;
  family: string;
  category: string;
  coverage: string | null;
  prompt?: string;
  input?: unknown;
};

export type RunDetails = {
  id: string;
  mode: string;
  status: string;
  output: unknown;
  assessment: { reason: string | null; oracle_version: string } | null;
  task: { prompt: string; input: unknown; assertion: unknown } | null;
};

export async function readEvaluation<T>(
  path: string,
  signal: AbortSignal,
): Promise<T> {
  return (await request(EVALUATION_API + path, { signal })).json();
}

export async function writeEvaluation<T>(
  path: string,
  body?: unknown,
): Promise<T> {
  return (
    await request(EVALUATION_API + path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken(),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  ).json();
}

export const queryProject = (project?: string) =>
  project ? `?${new URLSearchParams({ project })}` : "";
