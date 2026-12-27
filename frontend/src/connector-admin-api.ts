import { csrfToken, request } from "./api";

export const scopes = [
  "tools:search",
  "tools:execute",
  "scripts:submit",
  "skills:submit",
  "events:write",
] as const;
export type Scope = (typeof scopes)[number];
export type Owner = { id: string; username: string };
export type AdminAgent = {
  id: string;
  name: string;
  runtime: string;
  runtime_version: string | null;
  project_slug: string | null;
  status: "active" | "disabled" | "revoked";
  last_activity_at: string | null;
  last_heartbeat_at: string | null;
};
export type AgentKey = {
  id: string;
  scopes: Scope[];
  expires_at: string;
  revoked_at: string | null;
};
export type AgentMonitoring = {
  connector_version: string | null;
  collection_mode: "disabled" | "manual" | "wrapper" | "hook" | null;
  telemetry_enabled: boolean | null;
  reported_at: string | null;
  last_event_at: string | null;
  last_connection_error: string | null;
  last_connection_error_at: string | null;
  scripts_accepted: number;
  confirmed_executions: number;
  observed_calls: number;
  known_calls: number;
  session_snapshots: number;
  telemetry_coverage: number | null;
  key_status: "active" | "expired" | "revoked" | "missing";
  scopes: Scope[];
};

const ROOT = "/api/v1/admin";
const agentPath = (id: string) => `${ROOT}/agents/${encodeURIComponent(id)}`;

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init);
  return response.json();
}

function mutation(method: string, data?: unknown): RequestInit {
  return {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: data === undefined ? undefined : JSON.stringify(data),
  };
}

export async function connectOverview(signal: AbortSignal) {
  const [owners, agents] = await Promise.all([
    json<Owner[]>(`${ROOT}/agent-owners`, { signal }),
    json<{ items: AdminAgent[]; total: number }>(`${ROOT}/agents?limit=100`, {
      signal,
    }),
  ]);
  return { owners, agents: agents.items, total: agents.total };
}

export async function invite(
  owner_id: string,
  project_slug: string,
  allowed: Scope[],
  hours: number,
) {
  return json<{ token: string; expires_at: string }>(
    `${ROOT}/agent-invitations`,
    mutation("POST", { owner_id, project_slug, scopes: allowed, hours }),
  );
}

export function keys(id: string, signal: AbortSignal) {
  return json<{ items: AgentKey[] }>(`${agentPath(id)}/keys?limit=100`, {
    signal,
  });
}

export function monitoring(id: string, signal: AbortSignal) {
  return json<AgentMonitoring>(`${agentPath(id)}/monitoring`, { signal });
}

export async function rotate(id: string, key: string) {
  return json<{ token: string; expires_at: string }>(
    `${agentPath(id)}/keys/${encodeURIComponent(key)}/rotate`,
    mutation("POST"),
  );
}

export async function revoke(id: string, key: string) {
  await request(
    `${agentPath(id)}/keys/${encodeURIComponent(key)}`,
    mutation("DELETE"),
  );
}

export async function setAgentStatus(
  id: string,
  status: "disabled" | "active",
) {
  return json<AdminAgent>(
    `${agentPath(id)}/status`,
    mutation("PATCH", { status }),
  );
}

export async function downloadPackage() {
  const response = await request(`${ROOT}/connector-package`, {
    headers: { Accept: "application/zip" },
  });
  const sha = response.headers.get("X-Connector-SHA256");
  if (!sha || !/^[a-f0-9]{64}$/.test(sha))
    throw new Error("Missing package digest");
  const file = await response.blob();
  if (
    file.type !== "application/zip" ||
    file.size === 0 ||
    file.size > 1024 * 1024
  ) {
    throw new Error("Invalid package");
  }
  const link = document.createElement("a");
  const url = URL.createObjectURL(file);
  link.href = url;
  link.download = "agentcore-connector-0.2.0.zip";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return sha;
}

export type PackageRelease = {
  kind: "connector" | "bridge";
  version: string;
  released_on: string;
  runtime: { name: string; versions: string[] };
  api_versions: string[];
  size: number;
  sha256: string;
  signature: string | null;
  changelog: string[];
};

export function packageReleases(signal: AbortSignal) {
  return json<PackageRelease[]>(`${ROOT}/connector-releases`, { signal });
}
