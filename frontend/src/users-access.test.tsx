import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { UsersAccess } from "./users-access";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("opens the exact registration and submits a protected approval", async () => {
  let decided = false;
  const fetcher = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      decided = true;
      return Response.json({ status: "active" });
    }
    return Response.json({
      items: [
        {
          id: "synthetic-identity",
          username: "synthetic-applicant",
          display_name: "Synthetic Applicant",
          registration_comment: null,
          role_name: "viewer",
          status: decided ? "active" : "pending",
          created_at: "2026-01-01T00:00:00Z",
          reviewed_at: null,
          last_login_at: null,
          active_sessions: 0,
          projects: [],
          is_platform_owner: false,
        },
      ],
      total: 1,
    });
  });
  vi.stubGlobal("fetch", fetcher);
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-csrf",
  );
  const changed = vi.fn();
  render(
    <UsersAccess
      config={{ mode: "approval_required", pending: 1 }}
      identity="synthetic-identity"
      changed={changed}
    />,
  );
  expect(await screen.findByText("Synthetic Applicant")).toBeTruthy();
  expect(fetcher.mock.calls[0][0]).toContain("identity=synthetic-identity");
  fireEvent.click(screen.getByRole("button", { name: "Одобрить" }));
  expect(await screen.findByText("Изменения сохранены.")).toBeTruthy();
  const [path, init] =
    fetcher.mock.calls.find(([, init]) => init?.method === "POST") ?? [];
  expect(path).toContain("/registrations/synthetic-identity/decision");
  expect(new Headers(init?.headers).get("X-CSRF-Token")).toBe("synthetic-csrf");
  expect(changed).toHaveBeenCalledOnce();
});
