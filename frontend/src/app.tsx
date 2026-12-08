import {
  type FormEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  type Profile,
  serviceStatus,
  session,
  signIn,
  signInError,
  signOut,
} from "./api";

type Theme = "light" | "dark";
type Load<T> =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; value: T };

function useRemote<T>(load: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState<Load<T>>({ kind: "loading" });
  const current = useRef<AbortController | null>(null);

  const reload = useCallback(() => {
    current.current?.abort();
    const request = new AbortController();
    current.current = request;
    setState({ kind: "loading" });
    load(request.signal).then(
      (value) => {
        if (!request.signal.aborted) setState({ kind: "ready", value });
      },
      () => {
        if (!request.signal.aborted) setState({ kind: "error" });
      },
    );
  }, [load]);

  useEffect(() => {
    reload();
    return () => current.current?.abort();
  }, [reload]);

  return { state, setState, reload };
}

const roleLabels = {
  admin: "Администратор",
  reviewer: "Ревьюер",
  viewer: "Наблюдатель",
};

function initialTheme(): Theme {
  const saved = localStorage.getItem("agentcore-theme");
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

function Brand() {
  return (
    <span className="brand">
      <span className="brand-mark" aria-hidden="true">
        A
      </span>
      AgentCore
    </span>
  );
}

function Frame({
  children,
  themeButton,
}: {
  children: ReactNode;
  themeButton: ReactNode;
}) {
  return (
    <div className="access">
      <header className="access-header">
        <Brand />
        {themeButton}
      </header>
      <main className="access-content">{children}</main>
    </div>
  );
}

function Login({ onSuccess }: { onSuccess: (profile: Profile) => void }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setPending(true);
    setError(undefined);
    try {
      onSuccess(
        await signIn(
          String(values.get("username") ?? ""),
          String(values.get("password") ?? ""),
        ),
      );
    } catch (error) {
      setError(signInError(error));
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="login-card">
      <h1>Вход в AgentCore</h1>
      <form onSubmit={submit} aria-busy={pending}>
        <label>
          Имя пользователя
          <input
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            required
            maxLength={64}
          />
        </label>
        <label>
          Пароль
          <input
            name="password"
            type="password"
            autoComplete="current-password"
            required
            maxLength={256}
          />
        </label>
        {error && (
          <p className="feedback error" role="alert">
            {error}
          </p>
        )}
        <button className="button primary" disabled={pending} type="submit">
          {pending ? "Выполняется вход…" : "Войти"}
        </button>
      </form>
    </section>
  );
}

function StatusPage() {
  const { state: status, reload } = useRemote(serviceStatus);

  return (
    <main className="content" id="status">
      <header className="page-heading">
        <h1>Состояние сервиса</h1>
        <button
          type="button"
          className="button"
          onClick={reload}
          disabled={status.kind === "loading"}
        >
          Обновить
        </button>
      </header>
      {status.kind === "loading" && (
        <p className="feedback" role="status">
          Проверяем состояние…
        </p>
      )}
      {status.kind === "error" && (
        <p className="feedback error" role="alert">
          Не удалось получить состояние. Повторите проверку.
        </p>
      )}
      {status.kind === "ready" && (
        <>
          <dl className="metrics" aria-label="Результаты проверки">
            <div className="metric">
              <dt>Backend</dt>
              <dd>
                <span className="indicator good" /> Доступен
              </dd>
            </div>
            <div className="metric">
              <dt>Готовность БД</dt>
              <dd>
                <span
                  className={
                    status.value.databaseReady
                      ? "indicator good"
                      : "indicator warn"
                  }
                />
                {status.value.databaseReady ? "Готова" : "Не готова"}
              </dd>
            </div>
            <div className="metric">
              <dt>Версия API</dt>
              <dd className="version">{status.value.apiVersion}</dd>
            </div>
          </dl>
          <p className="checked-at">
            Проверено в{" "}
            <time dateTime={status.value.checkedAt.toISOString()}>
              {status.value.checkedAt.toLocaleTimeString("ru-RU")}
            </time>
          </p>
        </>
      )}
    </main>
  );
}

export function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const {
    state: identity,
    setState: setIdentity,
    reload: reloadIdentity,
  } = useRemote(session);
  const [leaving, setLeaving] = useState(false);
  const [logoutError, setLogoutError] = useState(false);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("agentcore-theme", theme);
  }, [theme]);

  const themeButton = (
    <button
      className="button theme"
      type="button"
      onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
    >
      {theme === "dark" ? "Светлая тема" : "Тёмная тема"}
    </button>
  );

  async function logout() {
    setLeaving(true);
    setLogoutError(false);
    try {
      await signOut();
      setIdentity({ kind: "ready", value: null });
    } catch {
      setLogoutError(true);
    } finally {
      setLeaving(false);
    }
  }

  if (identity.kind !== "ready" || !identity.value) {
    return (
      <Frame themeButton={themeButton}>
        {identity.kind === "loading" && (
          <p className="feedback" role="status">
            Проверяем сессию…
          </p>
        )}
        {identity.kind === "error" && (
          <div className="feedback error" role="alert">
            <p>Не удалось проверить сессию.</p>
            <button type="button" className="button" onClick={reloadIdentity}>
              Повторить
            </button>
          </div>
        )}
        {identity.kind === "ready" && (
          <Login onSuccess={(value) => setIdentity({ kind: "ready", value })} />
        )}
      </Frame>
    );
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <Brand />
        <nav aria-label="Основное меню">
          <a className="nav-active" href="#status" aria-current="page">
            <span className="nav-icon" />
            Состояние
          </a>
        </nav>
        <div className="account">
          <span className="account-name">{identity.value.username}</span>
          <span className="account-role">
            {roleLabels[identity.value.role]}
          </span>
          {themeButton}
          <button
            type="button"
            className="button"
            onClick={logout}
            disabled={leaving}
          >
            {leaving ? "Выходим…" : "Выйти"}
          </button>
          {logoutError && (
            <p className="feedback error" role="alert">
              Не удалось завершить сессию.
            </p>
          )}
        </div>
      </aside>
      <StatusPage />
    </div>
  );
}
