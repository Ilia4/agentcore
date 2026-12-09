import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PublicationDetail } from "./approval-publication";
import type { Publication } from "./approvals-api";

const draft: Publication = {
  id: "synthetic-publication",
  project_slug: "synthetic-approvals",
  proposal_id: "synthetic-proposal",
  tool_id: "synthetic_median",
  name: "Synthetic draft",
  version_id: "synthetic-version",
  version: "1.0.0",
  status: "pending",
  development_status: "awaiting_publication",
  requirements_revision: 1,
  evidence_version: 1,
  evidence_digest: "a".repeat(64),
  package_digest: "b".repeat(64),
  last_decision_id: null,
  created_at: "2026-01-03T10:00:00Z",
  checks: {
    independent_review: null,
    mandatory_tests: null,
    safe_runtime: false,
  },
  blockers: ["publication_gate_unavailable", "mandatory_tests"],
  history: [],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the unbuilt package as an empty state and keeps all tabs available", () => {
  render(<PublicationDetail value={null} writable saved={vi.fn()} />);
  expect(screen.getByText(/Пакет ещё не создан/)).toBeTruthy();
  expect(
    screen
      .getByRole("navigation", { name: "Детали версии" })
      .querySelectorAll("button"),
  ).toHaveLength(11);
});

it("shows real blocker codes and reads declared tests without recording execution", async () => {
  const fetcher = vi.fn(async () =>
    Response.json({
      digest: draft.package_digest,
      version_id: draft.version_id,
      source: "def run(parameters):\n    return parameters\n",
      test_files: ["tests/test_main.py"],
    }),
  );
  vi.stubGlobal("fetch", fetcher);
  render(<PublicationDetail value={draft} writable saved={vi.fn()} />);
  expect(
    screen.getByText("Технический шлюз публикации ещё недоступен"),
  ).toBeTruthy();
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Опубликовать" })
      .disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Tests" }));
  await screen.findByText("Независимые тесты ещё не запускались.");
  expect(screen.getByText("tests/test_main.py")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Playground" }));
  expect(screen.getByText(/Playground заблокирован/)).toBeTruthy();
  expect(fetcher).toHaveBeenCalledOnce();
});
