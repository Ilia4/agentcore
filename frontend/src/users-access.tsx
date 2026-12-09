import { type FormEvent, useCallback, useState } from "react";
import { ApiError, csrfToken, request } from "./api";
import { useRemote } from "./use-remote";

const ROOT = "/api/v1/admin/access";
type Status = "pending" | "active" | "rejected" | "suspended";
type Role = "admin" | "reviewer" | "viewer";
type Settings = {
  mode: "closed" | "approval_required" | "invite_only";
  pending: number;
};
type User = {
  id: string;
  username: string;
  display_name: string | null;
  registration_comment: string | null;
  role_name: Role;
  status: Status;
  created_at: string;
  reviewed_at: string | null;
  last_login_at: string | null;
  active_sessions: number;
  projects: string[];
  is_platform_owner: boolean;
};
type Page = { items: User[]; total: number };
type Token = { token: string; expires_at: string };
const statuses = {
  pending: "Ожидает решения",
  active: "Активен",
  rejected: "Отклонён",
  suspended: "Приостановлен",
};
const roles = {
  admin: "Администратор",
  reviewer: "Ревьюер",
  viewer: "Наблюдатель",
};

function date(raw: string | null) {
  return raw ? new Date(raw).toLocaleString("ru-RU") : "—";
}

export async function ownerSettings(
  signal: AbortSignal,
): Promise<Settings | null> {
  try {
    const config = await (await request(`${ROOT}/settings`, { signal })).json();
    return ["closed", "approval_required", "invite_only"].includes(
      config?.mode,
    ) && typeof config?.pending === "number"
      ? config
      : null;
  } catch (error) {
    if (error instanceof ApiError && [401, 403, 404].includes(error.status))
      return null;
    throw error;
  }
}

function mutate(path: string, method: string, value?: object) {
  return request(ROOT + path, {
    method,
    headers: {
      "X-CSRF-Token": csrfToken(),
      ...(value ? { "Content-Type": "application/json" } : {}),
    },
    body: value ? JSON.stringify(value) : undefined,
  });
}

export function UsersAccess({
  config,
  changed,
  identity,
}: {
  config: Settings;
  changed: () => void;
  identity?: string;
}) {
  const [filter, setFilter] = useState<"all" | Status>(
    identity ? "all" : "pending",
  );
  const [page, setPage] = useState(0);
  const [token, setToken] = useState<Token>();
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState(false);
  const [displayIdentity, setDisplayIdentity] = useState(identity);
  const [history, setHistory] = useState<{
    label: string;
    entries: { timestamp: string; action: string }[];
  }>();
  const limit = 25;
  const list = useCallback(
    async (signal: AbortSignal): Promise<Page> => {
      const query = new URLSearchParams({
        limit: String(limit),
        offset: String(page * limit),
      });
      if (filter !== "all") query.set("status", filter);
      if (displayIdentity) query.set("identity", displayIdentity);
      return (await request(`${ROOT}/users?${query}`, { signal })).json();
    },
    [displayIdentity, filter, page],
  );
  const { state, reload } = useRemote(list);

  async function perform(
    path: string,
    method: string,
    payload?: object,
    reveal = false,
  ) {
    setPending(true);
    setFailure(false);
    setNotice("");
    setToken(undefined);
    try {
      const response = await mutate(path, method, payload);
      if (reveal) setToken(await response.json());
      else setNotice("Изменения сохранены.");
      reload();
      changed();
    } catch {
      setFailure(true);
    } finally {
      setPending(false);
    }
  }

  async function showHistory(user: User) {
    setFailure(false);
    try {
      const entries = await (
        await request(`${ROOT}/users/${user.id}/history`)
      ).json();
      setHistory({ label: user.username, entries });
    } catch {
      setFailure(true);
    }
  }

  function applyMode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const mode = new FormData(event.currentTarget).get("mode");
    if (
      mode === "approval_required" &&
      !window.confirm("Открыть форму подачи заявок?")
    )
      return;
    void perform("/settings", "PUT", { mode });
  }

  return (
    <main className="content pattern-stack">
      <header>
        <h1>Users &amp; Access</h1>
      </header>
      <section className="pattern-card pattern-stack">
        <h2>Регистрация</h2>
        <form className="analytics-form" onSubmit={applyMode}>
          <label>
            Режим
            <select name="mode" defaultValue={config.mode} key={config.mode}>
              <option value="closed">Закрыта</option>
              <option value="approval_required">С подтверждением</option>
              <option value="invite_only">Только по приглашению</option>
            </select>
          </label>
          <button type="submit" className="button primary" disabled={pending}>
            Сохранить
          </button>
        </form>
        <button
          type="button"
          className="button"
          disabled={pending}
          onClick={() => perform("/invitations", "POST", undefined, true)}
        >
          Создать приглашение
        </button>
        {token && (
          <label>
            Одноразовый код до {date(token.expires_at)}
            <input readOnly value={token.token} autoComplete="off" />
          </label>
        )}
        {notice && <p role="status">{notice}</p>}
        {failure && (
          <p role="alert" className="feedback error">
            Действие не выполнено. Обновите список и повторите.
          </p>
        )}
      </section>
      <section className="pattern-card pattern-stack">
        <header className="pattern-section-header">
          <h2>Пользователи</h2>
          <label>
            Статус
            <select
              value={filter}
              onChange={(event) => {
                setFilter(event.target.value as "all" | Status);
                setPage(0);
                setDisplayIdentity(undefined);
              }}
            >
              <option value="all">Все</option>
              {Object.entries(statuses).map(([key, value]) => (
                <option key={key} value={key}>
                  {value}
                </option>
              ))}
            </select>
          </label>
        </header>
        {displayIdentity && (
          <button
            className="button"
            type="button"
            onClick={() => setDisplayIdentity(undefined)}
          >
            Показать весь список
          </button>
        )}
        {state.kind === "loading" && (
          <p role="status">Загружаем пользователей…</p>
        )}
        {state.kind === "error" && (
          <p role="alert">
            Список недоступен.{" "}
            <button className="button" type="button" onClick={reload}>
              Повторить
            </button>
          </p>
        )}
        {state.kind === "ready" &&
          (state.value.items.length === 0 ? (
            <p>Пользователей с выбранным статусом нет.</p>
          ) : (
            <div className="pipeline-table-wrap">
              <table className="pipeline-table">
                <thead>
                  <tr>
                    <th>Аккаунт</th>
                    <th>Роль и статус</th>
                    <th>Даты</th>
                    <th>Сессии и проекты</th>
                    <th>Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {state.value.items.map((user) => {
                    const path = `/users/${user.id}`;
                    return (
                      <tr key={user.id}>
                        <td>
                          <strong>{user.display_name ?? user.username}</strong>
                          <p>{user.username}</p>
                          {user.registration_comment && (
                            <p>{user.registration_comment}</p>
                          )}
                        </td>
                        <td>
                          {user.is_platform_owner
                            ? "Владелец платформы"
                            : roles[user.role_name]}
                          <p>{statuses[user.status]}</p>
                        </td>
                        <td>
                          Регистрация {date(user.created_at)}
                          <p>Решение {date(user.reviewed_at)}</p>
                          <p>Вход {date(user.last_login_at)}</p>
                        </td>
                        <td>
                          {user.active_sessions} сессий
                          <p>{user.projects.join(", ") || "Проектов нет"}</p>
                        </td>
                        <td>
                          <div className="pattern-stack">
                            {user.status === "pending" && (
                              <>
                                <button
                                  type="button"
                                  className="button primary"
                                  disabled={pending}
                                  onClick={() =>
                                    perform(
                                      `/registrations/${user.id}/decision`,
                                      "POST",
                                      { status: "active" },
                                    )
                                  }
                                >
                                  Одобрить
                                </button>
                                <button
                                  type="button"
                                  className="button"
                                  disabled={pending}
                                  onClick={() => {
                                    if (window.confirm("Отклонить заявку?"))
                                      void perform(
                                        `/registrations/${user.id}/decision`,
                                        "POST",
                                        { status: "rejected" },
                                      );
                                  }}
                                >
                                  Отклонить
                                </button>
                              </>
                            )}
                            {!user.is_platform_owner &&
                              ["active", "suspended"].includes(user.status) && (
                                <>
                                  <label>
                                    Изменить роль
                                    <select
                                      value={user.role_name}
                                      disabled={pending}
                                      onChange={(event) => {
                                        const role = event.target.value;
                                        if (
                                          window.confirm(
                                            "Изменить роль и завершить сессии аккаунта?",
                                          )
                                        )
                                          void perform(path, "PATCH", { role });
                                      }}
                                    >
                                      {Object.entries(roles).map(
                                        ([role, caption]) => (
                                          <option key={role} value={role}>
                                            {caption}
                                          </option>
                                        ),
                                      )}
                                    </select>
                                  </label>
                                  <button
                                    type="button"
                                    className="button"
                                    disabled={pending}
                                    onClick={() => {
                                      const next =
                                        user.status === "active"
                                          ? "suspended"
                                          : "active";
                                      if (
                                        window.confirm(
                                          next === "active"
                                            ? "Восстановить доступ?"
                                            : "Приостановить доступ и завершить сессии?",
                                        )
                                      )
                                        void perform(path, "PATCH", {
                                          status: next,
                                        });
                                    }}
                                  >
                                    {user.status === "active"
                                      ? "Приостановить доступ"
                                      : "Восстановить доступ"}
                                  </button>
                                </>
                              )}
                            {user.status === "active" && (
                              <>
                                <button
                                  type="button"
                                  className="button"
                                  disabled={pending}
                                  onClick={() => {
                                    if (
                                      window.confirm(
                                        "Завершить все сессии аккаунта?",
                                      )
                                    )
                                      void perform(
                                        `${path}/revoke-sessions`,
                                        "POST",
                                      );
                                  }}
                                >
                                  Отозвать сессии
                                </button>
                                <button
                                  type="button"
                                  className="button"
                                  disabled={pending}
                                  onClick={() =>
                                    perform(
                                      `${path}/password-reset`,
                                      "POST",
                                      undefined,
                                      true,
                                    )
                                  }
                                >
                                  Выдать код сброса
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              className="button"
                              onClick={() => showHistory(user)}
                            >
                              История
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ))}
        {state.kind === "ready" && state.value.total > limit && (
          <nav aria-label="Страницы пользователей">
            <button
              type="button"
              className="button"
              disabled={!page}
              onClick={() => setPage(page - 1)}
            >
              Назад
            </button>
            <span> Страница {page + 1} </span>
            <button
              type="button"
              className="button"
              disabled={(page + 1) * limit >= state.value.total}
              onClick={() => setPage(page + 1)}
            >
              Далее
            </button>
          </nav>
        )}
      </section>
      {history && (
        <section className="pattern-card">
          <h2>История · {history.label}</h2>
          <ul>
            {history.entries.map((entry) => (
              <li key={entry.timestamp + entry.action}>
                {date(entry.timestamp)} · {entry.action}
              </li>
            ))}
          </ul>
          <button
            className="button"
            type="button"
            onClick={() => setHistory(undefined)}
          >
            Закрыть
          </button>
        </section>
      )}
    </main>
  );
}
