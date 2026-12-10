import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProposalDetail } from "./approval-proposal";
import { ApprovalsBadge, ApprovalsPage } from "./approvals";
import type { Approval } from "./approvals-api";

const sample: Approval = {
  id: "synthetic-proposal",
  project_slug: "synthetic-approvals",
  group_id: null,
  decision_status: "pending",
  status: "pending",
  evidence_status: "current",
  evidence_version: 1,
  evidence_digest: "a".repeat(64),
  last_decision_id: null,
  updated_at: "2026-01-03T10:00:00Z",
  candidate: null,
  build: null,
  requirements: null,
  history: [],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("requires manual review and submits the exact evidence and edited business rules", async () => {
  const saved = vi.fn();
  const fetcher = vi.fn(async () =>
    Response.json({ id: "synthetic-decision" }),
  );
  vi.stubGlobal("fetch", fetcher);
  render(
    <ProposalDetail
      proposal={sample}
      writable
      saved={saved}
      reload={vi.fn()}
    />,
  );
  expect(screen.getByText(/Одинаковая структура не гарантирует/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Одобрить создание" }));
  const form = screen.getByRole("form", { name: "Решение по предложению" });
  const reviewed = within(form).getByRole("checkbox");
  expect(reviewed.hasAttribute("required")).toBe(true);
  fireEvent.click(reviewed);
  fireEvent.change(within(form).getByLabelText("Причина"), {
    target: { value: "reviewed" },
  });
  fireEvent.change(within(form).getByLabelText("Правила фильтрации"), {
    target: { value: "Exclude synthetic draft state" },
  });
  fireEvent.submit(form);
  await screen.findByText(/Одинаковая структура/);
  const call = (fetcher.mock.calls as unknown as [string, RequestInit][])[0];
  expect(call[0]).toBe("/api/v1/approvals/synthetic-proposal/decisions");
  expect(JSON.parse(String(call[1].body))).toMatchObject({
    action: "approve",
    evidence_version: 1,
    evidence_digest: sample.evidence_digest,
    expected_decision_id: null,
    requirements: {
      rules_reviewed: true,
      filtering: "Exclude synthetic draft state",
    },
  });
});

it("requires a reload after a conflict and displays missing forecasts without zeros", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({ code: "approval_evidence_changed" }, { status: 409 }),
    ),
  );
  const reload = vi.fn();
  render(
    <ProposalDetail
      proposal={sample}
      writable
      saved={vi.fn()}
      reload={reload}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Economics" }));
  expect(
    screen.getByText("Токены Builder").nextElementSibling?.textContent,
  ).toBe("Неизвестно");
  fireEvent.click(screen.getByRole("button", { name: "Отложить" }));
  fireEvent.submit(screen.getByRole("form"));
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Обновить карточку" }));
  expect(reload).toHaveBeenCalledOnce();
});

it("shows a real queue count and recovers from a list error", async () => {
  let unavailable = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.includes("/publications"))
        return Response.json({ items: [], total: 0 });
      if (path.includes("limit=1&") || path.endsWith("limit=1")) {
        return Response.json({ items: [sample], total: 3 });
      }
      return unavailable
        ? Response.json({}, { status: 503 })
        : Response.json({ items: [], total: 0 });
    }),
  );
  render(
    <>
      <ApprovalsBadge />
      <ApprovalsPage actorRole="admin" changed={vi.fn()} />
    </>,
  );
  expect(screen.getByText("Загружаем очередь…")).toBeTruthy();
  await screen.findByText("3");
  await screen.findByRole("alert");
  unavailable = false;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  await screen.findByText("В этой очереди пока нет записей.");
});
