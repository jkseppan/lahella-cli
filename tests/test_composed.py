"""Tests for texts that are written as lists of parts."""

import copy

import pytest
from conftest import run
from ruamel.yaml import YAML
from test_pull import FILE

from lahella_cli.field_mapping import join_texts
from lahella_cli.validate import validate_event

JOINED = "<p>Oma teksti</p><p>Kohderyhmä</p><ul><li><p>a</p></li></ul><p>Esteettömyys</p>"
COMPOSED = FILE.replace(
    '''  text: &text  # used by both
    fi: "<p>Yhteinen kuvaus</p>"
''',
    '''  texts:
    target: &target "<p>Kohderyhmä</p>"
    access: &access "<p>Esteettömyys</p>"
''',
).replace(
    "description: *text",
    '''description:
      fi:
        - "<p>Oma teksti</p>"
        - *target  # shared
        - "<ul><li><p>a</p></li></ul>"
        - *access''',
)


@pytest.fixture
def path(server, tmp_path):
    """A file with composed texts, and both of its events on the server."""
    server.db.clear()
    path = tmp_path / "events.yaml"
    path.write_text(COMPOSED)
    run("create", "Aamu")
    run("create", "Ilta")
    return path


def translations(server, title):
    return next(
        t for a in server.db.values()
        if (t := a["traits"]["translations"])["fi"]["name"] == title
    )


def test_parts_are_joined(server, path):
    assert translations(server, "Aamu")["fi"]["description"] == JOINED
    before = path.read_text()
    assert before.count("*target  # shared\n") == 2  # create only added the keys
    assert run("push").output.count("no changes") == 2
    assert run("pull").output.count("no changes") == 2
    assert path.read_text() == before


def test_changing_a_shared_part_updates_every_event(server, path):
    path.write_text(path.read_text().replace("Kohderyhmä", "Kaikille"))
    run("push", "--yes")
    for title in ("Aamu", "Ilta"):
        assert "<p>Kaikille</p>" in translations(server, title)["fi"]["description"]


def test_pull_leaves_edited_parts_to_the_user(server, path):
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = JOINED.replace("Kohderyhmä", "Kohderyhmät")
    before = path.read_text()
    result = run("pull", "--yes", ok=False)
    assert result.exit_code == 1
    assert "Kohderyhmät" in result.output
    assert "edit it by hand" in result.output
    assert "the server does not have part 2 (*target) as such" in result.output
    assert path.read_text() == before


def test_pull_copies_the_other_fields(server, path):
    fi = translations(server, "Ilta")["fi"]
    fi["description"] = JOINED.replace("Oma", "Uusi")
    fi["name"] = "Myöhään"
    before = path.read_text()
    result = run("pull", "--yes", ok=False)
    assert result.exit_code == 1
    assert "part 1 as such" in result.output
    assert path.read_text() == before.replace("fi: Ilta", "fi: Myöhään")


def test_pull_adds_a_translation_next_to_parts(server, path):
    translations(server, "Aamu")["en"] = {"description": "<p>Own text</p>"}
    before = YAML(typ="safe").load(path.read_text())["events"]
    run("pull", "--yes")
    after = YAML(typ="safe").load(path.read_text())["events"]
    assert after[0]["description"] == before[0]["description"] | {"en": "<p>Own text</p>"}
    assert after[1] == before[1]


def test_pull_when_the_server_has_no_text_any_more(server, path):
    del translations(server, "Aamu")["fi"]["description"]
    before = path.read_text()
    assert "by hand" in run("pull", "--yes", ok=False).output
    assert path.read_text() == before


def test_order_of_parts(server, path):
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = "<p>Kohderyhmä</p>" + JOINED.replace("<p>Kohderyhmä</p>", "")
    assert "their order differs" in run("pull", "--yes", ok=False).output


def test_shared_lists_and_spelling_of_html():
    event = {"description": {"fi": ["<p>a</p>", ["<p>b</p>\n", "<p>c</p>"]]}, "title": {"fi": "x"}}
    before = copy.deepcopy(event)
    assert join_texts(event)["description"]["fi"] == "<p>a</p><p>b</p>\n<p>c</p>"
    assert event == before


def test_validation():
    event = YAML(typ="safe").load(COMPOSED)["events"][0]
    assert validate_event(event).errors == []
    assert validate_event(event).warnings == []

    def problems(field, text):
        report = validate_event(event | {field: {"fi": text}})
        return report.errors, report.warnings

    assert problems("title", ["a", "b"])[0]
    assert problems("description", [])[0]
    assert problems("description", ["<p>a</p>", None])[0]
    assert problems("description", ["<p>a</p>", {"b": 1}])[0]
    assert problems("description", 5)[0]
    errors, warnings = problems("description", ["yksi", "kaksi"])
    assert not errors
    assert "parts 1 and 2 meet without a space" in warnings[0]
    assert any("characters" in w for w in problems("summary", ["<p>" + "a" * 5000 + "</p>"] * 2)[1])
    assert "title.fi" in problems("title", ["a", "b"])[0][0]


def test_download_with_templates_from_a_file_with_parts(server, path):
    result = run("download", "--templates", "events.yaml")
    downloaded = YAML(typ="safe").load(result.stdout)["events"]
    assert [e["description"]["fi"] for e in downloaded] == [JOINED, JOINED]
