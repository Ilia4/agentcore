import {
  Bell,
  Bot,
  Box,
  ChevronDown,
  Code2,
  FlaskConical,
  FolderKanban,
  Gauge,
  Home,
  Layers3,
  ListTodo,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Shield,
  SquareActivity,
  SquareChartGantt,
  Terminal,
  UserRound,
  Users,
  Workflow,
  X,
} from "lucide-react";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { type Profile, request } from "./api";
import { loadPendingApprovals } from "./approvals-api";
import { useText } from "./locale";
import { Badge, Button, Input, Select } from "./ui";
import { useRemote } from "./use-remote";
import { WorkspaceNotices } from "./workspace-notices";

type SearchKind = keyof typeof category;
type Result = {
  identity: string;
  kind: SearchKind;
  title: string;
  project: string | null;
};
export const shortcuts = [
  {
    heading: "Workspace",
    ru: "Рабочая область",
    items: [
      { path: "#status", title: "Overview", ru: "Обзор", Icon: Home },
      { path: "#agents", title: "Agents", ru: "Агенты", Icon: Bot },
      { path: "#scripts", title: "Scripts", ru: "Скрипты", Icon: Code2 },
      {
        path: "#patterns",
        title: "Patterns",
        ru: "Группы скриптов",
        Icon: FolderKanban,
      },
      {
        path: "#exchange",
        title: "Skill Exchange",
        ru: "Обмен навыками",
        Icon: Box,
      },
      { path: "#skills", title: "Skills", ru: "Инструменты", Icon: Layers3 },
      {
        path: "#playground",
        title: "Playground",
        ru: "Песочница инструментов",
        Icon: Terminal,
      },
    ],
  },
  {
    heading: "Development",
    ru: "Разработка",
    items: [
      {
        path: "#approvals",
        title: "Approvals",
        ru: "Согласования",
        Icon: Shield,
      },
      {
        path: "#build-pipeline",
        title: "Build Pipeline",
        ru: "Конвейер разработки",
        Icon: Workflow,
      },
      {
        path: "#testing",
        title: "Testing",
        ru: "Тестирование",
        Icon: FlaskConical,
      },
    ],
  },
  {
    heading: "Analytics",
    ru: "Аналитика",
    items: [
      {
        path: "#token-analytics",
        title: "Token Analytics",
        ru: "Расход токенов",
        Icon: SquareChartGantt,
      },
      {
        path: "#evaluation",
        title: "Evaluation Lab",
        ru: "Лаборатория оценки",
        Icon: Gauge,
      },
    ],
  },
  {
    heading: "Administration",
    ru: "Управление",
    items: [
      { path: "#ai-agents", title: "AI Agents", ru: "Роли ИИ", Icon: Bot },
      {
        path: "#jobs",
        title: "Jobs & Activity",
        ru: "Задания и активность",
        Icon: ListTodo,
      },
      { path: "#sandbox", title: "Sandbox", ru: "Изоляция", Icon: Box },
      {
        path: "#system-status",
        title: "System Status",
        ru: "Состояние системы",
        Icon: SquareActivity,
      },
      { path: "#settings", title: "Settings", ru: "Настройки", Icon: Settings },
      {
        path: "#users-access",
        title: "Users & Access",
        ru: "Пользователи и доступ",
        Icon: Users,
      },
    ],
  },
] as const;

const category = {
  agent: { label: ["Агент", "Agent"], path: "#agents", key: "agent" },
  script: { label: ["Скрипт", "Script"], path: "#scripts", key: "script" },
  skill: { label: ["Инструмент", "Skill"], path: "#skills", key: "skill" },
  candidate: {
    label: ["Кандидат", "Candidate"],
    path: "#approvals",
    key: "candidate",
  },
  pipeline: {
    label: ["Конвейер", "Pipeline"],
    path: "#build-pipeline",
    key: "run",
  },
  experiment: {
    label: ["Эксперимент", "Experiment"],
    path: "#evaluation",
    key: "experiment",
  },
  job: { label: ["Задание", "Job"], path: "#jobs", key: "job" },
} as const;

async function loadProjects(signal: AbortSignal): Promise<string[]> {
  const result = await (
    await request("/api/v1/workspace/projects", { signal })
  ).json();
  return Array.isArray(result?.items) ? result.items : [];
}

function GlobalSearch({ project }: { project?: string }) {
  const t = useText();
  const ref = useRef<HTMLInputElement>(null);
  const searchBox = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(false);
  const [state, setState] = useState<"loading" | "ready" | "error">("ready");
  const [items, setItems] = useState<Result[]>([]);
  const links = useRef<HTMLUListElement>(null);
  const term = query.trim();
  useEffect(() => {
    function keypress(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        ref.current?.focus();
      }
      if (event.key === "Escape") setActive(false);
    }
    function checkFocus(event: FocusEvent) {
      if (
        event.target instanceof Node &&
        !searchBox.current?.contains(event.target)
      )
        setActive(false);
    }
    window.addEventListener("keydown", keypress);
    window.addEventListener("focusin", checkFocus);
    return () => {
      window.removeEventListener("keydown", keypress);
      window.removeEventListener("focusin", checkFocus);
    };
  }, []);

  useEffect(() => {
    if (term.length < 2) {
      setItems([]);
      setState("ready");
      return;
    }
    setState("loading");
    const requestScope = new AbortController();
    const delay = window.setTimeout(async () => {
      const filters = new URLSearchParams({ q: term });
      if (project) filters.set("project", project);
      try {
        const response = await request(`/api/v1/workspace/search?${filters}`, {
          signal: requestScope.signal,
        });
        const result = await response.json();
        if (!requestScope.signal.aborted) {
          setItems(result);
          setState("ready");
        }
      } catch {
        if (!requestScope.signal.aborted) setState("error");
      }
    }, 220);
    return () => {
      window.clearTimeout(delay);
      requestScope.abort();
    };
  }, [term, project]);

  return (
    <div className="workspace-search" ref={searchBox}>
      <label className="workspace-search-input" htmlFor="workspace-search">
        <Search size={17} aria-hidden="true" />
        <Input
          id="workspace-search"
          ref={ref}
          type="search"
          maxLength={100}
          value={query}
          aria-label={t(["Глобальный поиск", "Global search"])}
          placeholder={t(["Поиск по рабочей области", "Search workspace"])}
          aria-controls={
            active && term.length >= 2 ? "workspace-search-results" : undefined
          }
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" && active) {
              event.preventDefault();
              links.current?.querySelector("a")?.focus();
            }
            if (event.key === "Enter" && active)
              links.current?.querySelector("a")?.click();
          }}
          onFocus={() => setActive(true)}
          onChange={(event) => {
            setActive(true);
            if (event.target.value.trim() !== term) {
              setItems([]);
              setState("loading");
            }
            setQuery(event.target.value);
          }}
        />
        <kbd>Ctrl K</kbd>
      </label>
      {active && term.length >= 2 && (
        <div
          className="workspace-menu search-results"
          id="workspace-search-results"
        >
          {state === "loading" && (
            <p role="status">{t(["Ищем…", "Searching…"])}</p>
          )}
          {state === "error" && (
            <p role="alert">
              {t(["Поиск временно недоступен.", "Search is unavailable."])}
            </p>
          )}
          {state === "ready" &&
            (items.length ? (
              <ul
                aria-label={t(["Результаты поиска", "Search results"])}
                ref={links}
                onKeyDown={(event) => {
                  if (event.key === "Escape") {
                    ref.current?.focus();
                    setActive(false);
                  }
                  if (event.key !== "ArrowDown" && event.key !== "ArrowUp")
                    return;
                  event.preventDefault();
                  const results = [
                    ...event.currentTarget.querySelectorAll("a"),
                  ];
                  if (!(event.target instanceof HTMLAnchorElement)) return;
                  const index = results.indexOf(event.target);
                  const next = index + (event.key === "ArrowDown" ? 1 : -1);
                  (results[next] ?? ref.current)?.focus();
                }}
              >
                {items.map((item) => {
                  const detail = category[item.kind];
                  const params = new URLSearchParams({
                    [detail.key]: item.identity,
                  });
                  if (item.project) params.set("project", item.project);
                  return (
                    <li key={item.kind + item.identity}>
                      <a
                        href={`${detail.path}?${params}`}
                        onClick={() => {
                          setActive(false);
                          setQuery("");
                        }}
                      >
                        <span>
                          {item.title}
                          <small>{item.project}</small>
                        </span>
                        <Badge>{t(detail.label)}</Badge>
                      </a>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p role="status">{t(["Ничего не найдено.", "No results."])}</p>
            ))}
        </div>
      )}
    </div>
  );
}

export function WorkspaceShell({
  current,
  profile,
  roleCaption,
  brand,
  themeButton,
  languageControl,
  signOut,
  leaving,
  logoutError,
  pending,
  approvalsVersion,
  project,
  selectProject,
  children,
}: {
  current: string;
  profile: Profile;
  roleCaption: string;
  brand: ReactNode;
  themeButton: ReactNode;
  languageControl?: ReactNode;
  signOut: () => void;
  leaving: boolean;
  logoutError: boolean;
  pending?: number;
  approvalsVersion: number;
  project?: string;
  selectProject: (project?: string) => void;
  children: ReactNode;
}) {
  const t = useText();
  const [compact, setCompact] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [noticeOpen, setNoticeOpen] = useState(false);
  const navigationButton = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const sidebar = useRef<HTMLElement>(null);
  const closeMenu = useCallback(() => {
    setMobile(false);
    requestAnimationFrame(() => navigationButton.current?.focus());
  }, []);
  const projectsLoad = useCallback(
    (signal: AbortSignal) => loadProjects(signal),
    [],
  );
  const { state: projects } = useRemote(projectsLoad);
  const loadCounters = useCallback(
    async (signal: AbortSignal) => {
      const params = new URLSearchParams({ limit: "0" });
      if (project) params.set("project", project);
      const [approvals, jobs] = await Promise.allSettled([
        loadPendingApprovals(signal, project),
        request(`/api/v1/workspace/job-index?${params}`, { signal })
          .then((response) => response.json())
          .then((value: { active: number }) => value.active),
      ]);
      return {
        project,
        version: approvalsVersion,
        approvals:
          approvals.status === "fulfilled" ? approvals.value : undefined,
        jobs: jobs.status === "fulfilled" ? jobs.value : undefined,
      };
    },
    [project, approvalsVersion],
  );
  const { state: counts } = useRemote(loadCounters);
  const counters =
    counts.kind === "ready" &&
    counts.value.project === project &&
    counts.value.version === approvalsVersion
      ? counts.value
      : undefined;
  const admin = profile.role === "admin";
  const show = (path: string) =>
    path === "#users-access"
      ? pending !== undefined
      : !["#connect-agent", "#ai-agents", "#sandbox", "#agents"].includes(
          path,
        ) || admin;

  useEffect(() => {
    if (!mobile) return;
    closeButton.current?.focus();
    const desktop = window.matchMedia("(min-width: 801px)");
    const resize = () => {
      if (desktop.matches) setMobile(false);
    };
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeMenu();
      if (event.key !== "Tab") return;
      const entries = [
        ...(sidebar.current?.querySelectorAll<HTMLElement>(
          "a[href], button:not([disabled])",
        ) ?? []),
      ].filter((entry) => entry.getClientRects().length > 0);
      const first = entries[0];
      const last = entries.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    desktop.addEventListener("change", resize);
    window.addEventListener("keydown", close);
    return () => {
      desktop.removeEventListener("change", resize);
      window.removeEventListener("keydown", close);
    };
  }, [mobile, closeMenu]);

  return (
    <div className={`shell workspace-shell ${compact ? "is-compact" : ""}`}>
      {mobile && (
        <button
          className="workspace-backdrop"
          type="button"
          aria-label={t(["Закрыть меню", "Close menu"])}
          tabIndex={-1}
          onClick={closeMenu}
        />
      )}
      <aside
        ref={sidebar}
        className={`sidebar workspace-sidebar ${mobile ? "is-open" : ""}`}
        id="workspace-sidebar"
      >
        <div className="workspace-brand">
          <a href="#status" title="AgentCore">
            {brand}
          </a>
          <Button
            className="sidebar-collapse"
            variant="quiet"
            title={
              compact
                ? t(["Развернуть меню", "Expand menu"])
                : t(["Свернуть меню", "Collapse menu"])
            }
            aria-label={
              compact
                ? t(["Развернуть меню", "Expand menu"])
                : t(["Свернуть меню", "Collapse menu"])
            }
            onClick={() => setCompact(!compact)}
          >
            {compact ? (
              <PanelLeftOpen size={17} aria-hidden="true" />
            ) : (
              <PanelLeftClose size={17} aria-hidden="true" />
            )}
          </Button>
          <Button
            ref={closeButton}
            variant="quiet"
            className="workspace-mobile-close"
            aria-label={t(["Закрыть меню", "Close menu"])}
            onClick={closeMenu}
          >
            <X size={20} aria-hidden="true" />
          </Button>
        </div>
        <nav aria-label={t(["Основное меню", "Main navigation"])}>
          {shortcuts.map(({ heading, ru, items }) => (
            <section key={heading} aria-label={t([ru, heading])}>
              <p>{t([ru, heading])}</p>
              {items
                .filter(({ path }) => show(path))
                .map(({ path, title, ru, Icon }) => (
                  <a
                    key={path}
                    href={
                      project
                        ? `${path}?${new URLSearchParams({ project })}`
                        : path
                    }
                    title={t([ru, title])}
                    aria-label={t([ru, title])}
                    className={current === path ? "nav-active" : "nav-link"}
                    aria-current={current === path ? "page" : undefined}
                    onClick={mobile ? closeMenu : undefined}
                  >
                    <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
                    <span className="sidebar-label">{t([ru, title])}</span>
                    {path === "#approvals" &&
                      counters?.approvals !== undefined && (
                        <Badge>{counters.approvals}</Badge>
                      )}
                    {path === "#jobs" && counters?.jobs !== undefined && (
                      <Badge>{counters.jobs}</Badge>
                    )}
                    {path === "#users-access" && Boolean(pending) && (
                      <Badge>{pending}</Badge>
                    )}
                  </a>
                ))}
            </section>
          ))}
        </nav>
      </aside>
      <div className="workspace-main" inert={mobile}>
        <header className="workspace-header">
          <Button
            ref={navigationButton}
            variant="quiet"
            className="workspace-mobile-toggle"
            aria-label={t(["Открыть меню", "Open menu"])}
            aria-expanded={mobile}
            aria-controls="workspace-sidebar"
            onClick={() => setMobile(!mobile)}
          >
            <Menu size={21} aria-hidden="true" />
          </Button>
          <GlobalSearch key={project} project={project} />
          {projects.kind === "ready" && projects.value.length > 0 && (
            <Select
              className="workspace-project"
              aria-label={t(["Текущий проект", "Current project"])}
              value={project ?? ""}
              onChange={(event) =>
                selectProject(event.target.value || undefined)
              }
            >
              <option value="">{t(["Все проекты", "All projects"])}</option>
              {projects.value.map((slug) => (
                <option key={slug} value={slug}>
                  {slug}
                </option>
              ))}
            </Select>
          )}
          {themeButton}
          <details
            className="workspace-details workspace-notifications"
            onToggle={(event) => setNoticeOpen(event.currentTarget.open)}
          >
            <summary
              title={t(["Уведомления", "Notifications"])}
              aria-label={t(["Уведомления", "Notifications"])}
            >
              <Bell size={18} aria-hidden="true" />
            </summary>
            <div className="workspace-menu">
              <a
                href={
                  project
                    ? `#approvals?${new URLSearchParams({ project })}`
                    : "#approvals"
                }
              >
                {t(["Ожидают решения", "Awaiting decision"])}{" "}
                {counters?.approvals !== undefined && (
                  <Badge>{counters.approvals}</Badge>
                )}
              </a>
              {pending !== undefined && (
                <a href="#users-access">
                  {t(["Заявки на регистрацию", "Registration requests"])}{" "}
                  <Badge>{pending}</Badge>
                </a>
              )}
              {noticeOpen && (
                <WorkspaceNotices key={project} project={project} />
              )}
            </div>
          </details>
          <details className="workspace-details workspace-profile">
            <summary
              aria-label={`${t(["Профиль", "Profile"])} ${profile.username}`}
            >
              <span className="workspace-avatar" aria-hidden="true">
                {profile.username.slice(0, 2).toUpperCase()}
              </span>
              <span className="workspace-profile-label">
                <strong>{profile.username}</strong>
                <small>{roleCaption}</small>
              </span>
              <ChevronDown size={16} aria-hidden="true" />
            </summary>
            <div className="workspace-menu">
              <a href="#account">
                <UserRound size={16} aria-hidden="true" />
                {t(["Личный кабинет", "Account"])}
              </a>
              {languageControl}
              <Button disabled={leaving} onClick={signOut}>
                {leaving
                  ? t(["Выходим…", "Signing out…"])
                  : t(["Выйти", "Sign out"])}
              </Button>
              {logoutError && (
                <p role="alert">
                  {t([
                    "Не удалось завершить сессию.",
                    "Could not end the session.",
                  ])}
                </p>
              )}
            </div>
          </details>
        </header>
        {children}
      </div>
    </div>
  );
}
