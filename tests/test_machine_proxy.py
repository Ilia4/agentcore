import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "infra" / "nginx-machine.conf.template"


@pytest.mark.parametrize(
    ("route", "allowed"),
    [
        ("POST:/api/v1/events", True),
        ("POST:/api/v1/exchange/submissions", True),
        ("POST:/api/v1/exchange/search", True),
        ("POST:/api/v1/exchange/download", True),
        ("POST:/api/v1/exchange/feedback", True),
        ("GET:/api/v1/exchange/library", False),
        ("POST:/api/v1/exchange/review/abc/request", False),
        ("GET:/api/v1", True),
        ("GET:/api/v1/agents/me", True),
        ("GET:/api/v1/tools/aggregate_table/versions/1.0.0", True),
        ("POST:/api/v1/tools/aggregate_table/versions/1.0.0/execute", True),
        ("GET:/api/v1/connector/releases/0.3.1/connector", True),
        ("GET:/api/v1/admin/agents", False),
        ("GET:/api/v1/auth/session", False),
        ("GET:/api/v1/scripts", False),
        ("GET:/api/v1/tools/aggregate_table/versions/1.0.0/source", False),
        ("GET:/api/v1/executions", False),
        ("GET:/health/ready", False),
        ("GET:/", False),
    ],
)
def test_method_and_path_allowlist(route, allowed):
    template = TEMPLATE.read_text(encoding="utf-8")
    rules = re.findall(r'^    "(GET:.*?|POST:.*?|~\^.*?)" 1;$', template, re.MULTILINE)
    assert (
        any(re.search(rule[1:], route) if rule.startswith("~") else rule == route for rule in rules)
        is allowed
    )
    assert 'proxy_set_header Cookie "";' in template
    assert "deny all;" in template


def test_renderer_requires_a_bounded_ipv4_source(tmp_path):
    config = tmp_path / "nginx.conf"
    command = [sys.executable, str(ROOT / "scripts" / "render-machine-proxy.py"), str(config)]
    invalid = subprocess.run([*command, "--source", "0.0.0.0/0"], capture_output=True, timeout=5)
    assert invalid.returncode != 0 and not config.exists()
    subprocess.run(
        [*command, "--source", "192.0.2.1", "--source", "192.0.2.1"],
        check=True,
        capture_output=True,
        timeout=5,
    )
    output = config.read_text(encoding="utf-8")
    assert output.count("allow 192.0.2.1/32;") == 1
    assert "@ALLOW_DIRECTIVES@" not in output
