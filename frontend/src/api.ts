export type Profile = {
  id: string;
  username: string;
  role: "admin" | "reviewer" | "viewer";
};

export type ServiceStatus = {
  databaseReady: boolean;
  apiVersion: string;
  checkedAt: Date;
};

export type AgentSummary = {
  id: string;
  name: string;
  runtime: string;
  runtime_version?: string | null;
  model_name?: string | null;
  project_slug: string | null;
  status: "active" | "disabled" | "revoked";
  last_activity_at: string | null;
  last_heartbeat_at: string | null;
};

export type AgentPage = { items: AgentSummary[]; total: number };

const SESSION = "/api/v1/auth/session";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
  }
}

export async function request(
  path: string,
  init?: RequestInit,
): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");
  const response = await fetch(path, {
    ...init,
    headers,
    credentials: "same-origin",
  });
  if (!response.ok) {
    const body = await response.json().catch(() => undefined);
    throw new ApiError(
      response.status,
      typeof body?.code === "string" ? body.code : "invalid_response",
    );
  }
  return response;
}

async function profile(response: Response): Promise<Profile> {
  const value = await response.json();
  if (
    typeof value?.id !== "string" ||
    typeof value?.username !== "string" ||
    !["admin", "reviewer", "viewer"].includes(value?.role)
  ) {
    throw new ApiError(response.status, "invalid_response");
  }
  return { id: value.id, username: value.username, role: value.role };
}

export async function session(signal: AbortSignal): Promise<Profile | null> {
  try {
    return await profile(await request(SESSION, { signal }));
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

export async function signIn(
  username: string,
  password: string,
): Promise<Profile> {
  return profile(
    await request(SESSION, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-AgentCore-Request": "1",
      },
      body: JSON.stringify({ username, password }),
    }),
  );
}

export function csrfToken(): string {
  const prefix = "agentcore_csrf=";
  const token = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix))
    ?.slice(prefix.length);
  return token ?? "";
}

export async function signOut(): Promise<void> {
  try {
    await request(SESSION, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken() },
    });
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 401)) throw error;
  }
}

export function signInError(error: unknown): readonly [string, string] {
  if (error instanceof ApiError && error.status === 429) {
    return [
      "Слишком много попыток. Повторите через минуту.",
      "Too many attempts. Try again in a minute.",
    ];
  }
  if (error instanceof ApiError && [401, 422].includes(error.status)) {
    return [
      "Проверьте имя пользователя и пароль.",
      "Check your username and password.",
    ];
  }
  return [
    "Не удалось войти. Повторите попытку.",
    "Could not sign in. Try again.",
  ];
}

export async function serviceStatus(
  signal: AbortSignal,
): Promise<ServiceStatus> {
  const readiness = request("/health/ready", { signal })
    .then(async (response) => {
      if ((await response.json()).status !== "ready") {
        throw new ApiError(response.status, "invalid_response");
      }
      return true;
    })
    .catch((error: unknown) => {
      if (
        error instanceof ApiError &&
        error.status === 503 &&
        error.code === "not_ready"
      ) {
        return false;
      }
      throw error;
    });

  const [live, version, databaseReady] = await Promise.all([
    request("/health/live", { signal }).then((response) => response.json()),
    request("/api/v1", { signal }).then((response) => response.json()),
    readiness,
  ]);
  if (live?.status !== "live" || typeof version?.api_version !== "string") {
    throw new ApiError(200, "invalid_response");
  }
  return {
    databaseReady,
    apiVersion: version.api_version,
    checkedAt: new Date(),
  };
}

export async function listAgents(
  signal: AbortSignal,
  project?: string,
): Promise<AgentPage> {
  const params = new URLSearchParams({ limit: "50", offset: "0" });
  if (project) params.set("project", project);
  const body = await request(`/api/v1/admin/agents?${params}`, {
    signal,
  }).then((response) => response.json());
  if (
    !Array.isArray(body?.items) ||
    typeof body?.total !== "number" ||
    body.items.some(
      (item: AgentSummary) =>
        typeof item?.id !== "string" ||
        typeof item?.name !== "string" ||
        typeof item?.runtime !== "string" ||
        (item?.project_slug !== null &&
          typeof item?.project_slug !== "string") ||
        (item?.last_activity_at !== null &&
          typeof item?.last_activity_at !== "string") ||
        (item?.last_heartbeat_at !== null &&
          typeof item?.last_heartbeat_at !== "string") ||
        !["active", "disabled", "revoked"].includes(item?.status),
    )
  ) {
    throw new ApiError(200, "invalid_response");
  }
  return { items: body.items, total: body.total };
}
