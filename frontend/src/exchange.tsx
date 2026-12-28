import { useEffect, useState } from "react";
import { csrfToken, request } from "./api";
import { useText } from "./locale";
import { Badge, Button, Input, Table } from "./ui";
import "./exchange.css";

type Grant = { user_id: string; organization: string; project: string };
type Entry = {
  author_label?: string;
  project?: string;
  parent_id?: string;
  builder_agent?: string;
  report_id?: string;
  report?: {
    checks: Record<string, boolean>;
    disposition: string;
    policy: string;
  };
  document?: string;
  id: string;
  slug: string;
  category: string;
  agent: string;
  agent_id: string;
  revision: number;
  digest: string;
  status: string;
  audience: string;
  platform: string;
  runtime_version: string | null;
  files: string[];
  description: string;
  analysis: Record<string, string> | null;
  installable: boolean;
  created_at: string;
};
type Stats = {
  id: string;
  slug: string;
  agent: string;
  revision: number;
  uses: number;
  reuse: number;
  installs: number;
  creation_tokens: number | null;
  use_tokens: number | null;
  mean_ms: number | null;
  failures: number;
  agents: number;
  synthetic: boolean;
};
type Change = {
  revision: number;
  status: string;
  added: string[];
  modified: string[];
  removed: string[];
};
const tabs = [
  ["Общая библиотека", "Library"],
  ["Новые навыки", "New skills"],
  ["На проверке", "Under review"],
  ["Мои навыки", "My skills"],
  ["Популярные", "Popular"],
  ["История версий", "Version history"],
  ["Аналитика", "Analytics"],
] as const;
const base = "/api/v1/exchange";
const states: Record<string, readonly [string, string]> = {
  awaiting_approval: ["Нужно одобрение", "Approval required"],
  awaiting_build: ["У Builder", "With Builder"],
  revision_created: ["Доработан", "Revised"],
  quarantined: ["Карантин", "Quarantine"],
  revoked: ["Отозван", "Revoked"],
  awaiting_review: ["Ожидает проверки", "Awaiting review"],
  awaiting_tests: ["Ожидает тестов", "Awaiting tests"],
  published: ["Опубликован", "Published"],
  suggest_build: ["Предложена доработка", "Revision suggested"],
};
export function Exchange({
  admin,
  owner = false,
}: {
  admin: boolean;
  owner?: boolean;
}) {
  const t = useText();
  const [accessError, failAccess] = useState(false);
  const [tab, choose] = useState(0);
  const [query, search] = useState("");
  const [filter, setFilter] = useState("");
  const [version, refresh] = useState(0);
  const [items, setItems] = useState<Entry[]>([]);
  const [stats, setStats] = useState<Stats[]>([]);
  const [history, setHistory] = useState<Change[]>([]);
  const [selection, select] = useState("");
  const [phase, setPhase] = useState("loading");
  const [synthetic, toggle] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    const cache = version ? "no-store" : "default";
    setPhase("loading");
    setMessage("");
    Promise.all([
      request(base + "/library?q=" + encodeURIComponent(filter), {
        signal,
        cache,
      }),
      request(base + "/analytics?synthetic=" + synthetic, { signal, cache }),
      selection
        ? request(base + "/submissions/" + selection + "/history", {
            signal,
            cache,
          })
        : null,
    ])
      .then(async ([a, b, c]) => {
        const [list, metrics, revisions] = await Promise.all([
          a.json(),
          b.json(),
          c?.json() ?? [],
        ]);
        if (signal.aborted) return;
        if (![list, metrics, revisions].every(Array.isArray)) throw Error();
        setItems(list);
        setStats(metrics);
        setHistory(revisions);
        setPhase("ready");
      })
      .catch(() => {
        if (!signal.aborted) setPhase("error");
      });
    return () => controller.abort();
  }, [filter, version, selection, synthetic]);
  const counts = new Map(stats.map((row) => [row.id, row]));
  const visible = items.filter((item) => {
    if (tab === 0) return item.installable;
    if (tab === 1) return item.status === "quarantined";
    if (tab === 2)
      return (
        item.status.startsWith("blocked_") ||
        [
          "awaiting_approval",
          "awaiting_build",
          "awaiting_review",
          "awaiting_tests",
          "suggest_build",
        ].includes(item.status)
      );
    if (tab === 4) return (counts.get(item.id)?.uses ?? 0) > 0;
    return true;
  });
  if (tab === 4)
    visible.sort(
      (a, b) => (counts.get(b.id)?.uses ?? 0) - (counts.get(a.id)?.uses ?? 0),
    );
  const [grants, setGrants] = useState<Grant[]>([]);
  useEffect(() => {
    if (!owner) return;
    const controller = new AbortController();
    request(base + "/memberships", {
      signal: controller.signal,
      cache: version ? "no-store" : "default",
    })
      .then((response) => response.json())
      .then((data) => {
        if (!Array.isArray(data)) throw Error();
        if (!controller.signal.aborted) {
          setGrants(data);
          failAccess(false);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) failAccess(true);
      });
    return () => controller.abort();
  }, [owner, version]);
  async function update(path: string, body: object) {
    try {
      await request(base + path, {
        method: "POST",
        headers: {
          "X-CSRF-Token": csrfToken(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      });
      refresh((v) => v + 1);
    } catch {
      setMessage(
        t([
          "Проверьте права, версию и результаты проверки.",
          "Check permissions, revision and test results.",
        ]),
      );
    }
  }
  async function action(item: Entry, review: boolean) {
    const suffix = review
      ? "/review/" + item.id + "/request"
      : "/submissions/" + item.id + "/revoke";
    if (
      !window.confirm(
        review
          ? t([
              "Разрешить передачу этого пакета синтетическому Reviewer?",
              "Allow transfer to the synthetic reviewer?",
            ])
          : t(["Отозвать эту версию?", "Revoke this revision?"]),
      )
    )
      return;
    try {
      await request(base + suffix, {
        method: "POST",
        headers: { "X-CSRF-Token": csrfToken() },
      });
      refresh((v) => v + 1);
    } catch {
      setMessage(
        t([
          "Действие недоступно. Проверьте права и условия проверки.",
          "Action unavailable. Check access and review requirements.",
        ]),
      );
    }
  }
  return (
    <main className="content exchange">
      <h1>{t(["Обмен навыками", "Skill Exchange"])}</h1>
      {owner && (
        <details>
          <summary>
            {t(["Доступ сотрудников к библиотеке", "Employee library access"])}
          </summary>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              const fields = Object.fromEntries(
                new FormData(event.currentTarget),
              );
              if (
                window.confirm(
                  t(["Выдать доступ к библиотеке?", "Grant library access?"]),
                )
              )
                void update("/memberships", { ...fields, enabled: true });
            }}
          >
            <Input
              required
              name="user_id"
              placeholder={t(["UUID сотрудника", "Employee UUID"])}
            />
            <Input
              required
              name="organization"
              placeholder={t(["Организация", "Organization"])}
            />
            <Input
              required
              name="project"
              placeholder={t([
                "Проект или * для всей организации",
                "Project or * for organization",
              ])}
            />
            <Button type="submit">{t(["Добавить", "Add"])}</Button>
          </form>
          {accessError && (
            <p role="alert">
              {t(["Не удалось загрузить список", "Unable to load members"])}
            </p>
          )}
          {grants.map((grant) => (
            <p key={JSON.stringify(grant)}>
              {grant.user_id} · {grant.organization} / {grant.project}{" "}
              <Button
                onClick={() =>
                  update("/memberships", { ...grant, enabled: false })
                }
              >
                {t(["Убрать доступ", "Remove access"])}
              </Button>
            </p>
          ))}
        </details>
      )}
      <nav className="pattern-tabs">
        {tabs.map((label, i) => (
          <Button
            key={label[1]}
            variant={i === tab ? "primary" : "quiet"}
            aria-pressed={tab === i}
            onClick={() => {
              choose(i);
              select("");
              setMessage("");
            }}
          >
            {t(label)}
          </Button>
        ))}
      </nav>
      {tab !== 6 && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setFilter(query.trim());
          }}
        >
          <Input
            aria-label={t(["Поиск", "Search"])}
            value={query}
            maxLength={120}
            placeholder={t(["Название или задача", "Skill or task"])}
            onChange={(e) => search(e.target.value)}
          />
          <Button>{t(["Найти", "Search"])}</Button>
        </form>
      )}
      <label>
        <input
          type="checkbox"
          checked={synthetic}
          onChange={(e) => toggle(e.target.checked)}
        />{" "}
        {t(["Синтетическая аналитика", "Synthetic analytics"])}
      </label>
      {message && <p role="alert">{message}</p>}
      {phase === "loading" ? (
        <p role="status">{t(["Загрузка…", "Loading…"])}</p>
      ) : phase === "error" ? (
        <p role="alert">
          {t(["Не удалось загрузить данные", "Load failed"])}{" "}
          <Button onClick={() => refresh((v) => v + 1)}>
            {t(["Повторить", "Retry"])}
          </Button>
        </p>
      ) : tab === 6 ? (
        stats.length ? (
          <Table>
            <thead>
              <tr>
                {[
                  ["Навык", "Skill"],
                  ["Установки", "Installs"],
                  ["Применения", "Uses"],
                  ["Повторно", "Reuses"],
                  ["Ошибки", "Failures"],
                  ["Токены создания", "Creation tokens"],
                  ["Токены применения", "Usage tokens"],
                  ["Время, мс", "Mean ms"],
                ].map(([ru, en]) => (
                  <th key={en}>{t([ru, en])}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {stats.map((row) => (
                <tr key={row.id}>
                  <td>
                    {row.slug} · v{row.revision} · {row.agent}
                  </td>
                  {[
                    row.installs,
                    row.uses,
                    row.reuse,
                    row.failures,
                    row.creation_tokens,
                    row.use_tokens,
                    row.mean_ms,
                  ].map((n, i) => (
                    <td
                      key={
                        [
                          "install",
                          "use",
                          "reuse",
                          "fail",
                          "creation",
                          "tokens",
                          "ms",
                        ][i]
                      }
                    >
                      {n == null ? "—" : Number(n).toLocaleString()}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <p>{t(["Нет измерений", "No measurements"])}</p>
        )
      ) : selection ? (
        <section>
          <Button onClick={() => select("")}>{t(["Назад", "Back"])}</Button>
          {history.map((row) => (
            <article key={row.revision}>
              <strong>
                v{row.revision} ·{" "}
                {t(states[row.status] ?? ["Заблокирован", "Blocked"])}
              </strong>
              <p>
                + {row.added.join(", ")} · Δ {row.modified.join(", ")} · −{" "}
                {row.removed.join(", ")}
              </p>
            </article>
          ))}
        </section>
      ) : visible.length ? (
        <div className="exchange-grid">
          {visible.map((row) => {
            const metric = counts.get(row.id);
            return (
              <article key={row.id}>
                <header>
                  <Badge tone={row.installable ? "positive" : "attention"}>
                    {t(states[row.status] ?? ["Заблокирован", "Blocked"])}
                  </Badge>
                  <small>
                    {row.category} / v{row.revision}
                  </small>
                </header>
                <h2>{row.slug}</h2>
                <ol className="origin-flow">
                  <li>
                    {row.author_label ?? "—"} → {row.agent} ·{" "}
                    {row.project ?? "—"}
                  </li>
                  {row.parent_id && (
                    <li>
                      {t(["Доработка", "Revision"])} · {row.builder_agent} ←{" "}
                      {row.parent_id}
                    </li>
                  )}
                  <li>
                    {row.analysis?.bridge_id ?? "Reviewer"} · {row.status}
                  </li>
                  {row.report && (
                    <li>
                      Tester · {row.report.disposition} · {row.report.policy}
                    </li>
                  )}
                  <li>
                    {t(["Повторы", "Reuses"])} {metric?.reuse ?? "—"} ·{" "}
                    {t(["Экономия неизвестна", "Savings unknown"])}
                  </li>
                </ol>
                {row.document ? (
                  <pre>{row.document}</pre>
                ) : (
                  <p>{row.description}</p>
                )}
                {row.report &&
                  Object.entries(row.report.checks)
                    .filter(([, ok]) => !ok)
                    .map(([field]) => (
                      <p key={field}>
                        {field} ·{" "}
                        {t([
                          "Исправьте и отправьте новую версию",
                          "Correct and resubmit a new revision",
                        ])}
                      </p>
                    ))}
                <p>
                  {t(["Источник", "Source"])} · {row.agent} → {row.platform}{" "}
                  {row.runtime_version ?? "—"}
                </p>
                <p>
                  {t(["Установки", "Installs"])} {metric?.installs ?? "—"} ·{" "}
                  {t(["Применения", "Uses"])} {metric?.uses ?? "—"}
                </p>
                <details>
                  <summary>
                    {t(["Состав и проверка", "Files and review"])}
                  </summary>
                  <p>
                    {new Date(row.created_at).toLocaleString()} · {row.audience}
                  </p>
                  <code>{row.digest}</code>
                  <ul>
                    {row.files.map((name) => (
                      <li key={name}>{name}</li>
                    ))}
                  </ul>
                  {Object.entries(row.analysis ?? {}).map(([field, value]) => (
                    <p key={field}>
                      {field} · {value}
                    </p>
                  ))}
                </details>
                <footer>
                  <Button
                    onClick={() => {
                      choose(5);
                      select(row.id);
                    }}
                  >
                    {t(tabs[5])}
                  </Button>
                  {admin &&
                    row.status === "awaiting_approval" &&
                    row.document &&
                    row.report_id && (
                      <Button
                        onClick={() => {
                          if (
                            window.confirm(
                              t([
                                "Инструкция прочитана. Опубликовать для указанной аудитории?",
                                "Document reviewed. Publish to this audience?",
                              ]) +
                                " " +
                                row.audience +
                                " · " +
                                row.digest,
                            )
                          )
                            void update("/submissions/" + row.id + "/publish", {
                              digest: row.digest,
                              revision: row.revision,
                              audience: row.audience,
                              report_id: row.report_id,
                              reviewed_document: true,
                            });
                        }}
                      >
                        {t(["Одобрить публикацию", "Approve publication"])} ·{" "}
                        {row.audience}
                      </Button>
                    )}
                  {admin && row.status === "quarantined" && (
                    <select
                      aria-label={t(["Аудитория", "Audience"])}
                      value={row.audience}
                      onChange={(event) =>
                        update(
                          "/submissions/" +
                            row.id +
                            "/audience?audience=" +
                            event.target.value,
                          {},
                        )
                      }
                    >
                      <option value="private">
                        {t(["Личный", "Private"])}
                      </option>
                      <option value="project">
                        {t(["Проект", "Project"])}
                      </option>
                      <option value="organization">
                        {t(["Организация", "Organization"])}
                      </option>
                    </select>
                  )}
                  {admin && row.status === "quarantined" && (
                    <Button onClick={() => action(row, true)}>
                      {t(["На проверку", "Request review"])}
                    </Button>
                  )}
                  {admin && row.status !== "revoked" && (
                    <Button onClick={() => action(row, false)}>
                      {t(["Отозвать", "Revoke"])}
                    </Button>
                  )}
                </footer>
              </article>
            );
          })}
        </div>
      ) : (
        <p>
          {t(["В этом разделе пока нет навыков", "No skills in this view"])}
        </p>
      )}
    </main>
  );
}
