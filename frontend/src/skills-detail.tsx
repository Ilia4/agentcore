import {
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { analyticsLink } from "./analytics-api";
import type { Profile } from "./api";
import {
  type RegistryAction,
  registryAction,
  registryRead,
  type ToolDetail,
  type ToolDocument,
  type ToolPage,
  type ToolSummary,
  type ToolTests,
  toolPath,
} from "./registry-api";
import { PythonCode } from "./scripts";
import { useRemote } from "./use-remote";

const tabNames = [
  "Overview",
  "Parameters",
  "Source Code",
  "Documentation",
  "Versions",
  "Tests",
  "Permissions",
  "Usage",
] as const;
type Tab = (typeof tabNames)[number];

const statuses = {
  draft: "Черновик",
  published: "Опубликован",
  deprecated: "Устарел",
  revoked: "Отозван",
};

export function toolStatus(tool: ToolSummary) {
  return tool.enabled ? statuses[tool.status] : "Отключён";
}

export function formattedDate(iso: string) {
  return new Date(iso).toLocaleDateString("ru-RU", { dateStyle: "medium" });
}

function LoadError({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="feedback error" role="alert">
      <p>Не удалось загрузить данные инструмента.</p>
      <button type="button" className="button" onClick={onRetry}>
        Повторить
      </button>
    </div>
  );
}

function JsonBlock({ value }: { value: unknown }) {
  return (
    <pre className="skill-pre">
      <code>{JSON.stringify(value, null, 2)}</code>
    </pre>
  );
}

function Overview({ tool }: { tool: ToolDetail }) {
  const { manifest } = tool;
  return (
    <div className="skill-stack">
      <section>
        <h3>Назначение</h3>
        <p>{manifest.purpose}</p>
      </section>
      <section>
        <h3>Ограничения</h3>
        <ul>
          {manifest.limitations.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      </section>
      <section>
        <h3>Когда не применять</h3>
        <ul>
          {manifest.contraindications.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      </section>
      <section>
        <h3>Примеры</h3>
        {manifest.examples.map((example) => (
          <details key={example.title}>
            <summary>{example.title}</summary>
            <div className="skill-pair">
              <div>
                <h4>Вход</h4>
                <JsonBlock value={example.input} />
              </div>
              <div>
                <h4>Выход</h4>
                <JsonBlock value={example.output} />
              </div>
            </div>
          </details>
        ))}
      </section>
    </div>
  );
}

function Parameters({ tool }: { tool: ToolDetail }) {
  const { manifest } = tool;
  return (
    <div className="skill-stack">
      <div className="skill-pair">
        <section>
          <h3>Входная схема</h3>
          <JsonBlock value={manifest.input_schema} />
        </section>
        <section>
          <h3>Выходная схема</h3>
          <JsonBlock value={manifest.output_schema} />
        </section>
      </div>
      <section>
        <h3>Пустые значения</h3>
        <p>{manifest.null_policy}</p>
      </section>
      {manifest.rounding && (
        <section>
          <h3>Округление</h3>
          <p>{manifest.rounding}</p>
        </section>
      )}
      {manifest.currency && (
        <section>
          <h3>Валюта</h3>
          <p>{manifest.currency}</p>
        </section>
      )}
      {Object.keys(manifest.units).length > 0 && (
        <section>
          <h3>Единицы измерения</h3>
          <dl className="skill-facts">
            {Object.entries(manifest.units).map(([field, unit]) => (
              <div key={field}>
                <dt>{field}</dt>
                <dd>{unit}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </div>
  );
}

function RemotePanel<T>({
  url,
  render,
}: {
  url: string;
  render: (value: T) => ReactNode;
}) {
  const load = useCallback(
    (signal: AbortSignal) => registryRead<T>(url, signal),
    [url],
  );
  const { state, reload } = useRemote(load);
  if (state.kind === "loading")
    return (
      <p className="feedback" role="status">
        Загружаем данные…
      </p>
    );
  if (state.kind === "error") return <LoadError onRetry={reload} />;
  return render(state.value);
}

function Versions({
  current,
  displayed,
  admin,
  choose,
  confirm,
}: {
  current: ToolDetail;
  displayed: ToolDetail;
  admin: boolean;
  choose: (version: string) => void;
  confirm: (action: RegistryAction) => void;
}) {
  const [offset, setOffset] = useState(0);
  const size = 10;
  return (
    <RemotePanel<ToolPage>
      url={`${toolPath(current.id)}/versions?limit=${size}&offset=${offset}`}
      render={({ items, total }) => (
        <>
          <ul className="skill-versions">
            {items.map((item) => (
              <li key={item.version}>
                <div>
                  <button
                    type="button"
                    className="skill-version-link"
                    aria-pressed={item.version === displayed.version}
                    onClick={() => choose(item.version)}
                  >
                    v{item.version}
                  </button>
                  <p>
                    {toolStatus(item)} · {formattedDate(item.created_at)}
                    {item.available ? " · Доступна агентам" : ""}
                  </p>
                </div>
                {admin &&
                  item.status === "published" &&
                  Date.parse(item.created_at) <
                    Date.parse(current.created_at) && (
                    <button
                      type="button"
                      className="button"
                      onClick={() =>
                        confirm({ kind: "rollback", version: item.version })
                      }
                    >
                      Откат к v{item.version}
                    </button>
                  )}
              </li>
            ))}
          </ul>
          {items.length === 0 && <p className="feedback">История пуста.</p>}
          {total > size && (
            <div className="skill-paging">
              <button
                type="button"
                className="button"
                disabled={offset === 0}
                onClick={() => setOffset(offset - size)}
              >
                Назад
              </button>
              <span>
                {Math.floor(offset / size) + 1} / {Math.ceil(total / size)}
              </span>
              <button
                type="button"
                className="button"
                disabled={offset + size >= total}
                onClick={() => setOffset(offset + size)}
              >
                Далее
              </button>
            </div>
          )}
        </>
      )}
    />
  );
}

function ConfirmAction({
  action,
  execute,
  cancel,
}: {
  action: RegistryAction;
  execute: () => Promise<void>;
  cancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && typeof dialog.showModal === "function") dialog.showModal();
    else dialog?.setAttribute("open", "");
    return () => {
      if (dialog && typeof dialog.close === "function") dialog.close();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="skill-confirm"
      aria-labelledby="registry-confirm-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!pending) cancel();
      }}
    >
      <h2 id="registry-confirm-title">
        {action.kind === "disable"
          ? "Отключить инструмент?"
          : `Откатить к версии ${action.version}?`}
      </h2>
      <p>
        {action.kind === "disable"
          ? "Инструмент исчезнет из результатов поиска агентов."
          : "Активная ссылка переключится на выбранную версию. История сохранится."}
      </p>
      {error && (
        <p className="feedback error" role="alert">
          Операция отклонена. Обновите каталог и проверьте состояние версии.
        </p>
      )}
      <div className="skill-actions">
        <button
          type="button"
          className="button"
          disabled={pending}
          onClick={cancel}
        >
          Отмена
        </button>
        <button
          type="button"
          className="button primary"
          disabled={pending}
          onClick={async () => {
            setPending(true);
            setError(false);
            try {
              await execute();
            } catch {
              setPending(false);
              setError(true);
            }
          }}
        >
          Подтвердить
        </button>
      </div>
    </dialog>
  );
}

function DetailPanel({
  current,
  displayed,
  role,
  tab,
  choose,
  confirm,
}: {
  current: ToolDetail;
  displayed: ToolDetail;
  role: Profile["role"];
  tab: Tab;
  choose: (version: string) => void;
  confirm: (action: RegistryAction) => void;
}) {
  const path = toolPath(displayed.id, displayed.version);
  const { manifest } = displayed;
  switch (tab) {
    case "Overview":
      return <Overview tool={displayed} />;
    case "Parameters":
      return <Parameters tool={displayed} />;
    case "Source Code":
      return role === "viewer" ? (
        <p className="feedback">
          Для просмотра исходника нужна роль администратора или ревьюера.
        </p>
      ) : (
        <RemotePanel<ToolDocument>
          url={`${path}/source`}
          render={({ text }) => <PythonCode source={text} />}
        />
      );
    case "Documentation":
      return (
        <RemotePanel<ToolDocument>
          url={`${path}/documentation`}
          render={({ text }) => <pre className="skill-readme">{text}</pre>}
        />
      );
    case "Versions":
      return (
        <Versions
          current={current}
          displayed={displayed}
          admin={role === "admin"}
          choose={choose}
          confirm={confirm}
        />
      );
    case "Tests":
      return (
        <RemotePanel<ToolTests>
          url={`${path}/tests`}
          render={({ files, result }) => (
            <div className="skill-stack">
              <p>Подтверждённый результат · {result ?? "Неизвестно"}</p>
              <ul>
                {files.map((file) => (
                  <li key={file}>
                    <code>{file}</code>
                  </li>
                ))}
              </ul>
            </div>
          )}
        />
      );
    case "Permissions":
      return (
        <div className="skill-stack">
          <section>
            <h3>Разрешения пакета</h3>
            {manifest.required_permissions.length ? (
              <ul>
                {manifest.required_permissions.map((permission) => (
                  <li key={permission}>
                    <code>{permission}</code>
                  </li>
                ))}
              </ul>
            ) : (
              <p>Дополнительные разрешения не требуются.</p>
            )}
          </section>
          <section>
            <h3>Заявленные лимиты</h3>
            <p>
              {manifest.resource_limits.cpu_millicores} mCPU ·{" "}
              {manifest.resource_limits.memory_mib} MiB ·{" "}
              {manifest.resource_limits.timeout_ms} мс
            </p>
          </section>
          <section>
            <h3>Точка входа и зависимости</h3>
            <p>
              <code>{manifest.entrypoint}</code>
            </p>
            {manifest.dependencies.length > 0 && (
              <ul>
                {manifest.dependencies.map(({ name, version }) => (
                  <li key={name}>
                    <code>
                      {name}=={version}
                    </code>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      );
    case "Usage":
      return (
        <p className="feedback">
          Подтверждённые вызовы · {displayed.call_count ?? "Неизвестно"}
        </p>
      );
  }
}

function ToolPanels({
  current,
  role,
  changed,
}: {
  current: ToolDetail;
  role: Profile["role"];
  changed: () => void;
}) {
  const [tab, setTab] = useState<Tab>("Overview");
  const [version, setVersion] = useState<string>();
  const [action, setAction] = useState<RegistryAction>();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);

  function keyboard(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const last = tabNames.length - 1;
    const indexes: Record<string, number> = {
      ArrowLeft: (index + last) % tabNames.length,
      ArrowRight: (index + 1) % tabNames.length,
      Home: 0,
      End: last,
    };
    const next = indexes[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setTab(tabNames[next]);
    buttons.current[next]?.focus();
  }

  const panel = (displayed: ToolDetail) => (
    <>
      {displayed.available && role !== "viewer" && (
        <a
          className="button skill-playground-link"
          href={`#playground?${new URLSearchParams({ tool: displayed.id, version: displayed.version })}`}
        >
          Открыть в Playground
        </a>
      )}
      <dl className="skill-facts" aria-label="Версия инструмента">
        <div>
          <dt>Просмотр версии</dt>
          <dd>v{displayed.version}</dd>
        </div>
        <div>
          <dt>Для агентов</dt>
          <dd>{displayed.available ? "Доступна" : "Недоступна"}</dd>
        </div>
        <div>
          <dt>SHA-256</dt>
          <dd>
            <code>{displayed.digest}</code>
          </dd>
        </div>
      </dl>
      <div
        role="tabpanel"
        id="skill-panel"
        aria-labelledby={`skill-tab-${tabNames.indexOf(tab)}`}
      >
        <DetailPanel
          key={`${tab}:${current.version}:${current.enabled}`}
          current={current}
          displayed={displayed}
          role={role}
          tab={tab}
          choose={setVersion}
          confirm={setAction}
        />
      </div>
    </>
  );

  return (
    <article className="skill-detail">
      <header className="skill-detail-header">
        <div>
          <p className="skill-id">
            {current.tool_id} · {current.project_slug}
          </p>
          <h2>{current.name}</h2>
          <a
            href={analyticsLink("Skill Economics", {
              skill_id: current.id,
              project: current.project_slug,
              synthetic: String(current.project_slug.startsWith("synthetic-")),
            })}
          >
            Экономика инструмента
          </a>
        </div>
        {role === "admin" && current.enabled && current.status !== "draft" && (
          <button
            type="button"
            className="button"
            onClick={() => setAction({ kind: "disable" })}
          >
            Отключить
          </button>
        )}
      </header>
      <div className="skill-tabs" role="tablist" aria-label="Инструмент">
        {tabNames.map((name, index) => (
          <button
            key={name}
            ref={(button) => {
              buttons.current[index] = button;
            }}
            type="button"
            role="tab"
            id={`skill-tab-${index}`}
            aria-controls="skill-panel"
            aria-selected={tab === name}
            tabIndex={tab === name ? 0 : -1}
            onKeyDown={(event) => keyboard(event, index)}
            onClick={() => setTab(name)}
          >
            {name}
          </button>
        ))}
      </div>
      {version && version !== current.version ? (
        <RemotePanel<ToolDetail>
          key={version}
          url={toolPath(current.id, version)}
          render={panel}
        />
      ) : (
        panel(current)
      )}
      {action && (
        <ConfirmAction
          action={action}
          cancel={() => setAction(undefined)}
          execute={async () => {
            await registryAction(current.id, action);
            setAction(undefined);
            setVersion(undefined);
            changed();
          }}
        />
      )}
    </article>
  );
}

export function SkillDetailPanel({
  id,
  role,
  saved,
}: {
  id: string;
  role: Profile["role"];
  saved: () => void;
}) {
  const load = useCallback(
    (signal: AbortSignal) => registryRead<ToolDetail>(toolPath(id), signal),
    [id],
  );
  const { state, reload } = useRemote(load);
  if (state.kind === "loading")
    return (
      <p className="feedback" role="status">
        Открываем инструмент…
      </p>
    );
  if (state.kind === "error") return <LoadError onRetry={reload} />;
  return (
    <ToolPanels
      current={state.value}
      role={role}
      changed={() => {
        reload();
        saved();
      }}
    />
  );
}
