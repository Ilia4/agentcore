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
import { analyticsLink } from "./analytics-api";
import {
  type Profile,
  serviceStatus,
  session,
  signIn,
  signInError,
  signOut,
} from "./api";
import { ApprovalsPage } from "./approvals";
import { BuildPipelinePage } from "./build-pipeline";
import { ConnectAgentPage } from "./connect-agent";
import { Exchange } from "./exchange";
import { LocaleProvider, useLanguage, useText } from "./locale";
import { OverviewPage } from "./overview";
import { PatternsPage } from "./patterns";
import { PlaygroundPage } from "./playground";
import { ScriptsPage } from "./scripts";
import { SkillsPage } from "./skills";
import { SystemInformation } from "./system-information";
import { SandboxPage, TestingPage } from "./testing";
import { Button, Input, Select } from "./ui";
import { useRemote } from "./use-remote";
import { ownerSettings, UsersAccess } from "./users-access";
import { shortcuts, WorkspaceShell } from "./workspace-shell";

type Theme = "light" | "dark";

const EvaluationPage = lazy(async () => ({
  default: (await import("./evaluation")).EvaluationPage,
}));
const AnalyticsPage = lazy(async () => ({
  default: (await import("./analytics")).AnalyticsPage,
}));
const AgentCatalog = lazy(async () => ({
  default: (await import("./agent-catalog")).AgentCatalog,
}));
const PlatformSettings = lazy(async () => ({
  default: (await import("./platform-settings")).PlatformSettings,
}));
const JobsPage = lazy(async () => ({
  default: (await import("./jobs")).JobsPage,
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
  const t = useText();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ReturnType<typeof signInError>>();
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
      <h1>{t(["Вход в AgentCore", "Sign in to AgentCore"])}</h1>
      <form onSubmit={submit} aria-busy={pending}>
        <label htmlFor="login-username">
          {t(["Имя пользователя", "Username"])}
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
          {t(["Пароль", "Password"])}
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
          {visible
            ? t(["Скрыть пароль", "Hide password"])
            : t(["Показать пароль", "Show password"])}
        </Button>
        {error && (
          <p className="feedback error" role="alert">
            {t(error)}
          </p>
        )}
        <Button variant="primary" disabled={pending} type="submit">
          {pending
            ? t(["Выполняется вход…", "Signing in…"])
            : t(["Войти", "Sign in"])}
        </Button>
      </form>
      <button
        className="button"
        type="button"
        onClick={() => setMode("register")}
      >
        {t(["Зарегистрироваться", "Register"])}
      </button>
      <button
        className="button"
        type="button"
        onClick={() => setMode("recover")}
      >
        {t(["Восстановить доступ", "Recover access"])}
      </button>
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
  const {
    state: identity,
    setState: setIdentity,
    reload: reloadIdentity,
  } = useRemote(session);
  const [scopeVersion, updateScope] = useState(0);
  const projectKey =
    identity.kind === "ready" && identity.value
      ? `agentcore-project-${identity.value.id}`
      : undefined;
  const storedProject = projectKey
    ? localStorage.getItem(projectKey)
    : undefined;
  const project = query.get("project") ?? storedProject ?? undefined;
  const routeScope = new URLSearchParams(query);
  if (project) routeScope.set("project", project);
  if (section === "#token-analytics" && project)
    routeScope.set("synthetic", String(project.startsWith("synthetic-")));
  const scopedKey = `${hash}:${project ?? ""}:${scopeVersion}`;
  function selectProject(value?: string) {
    if (projectKey) {
      if (value) localStorage.setItem(projectKey, value);
      else localStorage.removeItem(projectKey);
    }
    updateScope((version) => version + 1);
    if (hash.includes("?")) {
      location.hash = section;
      setHash(section);
    }
  }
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
      if (hash.includes("?")) {
        location.hash = section;
        setHash(section);
      }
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
            {t(["Проверяем сессию…", "Checking session…"])}
          </p>
        )}
        {identity.kind === "error" && (
          <div className="feedback error" role="alert">
            <p>
              {t([
                "Не удалось проверить сессию.",
                "Could not check the session.",
              ])}
            </p>
            <button type="button" className="button" onClick={reloadIdentity}>
              {t(["Повторить", "Retry"])}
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
        <AiAgentsPage key={scopedKey} project={project} />
      ) : section === "#exchange" ? (
        <Exchange
          owner={Boolean(platformAccess)}
          key={scopedKey}
          admin={identity.value.role === "admin"}
        />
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
          writable={identity.value.role !== "viewer"}
        />
      ) : section === "#agents" && admin ? (
        <Suspense
          fallback={
            <main className="content" aria-busy="true">
              {t(["Загрузка агентов", "Loading agents"])}
            </main>
          }
        >
          <AgentCatalog
            key={scopedKey}
            project={project}
            identity={query.get("agent") ?? undefined}
            event={query.get("event") ?? undefined}
          />
        </Suspense>
      ) : section === "#jobs" ? (
        <Suspense
          fallback={
            <main className="content" aria-busy="true">
              {t(["Загрузка заданий", "Loading jobs"])}
            </main>
          }
        >
          <JobsPage
            key={scopedKey}
            project={project}
            identity={query.get("job") ?? undefined}
          />
        </Suspense>
      ) : section === "#settings" ? (
        <Suspense
          fallback={
            <main className="content" aria-busy="true">
              {t(["Загрузка настроек", "Loading settings"])}
            </main>
          }
        >
          <PlatformSettings
            key={scopedKey}
            project={project}
            admin={admin}
            owner={Boolean(platformAccess)}
            appearance={
              <>
                {languageControl}
                {themeButton}
              </>
            }
            section={query.get("tab") ?? undefined}
            changed={() => setApprovalsVersion((value) => value + 1)}
          />
        </Suspense>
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
        <Suspense
          fallback={
            <main className="content" aria-busy="true">
              {t(["Загрузка аналитики", "Loading analytics"])}
            </main>
          }
        >
          <AnalyticsPage
            key={scopedKey}
            query={routeScope.toString()}
            actorRole={identity.value.role}
          />
        </Suspense>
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
