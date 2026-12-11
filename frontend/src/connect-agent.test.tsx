import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ConnectAgentPage } from "./connect-agent";
import { LocaleProvider } from "./locale";

const profile = {
  id: "synthetic-owner",
  username: "Synthetic owner",
  role: "admin",
} as const;
const agent = {
  id: "synthetic-agent",
  name: "Synthetic Hermes",
  runtime: "hermes",
  runtime_version: "synthetic",
  status: "active",
  project_slug: "synthetic-tools",
  last_activity_at: null,
  last_heartbeat_at: null,
};
const expires = "2099-01-03T10:00:00Z";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("shows loading, empty and error and retries the overview", async () => {
  let failing = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (failing) return Response.json({}, { status: 503 });
      return Response.json(
        path.includes("/agent-owners") ? [profile] : { items: [], total: 0 },
      );
    }),
  );
  render(<ConnectAgentPage profile={profile} />);
  expect(screen.getByText("Загружаем подключения…")).toBeTruthy();
  await screen.findByRole("alert");
  failing = false;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  await screen.findByText("Агенты пока не зарегистрированы.");
});

it("localizes the invitation and download controls in English", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) =>
      Response.json(
        path.includes("/agent-owners") ? [profile] : { items: [], total: 0 },
      ),
    ),
  );
  render(
    <LocaleProvider language="en">
      <ConnectAgentPage profile={profile} />
    </LocaleProvider>,
  );
  expect(
    await screen.findByRole("heading", { name: "One-time invitation" }),
  ).toBeTruthy();
  expect(screen.getByLabelText("Project")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Download Connector 0.1.0" }),
  ).toBeTruthy();
  expect(screen.getByText("No agents have been registered.")).toBeTruthy();
});

it("creates invitation and rotates, revokes and disables with protected mutations", async () => {
  vi.spyOn(document, "cookie", "get").mockReturnValue(
    "agentcore_csrf=synthetic-fixture",
  );
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.includes("/agent-owners")) return Response.json([profile]);
    if (path.includes("/agent-invitations"))
      return Response.json({ token: "synthetic-invite", expires_at: expires });
    if (path.endsWith("/rotate"))
      return Response.json({
        token: "synthetic-replacement",
        expires_at: expires,
      });
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    if (path.endsWith("/status"))
      return Response.json({ ...agent, status: "disabled" });
    if (path.endsWith("/monitoring"))
      return Response.json({
        connector_version: "0.1.0",
        collection_mode: "manual",
        telemetry_enabled: true,
        reported_at: null,
        last_event_at: null,
        last_connection_error: null,
        last_connection_error_at: null,
        scripts_accepted: 1,
        confirmed_executions: 1,
        observed_calls: 3,
        known_calls: 2,
        session_snapshots: 1,
        telemetry_coverage: null,
        key_status: "active",
        scopes: ["tools:search"],
      });
    if (path.includes("/keys?"))
      return Response.json({
        items: [
          {
            id: "synthetic-key",
            scopes: ["tools:search"],
            expires_at: expires,
            revoked_at: null,
          },
        ],
      });
    return Response.json({ items: [agent], total: 1 });
  });
  vi.stubGlobal("fetch", fetcher);
  render(<ConnectAgentPage profile={profile} />);
  fireEvent.change(await screen.findByLabelText("Проект"), {
    target: { value: "synthetic-tools" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Создать приглашение" }));
  const invitation = await screen.findByRole("region", {
    name: "Код приглашения",
  });
  expect(within(invitation).getByDisplayValue("synthetic-invite")).toBeTruthy();
  fireEvent.click(within(invitation).getByRole("button", { name: "Скрыть" }));
  expect(screen.queryByDisplayValue("synthetic-invite")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: /Synthetic Hermes/ }));
  await screen.findByText(/Счётчики у 2 из 3 наблюдавшихся вызовов/);
  const confirm = () =>
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
  fireEvent.click(await screen.findByRole("button", { name: "Заменить ключ" }));
  confirm();
  const replacement = await screen.findByRole("region", {
    name: "Новый ключ агента",
  });
  expect(
    within(replacement).getByDisplayValue("synthetic-replacement"),
  ).toBeTruthy();
  fireEvent.click(within(replacement).getByRole("button", { name: "Скрыть" }));
  fireEvent.click(await screen.findByRole("button", { name: "Отозвать ключ" }));
  confirm();
  await screen.findByRole("button", { name: "Отозвать ключ" });
  fireEvent.click(screen.getByRole("button", { name: "Отключить агента" }));
  confirm();
  await screen.findByRole("button", { name: "Включить агента" });

  const writes = fetcher.mock.calls.filter(([, init]) => init?.method);
  expect(writes.map(([, init]) => init?.method)).toEqual([
    "POST",
    "POST",
    "DELETE",
    "PATCH",
  ]);
  for (const [, init] of writes) {
    expect(new Headers(init?.headers).get("X-CSRF-Token")).toBe(
      "synthetic-fixture",
    );
  }
  expect(JSON.parse(String(writes[0][1]?.body))).toEqual({
    owner_id: "synthetic-owner",
    project_slug: "synthetic-tools",
    scopes: ["tools:search"],
    hours: 24,
  });
});
