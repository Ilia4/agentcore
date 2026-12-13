"""Use the pinned Hermes dispatch path with synthetic input and no provider calls."""

import time
from types import SimpleNamespace

from agent.api_request_hooks import ApiRequestHooksMixin
from agent.turn_response_intake import _fire_post_api_request_hook
from hermes_cli import kanban_db, lifecycle, plugins


class SyntheticAgent(ApiRequestHooksMixin):
    session_id = "synthetic-session"
    platform = "cli"
    model = "synthetic-reply"
    provider = "synthetic"
    base_url = ""
    api_mode = "chat_completions"
    context_compressor = None


def main() -> None:
    plugins.get_plugin_manager().discover_and_load()
    assert lifecycle.has_hook("kanban_task_completed")
    assert lifecycle.has_hook("post_api_request")
    kanban_db._fire_kanban_lifecycle_hook(
        "kanban_task_claimed", "synthetic-task", run_id=1, board="synthetic-board"
    )
    _fire_post_api_request_hook(
        SyntheticAgent(),
        SimpleNamespace(
            model="synthetic-reply", usage={"prompt_tokens": 10, "completion_tokens": 4}
        ),
        SimpleNamespace(content="synthetic-private-marker", tool_calls=[]),
        "stop",
        api_messages=[],
        api_call_count=1,
        api_duration=0.1,
        api_start_time=time.time(),
        api_request_id="synthetic-request",
        effective_task_id="synthetic-task",
        turn_id="synthetic-turn",
    )
    kanban_db._fire_kanban_lifecycle_hook(
        "kanban_task_completed",
        "synthetic-task",
        run_id=1,
        board="synthetic-board",
        summary="synthetic-private-marker",
    )
    time.sleep(1)


if __name__ == "__main__":
    main()
