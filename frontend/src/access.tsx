import { type FormEvent, useState } from "react";
import { ApiError, csrfToken, request } from "./api";
import { useRemote } from "./use-remote";

type RegistrationMode = "closed" | "approval_required" | "invite_only";

async function options(signal: AbortSignal): Promise<RegistrationMode> {
  const response = await request("/api/v1/auth/registration", { signal });
  return (await response.json()).mode;
}

function message(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429)
      return "Слишком много попыток. Повторите через минуту.";
    if (error.code === "registration_closed") return "Регистрация закрыта.";
    if (error.code === "invalid_invite")
      return "Приглашение недействительно или истекло.";
    if (error.code === "invalid_reset")
      return "Код восстановления недействителен или истёк.";
    if (error.code === "invalid_credentials")
      return "Проверьте текущий пароль.";
    if (error.status === 422) return "Проверьте значения полей формы.";
  }
  return "Не удалось выполнить запрос. Повторите попытку.";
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
      setError(message(error));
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
        {pending ? "Отправляем…" : label}
      </button>
    </form>
  );
}

export function RegistrationForm({ back }: { back: () => void }) {
  const { state, reload } = useRemote(options);
  const [sent, setSent] = useState(false);
  return (
    <section className="login-card">
      <h1>Регистрация</h1>
      {sent ? (
        <p className="feedback" role="status">
          Заявка на рассмотрении. После подтверждения можно войти.
        </p>
      ) : state.kind === "loading" ? (
        <p className="feedback" role="status">
          Проверяем доступность регистрации…
        </p>
      ) : state.kind === "error" ? (
        <div className="feedback error" role="alert">
          <p>Не удалось проверить регистрацию.</p>
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </div>
      ) : state.value === "closed" ? (
        <p className="feedback">Регистрация закрыта.</p>
      ) : (
        <AccessForm
          path="registration"
          label="Отправить заявку"
          finished={() => setSent(true)}
          failure={(form) =>
            form.get("password") !== form.get("confirm_password")
              ? "Пароли должны совпадать."
              : undefined
          }
        >
          <label>
            Имя
            <input name="name" autoComplete="name" required maxLength={120} />
          </label>
          <label>
            Имя пользователя
            <input
              name="username"
              autoComplete="username"
              required
              pattern="[a-z0-9][a-z0-9._\-]{2,63}"
              maxLength={64}
            />
          </label>
          <label>
            Пароль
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
            Повтор пароля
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
              Код приглашения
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
            Комментарий о цели доступа
            <textarea name="comment" maxLength={500} />
          </label>
        </AccessForm>
      )}
      <button className="button" type="button" onClick={back}>
        Ко входу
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
  const [done, setDone] = useState(false);
  return (
    <section className="login-card">
      <h1>{signedIn ? "Смена пароля" : "Восстановление доступа"}</h1>
      {done ? (
        <p className="feedback" role="status">
          Пароль обновлён. Войдите с новым паролем.
        </p>
      ) : (
        <AccessForm
          path={signedIn ? "password/change" : "password/recover"}
          signedIn={signedIn}
          label="Обновить пароль"
          finished={() => (signedIn ? back() : setDone(true))}
        >
          {signedIn ? (
            <label>
              Текущий пароль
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
              Одноразовый код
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
            Новый пароль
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
          Ко входу
        </button>
      )}
    </section>
  );
}
