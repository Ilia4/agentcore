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
          identity: "synthetic-run",
          kind: "pipeline",
          title: "Synthetic Excel pipeline",
          project: "synthetic-alpha",
        },
      ]);
    }
    if (path.includes("/projects"))
      return Response.json({ items: ["synthetic-alpha", "synthetic-beta"] });
    return Response.json({ items: [], total: 0 });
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
  expect(screen.queryByRole("link", { name: "Users & Access" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Agents" })).toBeNull();
  expect(await screen.findByLabelText("Текущий проект")).toBeTruthy();
  fireEvent.change(
    screen.getByRole("searchbox", { name: "Глобальный поиск" }),
    {
      target: { value: "Excel" },
    },
  );
  const hit = await screen.findByRole("link", {
    name: /Synthetic Excel pipeline/,
  });
  expect(hit.getAttribute("href")).toBe(
    "#build-pipeline?run=synthetic-run&project=synthetic-alpha",
  );
  expect(
    fetcher.mock.calls.some(([path]) =>
      path.includes("project=synthetic-alpha"),
    ),
  ).toBe(true);
});
