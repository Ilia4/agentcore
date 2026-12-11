import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PasswordForm, RegistrationForm } from "./access";
import { LocaleProvider } from "./locale";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows closed registration", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ mode: "closed" })),
  );
  render(<RegistrationForm back={() => {}} />);
  expect(await screen.findByText("Регистрация закрыта.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Отправить заявку" })).toBeNull();
});

it("submits a synthetic application and shows pending without signing in", async () => {
  const fetcher = vi.fn(async (_url: string, init?: RequestInit) =>
    init?.method === "POST"
      ? Response.json({ status: "pending" }, { status: 202 })
      : Response.json({ mode: "approval_required" }),
  );
  vi.stubGlobal("fetch", fetcher);
  render(<RegistrationForm back={() => {}} />);
  for (const [label, value] of [
    ["Имя", "Synthetic applicant"],
    ["Имя пользователя", "synthetic-applicant"],
    ["Пароль", "synthetic fixture credential"],
    ["Повтор пароля", "synthetic fixture credential"],
  ]) {
    fireEvent.change(await screen.findByLabelText(label, { exact: true }), {
      target: { value },
    });
  }
  fireEvent.click(screen.getByRole("button", { name: "Отправить заявку" }));
  expect(await screen.findByText(/Заявка на рассмотрении/)).toBeTruthy();
  const [, posted] =
    fetcher.mock.calls.find(([, init]) => init?.method === "POST") ?? [];
  expect(new Headers(posted?.headers).get("X-AgentCore-Request")).toBe("1");
});

it("shows a neutral expired recovery error", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({ code: "invalid_reset" }, { status: 403 }),
    ),
  );
  render(<PasswordForm back={() => {}} />);
  fireEvent.change(screen.getByLabelText("Одноразовый код"), {
    target: { value: "A".repeat(43) },
  });
  fireEvent.change(screen.getByLabelText("Новый пароль"), {
    target: { value: "synthetic fixture password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Обновить пароль" }));
  expect((await screen.findByRole("alert")).textContent).toContain("истёк");
});

it("shows the English invite-only form and validates matching passwords", async () => {
  const fetcher = vi.fn(async () => Response.json({ mode: "invite_only" }));
  vi.stubGlobal("fetch", fetcher);
  render(
    <LocaleProvider language="en">
      <RegistrationForm back={() => {}} />
    </LocaleProvider>,
  );
  expect(await screen.findByLabelText("Invitation code")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Password", { exact: true }), {
    target: { value: "different synthetic password" },
  });
  const form = screen
    .getByRole("button", { name: "Submit request" })
    .closest("form");
  if (!form) throw new Error("Missing registration form");
  fireEvent.submit(form);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Passwords must match.",
  );
  expect(fetcher).toHaveBeenCalledTimes(1);
});
