import { csrfToken, request } from "./api";
import type { Candidate } from "./patterns-api";

export const requirementLabels = {
  filtering: "Правила фильтрации",
  parameters: "Допустимые параметры",
  units: "Единицы измерения",
  currency: "Валюта",
  rounding: "Округление",
  nulls: "Обработка null",
  duplicates: "Обработка дубликатов",
  changes: "Необходимые изменения",
  constraints: "Дополнительные требования и ограничения",
} as const;

export type Requirements = Partial<
  Record<keyof typeof requirementLabels, string | null>
> & {
  rules_reviewed: boolean;
  operator_comment?: string | null;
};

export type Revision = {
  id: string;
  publication_id: string | null;
  requirements_revision: number;
  reason: string;
  status: string;
  created_at: string;
};

export type ApprovalState =
  | "pending"
  | "approved"
  | "rejected"
  | "deferred"
  | "changes_requested"
  | "merged"
  | "stale";
export type ProposalAction =
  | "approve"
  | "reject"
  | "defer"
  | "request_changes"
  | "merge"
  | "restore";

export type ApprovalDecision = {
  id: string;
  proposal_id: string;
  publication_id: string | null;
  project_slug: string;
  actor_role: string;
  action: string;
  reason: string;
  comment: string | null;
  previous_status: string;
  new_status: string;
  evidence_version: number;
  created_at: string;
};

export type Approval = {
  id: string;
  project_slug: string;
  approval_mode?: "manual" | "observation" | "semi_auto";
  group_id: string | null;
  decision_status: ApprovalState;
  status: ApprovalState;
  evidence_status: "current" | "changed" | "stale";
  evidence_version: number;
  evidence_digest: string;
  last_decision_id: string | null;
  updated_at: string;
  candidate: Candidate | null;
  build: {
    id: string;
    status: string;
    requirements_revision: number;
    requires_reconsideration: boolean;
  } | null;
  requirements: Requirements | null;
  revision?: Revision | null;
  history: ApprovalDecision[] | null;
};

const base = "/api/v1/approvals";
const path = (id: string) => `${base}/${encodeURIComponent(id)}`;

export type ApprovalMode = {
  project_slug: string;
  mode: "manual" | "observation" | "semi_auto";
  updated_at: string | null;
  semi_auto_available: false;
};

const modePath = (project: string) =>
  `${base}/modes/${encodeURIComponent(project)}`;

export function loadMode(project: string): Promise<ApprovalMode> {
  return request(modePath(project)).then((response) => response.json());
}

export function setMode(
  project: string,
  mode: "manual" | "observation",
): Promise<ApprovalMode> {
  return request(modePath(project), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({ mode }),
  }).then((response) => response.json());
}

export function loadProposals(
  query: URLSearchParams,
  signal: AbortSignal,
): Promise<{ items: Approval[]; total: number }> {
  return request(`${base}?${query}`, { signal }).then((response) =>
    response.json(),
  );
}

export async function loadPendingApprovals(
  signal: AbortSignal,
  project?: string,
): Promise<number> {
  const filters = new URLSearchParams({ status: "pending", limit: "1" });
  if (project) filters.set("project", project);
  const [proposals, publications] = await Promise.all([
    loadProposals(filters, signal),
    loadPublications(filters, signal),
  ]);
  return proposals.total + publications.total;
}

export function loadApprovalHistory(
  query: URLSearchParams,
  signal: AbortSignal,
): Promise<{ items: ApprovalDecision[]; total: number }> {
  return request(`${base}/history?${query}`, { signal }).then((response) =>
    response.json(),
  );
}

export function loadApproval(
  id: string,
  signal?: AbortSignal,
): Promise<Approval> {
  return request(path(id), { signal }).then((response) => response.json());
}

function snapshot(value: Approval) {
  return {
    evidence_version: value.evidence_version,
    evidence_digest: value.evidence_digest,
    expected_decision_id: value.last_decision_id,
  };
}

export async function decideApproval(
  value: Approval,
  action: ProposalAction,
  reason: string,
  comment: string | null,
  requirements: Requirements | null,
  key: string,
  targetId?: string,
): Promise<ApprovalDecision> {
  const target = targetId ? await loadApproval(targetId) : null;
  return request(`${path(value.id)}/decisions`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({
      ...snapshot(value),
      action,
      reason,
      comment,
      requirements,
      request_key: key,
      target: target ? { candidate_id: target.id, ...snapshot(target) } : null,
    }),
  }).then((response) => response.json());
}

export const proposalLabels: Record<string, string> = {
  pending: "Ожидает решения",
  approved: "Одобрено",
  rejected: "Отклонено",
  deferred: "Отложено",
  changes_requested: "На доработке",
  merged: "Объединено",
  stale: "Доказательства устарели",
};
export const evidenceLabels = {
  current: "Актуальны",
  changed: "Обновлены",
  stale: "Устарели",
};

export type PublicationAction =
  | "publish"
  | "reject"
  | "request_revision"
  | "rerun_review"
  | "rerun_tests";
export type Publication = {
  id: string;
  project_slug: string;
  proposal_id: string;
  tool_id: string;
  name: string;
  version_id: string;
  version: string;
  status: string;
  development_status: string;
  requirements_revision: number;
  evidence_version: number;
  evidence_digest: string;
  package_digest: string;
  last_decision_id: string | null;
  created_at: string;
  checks: Record<string, boolean | null>;
  blockers: string[];
  pipeline_id?: string | null;
  test_run_id?: string | null;
  history: ApprovalDecision[];
  approved_requirements?: Requirements | null;
  revision?: Revision | null;
};

export type PublicationPackage = {
  digest: string;
  version_id: string;
  created_at: string;
  source: string;
  previous_version: string | null;
  diff: string[];
  diff_truncated: boolean;
  test_files: string[];
  manifest: {
    input_schema: Record<string, unknown>;
    output_schema: Record<string, unknown>;
    null_policy: string;
    currency: string | null;
    rounding: string | null;
    units: Record<string, string>;
    limitations: string[];
    required_permissions: string[];
    dependencies: { name: string; version: string }[];
  };
};

export const publicationLabels: Record<string, string> = {
  pending: "Ожидает публикации",
  rejected: "Отклонено",
  revision_requested: "На доработке",
  published: "Опубликовано",
};

const publicationPath = (id: string) =>
  `${base}/publications/${encodeURIComponent(id)}`;

export function loadPublications(
  query: URLSearchParams,
  signal: AbortSignal,
): Promise<{ items: Publication[]; total: number }> {
  return request(`${base}/publications?${query}`, { signal }).then((response) =>
    response.json(),
  );
}

export function loadPublication(
  id: string,
  signal: AbortSignal,
): Promise<Publication> {
  return request(publicationPath(id), { signal }).then((response) =>
    response.json(),
  );
}

export function loadPublicationPackage(
  id: string,
  signal: AbortSignal,
): Promise<PublicationPackage> {
  return request(`${publicationPath(id)}/package`, { signal }).then(
    (response) => response.json(),
  );
}

export function decidePublication(
  value: Publication,
  action: PublicationAction,
  reason: string,
  comment: string | null,
  key: string,
  requirements: Requirements | null = null,
): Promise<ApprovalDecision> {
  return request(`${publicationPath(value.id)}/decisions`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({
      version_id: value.version_id,
      package_digest: value.package_digest,
      expected_decision_id: value.last_decision_id,
      action,
      reason,
      comment,
      requirements,
      request_key: key,
    }),
  }).then((response) => response.json());
}
