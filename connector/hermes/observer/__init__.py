"""Hermes loads this entry point from the installed profile plugin directory."""

from datetime import UTC, datetime
from pathlib import Path
from queue import Full, Queue
from threading import Thread
from uuid import NAMESPACE_URL, uuid5

from .connector.hermes.agentcore.client import ask  # type: ignore[import-not-found]
from .connector.hermes.observations import HermesObserver  # type: ignore[import-not-found]


def register(ctx) -> None:
    connection = Path(__file__).resolve().parents[2] / "skills" / "agentcore" / "connection.json"
    outbox: Queue[dict] = Queue(maxsize=32)

    def enqueue(event: dict) -> None:
        try:
            outbox.put_nowait(event)
        except Full:
            return

    def relay() -> None:
        while True:
            ask("report_observation", outbox.get(), settings=connection, timeout=0.25)

    def task_transition(event: str, **payload: object) -> None:
        task = payload.get("task_id")
        run = payload.get("run_id")
        if not isinstance(task, str) or not 1 <= len(task) <= 128 or type(run) is not int:
            return
        scope = payload.get("board")
        if not isinstance(scope, str) or not 1 <= len(scope) <= 128:
            return
        board = uuid5(NAMESPACE_URL, f"agentcore:kanban-board:{scope}")
        task_id = uuid5(board, task)
        run_id = uuid5(task_id, str(run))
        enqueue(
            {
                "schema_version": 1,
                "event_id": str(uuid5(run_id, event)),
                "type": event,
                "occurred_at": datetime.now(UTC).isoformat(),
                "task_id": str(task_id),
                "run_id": str(run_id),
                "payload": {"source": "hook"}
                if event == "task.started"
                else {"status": "succeeded", "duration_ms": None},
            }
        )

    HermesObserver(enqueue).install(ctx, enabled=True)
    ctx.register_hook(
        "kanban_task_claimed", lambda **payload: task_transition("task.started", **payload)
    )
    ctx.register_hook(
        "kanban_task_completed", lambda **payload: task_transition("task.completed", **payload)
    )
    Thread(target=relay, name="agentcore-observer", daemon=True).start()
