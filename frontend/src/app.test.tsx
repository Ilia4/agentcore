import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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

  it("reports DB readiness from the API and refreshes the result", async () => {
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
});
