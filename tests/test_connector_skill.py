from pathlib import Path

from connector.common import VERSION

SKILL = Path(__file__).resolve().parents[1] / "connector/hermes/agentcore/SKILL.md"


def test_skill_declares_supported_workflow_and_safe_replay():
    frontmatter, instructions = SKILL.read_text(encoding="utf-8").split("---", 2)[1:]
    assert "name: agentcore" in frontmatter
    assert f"version: {VERSION}" in frontmatter
    assert "hermes:" in frontmatter
    for operation in (
        "search_tools",
        "get_tool_version",
        "execute_tool",
        "get_execution",
        "cancel_execution",
        "submit_script",
    ):
        assert f"`{operation}`" in instructions
    assert "`idempotency_key`" in instructions
    assert "the same idempotency key" in instructions
    assert "synthetic rows only" in instructions
    assert "permitted fallback" in " ".join(instructions.split())
    assert "Bearer " not in instructions
