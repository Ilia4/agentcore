import { Box, Eye, EyeOff } from "lucide-react";
import {
  type FormEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useState,
} from "react";
import { PasswordForm, RegistrationForm } from "./access";
import { AiAgentsPage } from "./ai-agents";
import { AnalyticsPage } from "./analytics";
import { analyticsLink } from "./analytics-api";
import {
  type AgentSummary,
  listAgents,
  type Profile,
  serviceStatus,
  session,
  signIn,
  signInError,
  signOut,
} from "./api";
import { ApprovalsBadge, ApprovalsPage } from "./approvals";
import { BuildPipelinePage } from "./build-pipeline";
import { ConnectAgentPage } from "./connect-agent";
import { PatternsPage } from "./patterns";
import { PlaygroundPage } from "./playground";
import { ScriptsPage } from "./scripts";
import { SkillsPage } from "./skills";
import { SandboxPage, TestingPage } from "./testing";
import { Button, Input } from "./ui";
import { useRemote } from "./use-remote";
import { ownerSettings, UsersAccess } from "./users-access";

type Theme = "light" | "dark";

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
        <Box size={20} strokeWidth={2.2} />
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
  const [mode, setMode] = useState<"login" | "register" | "recover">("login");
  const [visible, setVisible] = useState(false);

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

  if (mode === "register")
    return <RegistrationForm back={() => setMode("login")} />;
  if (mode === "recover") return <PasswordForm back={() => setMode("login")} />;
  return (
    <section className="login-card">
      <h1>Вход в AgentCore</h1>
      <form onSubmit={submit} aria-busy={pending}>
        <label htmlFor="login-username">
          Имя пользователя
          <Input
            id="login-username"
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            required
            maxLength={64}
          />
        </label>
        <label htmlFor="login-password">
          Пароль
          <Input
            id="login-password"
            name="password"
            type={visible ? "text" : "password"}
            autoComplete="current-password"
            required
            maxLength={256}
          />
        </label>
        <Button
          variant="quiet"
          type="button"
          aria-pressed={visible}
          onClick={() => setVisible(!visible)}
        >
          {visible ? (
            <EyeOff size={16} aria-hidden="true" />
          ) : (
            <Eye size={16} aria-hidden="true" />
          )}
          {visible ? "Скрыть пароль" : "Показать пароль"}
        </Button>
        {error && (
          <p className="feedback error" role="alert">
            {error}
          </p>
        )}
        <Button variant="primary" disabled={pending} type="submit">
          {pending ? "Выполняется вход…" : "Войти"}
        </Button>
      </form>
      <button
        className="button"
        type="button"
        onClick={() => setMode("register")}
      >
        Зарегистрироваться
      </button>
      <button
        className="button"
        type="button"
        onClick={() => setMode("recover")}
      >
        Восстановить доступ
      </button>
    </section>
  );
}

function formatActivity(value: string | null): ReactNode {
  if (!value) return "Неизвестно";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Неизвестно";
  return (
    <time dateTime={value}>
      {parsed.toLocaleString("ru-RU", {
        dateStyle: "short",
        timeStyle: "short",
      })}
    </time>
  );
}

const agentStatuses: Record<AgentSummary["status"], string> = {
  active: "Активен",
  disabled: "Отключён",
  revoked: "Отозван",
};

function AdminAgents() {
  const { state, reload } = useRemote(listAgents);
  return (
    <section className="agents-panel" aria-labelledby="agents-title">
      <header className="page-heading">
        <h2 id="agents-title">Подключённые агенты</h2>
        <button type="button" className="button" onClick={reload}>
          Обновить список
        </button>
      </header>
      {state.kind === "loading" && <p role="status">Загружаем агентов…</p>}
      {state.kind === "error" && (
        <p className="feedback error" role="alert">
          Не удалось получить список агентов.
        </p>
      )}
      {state.kind === "ready" && state.value.items.length === 0 && (
        <p className="feedback">Агенты пока не зарегистрированы.</p>
      )}
      {state.kind === "ready" && state.value.items.length > 0 && (
        <>
          <div className="agents-list">
            {state.value.items.map((agent) => (
              <article className="agent-row" key={agent.id}>
                <div>
                  <strong>{agent.name}</strong>
                  <span>
                    {agent.runtime} ·{" "}
                    {agent.project_slug ?? "Проект неизвестен"}
                  </span>
                </div>
                <div>
                  <span>{agentStatuses[agent.status]}</span>
                  <span>
                    Активность: {formatActivity(agent.last_activity_at)}
                  </span>
                  <span>
                    Heartbeat: {formatActivity(agent.last_heartbeat_at)}
                  </span>
                  <a
                    href={analyticsLink("Agents", {
                      agent_id: agent.id,
                      synthetic: String(
                        agent.project_slug?.startsWith("synthetic-") ?? false,
                      ),
                    })}
                  >
                    Usage агента
                  </a>
                </div>
              </article>
            ))}
          </div>
          {state.value.total > state.value.items.length && (
            <p className="checked-at">
              Показаны первые {state.value.items.length} из {state.value.total}.
            </p>
          )}
        </>
      )}
    </section>
  );
}

function StatusPage({ isAdmin }: { isAdmin: boolean }) {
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
      {isAdmin && <AdminAgents />}
      <a className="button" href={analyticsLink("Overview")}>
        Аналитика токенов
      </a>
    </main>
  );
}

const sections = [
  ["#status", "Состояние"],
  ["#scripts", "Scripts"],
  ["#skills", "Skills"],
  ["#patterns", "Patterns"],
  ["#approvals", "Approvals"],
  ["#build-pipeline", "Build Pipeline"],
  ["#testing", "Testing"],
  ["#token-analytics", "Token Analytics"],
  ["#sandbox", "Sandbox"],
  ["#ai-agents", "AI Agents"],
  ["#playground", "Playground"],
  ["#connect-agent", "Connect Agent"],
  ["#account", "Личный кабинет"],
  ["#users-access", "Users & Access"],
] as const;

function currentHash() {
  return location.hash;
}

export function App() {
  const [hash, setHash] = useState(currentHash);
  const section =
    sections.find(([path]) => path === hash.split("?")[0])?.[0] ?? "#status";
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const {
    state: identity,
    setState: setIdentity,
    reload: reloadIdentity,
  } = useRemote(session);
  const [leaving, setLeaving] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const [approvalsVersion, setApprovalsVersion] = useState(0);
  const admin = identity.kind === "ready" && identity.value?.role === "admin";
  const adminId =
    admin && identity.kind === "ready" ? identity.value?.id : undefined;
  const settingsLoad = useCallback(
    (signal: AbortSignal) =>
      adminId ? ownerSettings(signal) : Promise.resolve(null),
    [adminId],
  );
  const { state: access, setState: setAccess } = useRemote(settingsLoad);
  const platformAccess = admin && access.kind === "ready" ? access.value : null;

  useEffect(() => {
    const changePage = () => setHash(currentHash());
    window.addEventListener("hashchange", changePage);
    return () => window.removeEventListener("hashchange", changePage);
  }, []);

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
          {sections
            .filter(([path]) =>
              path === "#users-access"
                ? Boolean(platformAccess)
                : !["#connect-agent", "#ai-agents", "#sandbox"].includes(
                    path,
                  ) || admin,
            )
            .map(([hash, label]) => (
              <a
                key={hash}
                className={section === hash ? "nav-active" : "nav-link"}
                href={hash}
                aria-current={section === hash ? "page" : undefined}
              >
                <span className="nav-icon" />
                {label}
                {hash === "#approvals" && (
                  <ApprovalsBadge key={approvalsVersion} />
                )}
                {hash === "#users-access" &&
                  Boolean(platformAccess?.pending) && (
                    <span className="pipeline-pill">
                      {platformAccess?.pending}
                    </span>
                  )}
              </a>
            ))}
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
      {section === "#connect-agent" && identity.value.role === "admin" ? (
        <ConnectAgentPage profile={identity.value} />
      ) : section === "#ai-agents" && identity.value.role === "admin" ? (
        <AiAgentsPage />
      ) : section === "#skills" ? (
        <SkillsPage actorRole={identity.value.role} />
      ) : section === "#scripts" ? (
        <ScriptsPage />
      ) : section === "#patterns" ? (
        <PatternsPage actorRole={identity.value.role} />
      ) : section === "#build-pipeline" ? (
        <BuildPipelinePage
          query={hash.split("?")[1]}
          actorRole={identity.value.role}
        />
      ) : section === "#testing" ? (
        <TestingPage
          query={hash.split("?")[1]}
          writable={identity.value.role !== "viewer"}
          admin={identity.value.role === "admin"}
        />
      ) : section === "#token-analytics" ? (
        <AnalyticsPage
          key={hash}
          query={hash.split("?")[1]}
          actorRole={identity.value.role}
        />
      ) : section === "#sandbox" && identity.value.role === "admin" ? (
        <SandboxPage />
      ) : section === "#approvals" ? (
        <ApprovalsPage
          key={hash}
          actorRole={identity.value.role}
          candidateId={
            new URLSearchParams(hash.split("?")[1]).get("candidate") ??
            undefined
          }
          changed={() => setApprovalsVersion((value) => value + 1)}
        />
      ) : section === "#playground" ? (
        <PlaygroundPage
          key={hash}
          query={hash.split("?")[1]}
          actorRole={identity.value.role}
        />
      ) : section === "#account" ? (
        <main className="content">
          <PasswordForm
            signedIn
            back={() => {
              location.hash = "";
              setIdentity({ kind: "ready", value: null });
            }}
          />
        </main>
      ) : section === "#users-access" && platformAccess ? (
        <UsersAccess
          key={hash}
          config={platformAccess}
          changed={() => {
            void settingsLoad(new AbortController().signal)
              .then((value) => setAccess({ kind: "ready", value }))
              .catch(() => undefined);
          }}
          identity={
            new URLSearchParams(hash.split("?")[1]).get("registration") ??
            undefined
          }
        />
      ) : (
        <StatusPage isAdmin={identity.value.role === "admin"} />
      )}
    </div>
  );
}
