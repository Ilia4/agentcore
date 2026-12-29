"""Consent hints are data, never an install capability."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from connector.common.helper import Helper
from connector.common.http import ConnectorError
from connector.hermes.reuse import authorized_action


def test_discovery_separates_publication_from_local_authority(tmp_path):
    actor = dict(id=str(uuid4()), runtime="hermes", runtime_version="0.21.5")
    row = dict(
        id=str(uuid4()),
        digest="a" * 64,
        slug="summary",
        revision=1,
        platform="hermes",
        runtime_version="0.21.5",
        category="synthetic",
        installable=True,
        description="---\nname: summary\n"
        "description: Synthetic inventory summary.\n---\n# Summary\nDO NOT COPY BODY",
        author="private",
        project="private",
        analysis="private",
    )

    class Local:
        config = SimpleNamespace(credential=tmp_path / "test")
        client = SimpleNamespace(search_native=lambda: {"items": [row]})

        def identity(self, client):
            return actor

    helper = Local()

    def search():
        return Helper._dispatch(helper, "search_skills", {"query": "inventory"})["items"]

    card = search()[0]
    assert card["untrusted_description"] == "Synthetic inventory summary."
    assert card["compatible"] and not card["operator_pin_matched"]
    assert not ({"author", "analysis", "project", "agent", "document"} & card.keys())
    assert "DO NOT COPY BODY" not in str(card) and str(tmp_path) not in str(card)
    pins = tmp_path / "native-pins.txt"
    line = f"{actor['id']} {tmp_path} {row['id']} {row['digest']}\n"
    pins.write_text(line, encoding="utf-8")
    pins.chmod(0o600)
    assert search()[0]["operator_pin_matched"]
    pins.write_text(line * 2, encoding="utf-8")
    assert not search()[0]["operator_pin_matched"]
    with pytest.raises(ConnectorError, match="skill_install_denied"):
        authorized_action(helper, "reuse_skill", dict(id=row["id"], digest=row["digest"]))
    actor["runtime_version"] = "unknown"
    assert not search()[0]["compatible"]
    row["description"] = "inventory text from an old preview"
    assert search()[0]["untrusted_description"] is None
    row["installable"] = False
    assert not search()
