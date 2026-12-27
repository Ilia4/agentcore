import pytest
from pydantic import ValidationError

from agentcore.registry.native_review import Analysis, disposition


def test_review_does_not_publish():
    data = dict(
        purpose="summary",
        audience="general",
        quality="good",
        benefit="likely",
        improvement="none",
        permissions="none",
        dependencies="none",
    )
    assert disposition(Analysis(**data)) == "awaiting_tests"
    assert disposition(Analysis(**dict(data, audience="specialized"))) == "suggest_build"
    assert disposition(Analysis(**dict(data, permissions="unknown"))) == "blocked_review"
    with pytest.raises(ValidationError):
        Analysis(**data, publish=True)
