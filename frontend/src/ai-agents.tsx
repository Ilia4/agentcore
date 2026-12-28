import { type FormEvent, useCallback, useState } from "react";
import { csrfToken, request } from "./api";
import { useText } from "./locale";
import { showDate } from "./patterns-api";
import { useRemote } from "./use-remote";
import "./patterns.css";

type Role = "builder" | "reviewer" | "tester";
type Bridge = {
  id: string;
  name: string;
  project: string;
  enabled: boolean;
  online: boolean;
  last_heartbeat: string;
  declaration: {
    runtime: string;
    version: string;
    model: string | null;
    provider: string | null;
    roles: Role[];
    usage: boolean;
    parallelism: number;
    controlled_calls: boolean;
  };
  verified: Record<string, boolean>;
  assignments: Role[];
  running: number;
  completed: number;
  last_error: string | null;
};

const roles: Role[] = ["builder", "reviewer", "tester"];
const names = { builder: "Builder", reviewer: "Reviewer", tester: "Tester" };
const base = "/api/v1/admin/ai";
const load = (signal: AbortSignal, project?: string): Promise<Bridge[]> =>
  request(
    project
      ? `${base}/agents?${new URLSearchParams({ project })}`
      : `${base}/agents`,
    { signal },
  ).then((response) => response.json());

function modify<T>(path: string, value: unknown): Promise<T> {
  return request(base + path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify(value),
  }).then((response) => response.json());
}

function BridgeInvite() {
  const t = useText();
  const [receipt, setReceipt] = useState<{ token: string }>();
  const [error, setError] = useState(false);
  const [pending, setPending] = useState(false);
  const [downloading, setDownloading] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setPending(true);
    setError(false);
    setReceipt(undefined);
    try {
      setReceipt(
        await modify("/invitations", {
          project: String(data.get("project")).trim(),
          owner_id: String(data.get("owner") ?? "").trim() || null,
          roles: data.getAll("role"),
        }),
      );
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }
  async function download() {
    setDownloading(true);
    setError(false);
    try {
      const file = await request(`${base}/connector-package`, {
        headers: { Accept: "application/zip" },
      });
      const url = URL.createObjectURL(await file.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "agentcore-bridge-0.3.1.zip";
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setError(true);
    } finally {
      setDownloading(false);
    }
  }
  return (
    <details className="pattern-card pattern-stack">
      <summary>
        {t(["Подключить Agent Bridge", "Connect Agent Bridge"])}
      </summary>
      <form className="pattern-stack" onSubmit={submit}>
        <div className="pattern-main-filters">
          <label>
            {t(["Синтетический проект", "Synthetic project"])}
            <input name="project" required maxLength={64} />
          </label>
          <label>
            {t(["UUID владельца", "Owner UUID"])}
            <input name="owner" maxLength={36} />
          </label>
        </div>
        <fieldset>
          <legend>{t(["Разрешённые роли", "Allowed roles"])}</legend>
          {roles.map((role) => (
            <label className="pattern-check" key={role}>
              <input
                type="checkbox"
                name="role"
                value={role}
                defaultChecked={role !== "tester"}
              />
              {names[role]}
            </label>
          ))}
        </fieldset>
        <div className="pattern-actions">
          <button className="button primary" type="submit" disabled={pending}>
            {t(["Создать приглашение", "Create invitation"])}
          </button>
          <button
            className="button"
            type="button"
            onClick={download}
            disabled={downloading}
          >
            {t(["Скачать ZIP Bridge", "Download Bridge ZIP"])}
          </button>
        </div>
      </form>
      {receipt && (
        <section className="feedback">
          <label>
            {t(["Одноразовое приглашение", "One-time invitation"])}
            <input value={receipt.token} readOnly autoComplete="off" />
          </label>
          <button
            className="button"
            type="button"
            onClick={() => setReceipt(undefined)}
          >
            {t(["Скрыть", "Hide"])}
          </button>
        </section>
      )}
      {error && (
        <p className="feedback error" role="alert">
          {t([
            "Запрос отклонён или пакет Bridge недоступен.",
            "The request was declined or the Bridge package is unavailable.",
          ])}
        </p>
      )}
    </details>
  );
}

function BridgeCard({ value, reload }: { value: Bridge; reload: () => void }) {
  const t = useText();
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [history, setHistory] =
    useState<{ id: string; action: string; created_at: string }[]>();
  async function action(path: string, body?: unknown) {
    setBusy(true);
    try {
      if (body !== undefined) {
        await modify(path, body);
        setFeedback(t(["Настройка сохранена.", "Settings saved."]));
        reload();
      } else if (path.endsWith("/history")) {
        setHistory(
          await request(base + path).then((response) => response.json()),
        );
      } else {
        const observed: Bridge = await request(base + path).then((response) =>
          response.json(),
        );
        setFeedback(
          observed.online
            ? t(["Heartbeat актуален.", "Heartbeat is current."])
            : t(["Актуального heartbeat нет.", "No recent heartbeat."]),
        );
      }
    } catch {
      setFeedback(
        t(["Не удалось выполнить действие.", "Could not complete the action."]),
      );
    } finally {
      setBusy(false);
    }
  }
  const info = value.declaration;
  const path = `/agents/${value.id}`;
  return (
    <article className="pattern-card pattern-stack">
      <header className="pattern-section-header">
        <div>
          <h2>{value.name}</h2>
          <p className="pattern-muted">
            {value.project} · {info.runtime} {info.version}
          </p>
        </div>
        <span className="pattern-tag">
          {!value.enabled
            ? t(["Отключён", "Disabled"])
            : value.online
              ? t(["На связи", "Online"])
              : t(["Недоступен", "Unavailable"])}
        </span>
      </header>
      <dl className="pattern-facts">
        {[
          ["Модель", info.model ?? t(["Неизвестно", "Unknown"])],
          ["Провайдер", info.provider ?? t(["Неизвестно", "Unknown"])],
          ["Heartbeat", showDate(value.last_heartbeat)],
          ["В работе", value.running],
          ["Завершено", value.completed],
          ["Параллельность", info.parallelism],
          [
            "Usage",
            info.usage
              ? t(["Заявлен", "Reported"])
              : t(["Неизвестно", "Unknown"]),
          ],
          [
            t(["Строгий бюджет", "Hard budget"]),
            value.verified.hard_budget_control
              ? t(["Подтверждён", "Verified"])
              : t(["Не подтверждён", "Unverified"]),
          ],
          [
            "Последняя ошибка",
            value.last_error ?? t(["Нет наблюдений", "No observations"]),
          ],
        ].map(([label, amount]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{amount}</dd>
          </div>
        ))}
      </dl>
      <div className="pattern-actions">
        {info.roles.map((role) => (
          <button
            type="button"
            className="button"
            key={role}
            disabled={busy}
            aria-pressed={value.assignments.includes(role)}
            onClick={() =>
              void action("/assignments", {
                bridge_id: value.id,
                role,
                assigned: !value.assignments.includes(role),
              })
            }
          >
            {value.assignments.includes(role)
              ? t([`Снять ${names[role]}`, `Unassign ${names[role]}`])
              : t([`Назначить ${names[role]}`, `Assign ${names[role]}`])}
          </button>
        ))}
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => void action(path)}
        >
          {t(["Проверить подключение", "Check connection"])}
        </button>
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => void action(path, { enabled: !value.enabled })}
        >
          {value.enabled
            ? t(["Отключить", "Disable"])
            : t(["Включить", "Enable"])}
        </button>
        <button
          type="button"
          className="button"
          disabled={busy}
          onClick={() => void action(`${path}/history`)}
        >
          {t(["История", "History"])}
        </button>
      </div>
      {feedback && <p role="status">{feedback}</p>}
      {history &&
        (history.length ? (
          <ul className="pattern-members">
            {history.map((item) => (
              <li key={item.id}>
                {item.action} · {showDate(item.created_at)}
              </li>
            ))}
          </ul>
        ) : (
          <p>{t(["Записей пока нет.", "No records yet."])}</p>
        ))}
    </article>
  );
}

export function AiAgentsPage({ project }: { project?: string } = {}) {
  const t = useText();
  const { state, reload } = useRemote(
    useCallback((signal) => load(signal, project), [project]),
  );
  return (
    <main className="content patterns" id="ai-agents">
      <header className="page-heading">
        <h1>AI Agents</h1>
        <button type="button" className="button" onClick={reload}>
          {t(["Обновить", "Refresh"])}
        </button>
      </header>
      <div className="pattern-stack">
        <BridgeInvite />
        {state.kind === "loading" && (
          <p role="status">
            {t(["Загружаем Bridge…", "Loading Bridge agents…"])}
          </p>
        )}
        {state.kind === "error" && (
          <p className="feedback error" role="alert">
            {t(["Не удалось загрузить агентов.", "Could not load agents."])}
          </p>
        )}
        {state.kind === "ready" &&
          (state.value.length ? (
            state.value.map((bridge) => (
              <BridgeCard key={bridge.id} value={bridge} reload={reload} />
            ))
          ) : (
            <p>
              {t([
                "Agent Bridge пока не подключены.",
                "No Bridge agents are connected.",
              ])}
            </p>
          ))}
      </div>
    </main>
  );
}
