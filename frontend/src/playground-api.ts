import { ApiError, csrfToken, request } from "./api";
import type { Parameters } from "./playground-form";
import { registryRead, type ToolDetail, toolPath } from "./registry-api";

export const executionStatuses = {
  queued: "В очереди",
  running: "Выполняется",
  succeeded: "Завершено",
  failed: "Ошибка",
  timed_out: "Истекло время",
  cancelled: "Отменено",
};

export type Execution = {
  execution_id: string;
  tool_id: string;
  version: string;
  status: keyof typeof executionStatuses;
  result: Parameters | null;
  error: { code: string; message: string } | null;
  created_at: string;
  duration_ms: number | null;
  queue_wait_ms: number | null;
  total_duration_ms: number | null;
  cpu_ms: number | null;
  peak_memory_bytes: number | null;
  output_validated: boolean | null;
  payload_expired: boolean;
};

const EXECUTIONS = "/api/v1/executions";

export function active(execution: Execution) {
  return execution.status === "queued" || execution.status === "running";
}

export function loadHistory(signal: AbortSignal) {
  return registryRead<{ items: Execution[] }>(
    `${EXECUTIONS}?source=playground&limit=10`,
    signal,
  );
}

export function readExecution(id: string, signal: AbortSignal) {
  return registryRead<Execution>(
    `${EXECUTIONS}/${encodeURIComponent(id)}`,
    signal,
  );
}

export async function cancelExecution(id: string) {
  const response = await request(
    `${EXECUTIONS}/${encodeURIComponent(id)}/cancel`,
    {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken() },
    },
  );
  return (await response.json()) as Execution;
}

export async function startExecution(
  tool: ToolDetail,
  requestBody: {
    parameters: Parameters;
    task_id: string;
    idempotency_key: string;
  },
) {
  const response = await request(`${toolPath(tool.id, tool.version)}/execute`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({ ...requestBody, expected_digest: tool.digest }),
  });
  return (await response.json()) as Execution;
}

export function executionError(error: unknown) {
  const errors: Record<string, string> = {
    invalid_parameters: "Параметры не соответствуют входной схеме.",
    validation_error: "Проверьте формат параметров.",
    tool_unavailable: "Версия инструмента больше недоступна.",
    sandbox_unavailable: "Режим Trusted Fixture Mode выключен.",
    permission_denied: "Для этого действия недостаточно прав.",
    execution_finished:
      "Запуск уже завершён. Откройте актуальную запись в истории.",
  };
  return error instanceof ApiError
    ? (errors[error.code] ?? `Запрос отклонён (${error.code}).`)
    : "Связь с сервером прервалась. Повторите запрос.";
}
