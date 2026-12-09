BRIDGE_HEARTBEAT = "ai:jobs:heartbeat"
BRIDGE_CLAIM = "ai:jobs:claim"
BRIDGE_COMPLETE = "ai:jobs:complete"
BRIDGE_USAGE = "ai:jobs:usage"
BRIDGE_SCOPES = frozenset({BRIDGE_HEARTBEAT, BRIDGE_CLAIM, BRIDGE_COMPLETE, BRIDGE_USAGE})
BRIDGE_ROLES = frozenset({"builder", "reviewer", "tester"})
AI_SCOPES = BRIDGE_SCOPES | {f"ai:role:{role}" for role in BRIDGE_ROLES}
