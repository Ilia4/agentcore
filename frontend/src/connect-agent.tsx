import { type FormEvent, useCallback, useState } from "react";
import { AgentMonitor } from "./agent-monitor";
import type { Profile } from "./api";
import {
  type AdminAgent,
  type AgentKey,
  connectOverview,
  downloadPackage,
  invite,
  keys,
  type Owner,
  revoke,
  rotate,
  type Scope,
  scopes,
  setAgentStatus,
} from "./connector-admin-api";
import { useRemote } from "./use-remote";
import "./connect-agent.css";

function date(value: string | null) {
  return value ? new Date(value).toLocaleString("ru-RU") : "Неизвестно";
}
const statusText = {
  active: "Активен",
  disabled: "Отключён",
  revoked: "Отозван",
};

function Receipt({
  value,
  close,
  title,
}: {
  value: { token: string; expires_at: string };
  close: () => void;
  title: string;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <section className="feedback connect-receipt" aria-label={title}>
      <label>
        {title}
        <input readOnly value={value.token} autoComplete="off" />
      </label>
      <p>
        Действует до {date(value.expires_at)}. Сохраните значение до закрытия.
      </p>
      <div className="connect-actions">
        <button
          type="button"
          className="button"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(value.token);
              setCopied(true);
            } catch {
              setCopied(false);
            }
          }}
        >
          {copied ? "Скопировано" : "Копировать"}
        </button>
        <button type="button" className="button" onClick={close}>
          Скрыть
        </button>
      </div>
    </section>
  );
}

function InvitationForm({
  profile,
  owners,
}: {
  profile: Profile;
  owners: Owner[];
}) {
  const [data, setData] = useState<{ token: string; expires_at: string }>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setPending(true);
    setError(false);
    try {
      setData(
        await invite(
          String(form.get("owner")),
          String(form.get("project")),
          form.getAll("scope") as Scope[],
          Number(form.get("hours")),
        ),
      );
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }
  return (
    <section className="skill-detail connect-panel" aria-label="Приглашение">
      <h2>Одноразовое приглашение</h2>
      <form onSubmit={submit}>
        <fieldset disabled={pending || Boolean(data)}>
          <div className="connect-fields">
            <label>
              Владелец
              <select name="owner" defaultValue={profile.id}>
                {(!owners.some((item) => item.id === profile.id)
                  ? [profile, ...owners]
                  : owners
                ).map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.username}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Проект
              <input
                name="project"
                placeholder="synthetic-tools"
                required
                maxLength={64}
                pattern="[a-z][a-z0-9\-]*"
              />
            </label>
            <label>
              Срок действия, ч
              <input
                name="hours"
                type="number"
                defaultValue={24}
                min={1}
                max={168}
                required
              />
            </label>
          </div>
          <fieldset className="connect-scopes">
            <legend>Scopes</legend>
            {scopes.map((value) => (
              <label key={value}>
                <input
                  type="checkbox"
                  name="scope"
                  value={value}
                  defaultChecked={value === "tools:search"}
                />
                <code>{value}</code>
              </label>
            ))}
          </fieldset>
          <button type="submit" className="button primary">
            {pending ? "Создаём…" : "Создать приглашение"}
          </button>
        </fieldset>
      </form>
      {error && (
        <p className="feedback error" role="alert">
          Приглашение отклонено. Проверьте проект и scopes.
        </p>
      )}
      {data && (
        <Receipt
          key={data.expires_at}
          value={data}
          close={() => setData(undefined)}
          title="Код приглашения"
        />
      )}
    </section>
  );
}

function PackagePanel() {
  const [sha, setSha] = useState("");
  const [error, setError] = useState(false);
  const [pending, setPending] = useState(false);
  return (
    <section
      className="skill-detail connect-panel"
      aria-labelledby="connect-package"
    >
      <h2 id="connect-package">Установка Connector</h2>
      <ol>
        <li>Распакуйте ZIP и откройте инструкцию Hermes внутри пакета.</li>
        <li>
          Настройте помощник и вызовите команду <code>enroll</code>.
        </li>
        <li>
          Введите приглашение в скрытом запросе. Проверьте подключение командой{" "}
          <code>diagnose</code>.
        </li>
      </ol>
      <button
        className="button"
        type="button"
        disabled={pending}
        onClick={async () => {
          setError(false);
          setPending(true);
          try {
            setSha(await downloadPackage());
          } catch {
            setError(true);
          } finally {
            setPending(false);
          }
        }}
      >
        Скачать Connector 0.1.0
      </button>
      {sha && (
        <p>
          SHA-256 <code>{sha}</code>
        </p>
      )}
      {error && (
        <p className="feedback error" role="alert">
          Пакет сейчас недоступен.
        </p>
      )}
    </section>
  );
}

function AgentDetails({
  agent,
  updated,
}: {
  agent: AdminAgent;
  updated: (agent: AdminAgent) => void;
}) {
  const load = useCallback(
    (signal: AbortSignal) => keys(agent.id, signal),
    [agent.id],
  );
  const { state, reload } = useRemote(load);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const [monitorRevision, setMonitorRevision] = useState(0);
  const [receipt, setReceipt] = useState<{
    token: string;
    expires_at: string;
  }>();
  const [choice, setChoice] = useState<{
    label: string;
    action: () => Promise<void>;
  }>();
  function chooseKey(key: AgentKey, replace: boolean) {
    setChoice({
      label: replace ? "Заменить ключ?" : "Отозвать ключ?",
      action: async () => {
        if (replace) setReceipt(await rotate(agent.id, key.id));
        else await revoke(agent.id, key.id);
        reload();
        setMonitorRevision((value) => value + 1);
      },
    });
  }
  async function confirm() {
    if (!choice) return;
    setError(false);
    setPending(true);
    try {
      await choice.action();
      setChoice(undefined);
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="connect-details">
      <dl className="skill-facts">
        <div>
          <dt>Состояние</dt>
          <dd>{statusText[agent.status]}</dd>
        </div>
        <div>
          <dt>Runtime</dt>
          <dd>
            {agent.runtime} {agent.runtime_version ?? "· версия неизвестна"}
          </dd>
        </div>
        <div>
          <dt>Последний heartbeat</dt>
          <dd>{date(agent.last_heartbeat_at)}</dd>
        </div>
        <div>
          <dt>Последняя активность</dt>
          <dd>{date(agent.last_activity_at)}</dd>
        </div>
      </dl>
      <AgentMonitor key={monitorRevision} id={agent.id} />
      {agent.status !== "revoked" && (
        <button
          className="button"
          type="button"
          disabled={pending}
          onClick={() => {
            const status = agent.status === "active" ? "disabled" : "active";
            setChoice({
              label:
                status === "disabled"
                  ? "Отключить агента?"
                  : "Включить агента?",
              action: async () =>
                updated(await setAgentStatus(agent.id, status)),
            });
          }}
        >
          {agent.status === "active" ? "Отключить агента" : "Включить агента"}
        </button>
      )}
      {state.kind === "loading" && <p role="status">Загружаем ключи…</p>}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          Не удалось загрузить ключи.{" "}
          <button type="button" className="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" &&
        (state.value.items.length > 0 ? (
          <ul className="connect-keys">
            {state.value.items.map((key) => {
              const active =
                !key.revoked_at && Date.parse(key.expires_at) > Date.now();
              return (
                <li key={key.id}>
                  <span>
                    {key.revoked_at
                      ? "Отозван"
                      : active
                        ? "Действует"
                        : "Истёк"}{" "}
                    · до {date(key.expires_at)}
                  </span>
                  <code>{key.scopes.join(", ")}</code>
                  {active && (
                    <div className="connect-actions">
                      <button
                        type="button"
                        className="button"
                        disabled={pending || agent.status !== "active"}
                        onClick={() => chooseKey(key, true)}
                      >
                        Заменить ключ
                      </button>
                      <button
                        type="button"
                        className="button"
                        disabled={pending}
                        onClick={() => chooseKey(key, false)}
                      >
                        Отозвать ключ
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p>Ключей пока нет.</p>
        ))}
      {choice && (
        <section className="feedback" aria-label="Подтверждение">
          <p>{choice.label}</p>
          <div className="connect-actions">
            <button
              type="button"
              className="button primary"
              disabled={pending}
              onClick={confirm}
            >
              Подтвердить
            </button>
            <button
              type="button"
              className="button"
              disabled={pending}
              onClick={() => {
                setChoice(undefined);
                setError(false);
              }}
            >
              Отмена
            </button>
          </div>
          {error && (
            <p className="feedback error" role="alert">
              Операция отклонена.
            </p>
          )}
        </section>
      )}
      {receipt && (
        <Receipt
          key={receipt.expires_at}
          value={receipt}
          close={() => setReceipt(undefined)}
          title="Новый ключ агента"
        />
      )}
    </div>
  );
}

export function ConnectAgentPage({
  profile,
  selection = "",
}: {
  profile: Profile;
  selection?: string;
}) {
  const { state, setState, reload } = useRemote(connectOverview);
  const [open, setOpen] = useState(selection);
  return (
    <main className="content connect-page">
      <header className="page-heading">
        <h1>Connect Agent</h1>
        <a className="button" href="#ai-agents">
          Режим Agent Bridge
        </a>
      </header>
      {state.kind === "loading" && <p role="status">Загружаем подключения…</p>}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          <p>Не удалось загрузить подключения.</p>
          <button className="button" type="button" onClick={reload}>
            Повторить
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          <div className="connect-grid">
            <InvitationForm profile={profile} owners={state.value.owners} />
            <PackagePanel />
          </div>
          <section
            className="skill-detail connect-panel"
            aria-labelledby="connector-agents"
          >
            <header className="skill-detail-header">
              <h2 id="connector-agents">Подключённые агенты</h2>
              <button type="button" className="button" onClick={reload}>
                Обновить
              </button>
            </header>
            {state.value.agents.length === 0 ? (
              <p>Агенты пока не зарегистрированы.</p>
            ) : (
              <ul className="connect-agent-list">
                {state.value.agents.map((agent) => (
                  <li key={agent.id}>
                    <button
                      type="button"
                      className="skill-select"
                      aria-expanded={open === agent.id}
                      onClick={() => setOpen(open === agent.id ? "" : agent.id)}
                    >
                      <strong>{agent.name}</strong>
                      <span>
                        {agent.project_slug ?? "Проект неизвестен"} ·{" "}
                        {statusText[agent.status]}
                      </span>
                    </button>
                    {open === agent.id && (
                      <AgentDetails
                        agent={agent}
                        updated={(record) => {
                          setState({
                            kind: "ready",
                            value: {
                              ...state.value,
                              agents: state.value.agents.map((item) =>
                                item.id === record.id ? record : item,
                              ),
                            },
                          });
                        }}
                      />
                    )}
                  </li>
                ))}
              </ul>
            )}
            {state.value.agents.length < state.value.total && (
              <p>Показаны первые {state.value.agents.length} агентов.</p>
            )}
          </section>
        </>
      )}
    </main>
  );
}
