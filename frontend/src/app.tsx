import { Box, Eye, EyeOff } from "lucide-react";
import {
  type FormEvent,
  lazy,
  type ReactNode,
  Suspense,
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
  request,
  serviceStatus,
  session,
  signIn,
  signInError,
  signOut,
} from "./api";
import { ApprovalsPage } from "./approvals";
import { BuildPipelinePage } from "./build-pipeline";
import { ConnectAgentPage } from "./connect-agent";
import { JobsPage } from "./jobs";
import { LocaleProvider, useLanguage, useText } from "./locale";
import { OverviewPage } from "./overview";
import { PatternsPage } from "./patterns";
import { PlaygroundPage } from "./playground";
import { ScriptsPage } from "./scripts";
import { SkillsPage } from "./skills";
import { SystemInformation } from "./system-information";
import { SandboxPage, TestingPage } from "./testing";
import { Badge, Button, Input, Select } from "./ui";
import { useRemote } from "./use-remote";
import { ownerSettings, UsersAccess } from "./users-access";
import { shortcuts, WorkspaceShell } from "./workspace-shell";

type Theme = "light" | "dark";

const EvaluationPage = lazy(async () => ({
  default: (await import("./evaluation")).EvaluationPage,
}));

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

function AdminAgents({
  identity,
  project,
}: {
  identity?: string;
  project?: string;
}) {
  const load = useCallback(
    async (signal: AbortSignal) => {
      if (!identity) return listAgents(signal, project);
      const response = await request(
        `/api/v1/admin/agents/${encodeURIComponent(identity)}`,
        { signal },
      );
      const agent = (await response.json()) as AgentSummary;
      const items = !project || agent.project_slug === project ? [agent] : [];
      return { items, total: items.length };
    },
    [identity, project],
  );
  const { state, reload } = useRemote(load);
  return (
    <section className="agents-panel" aria-labelledby="agents-title">
      <header className="page-heading">
        <h2 id="agents-title">Подключённые агенты</h2>
        <div className="pattern-actions">
          <a className="button" href="#connect-agent">
            Подключить агента
          </a>
          <button type="button" className="button" onClick={reload}>
            Обновить список
          </button>
        </div>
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
            {state.value.items.map((agent) => {
              const age =
                Date.now() - new Date(agent.last_heartbeat_at ?? "").getTime();
              const known = Number.isFinite(age) && age >= 0;
              const online = known && age < 5 * 60_000;
              const health =
                agent.status !== "active"
                  ? agentStatuses[agent.status]
                  : known
                    ? online
                      ? "Online"
                      : "Offline"
                    : "Статус неизвестен";
              return (
                <article className="agent-row" key={agent.id}>
                  <div>
                    <strong>{agent.name}</strong>
                    <span>
                      {agent.runtime}
                      {agent.runtime_version ? ` ${agent.runtime_version}` : ""}{" "}
                      · {agent.project_slug ?? "Проект неизвестен"}
                    </span>
                    <span>Модель {agent.model_name ?? "не указана"}</span>
                  </div>
                  <div>
                    <Badge
                      tone={
                        agent.status === "active" && online
                          ? "positive"
                          : "neutral"
                      }
                    >
                      {health}
                    </Badge>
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
                    <a href={`#connect-agent?agent=${agent.id}`}>
                      Настройки подключения
                    </a>
                  </div>
                </article>
              );
            })}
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
      {isAdmin && <SystemInformation />}
      <a className="button" href={analyticsLink("Overview")}>
        Аналитика токенов
      </a>
    </main>
  );
}

const sections = new Set<string>([
  ...shortcuts.flatMap((group) => group.items.map((item) => item.path)),
  "#account",
  "#connect-agent",
]);

function currentHash() {
  return location.hash;
}

export function App() {
  const { language, setLanguage } = useLanguage();
  return (
    <LocaleProvider language={language}>
      <WorkspaceApp
        languageControl={
          <Select
            aria-label="Язык / Language"
            value={language}
            onChange={(event) =>
              setLanguage(event.target.value === "en" ? "en" : "ru")
            }
          >
            <option value="ru">Русский</option>
            <option value="en">English</option>
          </Select>
        }
      />
    </LocaleProvider>
  );
}

function WorkspaceApp({ languageControl }: { languageControl: ReactNode }) {
  const t = useText();
  const [hash, setHash] = useState(currentHash);
  const [route, rawQuery] = hash.split("?");
  const section = sections.has(route) ? route : "#status";
  const query = new URLSearchParams(rawQuery);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [selectedProject, setProject] = useState<string>();
  const project = query.get("project") ?? selectedProject;
  const routeScope = new URLSearchParams(query);
  if (project) routeScope.set("project", project);
  if (section === "#token-analytics" && project)
    routeScope.set("synthetic", String(project.startsWith("synthetic-")));
  const scopedKey = `${hash}:${project ?? ""}`;
  function selectProject(value?: string) {
    setProject(value);
    if (hash.includes("?")) {
      location.hash = section;
      setHash(section);
    }
  }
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
      {theme === "dark"
        ? t(["Светлая тема", "Light theme"])
        : t(["Тёмная тема", "Dark theme"])}
    </button>
  );

  async function logout() {
    setLeaving(true);
    setLogoutError(false);
    try {
      await signOut();
      setIdentity({ kind: "ready", value: null });
      selectProject(undefined);
    } catch {
      setLogoutError(true);
    } finally {
      setLeaving(false);
    }
  }

  if (identity.kind !== "ready" || !identity.value) {
    return (
      <Frame
        themeButton={
          <>
            {languageControl}
            {themeButton}
          </>
        }
      >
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
    <WorkspaceShell
      current={section === "#connect-agent" ? "#agents" : section}
      profile={identity.value}
      roleCaption={t([
        roleLabels[identity.value.role],
        { admin: "Administrator", reviewer: "Reviewer", viewer: "Viewer" }[
          identity.value.role
        ],
      ])}
      brand={<Brand />}
      themeButton={themeButton}
      languageControl={languageControl}
      signOut={logout}
      leaving={leaving}
      logoutError={logoutError}
      pending={platformAccess?.pending}
      approvalsVersion={approvalsVersion}
      project={project}
      selectProject={selectProject}
    >
      {section === "#status" ? (
        <OverviewPage key={project} project={project} admin={admin} />
      ) : section === "#connect-agent" && identity.value.role === "admin" ? (
        <ConnectAgentPage
          key={hash}
          profile={identity.value}
          selection={query.get("agent") ?? undefined}
        />
      ) : section === "#ai-agents" && identity.value.role === "admin" ? (
        <AiAgentsPage />
      ) : section === "#skills" ? (
        <SkillsPage
          key={scopedKey}
          actorRole={identity.value.role}
          selection={query.get("skill") ?? undefined}
          project={project}
          status={query.get("status") ?? undefined}
        />
      ) : section === "#scripts" ? (
        <ScriptsPage
          key={scopedKey}
          project={project}
          selection={query.get("script") ?? undefined}
          dateFrom={query.get("date_from") ?? undefined}
          dateTo={query.get("date_to") ?? undefined}
        />
      ) : section === "#agents" && admin ? (
        <main className="content">
          <h1>{t(["Агенты", "Agents"])}</h1>
          <AdminAgents
            key={scopedKey}
            project={project}
            identity={query.get("agent") ?? undefined}
          />
        </main>
      ) : section === "#jobs" ? (
        <JobsPage
          key={scopedKey}
          project={project}
          identity={query.get("job") ?? undefined}
        />
      ) : section === "#settings" ? (
        <main className="content pattern-stack">
          <h1>Settings</h1>
          <div className="pattern-card pattern-stack">
            <a href="#account">Личный кабинет</a>
            {platformAccess && <a href="#users-access">Users &amp; Access</a>}
            <a href="#system-status">Состояние сервиса</a>
          </div>
        </main>
      ) : section === "#patterns" ? (
        <PatternsPage
          key={scopedKey}
          project={project}
          actorRole={identity.value.role}
        />
      ) : section === "#build-pipeline" ? (
        <BuildPipelinePage
          key={scopedKey}
          query={routeScope.toString()}
          actorRole={identity.value.role}
        />
      ) : section === "#testing" ? (
        <TestingPage
          key={scopedKey}
          query={routeScope.toString()}
          writable={identity.value.role !== "viewer"}
          admin={identity.value.role === "admin"}
        />
      ) : section === "#token-analytics" ? (
        <AnalyticsPage
          key={scopedKey}
          query={routeScope.toString()}
          actorRole={identity.value.role}
        />
      ) : section === "#evaluation" ? (
        <Suspense
          fallback={
            <main className="content" aria-busy="true">
              Загрузка Evaluation Lab…
            </main>
          }
        >
          <EvaluationPage
            key={scopedKey}
            project={project}
            admin={admin}
            experiment={query.get("experiment") ?? undefined}
          />
        </Suspense>
      ) : section === "#sandbox" && identity.value.role === "admin" ? (
        <SandboxPage />
      ) : section === "#approvals" ? (
        <ApprovalsPage
          key={scopedKey}
          actorRole={identity.value.role}
          project={project}
          candidateId={
            new URLSearchParams(hash.split("?")[1]).get("candidate") ??
            undefined
          }
          publicationId={query.get("publication") ?? undefined}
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
      ) : section === "#system-status" ? (
        <StatusPage isAdmin={Boolean(platformAccess)} />
      ) : (
        <main className="content">
          <p role="alert">{t(["Раздел недоступен.", "Access denied."])}</p>
        </main>
      )}
    </WorkspaceShell>
  );
}
