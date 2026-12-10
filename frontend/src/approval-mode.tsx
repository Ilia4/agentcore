import { type FormEvent, useState } from "react";
import { ApiError } from "./api";
import { type ApprovalMode, loadMode, setMode } from "./approvals-api";

export function ProjectMode({
  changed,
  project,
}: {
  changed: () => void;
  project?: string;
}) {
  const [entry, setEntry] = useState<ApprovalMode>();
  const [mode, select] = useState<"manual" | "observation">("manual");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  async function find(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const project = String(
      new FormData(event.currentTarget).get("project") ?? "",
    ).trim();
    setBusy(true);
    setSaved(false);
    setError("");
    setEntry(undefined);
    try {
      const current = await loadMode(project);
      setEntry(current);
      select(current.mode === "observation" ? "observation" : "manual");
    } catch (issue) {
      setError(
        issue instanceof ApiError && issue.status === 404
          ? "Проект не найден."
          : "Не удалось получить режим проекта.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!entry || busy) return;
    setBusy(true);
    setSaved(false);
    setError("");
    try {
      setEntry(await setMode(entry.project_slug, mode));
      setSaved(true);
      changed();
    } catch {
      setError("Не удалось сохранить режим проекта.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="pattern-card approval-filters">
      <summary>Режим работы проекта</summary>
      <form className="pattern-main-filters" onSubmit={find}>
        <label>
          Проект для режима
          <input
            name="project"
            required
            maxLength={64}
            defaultValue={project}
          />
        </label>
        <button type="submit" className="button" disabled={busy}>
          Проверить режим
        </button>
      </form>
      {entry && (
        <form className="pattern-stack" onSubmit={save}>
          <label>
            Режим проекта{" "}
            <select
              value={mode}
              onChange={(event) =>
                select(
                  event.target.value === "observation"
                    ? "observation"
                    : "manual",
                )
              }
            >
              <option value="manual">Ручной</option>
              <option value="observation">Наблюдение</option>
              <option value="semi_auto" disabled>
                Полуавтоматический · недоступен
              </option>
            </select>
          </label>
          <p className="pattern-muted">
            {mode === "observation"
              ? "Предложения остаются доступны. Одобрение разработки заблокировано."
              : "Разработку каждого инструмента и публикацию его версии рассматривают отдельно."}
          </p>
          <button
            type="submit"
            className="button"
            disabled={busy || mode === entry.mode}
          >
            Сохранить режим
          </button>
        </form>
      )}
      {saved && <p role="status">Режим сохранён.</p>}
      {error && (
        <p role="alert" className="feedback error">
          {error}
        </p>
      )}
    </details>
  );
}
