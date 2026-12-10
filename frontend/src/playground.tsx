import {
  type FormEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import type { Profile } from "./api";
import {
  active,
  cancelExecution,
  type Execution,
  executionError,
  executionStatuses,
  loadHistory,
  readExecution,
  startExecution,
} from "./playground-api";
import {
  Fields,
  type FormFields,
  formSchema,
  fromFields,
  parseObject,
  toFields,
} from "./playground-form";
import {
  registryRead,
  type ToolDetail,
  type ToolPage,
  toolPath,
} from "./registry-api";
import { useRemote } from "./use-remote";
import "./playground.css";

function loadTools(signal: AbortSignal) {
  return registryRead<ToolPage>(
    "/api/v1/tools?status=published&sort=name&limit=100",
    signal,
  );
}

function Retry({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="feedback error" role="alert">
      <p>{message}</p>
      <button className="button" type="button" onClick={retry}>
        Повторить
      </button>
    </div>
  );
}

function InputEditor({
  tool,
  started,
}: {
  tool: ToolDetail;
  started: (record: Execution) => void;
}) {
  const { manifest } = tool;
  const schema = formSchema(manifest.input_schema);
  const [mode, setMode] = useState<"form" | "json">(schema ? "form" : "json");
  const [fields, setFields] = useState<FormFields>({});
  const [json, setJson] = useState("{}");
  const [example, setExample] = useState("0");
  const [error, setError] = useState<string>();
  const [pending, setPending] = useState(false);
  const attempt = useRef<{ signature: string; task: string; key: string }>(
    null,
  );

  function switchMode(next: "form" | "json") {
    if (mode === next) return;
    try {
      if (next === "form" && schema)
        setFields(toFields(parseObject(json), schema));
      if (next === "json" && schema)
        setJson(JSON.stringify(fromFields(fields, schema), null, 2));
      setMode(next);
      setError(undefined);
    } catch {
      setError("Проверьте синтаксис JSON и типы значений перед сменой режима.");
    }
  }

  function loadExample() {
    const value = manifest.examples[Number(example)].input;
    setError(undefined);
    setJson(JSON.stringify(value, null, 2));
    if (schema) {
      try {
        setFields(toFields(parseObject(JSON.stringify(value)), schema));
      } catch {
        setMode("json");
      }
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    let parameters: ReturnType<typeof parseObject>;
    try {
      parameters =
        mode === "form" && schema
          ? fromFields(fields, schema)
          : parseObject(json);
    } catch {
      setError("Проверьте синтаксис JSON. Вход должен быть объектом.");
      return;
    }
    const signature = JSON.stringify(parameters);
    if (attempt.current?.signature !== signature) {
      attempt.current = {
        signature,
        task: crypto.randomUUID(),
        key: crypto.randomUUID(),
      };
    }
    setPending(true);
    setError(undefined);
    try {
      started(
        await startExecution(tool, {
          parameters,
          task_id: attempt.current.task,
          idempotency_key: attempt.current.key,
        }),
      );
      attempt.current = null;
    } catch (issue) {
      setError(executionError(issue));
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="play-tool">
      <h2>{tool.name}</h2>
      <p>{manifest.purpose}</p>
      <details>
        <summary>Ограничения и входная схема</summary>
        <ul>
          {manifest.limitations.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p>Лимит времени {manifest.resource_limits.timeout_ms} мс.</p>
        <pre className="skill-pre">
          {JSON.stringify(manifest.input_schema, null, 2)}
        </pre>
      </details>
      <form onSubmit={submit}>
        <fieldset disabled={pending}>
          <legend>Входные данные</legend>
          {manifest.examples.length > 0 && (
            <div className="play-example">
              <label>
                Синтетический пример
                <select
                  value={example}
                  onChange={(event) => setExample(event.target.value)}
                >
                  {manifest.examples.map(({ title }, index) => (
                    <option key={title} value={index}>
                      {title}
                    </option>
                  ))}
                </select>
              </label>
              <button className="button" type="button" onClick={loadExample}>
                Загрузить пример
              </button>
            </div>
          )}
          {schema && (
            <div className="skill-actions">
              <button
                type="button"
                className="button"
                aria-pressed={mode === "form"}
                onClick={() => switchMode("form")}
              >
                Простая форма
              </button>
              <button
                type="button"
                className="button"
                aria-pressed={mode === "json"}
                onClick={() => switchMode("json")}
              >
                JSON-редактор
              </button>
            </div>
          )}
          {mode === "form" && schema ? (
            <Fields schema={schema} values={fields} change={setFields} />
          ) : (
            <label>
              JSON-параметры
              <textarea
                rows={13}
                spellCheck={false}
                value={json}
                onChange={(event) => setJson(event.target.value)}
              />
            </label>
          )}
          {error && (
            <p className="feedback error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" className="button primary">
            {pending ? "Отправляем…" : "Запустить"}
          </button>
        </fieldset>
      </form>
    </div>
  );
}

function ToolInput({
  id,
  version,
  started,
}: {
  id: string;
  version: string;
  started: (record: Execution) => void;
}) {
  const load = useCallback(
    (signal: AbortSignal) =>
      registryRead<ToolDetail>(toolPath(id, version), signal),
    [id, version],
  );
  const { state, reload } = useRemote(load);
  if (state.kind === "loading") return <p role="status">Загружаем версию…</p>;
  if (state.kind === "error")
    return <Retry message="Не удалось загрузить версию." retry={reload} />;
  if (!state.value.available || state.value.version !== version)
    return <p>Версия недоступна.</p>;
  return (
    <InputEditor
      key={state.value.digest}
      tool={state.value}
      started={started}
    />
  );
}

function measure(value: number | null, unit: string) {
  return value === null
    ? "Неизвестно"
    : `${value.toLocaleString("ru-RU")} ${unit}`;
}

function ExecutionPanel({
  record,
  cancel,
  canCancel,
}: {
  record: Execution;
  cancel: () => Promise<void>;
  canCancel: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();
  const [copied, setCopied] = useState(false);

  async function cancelCurrent() {
    setPending(true);
    setError(undefined);
    try {
      await cancel();
    } catch (issue) {
      setError(executionError(issue));
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      <div className="play-run-head">
        <p className="skill-id">
          {record.tool_id} · v{record.version}
        </p>
        <strong className={`play-status play-${record.status}`} role="status">
          {executionStatuses[record.status]}
        </strong>
      </div>
      {active(record) && canCancel && (
        <button
          className="button"
          type="button"
          onClick={cancelCurrent}
          disabled={pending}
        >
          Отменить запуск
        </button>
      )}
      {error && (
        <p className="feedback error" role="alert">
          {error}
        </p>
      )}
      {record.error && (
        <div className="feedback error" role="alert">
          <code>{record.error.code}</code>
          <p>{record.error.message}</p>
        </div>
      )}
      <dl className="play-metrics">
        <div>
          <dt>В очереди</dt>
          <dd>{measure(record.queue_wait_ms, "мс")}</dd>
        </div>
        <div>
          <dt>Время выполнения</dt>
          <dd>{measure(record.duration_ms, "мс")}</dd>
        </div>
        <div>
          <dt>Полное время</dt>
          <dd>{measure(record.total_duration_ms, "мс")}</dd>
        </div>
        <div>
          <dt>CPU</dt>
          <dd>{measure(record.cpu_ms, "мс")}</dd>
        </div>
        <div>
          <dt>Пиковая память</dt>
          <dd>{measure(record.peak_memory_bytes, "байт")}</dd>
        </div>
      </dl>
      {record.output_validated === true && (
        <p>Результат соответствует выходной схеме.</p>
      )}
      {record.payload_expired && <p>Срок хранения результата истёк.</p>}
      {record.result !== null && (
        <div className="play-output">
          <pre className="skill-pre">
            {JSON.stringify(record.result, null, 2)}
          </pre>
          <button
            className="button"
            type="button"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(
                  JSON.stringify(record.result, null, 2),
                );
                setCopied(true);
                setError(undefined);
              } catch {
                setError("Не удалось скопировать результат.");
              }
            }}
          >
            Копировать JSON
          </button>
          {copied && <span role="status">Скопировано</span>}
        </div>
      )}
    </>
  );
}

export function PlaygroundPage({
  query,
  actorRole,
}: {
  query?: string;
  actorRole: Profile["role"];
}) {
  const initial = new URLSearchParams(query);
  const [id, setId] = useState(initial.get("tool") ?? "");
  const [version, setVersion] = useState(initial.get("version") ?? "");
  const [record, setRecord] = useState<Execution>();
  const [inspect, setInspect] = useState<{ id: string } | undefined>(() => {
    const execution = initial.get("execution");
    return execution ? { id: execution } : undefined;
  });
  const [pollError, setPollError] = useState(false);
  const tools = useRemote(loadTools);
  const { state: history, reload: reloadHistory } = useRemote(loadHistory);
  const available =
    tools.state.kind === "ready"
      ? tools.state.value.items.filter((item) => item.available)
      : [];
  const selected = available.find((item) => item.id === id);
  const canLaunch = actorRole !== "viewer";

  useEffect(() => {
    if (!inspect) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const update = await readExecution(
          inspect?.id ?? "",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setRecord(update);
        setPollError(false);
        if (active(update)) timer = setTimeout(read, 500);
        else reloadHistory();
      } catch {
        if (!controller.signal.aborted) setPollError(true);
      }
    }
    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [inspect, reloadHistory]);

  function show(next: Execution) {
    setRecord(next);
    setPollError(false);
    setInspect({ id: next.execution_id });
    if (active(next)) reloadHistory();
  }

  return (
    <main className="content playground">
      <header className="page-heading">
        <div>
          <h1>Playground</h1>
          <p>Запускайте проверенные инструменты на синтетических данных.</p>
        </div>
        <span className="play-mode">Trusted Fixture Mode</span>
      </header>
      <div className="play-workspace">
        <section
          className="skill-detail play-config"
          aria-label="Настройка запуска"
        >
          {tools.state.kind === "loading" && (
            <p role="status">Загружаем инструменты…</p>
          )}
          {tools.state.kind === "error" && (
            <Retry
              message="Не удалось загрузить инструменты."
              retry={tools.reload}
            />
          )}
          {tools.state.kind === "ready" && available.length === 0 && (
            <p>Нет доступных инструментов.</p>
          )}
          {!canLaunch && (
            <p>Для запуска нужна роль администратора или ревьюера.</p>
          )}
          {available.length > 0 && (
            <div className="play-select">
              <label>
                Инструмент
                <select
                  value={selected?.id ?? ""}
                  onChange={(event) => {
                    const tool = available.find(
                      (item) => item.id === event.target.value,
                    );
                    setId(tool?.id ?? "");
                    setVersion(tool?.version ?? "");
                  }}
                >
                  <option value="">Выберите инструмент</option>
                  {available.map((item) => (
                    <option value={item.id} key={item.id}>
                      {item.name} · {item.project_slug}
                    </option>
                  ))}
                </select>
              </label>
              {selected && (
                <label>
                  Версия
                  <select
                    value={version}
                    onChange={(event) => setVersion(event.target.value)}
                  >
                    {version !== selected.version && (
                      <option value={version}>Выберите доступную версию</option>
                    )}
                    <option value={selected.version}>
                      v{selected.version}
                    </option>
                  </select>
                </label>
              )}
            </div>
          )}
          {tools.state.kind === "ready" &&
            id &&
            (!selected || version !== selected.version) && (
              <p>Запрошенная версия недоступна.</p>
            )}
          {selected && version === selected.version && canLaunch && (
            <ToolInput
              key={`${id}:${version}`}
              id={id}
              version={version}
              started={show}
            />
          )}
        </section>
        <div className="play-side">
          <section className="skill-detail" aria-labelledby="play-result">
            <h2 id="play-result">Результат запуска</h2>
            {!record && (
              <p>Выберите запуск в истории или запустите инструмент.</p>
            )}
            {pollError && (
              <Retry
                message="Не удалось обновить состояние запуска."
                retry={() => setInspect(inspect && { ...inspect })}
              />
            )}
            {record && (
              <ExecutionPanel
                key={record.execution_id}
                record={record}
                canCancel={canLaunch}
                cancel={async () =>
                  show(await cancelExecution(record.execution_id))
                }
              />
            )}
          </section>
          <section className="skill-detail" aria-labelledby="play-history">
            <header className="skill-detail-header">
              <h2 id="play-history">Последние запуски</h2>
              <button type="button" className="button" onClick={reloadHistory}>
                Обновить
              </button>
            </header>
            {history.kind === "loading" && (
              <p role="status">Загружаем историю…</p>
            )}
            {history.kind === "error" && (
              <Retry
                message="Не удалось загрузить историю."
                retry={reloadHistory}
              />
            )}
            {history.kind === "ready" &&
              (history.value.items.length > 0 ? (
                <ul className="play-history">
                  {history.value.items.map((item) => (
                    <li key={item.execution_id}>
                      <button
                        className="skill-select"
                        type="button"
                        aria-pressed={
                          record?.execution_id === item.execution_id
                        }
                        onClick={() => show(item)}
                      >
                        <strong>
                          {item.tool_id} · v{item.version}
                        </strong>
                        <span>
                          {executionStatuses[item.status]} ·{" "}
                          {new Date(item.created_at).toLocaleString("ru-RU")}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>История запусков пока пуста.</p>
              ))}
          </section>
        </div>
      </div>
    </main>
  );
}
