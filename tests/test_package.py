from importlib.metadata import version

import agentcore


def test_agentcore_is_installed_as_a_package() -> None:
    assert agentcore.__name__ == "agentcore"
    assert version("agentcore")
