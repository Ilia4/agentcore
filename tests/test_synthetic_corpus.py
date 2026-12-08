import json
import subprocess
import sys
from pathlib import Path

from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

from agentcore.config import Settings
from agentcore.scripts.import_corpus import import_manifest

DATASET = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic"


def test_handwritten_synthetic_programs_match_reference_outputs(tmp_path):
    # Fixed paths for checked-in, hand-written programs. Never execute manifest paths or uploads.
    programs = [(f"{i:02}", f"{i:02}") for i in range(1, 25)]
    programs += [("01_sorted", "01"), ("22_seen", "22")]
    input_path = tmp_path / "input.json"
    for script, fixture in programs:
        case = json.loads((DATASET / "cases" / f"sy_{fixture}.json").read_text(encoding="utf-8"))
        input_path.write_text(json.dumps(case["input"]), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", str(DATASET / "scripts" / f"sy_{script}.py"), str(input_path)],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            timeout=5,
        )
        assert json.loads(result.stdout) == case["expected"], script


def test_import_dry_run_and_repeated_apply(catalog, migrated_db):
    client, _ = catalog
    bearer = enroll(client, "synthetic-corpus", ["scripts:submit"])
    raw = bearer["Authorization"].removeprefix("Bearer ")
    manifest = DATASET / "manifest.json"
    settings = Settings(database_url=migrated_db)
    plan = import_manifest(manifest, 30, Settings())
    assert len(plan["accepted"]) == 26 and not plan["rejected"]
    assert client.get("/api/v1/scripts", headers=bearer).json()["total"] == 0
    assert import_manifest(manifest, 30, settings, raw) == plan
    repeated = import_manifest(manifest, 30, settings, raw)
    assert repeated == {"accepted": [], "rejected": [], "duplicate": plan["accepted"]}
    items = client.get("/api/v1/scripts", headers=bearer).json()["items"]
    assert len(items) == 26 and all(item["source"] == "synthetic" for item in items)
