from test_skill_packages import sample_files

from agentcore.static_analysis.service import ANALYZER_VERSION, POLICY_VERSION, inspect_files


def test_static_uses_ruff_without_importing_the_package():
    files = sample_files()
    files["main.py"] = "import statistics\n" + files["main.py"]
    clean = inspect_files(files)
    assert clean.status == "clear"
    assert clean.analyzer_version == ANALYZER_VERSION and clean.policy_version == POLICY_VERSION
    assert any(item.code == "F401" and not item.blocker for item in clean.findings)

    files["main.py"] = "raise RuntimeError('Synthetic marker')\n" + files["main.py"]
    result = inspect_files(files)
    assert result.status == "blocked"
    assert any(item.code == "module_side_effect" for item in result.findings)


def test_static_blocks_forbidden_imports_calls_and_secret_assignments():
    files = sample_files()
    files["main.py"] = "import os\ndef run(parameters):\n    return eval('1')\n"
    report = inspect_files(files)
    assert report.status == "blocked"
    assert {"import_denied", "dynamic_or_external_operation", "S307"} <= {
        item.code for item in report.findings
    }
    files["main.py"] = (
        "api_" + "key = 'synthetic-only-placeholder'\ndef run(parameters):\n    return 1\n"
    )
    rejected = inspect_files(files)
    assert rejected.status == "blocked"
    assert rejected.findings[0].code == "ai_transfer_denied"
