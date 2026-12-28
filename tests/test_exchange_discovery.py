"""Synthetic Hermes categories only. No production profile is opened."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from connector.common.http import ConnectorError
from connector.common.skill_tree import content_id, read_skill, valid_path
from connector.hermes.exchange import scan
from connector.hermes.exchange_upload import automatic_policy, transfer


def test_digest_binds_path_and_bytes():
    assert content_id({"a": b"x", "b": b"y"}) == content_id({"b": b"y", "a": b"x"})
    assert content_id({"a": b"x"}) != content_id({"b": b"x"})
    assert content_id({"a": b"x"}) != content_id({"a": b"y"})
    for path in ("../escape", "/absolute", "sub/CON.txt", "a\\b", "foo/.env"):
        assert not valid_path(path)


@pytest.mark.skipif(os.name != "posix", reason="Native Linux Connector directory handles")
def test_discovery_restarts_and_isolates_authors(tmp_path: Path):
    category = tmp_path / "skills" / "synthetic"
    skill = category / "summary"
    assets = skill / "templates"
    assets.mkdir(parents=True)
    (skill / "SKILL.md").write_bytes(b"# Synthetic summary")
    (assets / "output.md").write_bytes(b"Synthetic template")
    state, author = tmp_path / "state", uuid4()
    (first,) = scan(state, category, author)
    assert first["revision"] == 1
    assert list(scan(state, category, author)) == []
    (assets / "output.md").unlink()
    (second,) = scan(state, category, author)
    assert second["revision"] == 2 and second["digest"] != first["digest"]
    (independent,) = scan(state, category, uuid4())
    assert independent["revision"] == 1
    (skill / "private.txt").symlink_to(tmp_path / "outside")
    assert list(scan(state, category, author))[0]["error"] == "invalid_skill_tree"
    (skill / "private.txt").unlink()
    (skill / "private.txt").hardlink_to(skill / "SKILL.md")
    with pytest.raises(ConnectorError, match="invalid_skill_tree"):
        read_skill(skill)
    with pytest.raises(ConnectorError, match="select_one_skill_category"):
        list(scan(state, tmp_path, author))


@pytest.mark.skipif(os.name != "posix", reason="Native Linux Connector directory handles")
def test_authorized_transfer_recovers_from_offline(tmp_path):
    import json

    class SyntheticClient:
        calls = 0

        def submit_native(self, body):
            self.calls += 1
            if self.calls == 1:
                raise ConnectorError("api_unavailable")
            return {"digest": body["digest"], "status": "quarantined"}

    category = tmp_path / "skills" / "synthetic"
    skill = category / "summary"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_bytes(b"# Synthetic")
    state, author = tmp_path / "state", uuid4()
    (change,) = scan(state, category, author)
    digest = change["digest"]
    client = SyntheticClient()
    policy = {"agent_id": str(author), "category": str(category), "approved": {"summary": [digest]}}
    (state / "exchange-policy.json").write_text(json.dumps(policy))
    assert automatic_policy(state, category, author) == policy["approved"]
    with pytest.raises(ConnectorError, match="invalid_exchange_policy"):
        automatic_policy(state, category, uuid4())
    with pytest.raises(ConnectorError, match="api_unavailable"):
        transfer(client, state, category, author, "summary", digest)
    for _ in range(2):
        assert transfer(client, state, category, author, "summary", digest)["digest"] == digest
    assert client.calls == 2
    (skill / "SKILL.md").write_text("Changed synthetic content")
    with pytest.raises(ConnectorError, match="native_digest_mismatch"):
        transfer(client, state, category, author, "summary", digest)


def test_document_snapshot_and_pin_refuse_linked_file(tmp_path):
    from connector.common.skill_tree import checksums
    from connector.hermes.native_install import install
    from connector.hermes.reuse import pinned_profile

    category = tmp_path / "skills" / "synthetic"
    skill = category / "summary"
    skill.mkdir(parents=True)
    state = tmp_path / "state"
    agent = uuid4()
    (skill / "SKILL.md").write_bytes(b"# Synthetic")
    (found,) = scan(state, category, agent)
    assert list(scan(state, category, agent)) == []
    (skill / "SKILL.md").write_bytes(b"# Changed")
    assert list(scan(state, category, agent))[0]["revision"] == 2
    (skill / "copy.md").hardlink_to(skill / "SKILL.md")
    assert "error" in list(scan(state, category, agent))[0]
    identity = uuid4()
    pins = state / "native-pins.txt"
    pins.write_text(f"{agent} {tmp_path} {identity} {found['digest']}\n")
    pins.chmod(0o600)
    assert pinned_profile(state, str(agent), identity, found["digest"]) == tmp_path
    with pytest.raises(ConnectorError):
        pinned_profile(state, str(uuid4()), identity, found["digest"])
    dest = tmp_path / "skills" / f"agentcore-{identity}"
    dest.mkdir()
    (dest / "SKILL.md").write_bytes(b"Local document")
    with pytest.raises(ConnectorError):
        install(
            tmp_path,
            identity,
            found["digest"],
            {"SKILL.md": "# Synthetic"},
            checksums({"SKILL.md": b"# Synthetic"}),
            None,
        )
    assert (dest / "SKILL.md").read_bytes() == b"Local document"
