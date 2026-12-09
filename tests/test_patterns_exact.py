from uuid import UUID

from test_scripts_api import catalog as catalog
from test_scripts_api import enroll, submission

from agentcore.patterns.exact import fingerprint, matches, record
from agentcore.scripts.models import Script


def test_formatting_keeps_indentation_literals_and_semantic_comments():
    a = fingerprint("if True:\n    x = 'synthetic data'\n", "python")
    b = fingerprint("if True:\r\n  x='synthetic data'\r\n", "python")
    assert a.original != b.original and a.normalized == b.normalized
    assert (
        a.normalized != fingerprint("if True:\n  pass\nx='synthetic data'\n", "python").normalized
    )
    assert a.normalized != fingerprint("if True:\n  x='synthetic datum'\n", "python").normalized
    assert (
        fingerprint("x=1 # type: int", "python").normalized
        != fingerprint("x=1", "python").normalized
    )


def test_distinct_records_match_only_inside_explicit_scope(catalog):
    client, database = catalog
    first = enroll(client, "synthetic-one", ["scripts:submit"])
    second = enroll(client, "synthetic-one", ["scripts:submit"])
    other = enroll(client, "synthetic-other", ["scripts:submit"])
    ids = []
    for headers in (first, second, other):
        response = client.post(
            "/api/v1/scripts",
            headers=headers,
            json=submission("def rows(data):\n    return len(data)\n"),
        )
        assert response.status_code == 201
        ids.append(UUID(response.json()["id"]))
    with database.session.begin() as db:
        source = db.get_one(Script, ids[0])
        key = fingerprint(source.code, source.language)
        for script_id in ids:
            record(db, db.get_one(Script, script_id), key)
        assert {
            item.script_id
            for item in matches(db, source.owner_id, source.project_slug, key, "python")
        } == set(ids[:2])
        db.delete(source)
        db.flush()
        assert {
            item.script_id
            for item in matches(db, source.owner_id, source.project_slug, key, "python")
        } == {ids[1]}
