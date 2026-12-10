import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WorkspaceShell } from "./workspace-shell";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("searches the selected project and links to the real destination", async () => {
  const fetcher = vi.fn(async (path: string) => {
    if (path.includes("/search")) {
      return Response.json([
        {
          identity: "synthetic-experiment",
          kind: "experiment",
          title: "Synthetic Excel experiment",
          project: "synthetic-alpha",
        },
      ]);
    }
    if (path.includes("/projects"))
      return Response.json({ items: ["synthetic-alpha", "synthetic-beta"] });
    if (path.includes("/job-index"))
      return Response.json({ active: 2, items: [] });
    if (path.includes("/publications"))
      return Response.json({ items: [], total: 3 });
    return Response.json({ items: [], total: 4 });
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <WorkspaceShell
      current="#status"
      profile={{
        id: "synthetic-viewer",
        username: "synthetic-viewer",
        role: "viewer",
      }}
      roleCaption="Наблюдатель"
      brand="AgentCore"
      themeButton={null}
      signOut={() => {}}
      leaving={false}
      logoutError={false}
      approvalsVersion={0}
      project="synthetic-alpha"
      selectProject={() => {}}
    >
      <main>Overview</main>
    </WorkspaceShell>,
  );
  expect(
    screen.queryByRole("link", { name: "Пользователи и доступ" }),
  ).toBeNull();
  expect(screen.queryByRole("link", { name: "Агенты" })).toBeNull();
  expect(await screen.findByLabelText("Текущий проект")).toBeTruthy();
  const search = screen.getByRole("searchbox", { name: "Глобальный поиск" });
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  expect(document.activeElement).toBe(search);
  fireEvent.change(search, { target: { value: "Excel" } });
  const hit = await screen.findByRole("link", {
    name: /Synthetic Excel experiment/,
  });
  fireEvent.keyDown(search, { key: "ArrowDown" });
  expect(document.activeElement).toBe(hit);
  expect(hit.getAttribute("href")).toBe(
    "#evaluation?experiment=synthetic-experiment&project=synthetic-alpha",
  );
  expect(
    screen.getByRole("link", { name: "Задания и активность" }).textContent,
  ).toContain("2");
  expect(
    screen.getByRole("link", { name: "Согласования" }).textContent,
  ).toContain("7");
  expect(
    fetcher.mock.calls.some(([path]) =>
      path.includes("project=synthetic-alpha"),
    ),
  ).toBe(true);
});
