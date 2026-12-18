"""Synthetic Hermes categories only. No production profile is opened."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from connector.common.http import ConnectorError
from connector.common.skill_tree import content_id, read_skill, valid_path
from connector.hermes.exchange import scan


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
