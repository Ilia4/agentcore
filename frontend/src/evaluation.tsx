import { type FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError } from "./api";
import {
  EVALUATION_API,
  type EvaluationOptions,
  type EvaluationOverview,
  type Experiment,
  type Preflight,
  queryProject,
  type Report,
  type RunDetails,
  readEvaluation,
  type Suite,
  type Task,
  writeEvaluation,
} from "./evaluation-api";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Input,
  PageHeader,
  Select,
  Skeleton,
  Table,
  Toast,
} from "./ui";
import { useRemote } from "./use-remote";
import "./evaluation.css";

const pages = [
  "Overview",
  "Experiments",
  "Benchmark Suites",
  "Task Library",
  "Results",
  "Model Comparison",
  "Reports",
] as const;
const sections = [
  "Summary",
  "A/B Comparison",
  "Tasks",
  "Correctness",
  "Token Usage",
  "Cost",
  "Performance",
  "Tool Usage",
  "Errors",
  "Configuration",
  "History",
] as const;
const number = (value: number | null | undefined) =>
  value == null ? "—" : new Intl.NumberFormat("ru-RU").format(value);
const percent = (value: number | null | undefined) =>
  value == null
    ? "—"
    : Intl.NumberFormat("ru-RU", {
        style: "percent",
        maximumFractionDigits: 1,
      }).format(value);
const active = (status: string) => status === "queued" || status === "running";
const labels: Record<string, string> = {
  suite_not_frozen: "Сначала зафиксируйте версию набора.",
  insufficient_tasks: "В наборе меньше задач, чем выбрано.",
  evaluation_adapter_unavailable:
    "Для запуска требуется отдельный допущенный тестовый контур.",
  adapter_capabilities_unverified:
    "Возможности тестового профиля A/B ещё не подтверждены.",
  evaluation_budget_exceeded:
    "Предельный расход превышает бюджет эксперимента.",
  commercial_budget_unavailable:
    "Денежный бюджет требует отдельного согласования.",
  evaluation_tool_changed: "Закреплённая версия инструмента недоступна.",
};

function JsonValue({ value }: { value: unknown }) {
  return value == null ? (
    <EmptyState>Данных нет.</EmptyState>
  ) : (
    <pre className="evaluation-json">{JSON.stringify(value, null, 2)}</pre>
  );
}

function OverviewMetrics({ value }: { value: EvaluationOverview }) {
  const items = [
    ["Эксперименты", number(value.experiments)],
    ["Активные", number(value.active_experiments)],
    ["Завершённые прогоны", number(value.completed_runs)],
    ["Оценённые прогоны", number(value.evaluated_runs)],
    ["Правильность", percent(value.correctness)],
    ["Наблюдаемая экономия токенов", number(value.observed_token_saving)],
  ];
  return (
    <dl className="evaluation-fields evaluation-kpi">
      {items.map(([label, amount]) => (
        <div key={label} className="pattern-card">
          <dt>{label}</dt>
          <dd>{amount}</dd>
        </div>
      ))}
    </dl>
  );
}

function SuiteEditor({
  project,
  completed,
}: {
  project?: string;
  completed: () => void;
}) {
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setNotice("");
    try {
      const body = JSON.parse(String(data.get("definition")));
      await writeEvaluation<Suite>("/suites", {
        ...body,
        project_slug: String(data.get("project")),
      });
      completed();
    } catch (error) {
      setNotice(
        error instanceof ApiError ? error.code : "Проверьте синтаксис JSON.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="pattern-card">
      <summary>Добавить черновик набора</summary>
      <form className="pattern-stack" onSubmit={submit}>
        <label htmlFor="benchmark-project">
          Проект{" "}
          <Input
            id="benchmark-project"
            name="project"
            defaultValue={project}
            required
            maxLength={64}
          />
        </label>
        <label>
          Описание набора и задач в JSON{" "}
          <textarea className="control" name="definition" rows={8} required />
        </label>
        <Button type="submit" disabled={busy}>
          Сохранить
        </Button>
        {notice && <Toast error>{notice}</Toast>}
      </form>
    </details>
  );
}

function ExperimentForm({
  suites,
  created,
}: {
  suites: Suite[];
  created: (experiment: Experiment) => void;
}) {
  const [step, setStep] = useState(1);
  const [suite, selectSuite] = useState(
    suites.find((item) => item.status === "frozen")?.id ?? "",
  );
  const [plan, setPlan] = useState<{ body: object; report: Preflight }>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const frozen = suites.filter((item) => item.status === "frozen");
  const loadOptions = useCallback(
    (signal: AbortSignal) =>
      suite
        ? readEvaluation<EvaluationOptions>(`/suites/${suite}/options`, signal)
        : Promise.resolve({ profile: null, tools: [] }),
    [suite],
  );
  const { state: options } = useRemote(loadOptions);
  async function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const body = {
      suite_id: suite,
      agent_id:
        options.kind === "ready"
          ? (options.value.profile?.agent_id ?? null)
          : null,
      tools:
        options.kind === "ready"
          ? options.value.tools.filter((pin) =>
              values.getAll("tool").includes(pin.tool),
            )
          : [],
      name: String(values.get("name")),
      request_key: crypto.randomUUID(),
      seed: Number(values.get("seed")),
      limits: {
        task_limit: Number(values.get("tasks")),
        repetitions: Number(values.get("repeats")),
        token_budget: Number(values.get("tokens")),
        call_budget: Number(values.get("calls")),
        duration_seconds: Number(values.get("duration")),
      },
    };
    setBusy(true);
    setError("");
    try {
      setPlan({
        body,
        report: await writeEvaluation<Preflight>(
          "/experiments/preflight",
          body,
        ),
      });
      setStep(3);
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? (labels[failure.code] ?? failure.code)
          : "Проверка недоступна.",
      );
    } finally {
      setBusy(false);
    }
  }
  async function create() {
    if (!plan?.report.ready) return;
    setBusy(true);
    setError("");
    try {
      created(await writeEvaluation<Experiment>("/experiments", plan.body));
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? (labels[failure.code] ?? failure.code)
          : "Эксперимент не сохранён.",
      );
    } finally {
      setBusy(false);
    }
  }
  if (!frozen.length)
    return (
      <EmptyState>Зафиксируйте набор, чтобы настроить эксперимент.</EmptyState>
    );
  return (
    <Card className="pattern-stack">
      <h2>Новый эксперимент</h2>
      {step === 1 && (
        <>
          <label htmlFor="evaluation-suite">
            Зафиксированный набор{" "}
            <Select
              id="evaluation-suite"
              value={suite}
              onChange={(event) => selectSuite(event.target.value)}
            >
              {frozen.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · v{item.version}
                </option>
              ))}
            </Select>
          </label>
          <Button onClick={() => setStep(2)} disabled={!suite}>
            Настроить A/B
          </Button>
        </>
      )}
      {step === 2 && (
        <form className="pattern-stack" onSubmit={preview}>
          <p>Профиль вычислителя и доступность A/B проверяются сервером.</p>
          {options.kind === "loading" && <Skeleton label="Проверка профиля" />}
          {options.kind === "error" && (
            <Toast error>Профиль и доступные инструменты не загружены.</Toast>
          )}
          {options.kind === "ready" && (
            <>
              <label htmlFor="evaluation-profile">
                Агент и модель{" "}
                <Select
                  id="evaluation-profile"
                  disabled={!options.value.profile}
                >
                  <option>
                    {options.value.profile
                      ? `${options.value.profile.runtime} · ${options.value.profile.model ?? "модель неизвестна"}`
                      : "Доступный профиль отсутствует"}
                  </option>
                </Select>
              </label>
              {options.value.tools.length > 0 && (
                <fieldset className="pattern-stack">
                  <legend>Инструменты режима B</legend>
                  {options.value.tools.map((pin) => (
                    <label key={pin.tool}>
                      <input type="checkbox" name="tool" value={pin.tool} />{" "}
                      {pin.tool} · {pin.version}
                    </label>
                  ))}
                </fieldset>
              )}
            </>
          )}
          <div className="evaluation-fields">
            <label htmlFor="evaluation-name">
              Название{" "}
              <Input
                id="evaluation-name"
                name="name"
                required
                maxLength={128}
              />
            </label>
            <label htmlFor="evaluation-task-limit">
              Задач{" "}
              <Input
                id="evaluation-task-limit"
                name="tasks"
                type="number"
                min={1}
                max={frozen.find((item) => item.id === suite)?.task_count}
                defaultValue={1}
                required
              />
            </label>
            <label htmlFor="evaluation-repeats">
              Повторов{" "}
              <Input
                id="evaluation-repeats"
                name="repeats"
                type="number"
                min={1}
                max={5}
                defaultValue={1}
                required
              />
            </label>
            <label htmlFor="evaluation-tokens">
              Лимит токенов{" "}
              <Input
                id="evaluation-tokens"
                name="tokens"
                type="number"
                min={1}
                defaultValue={12000}
                required
              />
            </label>
            <label htmlFor="evaluation-calls">
              Лимит модельных вызовов{" "}
              <Input
                id="evaluation-calls"
                name="calls"
                type="number"
                min={1}
                defaultValue={12}
                required
              />
            </label>
            <label htmlFor="evaluation-duration">
              Время, с{" "}
              <Input
                id="evaluation-duration"
                name="duration"
                type="number"
                min={1}
                max={7200}
                defaultValue={600}
                required
              />
            </label>
            <label htmlFor="evaluation-seed">
              Seed{" "}
              <Input
                id="evaluation-seed"
                name="seed"
                type="number"
                min={0}
                defaultValue={17}
                required
              />
            </label>
          </div>
          <div className="pattern-actions">
            <Button onClick={() => setStep(1)}>Назад</Button>
            <Button type="submit" disabled={busy}>
              Проверить конфигурацию
            </Button>
          </div>
        </form>
      )}
      {step === 3 && plan && (
        <>
          <p>
            Задач {plan.report.tasks} · пар {plan.report.pairs} · прогонов{" "}
            {plan.report.runs}
          </p>
          <p>
            Токены до {number(plan.report.reserved_tokens)} · модельные вызовы
            до {number(plan.report.max_model_calls)}
          </p>
          {plan.report.provenance && <Badge>{plan.report.provenance}</Badge>}
          {plan.report.blockers.map((blocker) => (
            <Toast key={blocker} error>
              {labels[blocker] ?? blocker}
            </Toast>
          ))}
          <div className="pattern-actions">
            <Button onClick={() => setStep(2)}>Назад</Button>
            <Button onClick={create} disabled={!plan.report.ready || busy}>
              Сохранить эксперимент
            </Button>
          </div>
        </>
      )}
      {error && <Toast error>{error}</Toast>}
    </Card>
  );
}

function TaskLibrary({ suites, admin }: { suites: Suite[]; admin: boolean }) {
  const [selected, select] = useState(suites[0]?.id ?? "");
  const [task, setTask] = useState<string>();
  const loadTasks = useCallback(
    (signal: AbortSignal) =>
      selected
        ? readEvaluation<Task[]>(
            `/tasks?${new URLSearchParams({ suite: selected })}`,
            signal,
          )
        : Promise.resolve([]),
    [selected],
  );
  const loadTask = useCallback(
    (signal: AbortSignal) =>
      task
        ? readEvaluation<Task>(`/tasks/${task}`, signal)
        : Promise.resolve(null),
    [task],
  );
  const { state: items } = useRemote(loadTasks);
  const { state: detail } = useRemote(loadTask);
  return (
    <Card className="pattern-stack">
      {suites.length ? (
        <label htmlFor="task-library-suite">
          Набор{" "}
          <Select
            id="task-library-suite"
            value={selected}
            onChange={(event) => {
              select(event.target.value);
              setTask(undefined);
            }}
          >
            {suites.map((suite) => (
              <option value={suite.id} key={suite.id}>
                {suite.name}
              </option>
            ))}
          </Select>
        </label>
      ) : (
        <EmptyState>Наборов пока нет.</EmptyState>
      )}
      {items.kind === "loading" && selected && (
        <Skeleton label="Загрузка задач" />
      )}
      {items.kind === "error" && <Toast error>Задачи недоступны.</Toast>}
      {items.kind === "ready" && items.value.length > 0 && (
        <Table>
          <thead>
            <tr>
              <th>Задача</th>
              <th>Категория</th>
              <th>Инструмент</th>
            </tr>
          </thead>
          <tbody>
            {items.value.map((row) => (
              <tr key={row.id}>
                <td>
                  {admin ? (
                    <Button variant="quiet" onClick={() => setTask(row.id)}>
                      {row.name}
                    </Button>
                  ) : (
                    row.name
                  )}
                </td>
                <td>{row.category}</td>
                <td>{row.coverage ?? "Без покрытия"}</td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      {detail.kind === "error" && <Toast error>Задача недоступна.</Toast>}
      {detail.kind === "ready" && detail.value && (
        <div className="pattern-stack">
          <h3>{detail.value.name}</h3>
          <p>{detail.value.prompt}</p>
          <JsonValue value={detail.value.input} />
        </div>
      )}
    </Card>
  );
}

function SelectedPair({ ids }: { ids: [string, string] }) {
  const [a, b] = ids;
  const load = useCallback(
    (signal: AbortSignal) =>
      Promise.all([
        readEvaluation<RunDetails>(`/runs/${a}`, signal),
        readEvaluation<RunDetails>(`/runs/${b}`, signal),
      ]),
    [a, b],
  );
  const { state } = useRemote(load);
  if (state.kind === "loading")
    return <Skeleton label="Загрузка результатов пары" />;
  if (state.kind === "error")
    return <Toast error>Данные пары недоступны.</Toast>;
  const task = state.value[0].task ?? state.value[1].task;
  return (
    <Card className="pattern-stack">
      {task && (
        <>
          <h3>Задача</h3>
          <p>{task.prompt}</p>
          <JsonValue value={task.input} />
          <h3>Эталон</h3>
          <JsonValue value={task.assertion} />
        </>
      )}
      <div className="evaluation-fields">
        {state.value.map((run) => (
          <div key={run.id}>
            <h3>Ответ {run.mode}</h3>
            <Badge>{run.status}</Badge>
            <JsonValue value={run.output} />
          </div>
        ))}
      </div>
    </Card>
  );
}

function PairMeasurements({
  report,
  metric,
}: {
  report: Report;
  metric: "total_tokens" | "wall_ms";
}) {
  const known = report.pairs
    .filter((pair) => pair.A[metric] !== null || pair.B[metric] !== null)
    .slice(0, 24);
  if (!known.length)
    return <EmptyState>Измерений по парам пока нет.</EmptyState>;
  const max = Math.max(
    1,
    ...known.flatMap((pair) => [pair.A[metric] ?? 0, pair.B[metric] ?? 0]),
  );
  return (
    <Table>
      <thead>
        <tr>
          <th>Задача</th>
          <th>A</th>
          <th>B</th>
        </tr>
      </thead>
      <tbody>
        {known.map((pair) => (
          <tr key={pair.id}>
            <td>
              {pair.category} · {pair.task_id.slice(0, 8)}
            </td>
            {(["A", "B"] as const).map((mode) => {
              const value = pair[mode][metric];
              return (
                <td key={mode}>
                  {value === null ? (
                    "—"
                  ) : (
                    <>
                      <meter
                        aria-label={`${metric} ${mode}`}
                        min={0}
                        max={max}
                        value={value}
                      />{" "}
                      {number(value)}
                    </>
                  )}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function ReportPanel({
  experiment,
  admin,
  changed,
}: {
  experiment: Experiment;
  admin: boolean;
  changed: () => void;
}) {
  const [tab, select] = useState<(typeof sections)[number]>("Summary");
  const [pair, setPair] = useState<[string, string]>();
  const [error, setError] = useState("");
  const path = `/experiments/${experiment.id}`;
  const load = useCallback(
    (signal: AbortSignal) => readEvaluation<Report>(`${path}/metrics`, signal),
    [path],
  );
  const { state, reload } = useRemote(load);
  useEffect(() => {
    if (!active(experiment.status)) return;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [experiment.status, reload]);
  async function action(name: string) {
    setError("");
    try {
      await writeEvaluation<Experiment>(`${path}/${name}`);
      changed();
      reload();
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? (labels[failure.code] ?? failure.code)
          : "Операция недоступна.",
      );
    }
  }
  const report = state.kind === "ready" ? state.value : undefined;
  return (
    <Card className="pattern-stack">
      <header className="page-heading">
        <h2>{experiment.name}</h2>
        <Badge>{experiment.status}</Badge>
        <Badge>{experiment.provenance}</Badge>
      </header>
      {experiment.reason && (
        <Toast error>{labels[experiment.reason] ?? experiment.reason}</Toast>
      )}
      <div className="pattern-actions">
        {admin && experiment.status === "paused" && (
          <Button onClick={() => void action("start")}>Запустить</Button>
        )}
        {admin &&
          (experiment.status === "paused" || active(experiment.status)) && (
            <Button onClick={() => void action("cancel")}>Отменить</Button>
          )}
        <a href={`${EVALUATION_API}${path}/export?format=json`}>JSON</a>
        <a href={`${EVALUATION_API}${path}/export?format=csv`}>CSV</a>
      </div>
      {error && <Toast error>{error}</Toast>}
      <nav className="pattern-tabs" aria-label="Разделы результатов">
        {sections.map((entry) => (
          <Button
            key={entry}
            variant={entry === tab ? "primary" : "quiet"}
            aria-pressed={entry === tab}
            onClick={() => select(entry)}
          >
            {entry}
          </Button>
        ))}
      </nav>
      {state.kind === "loading" && <Skeleton label="Загрузка метрик" />}
      {state.kind === "error" && <Toast error>Метрики недоступны.</Toast>}
      {report && (tab === "Tasks" || tab === "A/B Comparison") && (
        <>
          <p>
            Корректных пар {report.both_correct} из {report.pairs_total} · с
            токенами {report.correct_pairs_with_tokens}
          </p>
          <Table>
            <thead>
              <tr>
                <th>Задача</th>
                <th>A</th>
                <th>B</th>
                <th>Токены A − B</th>
                <th>Время A − B, мс</th>
              </tr>
            </thead>
            <tbody>
              {report.pairs.map((entry) => (
                <tr key={entry.id}>
                  <td>
                    <Button
                      variant="quiet"
                      onClick={() => setPair([entry.A.id, entry.B.id])}
                    >
                      {entry.category} · {entry.task_id.slice(0, 8)} ·{" "}
                      {entry.repetition}
                    </Button>
                  </td>
                  <td>{entry.A.status}</td>
                  <td>{entry.B.status}</td>
                  <td>{number(entry.difference.total_tokens)}</td>
                  <td>{number(entry.difference.wall_ms)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
          {pair && <SelectedPair ids={pair} />}
        </>
      )}
      {report && tab === "Configuration" && (
        <JsonValue value={report.configuration} />
      )}
      {report &&
        (tab === "Summary" ||
          tab === "Correctness" ||
          tab === "Token Usage" ||
          tab === "Performance" ||
          tab === "Cost" ||
          tab === "Tool Usage" ||
          tab === "Errors" ||
          tab === "History") && (
          <Table>
            <thead>
              <tr>
                <th>Режим</th>
                <th>Запланировано</th>
                <th>Проверено</th>
                <th>Правильность</th>
                <th>Токены</th>
                <th>Медиана, мс</th>
                <th>Известные токены</th>
                <th>Стоимость</th>
                <th>Вызовы инструментов</th>
              </tr>
            </thead>
            <tbody>
              {(["A", "B"] as const).map((mode) => {
                const row = report.modes[mode];
                return (
                  <tr key={mode}>
                    <th>{mode}</th>
                    <td>{row.planned}</td>
                    <td>{row.evaluated}</td>
                    <td>{percent(row.correctness)}</td>
                    <td>{number(row.total_tokens.total)}</td>
                    <td>{number(row.wall_ms.median)}</td>
                    <td>
                      {row.total_tokens.known} / {row.planned}
                    </td>
                    <td>{number(row.cost)}</td>
                    <td>{number(row.tool_calls)}</td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      {report && tab === "Correctness" && (
        <Table>
          <thead>
            <tr>
              <th>Категория</th>
              <th>A</th>
              <th>B</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(report.categories).map(([name, data]) => (
              <tr key={name}>
                <td>{name}</td>
                <td>{percent(data.A.correctness)}</td>
                <td>{percent(data.B.correctness)}</td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      {report && tab === "Errors" && (
        <JsonValue
          value={{ A: report.modes.A.statuses, B: report.modes.B.statuses }}
        />
      )}
      {report && tab === "Token Usage" && (
        <PairMeasurements report={report} metric="total_tokens" />
      )}
      {report && tab === "Performance" && (
        <PairMeasurements report={report} metric="wall_ms" />
      )}
    </Card>
  );
}

export function EvaluationPage({
  project,
  admin,
  experiment,
}: {
  project?: string;
  admin: boolean;
  experiment?: string;
}) {
  const [tab, selectTab] = useState<(typeof pages)[number]>(
    experiment ? "Results" : "Overview",
  );
  const [identity, selectExperiment] = useState<string | undefined>(experiment);
  const [error, setError] = useState("");
  const query = queryProject(project);
  const load = useCallback(
    (signal: AbortSignal) =>
      Promise.all([
        readEvaluation<{ items: Suite[] }>(`/suites${query}`, signal),
        readEvaluation<Experiment[]>(`/experiments${query}`, signal),
        readEvaluation<Record<"approved" | "synthetic", EvaluationOverview>>(
          `/summary${query}`,
          signal,
        ),
        experiment
          ? readEvaluation<Experiment>(
              `/experiments/${encodeURIComponent(experiment)}`,
              signal,
            )
          : Promise.resolve(undefined),
      ]),
    [query, experiment],
  );
  const { state, reload } = useRemote(load);
  const entries = state.kind === "ready" ? state.value : undefined;
  const selected =
    entries?.[1].find((item) => item.id === identity) ??
    (entries?.[3]?.id === identity ? entries?.[3] : undefined);
  useEffect(() => {
    if (!selected || !active(selected.status)) return;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [selected, reload]);
  function choose(id: string) {
    selectExperiment(id);
    selectTab("Results");
  }
  async function freeze(id: string) {
    setError("");
    try {
      await writeEvaluation(`/suites/${id}/freeze`);
      reload();
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? (labels[failure.code] ?? failure.code)
          : "Набор не зафиксирован.",
      );
    }
  }
  return (
    <main className="content pattern-stack">
      <PageHeader title="Evaluation Lab">
        <a href="#token-analytics">Token Analytics</a>
      </PageHeader>
      <nav className="pattern-tabs" aria-label="Разделы Evaluation Lab">
        {pages.map((page) => (
          <Button
            key={page}
            variant={page === tab ? "primary" : "quiet"}
            aria-pressed={page === tab}
            onClick={() => selectTab(page)}
          >
            {page}
          </Button>
        ))}
      </nav>
      {state.kind === "loading" && <Skeleton label="Загрузка Evaluation Lab" />}
      {state.kind === "error" && (
        <>
          <Toast error>Evaluation Lab недоступна.</Toast>
          <Button onClick={reload}>Повторить</Button>
        </>
      )}
      {error && <Toast error>{error}</Toast>}
      {entries && tab === "Overview" && (
        <Card className="pattern-stack">
          <h2>Эксперименты</h2>
          <OverviewMetrics value={entries[2].approved} />
          {entries[2].synthetic.experiments > 0 && (
            <details>
              <summary>Синтетический контур</summary>
              <OverviewMetrics value={entries[2].synthetic} />
            </details>
          )}
          {entries[1].length ? (
            <Button onClick={() => selectTab("Experiments")}>
              Открыть список
            </Button>
          ) : (
            <EmptyState>
              Пока нет прогона для оценки правильности, токенов и времени.
            </EmptyState>
          )}
        </Card>
      )}
      {entries && tab === "Benchmark Suites" && (
        <>
          {admin && <SuiteEditor project={project} completed={reload} />}
          {entries[0].items.length ? (
            <Table>
              <thead>
                <tr>
                  <th>Набор</th>
                  <th>Проект</th>
                  <th>Версия</th>
                  <th>Задач</th>
                  <th>Статус</th>
                </tr>
              </thead>
              <tbody>
                {entries[0].items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      {item.name}
                      <small> · {item.purpose}</small>
                    </td>
                    <td>{item.project_slug}</td>
                    <td>{item.version}</td>
                    <td>{item.task_count}</td>
                    <td>
                      <Badge>{item.status}</Badge>
                      {admin && item.status === "draft" && (
                        <Button
                          variant="quiet"
                          onClick={() => void freeze(item.id)}
                        >
                          Зафиксировать
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : (
            <EmptyState>Наборов пока нет.</EmptyState>
          )}
        </>
      )}
      {entries && tab === "Task Library" && (
        <TaskLibrary suites={entries[0].items} admin={admin} />
      )}
      {entries && (tab === "Experiments" || tab === "Reports") && (
        <>
          {tab === "Experiments" && admin && (
            <ExperimentForm
              suites={entries[0].items}
              created={(item) => {
                choose(item.id);
                reload();
              }}
            />
          )}
          {entries[1].length ? (
            <Table>
              <thead>
                <tr>
                  <th>Эксперимент</th>
                  <th>Статус</th>
                  <th>Происхождение</th>
                  {tab === "Reports" && <th>Экспорт</th>}
                </tr>
              </thead>
              <tbody>
                {entries[1].map((item) => (
                  <tr key={item.id}>
                    <td>
                      <Button variant="quiet" onClick={() => choose(item.id)}>
                        {item.name}
                      </Button>
                    </td>
                    <td>{item.status}</td>
                    <td>{item.provenance}</td>
                    {tab === "Reports" && (
                      <td>
                        <a
                          href={`${EVALUATION_API}/experiments/${item.id}/export`}
                        >
                          JSON
                        </a>{" "}
                        ·{" "}
                        <a
                          href={`${EVALUATION_API}/experiments/${item.id}/export?format=csv`}
                        >
                          CSV
                        </a>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : (
            <EmptyState>Экспериментов пока нет.</EmptyState>
          )}
        </>
      )}
      {entries && tab === "Model Comparison" && (
        <EmptyState>
          Сопоставимых наблюдений по разным моделям пока нет.
        </EmptyState>
      )}
      {entries &&
        tab === "Results" &&
        (selected ? (
          <ReportPanel
            key={selected.id}
            experiment={selected}
            admin={admin}
            changed={reload}
          />
        ) : (
          <EmptyState>Выберите эксперимент в списке.</EmptyState>
        ))}
    </main>
  );
}
