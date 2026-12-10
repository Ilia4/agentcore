import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PlatformSettings } from "./platform-settings";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("keeps execution policy read-only and updates opt-in delivery through protected API", async () => {
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-fixture",
  );
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.includes("/admin/settings"))
      return Response.json({
        telegram_configured: true,
        execution: {
          mode: "disabled",
          policy_version: "agentcore-sandbox-v1",
          parallel_limit: 2,
          agent_queue_limit: 8,
          project_queue_limit: 24,
          sandbox_adapter_available: false,
        },
      });
    return Response.json({ telegram: init?.method === "PUT" });
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <PlatformSettings
      project="synthetic-settings"
      admin
      owner
      appearance={null}
      changed={() => {}}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Политика исполнения" }));
  expect(await screen.findByText("agentcore-sandbox-v1")).toBeTruthy();
  expect(screen.queryByRole("combobox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Уведомления" }));
  const toggle = await screen.findByRole("checkbox");
  expect((toggle as HTMLInputElement).checked).toBe(false);
  fireEvent.click(toggle);
  await waitFor(() => expect((toggle as HTMLInputElement).checked).toBe(true));
  const sent = fetcher.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(sent?.[0]).toBe("/api/v1/workspace/notifications/preferences");
  expect(new Headers(sent?.[1]?.headers).get("X-CSRF-Token")).toBe(
    "synthetic-fixture",
  );
});
