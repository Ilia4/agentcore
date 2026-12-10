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
import { ApprovalsBadge } from "./approvals";
import { Badge, Button, Input, Select } from "./ui";
import { useRemote } from "./use-remote";

type SearchKind = "agent" | "script" | "skill" | "candidate" | "pipeline";
type Result = {
  identity: string;
  kind: SearchKind;
  title: string;
  project: string | null;
};
export const shortcuts = [
  {
    heading: "Workspace",
    items: [
      { path: "#status", title: "Overview", Icon: Home },
      { path: "#agents", title: "Agents", Icon: Bot },
      { path: "#scripts", title: "Scripts", Icon: Code2 },
      { path: "#patterns", title: "Patterns", Icon: FolderKanban },
      { path: "#skills", title: "Skills", Icon: Layers3 },
      { path: "#playground", title: "Playground", Icon: Terminal },
    ],
  },
  {
    heading: "Development",
    items: [
      { path: "#approvals", title: "Approvals", Icon: Shield },
      { path: "#build-pipeline", title: "Build Pipeline", Icon: Workflow },
      { path: "#testing", title: "Testing", Icon: FlaskConical },
    ],
  },
  {
    heading: "Analytics",
    items: [
      {
        path: "#token-analytics",
        title: "Token Analytics",
        Icon: SquareChartGantt,
      },
      { path: "#evaluation", title: "Evaluation Lab", Icon: Gauge },
    ],
  },
  {
    heading: "Administration",
    items: [
      { path: "#ai-agents", title: "AI Agents", Icon: Bot },
      { path: "#sandbox", title: "Sandbox", Icon: Box },
      { path: "#connect-agent", title: "Connect Agent", Icon: Terminal },
      { path: "#settings", title: "Settings", Icon: Settings },
      { path: "#users-access", title: "Users & Access", Icon: Users },
    ],
  },
] as const;

const category = {
  agent: { title: "Агент", path: "#agents", key: "agent" },
  script: { title: "Скрипт", path: "#scripts", key: "script" },
  skill: { title: "Инструмент", path: "#skills", key: "skill" },
  candidate: { title: "Кандидат", path: "#approvals", key: "candidate" },
  pipeline: { title: "Конвейер", path: "#build-pipeline", key: "run" },
};

async function loadProjects(signal: AbortSignal): Promise<string[]> {
  const result = await (
    await request("/api/v1/workspace/projects", { signal })
  ).json();
  return Array.isArray(result?.items) ? result.items : [];
}

function GlobalSearch({ project }: { project?: string }) {
  const ref = useRef<HTMLInputElement>(null);
  const searchBox = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(false);
  const [state, setState] = useState<"loading" | "ready" | "error">("ready");
  const [items, setItems] = useState<Result[]>([]);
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
          aria-label="Глобальный поиск"
          placeholder="Поиск агентов, скриптов и инструментов"
          onFocus={() => setActive(true)}
          onChange={(event) => {
            setActive(true);
            setQuery(event.target.value);
          }}
        />
        <kbd>Ctrl K</kbd>
      </label>
      {active && term.length >= 2 && (
        <div className="workspace-menu search-results">
          {state === "loading" && <p role="status">Ищем…</p>}
          {state === "error" && <p role="alert">Поиск временно недоступен.</p>}
          {state === "ready" &&
            (items.length ? (
              <ul aria-label="Результаты поиска">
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
                        <Badge>{detail.title}</Badge>
                      </a>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p role="status">Ничего не найдено.</p>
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
  signOut: () => void;
  leaving: boolean;
  logoutError: boolean;
  pending?: number;
  approvalsVersion: number;
  project?: string;
  selectProject: (project?: string) => void;
  children: ReactNode;
}) {
  const [compact, setCompact] = useState(false);
  const [mobile, setMobile] = useState(false);
  const navigationButton = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const closeMenu = useCallback(() => {
    setMobile(false);
    requestAnimationFrame(() => navigationButton.current?.focus());
  }, []);
  const projectsLoad = useCallback(
    (signal: AbortSignal) => loadProjects(signal),
    [],
  );
  const { state: projects } = useRemote(projectsLoad);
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
          aria-label="Закрыть меню"
          tabIndex={-1}
          onClick={closeMenu}
        />
      )}
      <aside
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
            title={compact ? "Развернуть меню" : "Свернуть меню"}
            aria-label={compact ? "Развернуть меню" : "Свернуть меню"}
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
            aria-label="Закрыть меню"
            onClick={closeMenu}
          >
            <X size={20} aria-hidden="true" />
          </Button>
        </div>
        <nav aria-label="Основное меню">
          {shortcuts.map(({ heading, items }) => (
            <section key={heading} aria-label={heading}>
              <p>{heading}</p>
              {items
                .filter(({ path }) => show(path))
                .map(({ path, title, Icon }) => (
                  <a
                    key={path}
                    href={path}
                    title={title}
                    aria-label={title}
                    className={current === path ? "nav-active" : "nav-link"}
                    aria-current={current === path ? "page" : undefined}
                    onClick={mobile ? closeMenu : undefined}
                  >
                    <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
                    <span className="sidebar-label">{title}</span>
                    {path === "#approvals" && (
                      <ApprovalsBadge key={approvalsVersion} />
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
            aria-label="Открыть меню"
            aria-expanded={mobile}
            aria-controls="workspace-sidebar"
            onClick={() => setMobile(!mobile)}
          >
            <Menu size={21} aria-hidden="true" />
          </Button>
          <GlobalSearch project={project} />
          {projects.kind === "ready" && projects.value.length > 1 && (
            <Select
              className="workspace-project"
              aria-label="Текущий проект"
              value={project ?? ""}
              onChange={(event) =>
                selectProject(event.target.value || undefined)
              }
            >
              <option value="">Все проекты</option>
              {projects.value.map((slug) => (
                <option key={slug} value={slug}>
                  {slug}
                </option>
              ))}
            </Select>
          )}
          {themeButton}
          <details className="workspace-details workspace-notifications">
            <summary title="Уведомления" aria-label="Уведомления">
              <Bell size={18} aria-hidden="true" />
            </summary>
            <div className="workspace-menu">
              <a href="#approvals">
                На рассмотрении <ApprovalsBadge key={approvalsVersion} />
              </a>
              {pending !== undefined && (
                <a href="#users-access">
                  Заявки на регистрацию <Badge>{pending}</Badge>
                </a>
              )}
            </div>
          </details>
          <details className="workspace-details workspace-profile">
            <summary aria-label={`Профиль ${profile.username}`}>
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
                Личный кабинет
              </a>
              <a href="#system-status">
                <SquareActivity size={16} aria-hidden="true" />
                Состояние сервиса
              </a>
              <Button disabled={leaving} onClick={signOut}>
                {leaving ? "Выходим…" : "Выйти"}
              </Button>
              {logoutError && <p role="alert">Не удалось завершить сессию.</p>}
            </div>
          </details>
        </header>
        {children}
      </div>
    </div>
  );
}
