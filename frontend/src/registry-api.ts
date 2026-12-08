import { csrfToken, request } from "./api";

export type ToolSummary = {
  id: string;
  tool_id: string;
  name: string;
  description: string;
  category: string;
  project_slug: string;
  version: string;
  status: "draft" | "published" | "deprecated" | "revoked";
  available: boolean;
  enabled: boolean;
  created_at: string;
  digest: string;
  test_result: string | null;
  call_count: number | null;
};

export type ToolDetail = ToolSummary & {
  manifest: {
    purpose: string;
    tags: string[];
    input_schema: Record<string, unknown>;
    output_schema: Record<string, unknown>;
    examples: { title: string; input: unknown; output: unknown }[];
    limitations: string[];
    contraindications: string[];
    null_policy: string;
    units: Record<string, string>;
    currency: string | null;
    rounding: string | null;
    required_permissions: string[];
    resource_limits: {
      cpu_millicores: number;
      memory_mib: number;
      timeout_ms: number;
    };
    dependencies: { name: string; version: string }[];
    entrypoint: string;
  };
};
export type ToolPage = { items: ToolSummary[]; total: number };
export type ToolDocument = { text: string };
export type ToolTests = { files: string[]; result: string | null };
export type RegistryAction =
  | { kind: "disable" }
  | { kind: "rollback"; version: string };

export const TOOLS = "/api/v1/tools";

export function toolPath(id: string, version?: string) {
  const tool = `${TOOLS}/${encodeURIComponent(id)}`;
  return version ? `${tool}/versions/${encodeURIComponent(version)}` : tool;
}

export async function registryRead<T>(
  url: string,
  signal: AbortSignal,
): Promise<T> {
  const response = await request(url, { signal });
  return response.json();
}

export async function registryAction(
  id: string,
  action: RegistryAction,
): Promise<void> {
  await request(
    `/api/v1/admin/tools/${encodeURIComponent(id)}/${action.kind}`,
    {
      method: "POST",
      headers: {
        "X-CSRF-Token": csrfToken(),
        "Content-Type": "application/json",
      },
      body:
        action.kind === "rollback"
          ? JSON.stringify({ version: action.version })
          : undefined,
    },
  );
}
