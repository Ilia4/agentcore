import { useEffect, useState } from "react";
import { csrfToken, request } from "./api";
import { useText } from "./locale";
import { Badge, Button, Input, Table } from "./ui";
import "./exchange.css";

type Entry = {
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
  quarantined: ["Карантин", "Quarantine"],
  revoked: ["Отозван", "Revoked"],
  awaiting_review: ["Ожидает проверки", "Awaiting review"],
  awaiting_tests: ["Ожидает тестов", "Awaiting tests"],
  published: ["Опубликован", "Published"],
  suggest_build: ["Предложена доработка", "Revision suggested"],
};
export function Exchange({ admin }: { admin: boolean }) {
  const t = useText();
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
      return ["awaiting_review", "awaiting_tests", "suggest_build"].includes(
        item.status,
      );
    if (tab === 4) return (counts.get(item.id)?.uses ?? 0) > 0;
    return true;
  });
  if (tab === 4)
    visible.sort(
      (a, b) => (counts.get(b.id)?.uses ?? 0) - (counts.get(a.id)?.uses ?? 0),
    );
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
                <p>{row.description}</p>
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
