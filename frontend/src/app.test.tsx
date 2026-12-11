import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./app";

const syntheticProfile = {
  id: "synthetic-id",
  username: "synthetic-user",
  role: "viewer",
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  history.replaceState(null, "", "/");
});

describe("AgentCore UI", () => {
  it("shows loading before the signed-out state and renders an authentication error", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ code: "unauthenticated" }, { status: 401 }),
      )
      .mockResolvedValueOnce(
        Response.json({ code: "invalid_credentials" }, { status: 401 }),
      );
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    expect(screen.getByRole("status").textContent).toContain(
      "Проверяем сессию",
    );
    await screen.findByRole("heading", { name: "Вход в AgentCore" });
    fireEvent.change(screen.getByLabelText("Имя пользователя"), {
      target: { value: "synthetic-user" },
    });
    fireEvent.change(screen.getByLabelText("Пароль"), {
      target: { value: "synthetic-only" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Войти" }));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Проверьте",
    );
    expect(fetch.mock.calls[1][1].headers.get("X-AgentCore-Request")).toBe("1");
  });

  it("switches the signed-out login and its errors to English", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({ code: "invalid_credentials" }, { status: 401 }),
      ),
    );
    render(<App />);
    await screen.findByRole("heading", { name: "Вход в AgentCore" });
    fireEvent.change(screen.getByLabelText("Язык / Language"), {
      target: { value: "en" },
    });
    await screen.findByRole("heading", { name: "Sign in to AgentCore" });
    fireEvent.change(screen.getByLabelText("Username"), {
      target: { value: "synthetic-user" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "synthetic-only" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Check your username and password.",
    );
  });

  it("reports DB readiness from the API and refreshes the result", async () => {
    history.replaceState(null, "", "#system-status");
    let databaseReady = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        switch (path) {
          case "/api/v1/auth/session":
            return Response.json(syntheticProfile);
          case "/api/v1":
            return Response.json({ api_version: "v1" });
          case "/health/live":
            return Response.json({ status: "live" });
          case "/health/ready":
            return databaseReady
              ? Response.json({ status: "ready" })
              : Response.json({ code: "not_ready" }, { status: 503 });
          default:
            throw new Error("Unexpected synthetic request");
        }
      }),
    );
    render(<App />);
    await screen.findByText("Не готова");
    expect(screen.getByText("v1")).toBeTruthy();
    databaseReady = true;
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await screen.findByText("Готова");
    fireEvent.click(screen.getByRole("button", { name: "Тёмная тема" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("shows a status error if an API request fails", async () => {
    history.replaceState(null, "", "#system-status");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        if (path === "/api/v1/auth/session")
          return Response.json(syntheticProfile);
        throw new Error("Synthetic network error");
      }),
    );
    render(<App />);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Не удалось получить состояние",
    );
  });

  it("shows admin agent loading, empty, activity and error states", async () => {
    history.replaceState(null, "", "#agents");
    let agents: "empty" | "ready" | "error" = "empty";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        if (path.startsWith("/api/v1/workspace/agents?")) {
          if (agents === "error") throw new Error("Synthetic network error");
          return Response.json({
            total: agents === "empty" ? 0 : 1,
            items:
              agents === "empty"
                ? []
                : [
                    {
                      id: "synthetic-agent-id",
                      name: "synthetic Hermes",
                      runtime: "hermes",
                      project_slug: "synthetic-project",
                      state: "unknown",
                      key_state: "missing",
                      last_activity_at: "2026-01-01T10:00:00Z",
                      last_heartbeat_at: null,
                      tasks: 0,
                      known_token_rows: 0,
                      usage_rows: 0,
                      total_tokens: null,
                    },
                  ],
          });
        }
        switch (path) {
          case "/api/v1/auth/session":
            return Response.json({ ...syntheticProfile, role: "admin" });
          case "/api/v1":
            return Response.json({ api_version: "v1" });
          case "/health/live":
            return Response.json({ status: "live" });
          case "/health/ready":
            return Response.json({ status: "ready" });
          default:
            throw new Error("Unexpected synthetic request");
        }
      }),
    );
    render(<App />);
    await screen.findByText("Агенты пока не зарегистрированы.");
    agents = "ready";
    fireEvent.click(screen.getByRole("button", { name: "Обновить список" }));
    await screen.findByText("synthetic Hermes");
    expect(
      within(screen.getByRole("table")).getByText("Статус неизвестен"),
    ).toBeTruthy();
    agents = "error";
    fireEvent.click(screen.getByRole("button", { name: "Обновить список" }));
    await screen.findByText("Не удалось получить список агентов.");
  });

  it("restores the selected navigation language", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        if (path === "/api/v1/auth/session")
          return Response.json(syntheticProfile);
        return Response.json({ items: [], total: 0 });
      }),
    );
    history.replaceState(null, "", "#jobs");
    const first = render(<App />);
    await screen.findByRole("navigation", { name: "Основное меню" });
    fireEvent.change(screen.getByLabelText("Язык / Language"), {
      target: { value: "en" },
    });
    expect(
      await screen.findByRole("navigation", { name: "Main navigation" }),
    ).toBeTruthy();
    expect(document.documentElement.lang).toBe("en");
    first.unmount();
    render(<App />);
    expect(
      await screen.findByRole("searchbox", { name: "Global search" }),
    ).toBeTruthy();
  });
});
