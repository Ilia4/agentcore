import { type FormEvent, type ReactNode, useCallback, useState } from "react";
import { csrfToken, type Profile, request } from "./api";
import { type Owner, scopes } from "./connector-admin-api";
import { useText } from "./locale";
import { monitorInterval, useRemote } from "./use-remote";

const ROOT = "/api/v1/admin/connector-setups";
const roles = ["builder", "reviewer", "tester"] as const;
type Options = {
  machine_origin: string | null;
  connector_version: string;
  bridge_available: boolean;
};
type Setup = {
  id: string;
  created_at: string;
  revoked_at: string | null;
  package_downloaded_at: string | null;
  enrolled_at: string | null;
  configuration_confirmed_at: string | null;
  heartbeat_at: string | null;
  diagnostics_completed_at: string | null;
  connected: boolean;
};
type Receipt = { setup: Setup; invitation: string; instructions: string };
const loadOptions = (signal: AbortSignal): Promise<Options> =>
  request(`${ROOT}/options`, { signal }).then((response) => response.json());

function Progress({ initial, revoke }: { initial: Setup; revoke: () => void }) {
  const t = useText();
  const path = `${ROOT}/${encodeURIComponent(initial.id)}`;
  const load = useCallback(
    (signal: AbortSignal): Promise<Setup> =>
      request(path, { signal }).then((response) => response.json()),
    [path],
  );
  const { state, reload } = useRemote(load, monitorInterval);
  const [unavailable, setUnavailable] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const observed = state.kind === "ready" ? state.value : initial;
  const phases = [
    [t(["Приглашение создано", "Invitation created"]), observed.created_at],
    [t(["Пакет скачан", "Package downloaded"]), observed.package_downloaded_at],
    [t(["Агент зарегистрирован", "Agent enrolled"]), observed.enrolled_at],
    [
      t(["Настройка подтверждена", "Configuration confirmed"]),
      observed.configuration_confirmed_at,
    ],
    [t(["Получен heartbeat", "Heartbeat received"]), observed.heartbeat_at],
    [
      t(["Диагностика завершена", "Diagnostics completed"]),
      observed.diagnostics_completed_at,
    ],
  ];
  return (
    <div className="pattern-stack" aria-live="polite">
      <ol>
        {phases.map(([label, at]) => (
          <li key={label}>
            {label} ·{" "}
            {at
              ? new Date(at).toLocaleString()
              : t(["Нет наблюдения", "Awaiting evidence"])}
          </li>
        ))}
      </ol>
      {observed.connected && state.kind === "ready" && !state.refreshFailed && (
        <strong>{t(["Подключён", "Connected"])}</strong>
      )}
      {!observed.enrolled_at && !observed.revoked_at && (
        <button
          type="button"
          className="button"
          disabled={cancelling}
          onClick={async () => {
            setCancelling(true);
            setUnavailable(false);
            try {
              await request(path, {
                method: "DELETE",
                headers: { "X-CSRF-Token": csrfToken() },
              });
              revoke();
              reload();
            } catch {
              setUnavailable(true);
            } finally {
              setCancelling(false);
            }
          }}
        >
          {t(["Отменить приглашение", "Revoke invitation"])}
        </button>
      )}
      {observed.revoked_at && (
        <p>{t(["Приглашение отменено", "Invitation revoked"])}</p>
      )}
      {(state.kind === "error" ||
        (state.kind === "ready" && state.refreshFailed) ||
        unavailable) && (
        <p role="alert">
          {t([
            "Не удалось проверить подключение.",
            "Could not check the setup.",
          ])}
        </p>
      )}
    </div>
  );
}

export function ConnectorSetup({
  profile,
  owners,
  fallback,
}: {
  profile: Profile;
  owners: Owner[];
  fallback: ReactNode;
}) {
  const t = useText();
  const { state } = useRemote(loadOptions);
  const [kind, setKind] = useState<"connector" | "bridge">("connector");
  const [receipt, setReceipt] = useState<Receipt>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const [copied, setCopied] = useState(false);
  const [showCode, setShowCode] = useState(false);
  if (state.kind !== "ready" || !state.value.machine_origin) return fallback;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setPending(true);
    setError(false);
    setCopied(false);
    setShowCode(false);
    setReceipt(undefined);
    try {
      const response = await request(ROOT, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken(),
        },
        body: JSON.stringify({
          kind,
          name: String(data.get("name")).trim(),
          owner_id: data.get("owner"),
          project_slug: String(data.get("project")).trim(),
          hours: Number(data.get("hours")),
          scopes: data.getAll("scope"),
          roles: data.getAll("role"),
        }),
      });
      setReceipt(await response.json());
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="skill-detail connect-panel pattern-stack">
      <h2>{t(["Подключить агента", "Set up an agent"])}</h2>
      <form className="pattern-stack" onSubmit={submit}>
        <fieldset className="pattern-stack" disabled={pending}>
          <div className="connect-fields">
            <label>
              {t(["Тип подключения", "Connection type"])}
              <select
                value={kind}
                onChange={(event) =>
                  setKind(
                    event.target.value === "bridge" ? "bridge" : "connector",
                  )
                }
              >
                <option value="connector">Hermes Connector</option>
                <option value="bridge" disabled={!state.value.bridge_available}>
                  Hermes Agent Bridge
                </option>
              </select>
            </label>
            <label>
              {t(["Название агента", "Agent name"])}
              <input
                name="name"
                required
                maxLength={128}
                defaultValue="Hermes"
              />
            </label>
            <label>
              {t(["Проект", "Project"])}
              <input
                name="project"
                required
                maxLength={64}
                pattern="[a-z][a-z0-9\-]*"
              />
            </label>
            <label>
              {t(["Владелец", "Owner"])}
              <select name="owner" defaultValue={profile.id}>
                {(owners.some((item) => item.id === profile.id)
                  ? owners
                  : [profile, ...owners]
                ).map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.username}
                  </option>
                ))}
              </select>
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
          <fieldset className="connect-scopes" key={kind}>
            <legend>
              {kind === "connector"
                ? "Scopes"
                : t(["Роли Bridge", "Bridge roles"])}
            </legend>
            {(kind === "connector" ? scopes : roles).map((value) => (
              <label key={value}>
                <input
                  type="checkbox"
                  name={kind === "connector" ? "scope" : "role"}
                  value={value}
                  defaultChecked={value === "tools:search"}
                />
                <code>{value}</code>
              </label>
            ))}
          </fieldset>
          <button type="submit" className="button primary">
            {t(["Создать приглашение", "Create invitation"])}
          </button>
        </fieldset>
      </form>
      {error && (
        <p role="alert">
          {t([
            "Приглашение отклонено.",
            "The invitation could not be created.",
          ])}
        </p>
      )}
      {receipt && (
        <>
          <button
            type="button"
            className="button primary"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(receipt.instructions);
                setCopied(true);
              } catch {
                setCopied(false);
              }
            }}
          >
            {copied
              ? t(["Инструкция скопирована", "Instructions copied"])
              : t([
                  "Скопировать инструкцию для ИИ-агента",
                  "Copy instructions for the AI agent",
                ])}
          </button>
          <details>
            <summary>
              {t(["Просмотреть инструкцию", "Preview instructions"])}
            </summary>
            <textarea readOnly value={receipt.instructions} rows={8} />
          </details>
          {receipt.invitation && (
            <div className="feedback">
              <button
                type="button"
                className="button"
                onClick={() => setShowCode(!showCode)}
              >
                {showCode
                  ? t(["Скрыть код приглашения", "Hide invitation code"])
                  : t([
                      "Показать код для оператора",
                      "Show code for the operator",
                    ])}
              </button>
              {showCode && (
                <input
                  readOnly
                  value={receipt.invitation}
                  aria-label={t(["Одноразовый код", "One-time code"])}
                  autoComplete="off"
                />
              )}
            </div>
          )}
          <Progress
            key={receipt.setup.id}
            initial={receipt.setup}
            revoke={() =>
              setReceipt((current) => current && { ...current, invitation: "" })
            }
          />
        </>
      )}
    </section>
  );
}
