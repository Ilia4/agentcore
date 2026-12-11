import { type FormEvent, useState } from "react";
import { ApiError, csrfToken, request } from "./api";
import { useText } from "./locale";
import { useRemote } from "./use-remote";

type RegistrationMode = "closed" | "approval_required" | "invite_only";

async function options(signal: AbortSignal): Promise<RegistrationMode> {
  const response = await request("/api/v1/auth/registration", { signal });
  return (await response.json()).mode;
}

function message(error: unknown, t: ReturnType<typeof useText>): string {
  if (error instanceof ApiError) {
    if (error.status === 429)
      return t([
        "Слишком много попыток. Повторите через минуту.",
        "Too many attempts. Try again in a minute.",
      ]);
    if (error.code === "registration_closed")
      return t(["Регистрация закрыта.", "Registration is closed."]);
    if (error.code === "invalid_invite")
      return t([
        "Приглашение недействительно или истекло.",
        "The invitation is invalid or has expired.",
      ]);
    if (error.code === "invalid_reset")
      return t([
        "Код восстановления недействителен или истёк.",
        "The recovery code is invalid or has expired.",
      ]);
    if (error.code === "invalid_credentials")
      return t(["Проверьте текущий пароль.", "Check your current password."]);
    if (error.status === 422)
      return t([
        "Проверьте значения полей формы.",
        "Check the values in the form.",
      ]);
  }
  return t([
    "Не удалось выполнить запрос. Повторите попытку.",
    "The request failed. Try again.",
  ]);
}

function submitAccess(path: string, values: FormData, signedIn: boolean) {
  return request(`/api/v1/auth/${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-AgentCore-Request": "1",
      ...(signedIn ? { "X-CSRF-Token": csrfToken() } : {}),
    },
    body: JSON.stringify(Object.fromEntries(values)),
  });
}

function AccessForm({
  path,
  failure,
  finished,
  label,
  children,
  signedIn = false,
}: {
  path: string;
  failure?: (form: FormData) => string | undefined;
  finished: () => void;
  label: string;
  children: React.ReactNode;
  signedIn?: boolean;
}) {
  const t = useText();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const problem = failure?.(values);
    if (problem) {
      setError(problem);
      return;
    }
    setPending(true);
    setError(undefined);
    try {
      await submitAccess(path, values, signedIn);
      form.reset();
      finished();
    } catch (error) {
      setError(message(error, t));
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} aria-busy={pending}>
      {children}
      {error && (
        <p className="feedback error" role="alert">
          {error}
        </p>
      )}
      <button className="button primary" disabled={pending} type="submit">
        {pending ? t(["Отправляем…", "Submitting…"]) : label}
      </button>
    </form>
  );
}

export function RegistrationForm({ back }: { back: () => void }) {
  const t = useText();
  const { state, reload } = useRemote(options);
  const [sent, setSent] = useState(false);
  return (
    <section className="login-card">
      <h1>{t(["Регистрация", "Registration"])}</h1>
      {sent ? (
        <p className="feedback" role="status">
          {t([
            "Заявка на рассмотрении. После подтверждения можно войти.",
            "Your request is pending. You can sign in once it is approved.",
          ])}
        </p>
      ) : state.kind === "loading" ? (
        <p className="feedback" role="status">
          {t([
            "Проверяем доступность регистрации…",
            "Checking registration availability…",
          ])}
        </p>
      ) : state.kind === "error" ? (
        <div className="feedback error" role="alert">
          <p>
            {t([
              "Не удалось проверить регистрацию.",
              "Could not check registration availability.",
            ])}
          </p>
          <button type="button" className="button" onClick={reload}>
            {t(["Повторить", "Retry"])}
          </button>
        </div>
      ) : state.value === "closed" ? (
        <p className="feedback">
          {t(["Регистрация закрыта.", "Registration is closed."])}
        </p>
      ) : (
        <AccessForm
          path="registration"
          label={t(["Отправить заявку", "Submit request"])}
          finished={() => setSent(true)}
          failure={(form) =>
            form.get("password") !== form.get("confirm_password")
              ? t(["Пароли должны совпадать.", "Passwords must match."])
              : undefined
          }
        >
          <label>
            {t(["Имя", "Name"])}
            <input name="name" autoComplete="name" required maxLength={120} />
          </label>
          <label>
            {t(["Имя пользователя", "Username"])}
            <input
              name="username"
              autoComplete="username"
              required
              pattern="[a-z0-9][a-z0-9._\-]{2,63}"
              maxLength={64}
            />
          </label>
          <label>
            {t(["Пароль", "Password"])}
            <input
              name="password"
              type="password"
              autoComplete="new-password"
              required
              minLength={14}
              maxLength={256}
            />
          </label>
          <label>
            {t(["Повтор пароля", "Confirm password"])}
            <input
              name="confirm_password"
              type="password"
              autoComplete="new-password"
              required
              minLength={14}
              maxLength={256}
            />
          </label>
          {state.value === "invite_only" && (
            <label>
              {t(["Код приглашения", "Invitation code"])}
              <input
                name="invite"
                type="password"
                autoComplete="off"
                required
                minLength={43}
                maxLength={43}
              />
            </label>
          )}
          <label>
            {t(["Комментарий о цели доступа", "Reason for requesting access"])}
            <textarea name="comment" maxLength={500} />
          </label>
        </AccessForm>
      )}
      <button className="button" type="button" onClick={back}>
        {t(["Ко входу", "Back to sign-in"])}
      </button>
    </section>
  );
}

export function PasswordForm({
  back,
  signedIn = false,
}: {
  back: () => void;
  signedIn?: boolean;
}) {
  const t = useText();
  const [done, setDone] = useState(false);
  return (
    <section className="login-card">
      <h1>
        {signedIn
          ? t(["Смена пароля", "Change password"])
          : t(["Восстановление доступа", "Recover access"])}
      </h1>
      {done ? (
        <p className="feedback" role="status">
          {t([
            "Пароль обновлён. Войдите с новым паролем.",
            "Password updated. Sign in with your new password.",
          ])}
        </p>
      ) : (
        <AccessForm
          path={signedIn ? "password/change" : "password/recover"}
          signedIn={signedIn}
          label={t(["Обновить пароль", "Update password"])}
          finished={() => (signedIn ? back() : setDone(true))}
        >
          {signedIn ? (
            <label>
              {t(["Текущий пароль", "Current password"])}
              <input
                name="current_password"
                type="password"
                autoComplete="current-password"
                required
                maxLength={256}
              />
            </label>
          ) : (
            <label>
              {t(["Одноразовый код", "One-time code"])}
              <input
                name="token"
                type="password"
                autoComplete="one-time-code"
                required
                minLength={43}
                maxLength={43}
              />
            </label>
          )}
          <label>
            {t(["Новый пароль", "New password"])}
            <input
              name="password"
              type="password"
              autoComplete="new-password"
              required
              minLength={14}
              maxLength={256}
            />
          </label>
        </AccessForm>
      )}
      {!signedIn && (
        <button className="button" type="button" onClick={back}>
          {t(["Ко входу", "Back to sign-in"])}
        </button>
      )}
    </section>
  );
}
