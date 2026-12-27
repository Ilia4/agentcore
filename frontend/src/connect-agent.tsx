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
  packageReleases,
  revoke,
  rotate,
  type Scope,
  scopes,
  setAgentStatus,
} from "./connector-admin-api";
import { ConnectorSetup } from "./connector-setup";
import { useText } from "./locale";
import { useRemote } from "./use-remote";
import "./connect-agent.css";

function date(value: string | null, t: ReturnType<typeof useText>) {
  return value
    ? new Date(value).toLocaleString(t(["ru-RU", "en-US"]))
    : t(["Неизвестно", "Unknown"]);
}
const statusText = {
  active: ["Активен", "Active"],
  disabled: ["Отключён", "Disabled"],
  revoked: ["Отозван", "Revoked"],
} as const;

function Receipt({
  value,
  close,
  title,
}: {
  value: { token: string; expires_at: string };
  close: () => void;
  title: string;
}) {
  const t = useText();
  const [copied, setCopied] = useState(false);
  return (
    <section className="feedback connect-receipt" aria-label={title}>
      <label>
        {title}
        <input readOnly value={value.token} autoComplete="off" />
      </label>
      <p>
        {t([
          `Действует до ${date(value.expires_at, t)}. Сохраните значение до закрытия.`,
          `Expires at ${date(value.expires_at, t)}. Save it before closing.`,
        ])}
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
          {copied ? t(["Скопировано", "Copied"]) : t(["Копировать", "Copy"])}
        </button>
        <button type="button" className="button" onClick={close}>
          {t(["Скрыть", "Hide"])}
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
  const t = useText();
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
    <section
      className="skill-detail connect-panel"
      aria-label={t(["Приглашение", "Invitation"])}
    >
      <h2>{t(["Одноразовое приглашение", "One-time invitation"])}</h2>
      <form onSubmit={submit}>
        <fieldset disabled={pending || Boolean(data)}>
          <div className="connect-fields">
            <label>
              {t(["Владелец", "Owner"])}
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
              {t(["Проект", "Project"])}
              <input
                name="project"
                placeholder="synthetic-tools"
                required
                maxLength={64}
                pattern="[a-z][a-z0-9\-]*"
              />
            </label>
            <label>
              {t(["Срок действия, ч", "Expires in, hours"])}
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
            {pending
              ? t(["Создаём…", "Creating…"])
              : t(["Создать приглашение", "Create invitation"])}
          </button>
        </fieldset>
      </form>
      {error && (
        <p className="feedback error" role="alert">
          {t([
            "Приглашение отклонено. Проверьте проект и scopes.",
            "Invitation declined. Check the project and scopes.",
          ])}
        </p>
      )}
      {data && (
        <Receipt
          key={data.expires_at}
          value={data}
          close={() => setData(undefined)}
          title={t(["Код приглашения", "Invitation code"])}
        />
      )}
    </section>
  );
}

function PackageReleases() {
  const t = useText();
  const { state, reload } = useRemote(packageReleases);
  if (state.kind === "loading") {
    return <p role="status">{t(["Загружаем версии…", "Loading releases…"])}</p>;
  }
  if (state.kind === "error") {
    return (
      <button type="button" className="button" onClick={reload}>
        {t(["Повторить загрузку версий", "Retry loading releases"])}
      </button>
    );
  }
  if (!Array.isArray(state.value) || !state.value.length) {
    return <p>{t(["Пакеты недоступны.", "No packages are available."])}</p>;
  }
  return state.value.map((release) => (
    <details key={`${release.kind}-${release.version}`}>
      <summary>
        AgentCore {release.kind === "bridge" ? "Bridge" : "Connector"}{" "}
        {release.version}
      </summary>
      <p>
        {release.released_on} · {release.runtime.name}{" "}
        {release.runtime.versions.join(", ")}
        {" · API "}
        {release.api_versions.join(", ")}
        {" · "}
        {release.size.toLocaleString()} {t(["байт", "bytes"])}
      </p>
      <p>
        SHA-256 <code>{release.sha256}</code>
      </p>
      {release.signature && (
        <p>
          {t(["Подпись", "Signature"])} <code>{release.signature}</code>
        </p>
      )}
      <ul>
        {release.changelog.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </details>
  ));
}

function PackagePanel() {
  const t = useText();
  const [sha, setSha] = useState("");
  const [error, setError] = useState(false);
  const [pending, setPending] = useState(false);
  return (
    <section
      className="skill-detail connect-panel"
      aria-labelledby="connect-package"
    >
      <h2 id="connect-package">
        {t(["Установка Connector", "Install Connector"])}
      </h2>
      <ol>
        <li>
          {t([
            "Сверьте SHA-256 ZIP перед распаковкой и откройте инструкцию Hermes.",
            "Verify the ZIP SHA-256 before extraction and open the Hermes guide.",
          ])}
        </li>
        <li>
          {t([
            "Настройте помощник и вызовите команду",
            "Configure the helper and run",
          ])}{" "}
          <code>enroll</code>.
        </li>
        <li>
          {t([
            "Введите приглашение в скрытом запросе. Проверьте подключение командой",
            "Enter the invitation at the hidden prompt. Check the connection with",
          ])}{" "}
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
        {t(["Скачать Connector 0.3.0", "Download Connector 0.3.0"])}
      </button>
      {sha && (
        <p>
          SHA-256 <code>{sha}</code>
        </p>
      )}
      {error && (
        <p className="feedback error" role="alert">
          {t([
            "Пакет сейчас недоступен.",
            "The package is currently unavailable.",
          ])}
        </p>
      )}
      <PackageReleases />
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
  const t = useText();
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
      label: replace
        ? t(["Заменить ключ?", "Rotate the key?"])
        : t(["Отозвать ключ?", "Revoke the key?"]),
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
          <dt>{t(["Состояние", "Status"])}</dt>
          <dd>{t(statusText[agent.status])}</dd>
        </div>
        <div>
          <dt>Runtime</dt>
          <dd>
            {agent.runtime}{" "}
            {agent.runtime_version ??
              t(["· версия неизвестна", "· version unknown"])}
          </dd>
        </div>
        <div>
          <dt>{t(["Последний heartbeat", "Last heartbeat"])}</dt>
          <dd>{date(agent.last_heartbeat_at, t)}</dd>
        </div>
        <div>
          <dt>{t(["Последняя активность", "Last activity"])}</dt>
          <dd>{date(agent.last_activity_at, t)}</dd>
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
                  ? t(["Отключить агента?", "Disable this agent?"])
                  : t(["Включить агента?", "Enable this agent?"]),
              action: async () =>
                updated(await setAgentStatus(agent.id, status)),
            });
          }}
        >
          {agent.status === "active"
            ? t(["Отключить агента", "Disable agent"])
            : t(["Включить агента", "Enable agent"])}
        </button>
      )}
      {state.kind === "loading" && (
        <p role="status">{t(["Загружаем ключи…", "Loading keys…"])}</p>
      )}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          {t(["Не удалось загрузить ключи.", "Could not load keys."])}{" "}
          <button type="button" className="button" onClick={reload}>
            {t(["Повторить", "Retry"])}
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
                      ? t(["Отозван", "Revoked"])
                      : active
                        ? t(["Действует", "Valid"])
                        : t(["Истёк", "Expired"])}{" "}
                    · {t(["до", "until"])} {date(key.expires_at, t)}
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
                        {t(["Заменить ключ", "Rotate key"])}
                      </button>
                      <button
                        type="button"
                        className="button"
                        disabled={pending}
                        onClick={() => chooseKey(key, false)}
                      >
                        {t(["Отозвать ключ", "Revoke key"])}
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p>{t(["Ключей пока нет.", "No keys yet."])}</p>
        ))}
      {choice && (
        <section
          className="feedback"
          aria-label={t(["Подтверждение", "Confirmation"])}
        >
          <p>{choice.label}</p>
          <div className="connect-actions">
            <button
              type="button"
              className="button primary"
              disabled={pending}
              onClick={confirm}
            >
              {t(["Подтвердить", "Confirm"])}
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
              {t(["Отмена", "Cancel"])}
            </button>
          </div>
          {error && (
            <p className="feedback error" role="alert">
              {t(["Операция отклонена.", "The operation was declined."])}
            </p>
          )}
        </section>
      )}
      {receipt && (
        <Receipt
          key={receipt.expires_at}
          value={receipt}
          close={() => setReceipt(undefined)}
          title={t(["Новый ключ агента", "New agent key"])}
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
  const t = useText();
  const { state, setState, reload } = useRemote(connectOverview);
  const [open, setOpen] = useState(selection);
  return (
    <main className="content connect-page">
      <header className="page-heading">
        <h1>Connect Agent</h1>
        <a className="button" href="#ai-agents">
          {t(["Режим Agent Bridge", "Agent Bridge"])}
        </a>
      </header>
      {state.kind === "loading" && (
        <p role="status">
          {t(["Загружаем подключения…", "Loading connections…"])}
        </p>
      )}
      {state.kind === "error" && (
        <div role="alert" className="feedback error">
          <p>
            {t([
              "Не удалось загрузить подключения.",
              "Could not load connections.",
            ])}
          </p>
          <button className="button" type="button" onClick={reload}>
            {t(["Повторить", "Retry"])}
          </button>
        </div>
      )}
      {state.kind === "ready" && (
        <>
          <div className="connect-grid">
            <ConnectorSetup
              profile={profile}
              owners={state.value.owners}
              fallback={
                <InvitationForm profile={profile} owners={state.value.owners} />
              }
            />
            <PackagePanel />
          </div>
          <section
            className="skill-detail connect-panel"
            aria-labelledby="connector-agents"
          >
            <header className="skill-detail-header">
              <h2 id="connector-agents">
                {t(["Подключённые агенты", "Connected agents"])}
              </h2>
              <button type="button" className="button" onClick={reload}>
                {t(["Обновить", "Refresh"])}
              </button>
            </header>
            {state.value.agents.length === 0 ? (
              <p>
                {t([
                  "Агенты пока не зарегистрированы.",
                  "No agents have been registered.",
                ])}
              </p>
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
                        {agent.project_slug ??
                          t(["Проект неизвестен", "Unknown project"])}{" "}
                        · {t(statusText[agent.status])}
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
              <p>
                {t([
                  `Показаны первые ${state.value.agents.length} агентов.`,
                  `Showing the first ${state.value.agents.length} agents.`,
                ])}
              </p>
            )}
          </section>
        </>
      )}
    </main>
  );
}
