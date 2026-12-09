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
  history: ApprovalDecision[] | null;
};

const base = "/api/v1/approvals";
const path = (id: string) => `${base}/${encodeURIComponent(id)}`;

export function loadProposals(
  query: URLSearchParams,
  signal: AbortSignal,
): Promise<{ items: Approval[]; total: number }> {
  return request(`${base}?${query}`, { signal }).then((response) =>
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
