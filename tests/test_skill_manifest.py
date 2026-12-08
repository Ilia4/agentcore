from copy import deepcopy

import pytest
from pydantic import ValidationError

from agentcore.registry.manifest import DIALECT, Manifest, validate_payload


def sample_manifest(tool_id="synthetic_count", version="1.0.0"):
    return {
        "schema_version": 1,
        "tool_id": tool_id,
        "machine_name": tool_id,
        "version": version,
        "name": "Synthetic count",
        "description": "Count synthetic rows",
        "purpose": "Подсчёт строк в таблице",
        "category": "tables",
        "tags": ["rows"],
        "input_schema": {
            "$schema": DIALECT,
            "type": "object",
            "additionalProperties": False,
            "properties": {"rows": {"type": "array", "items": {"type": "number"}}},
            "required": ["rows"],
        },
        "output_schema": {
            "$schema": DIALECT,
            "type": "object",
            "additionalProperties": False,
            "properties": {"count": {"type": "integer"}},
            "required": ["count"],
        },
        "entrypoint": "main:run",
        "dependencies": [],
        "required_permissions": [],
        "resource_limits": {"cpu_millicores": 500, "memory_mib": 64, "timeout_ms": 2000},
        "examples": [
            {"title": "Count two rows", "input": {"rows": [1, 2]}, "output": {"count": 2}}
        ],
        "limitations": ["One numeric column"],
        "contraindications": ["Unstructured text"],
        "null_policy": "Null is invalid",
    }


def test_validate_manifest_and_both_schema_directions():
    data = sample_manifest(version="1.2.3-rc.1+build.9")
    manifest = Manifest.model_validate(data)
    validate_payload(manifest.input_schema, {"rows": []})
    validate_payload(manifest.output_schema, {"count": 0})
    with pytest.raises(ValueError):
        validate_payload(manifest.input_schema, {"rows": ["bad"]})
    with pytest.raises(ValueError):
        validate_payload(manifest.output_schema, {"count": 1.5})
    invalid = deepcopy(data)
    invalid["examples"][0]["output"]["count"] = "bad"
    with pytest.raises(ValidationError):
        Manifest.model_validate(invalid)


@pytest.mark.parametrize("version", ["1.0", "01.2.3", "1.2.3-01", "v1.2.3"])
def test_reject_invalid_semver(version):
    with pytest.raises(ValidationError):
        Manifest.model_validate(sample_manifest(version=version))


@pytest.mark.parametrize("keyword", ["$ref", "$dynamicRef", "$id", "pattern", "oneOf"])
def test_schema_does_not_resolve_references_or_costly_keywords(keyword):
    doc = sample_manifest()
    doc["input_schema"]["properties"]["rows"][keyword] = "https://example.invalid/schema"
    with pytest.raises(ValidationError):
        Manifest.model_validate(doc)


def test_schema_depth_is_bounded():
    data = sample_manifest()
    leaf = {"type": "number"}
    for _ in range(20):
        leaf = {"type": "array", "items": leaf}
    data["input_schema"]["properties"]["rows"] = leaf
    with pytest.raises(ValidationError):
        Manifest.model_validate(data)
