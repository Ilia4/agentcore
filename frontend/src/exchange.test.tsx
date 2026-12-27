import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Exchange } from "./exchange";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("shows errors, retries and separates quarantine", async () => {
  const fetch = vi
    .fn()
    .mockRejectedValueOnce(Error())
    .mockImplementation(async (path: string) =>
      Response.json(
        path.includes("library")
          ? [
              {
                id: "synthetic",
                slug: "synthetic-summary",
                agent: "Synthetic Hermes",
                created_at: "2026-01-01",
                status: "quarantined",
                files: ["SKILL.md"],
                revision: 1,
              },
            ]
          : [],
      ),
    );
  vi.stubGlobal("fetch", fetch);
  render(<Exchange admin={false} />);
  expect(screen.getByRole("status")).toBeTruthy();
  fireEvent.click(await screen.findByText("Повторить"));
  expect(
    await screen.findByText("В этом разделе пока нет навыков"),
  ).toBeTruthy();
  fireEvent.click(screen.getByText("Новые навыки"));
  expect(screen.getByText("synthetic-summary")).toBeTruthy();
  expect(screen.queryByText("Отозвать")).toBeNull();
  fireEvent.click(screen.getByText("Аналитика"));
  expect(screen.getByText("Нет измерений")).toBeTruthy();
});
