from typing import Final

from agentcore.api.errors import ApiError

PROPOSAL_STATES = (
    "pending",
    "approved",
    "rejected",
    "deferred",
    "changes_requested",
    "merged",
    "stale",
)
DEVELOPMENT_STATES = (
    "awaiting_builder",
    "queued",
    "building",
    "reviewing",
    "testing",
    "awaiting_publication",
    "awaiting_testing",
    "revision_requested",
    "failed",
    "cancelled",
    "published",
)
PUBLICATION_STATES = ("pending", "rejected", "revision_requested", "published")
MODES = ("manual", "observation", "semi_auto")

PROPOSAL_ACTIONS: Final = {
    "approve": ("approved", frozenset({"pending", "changes_requested"})),
    "reject": ("rejected", frozenset({"pending", "changes_requested"})),
    "defer": ("deferred", frozenset({"pending", "changes_requested"})),
    "request_changes": (
        "changes_requested",
        frozenset({"pending", "approved", "changes_requested"}),
    ),
    "merge": ("merged", frozenset({"pending", "deferred", "changes_requested"})),
    "restore": ("pending", frozenset({"rejected", "deferred", "changes_requested", "approved"})),
}


def proposal_transition(status: str, action: str) -> str:
    if action not in PROPOSAL_ACTIONS:
        raise ApiError(422, "invalid_approval_action", "Unknown proposal action.")
    target, allowed = PROPOSAL_ACTIONS[action]
    if status not in allowed:
        raise ApiError(
            409,
            "approval_transition_conflict",
            "This decision is incompatible with the current state.",
        )
    return target
