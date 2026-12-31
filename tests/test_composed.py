"""Tests for texts that are written as lists of parts."""

import copy
import re
import time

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


def edit_shared(server, title="Aamu", text="Kaikille"):
    fi = translations(server, title)["fi"]
    fi["description"] = JOINED.replace("Kohderyhmä", text)


def test_own_part_is_an_ordinary_change(server, path):
    translations(server, "Aamu")["fi"]["description"] = JOINED.replace("Oma", "Uusi")
    before = path.read_text()
    run("pull", input="y\n")
    assert path.read_text() == before.replace("Oma", "Uusi", 1)


@pytest.mark.parametrize("args, answer", [([], "c\n"), (["--yes", "--shared=change"], "")])
def test_change_a_shared_part(server, path, args, answer):
    edit_shared(server)
    before = path.read_text()
    result = run("pull", *args, input=answer)
    assert "*target, which 1 other event(s) use" in result.output
    assert "Ilta: the text in your file, without this edit" in result.output
    assert "Ilta: no changes" in result.output
    assert "old version of what you changed for all, in:\n  - Ilta\n" in result.output
    assert path.read_text() == before.replace("Kohderyhmä", "Kaikille")
    run("push", "--yes")
    assert "Kaikille" in translations(server, "Ilta")["fi"]["description"]
    assert run("pull").output.count("no changes") == 2


@pytest.mark.parametrize("args, answer", [([], "o\n"), (["--yes", "--shared=copy"], "")])
def test_opt_out_of_sharing(server, path, args, answer):
    edit_shared(server)
    before = path.read_text()
    result = run("pull", *args, input=answer)
    assert "old version" not in result.output
    assert path.read_text() == before.replace("*target  # shared", '"<p>Kaikille</p>"  # shared', 1)


@pytest.mark.parametrize("args, answer", [([], "s\n"), ([], ""), (["--yes"], "")])
def test_shared_parts_need_an_answer(server, path, args, answer):
    edit_shared(server)
    before = path.read_text()
    assert run("pull", *args, ok=False, input=answer).exit_code == 1
    assert path.read_text() == before


def test_each_shared_part_is_a_question_of_its_own(server, path):
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = JOINED.replace("Oma", "Uusi").replace("ryhmä", "x").replace("tömyys", "y")
    before = path.read_text()
    # The event's own part, *access and *target.
    result = run("pull", ok=False, input="y\nc\ns\n")
    assert result.exit_code == 1
    assert path.read_text() == before.replace("Oma", "Uusi", 1).replace("tömyys", "y")


def test_same_edit_in_every_event(server, path):
    edit_shared(server, "Aamu")
    edit_shared(server, "Ilta")
    result = run("pull", input="c\n")
    assert "Ilta: the same edit" in result.output
    assert "Ilta: no changes" in result.output
    assert "old version" not in result.output


def test_different_edits_in_the_same_part(server, path):
    edit_shared(server, "Aamu", "Yksi")
    edit_shared(server, "Ilta", "Kaksi")
    before = path.read_text()
    result = run("pull", "--yes", "--shared=change", ok=False)
    assert result.output.count("cannot be changed without asking you") == 2
    assert path.read_text() == before

    result = run("pull", input="c\no\n")
    assert "Ilta: a different edit" in result.output
    assert '&target "<p>Yksi</p>"' in path.read_text()
    assert path.read_text().count("<p>Kaksi</p>") == 1
    assert "old version" not in result.output
    assert run("pull").output.count("no changes") == 2


def test_text_between_parts_and_removed_parts(server, path):
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = JOINED.replace("<p>Kohderyhmä</p>", "").replace(
        "</ul>", "</ul><p>Uusi kappale</p>"
    )
    run("pull", "--yes")
    events = YAML(typ="safe").load(path.read_text())["events"]
    assert events[0]["description"]["fi"] == [
        "<p>Oma teksti</p>",
        "<ul><li><p>a</p></li></ul><p>Uusi kappale</p>",
        "<p>Esteettömyys</p>",
    ]
    assert path.read_text().count("*target") == 1
    assert path.read_text().count("*access") == 2


def test_order_of_parts(server, path):
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = "<p>Kohderyhmä</p>" + JOINED.replace("<p>Kohderyhmä</p>", "")
    before = path.read_text()
    run("pull", "--yes")
    assert path.read_text().count("*target") == before.count("*target")
    assert YAML(typ="safe").load(path.read_text())["events"][0]["description"]["fi"][:2] == [
        "<p>Kohderyhmä</p>", "<p>Oma teksti</p>"
    ]


def test_edit_that_does_not_fit_the_parts(server, path):
    text = path.read_text().replace(
        '- *target  # shared\n        - "<ul>', '- *target  # shared\n        - "<p>Loppu</p><ul>'
    )
    path.write_text(text)
    run("push", "--yes")
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = JOINED.replace("ryhmä</p>", " yhdessä ")
    before = path.read_text()
    result = run("pull", "--yes", ok=False)
    assert "cannot be divided between them" in result.output
    assert path.read_text() == before
    run("pull", input="o\n")
    events = YAML(typ="safe").load(path.read_text())["events"]
    assert events[0]["description"]["fi"] == fi["description"]
    assert isinstance(events[1]["description"]["fi"], list)


def test_edits_in_a_shared_list(server, path):
    path.write_text(
        path.read_text().replace(
            "events:\n", '  whole: &whole {fi: [*target, "<p>Loput</p>", *access]}\nevents:\n'
        )
    )
    config = YAML()
    config.preserve_quotes = True
    data = config.load(path.read_text())
    for event in data["events"]:
        event["description"] = data["defaults"]["whole"]
    config.dump(data, path)
    run("push", "--yes")
    before = path.read_text()
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = fi["description"].replace("Loput", "Muut")

    result = run("pull", input="s\n", ok=False)
    assert "*whole, which 1 other" in result.output
    run("pull", input="o\n")
    assert '&whole {fi: [*target, "<p>Loput</p>", *access]}' in path.read_text()
    assert path.read_text().count("*target") == 2  # the copy still refers to the parts
    path.write_text(before)
    run("pull", input="c\n")
    assert path.read_text() == before.replace("Loput", "Muut")


def test_shared_address(server, path):
    activity = next(iter(server.db.values()))
    address = activity["traits"]["channels"][0]["translations"]["fi"]["address"]
    address["street"] = "Katu 9"
    before = path.read_text()
    result = run("pull", input="c\n")
    assert "*hall, which 1 other" in result.output
    assert path.read_text() == before.replace("Katu 1", "Katu 9")


def test_anchor_that_nobody_else_uses(server, path):
    path.write_text(path.read_text().replace("fi: Ilta", "fi: &name Ilta"))
    translations(server, "Ilta")["fi"]["name"] = "Myöhään"
    before = path.read_text()
    assert run("pull", input="n\n", ok=False).exit_code == 1
    assert path.read_text() == before
    run("pull", input="y\n")
    assert path.read_text() == before.replace("&name Ilta", "&name Myöhään")


def test_pull_adds_a_translation_next_to_parts(server, path):
    translations(server, "Aamu")["en"] = {"description": "<p>Own text</p>"}
    before = YAML(typ="safe").load(path.read_text())["events"]
    run("pull", "--yes")
    after = YAML(typ="safe").load(path.read_text())["events"]
    assert after[0]["description"] == before[0]["description"] | {"en": "<p>Own text</p>"}
    assert after[1] == before[1]


def test_pull_when_the_server_has_no_text_any_more(server, path):
    del translations(server, "Aamu")["fi"]["description"]
    assert "- description.fi" in run("pull", "--yes").output
    events = YAML(typ="safe").load(path.read_text())["events"]
    assert not events[0].get("description")
    assert events[1]["description"]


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


def test_part_that_is_defined_in_an_event(server, path):
    text = path.read_text().replace('    target: &target "<p>Kohderyhmä</p>"\n', "", 1)
    path.write_text(text.replace("- *target  # shared", '- &target "<p>Kohderyhmä</p>"', 1))
    before = path.read_text()
    assert before.count("target") == 2
    edit_shared(server)

    run("pull", input="o\n")
    assert path.read_text() == before.replace('&target "<p>Kohderyhmä</p>"', '"<p>Kaikille</p>"', 1
    ).replace("*target", '&target "<p>Kohderyhmä</p>"')
    path.write_text(before)
    run("pull", input="c\n")
    assert path.read_text() == before.replace("Kohderyhmä", "Kaikille")


def test_own_edits_next_to_a_shared_change(server, path):
    """The other event has the old shared text, which is not an edit, and one that is."""
    edit_shared(server)
    fi = translations(server, "Ilta")["fi"]
    fi["name"] = "Yö"
    before = path.read_text()
    result = run("pull", input="c\ny\n")
    assert "Kohderyhmä-]" in result.output
    assert "Kaikille-]" not in result.output
    assert path.read_text() == before.replace("Kohderyhmä", "Kaikille").replace("Ilta", "Yö")
    assert "in:\n  - Ilta\n" in result.output


def test_own_edits_that_the_shared_change_hides(server, path):
    edit_shared(server)
    fi = translations(server, "Ilta")["fi"]
    fi["description"] = JOINED.replace("teksti</p><p>Kohde", "teksti ja kohde")
    result = run("pull", ok=False, input="c\n")
    assert "Ilta: no changes" not in result.output
    assert "Ilta" in result.output.split("Saved in")[1]
    assert result.exit_code != 0


def test_shared_part_used_twice_in_an_event(server, path):
    text = path.read_text().replace("- *access", "- *access\n        - *target", 1)
    path.write_text(text)
    run("push", "--yes")
    before = path.read_text()
    fi = translations(server, "Aamu")["fi"]
    old = fi["description"]
    fi["description"] = old.replace("Kohderyhmä", "Kaikille", 1)
    result = run("pull", ok=False, input="s\n")
    assert "is used in several places" in result.output
    assert "change *target" not in result.output
    assert path.read_text() == before

    fi["description"] = old.replace("Kohderyhmä", "Kaikille")
    run("pull", input="c\n")
    assert path.read_text() == before.replace("Kohderyhmä", "Kaikille")


def test_what_the_other_events_have(server, path):
    text = path.read_text()
    second = text[text.index("  # The second one"):]
    third = second.replace("Ilta", "Yö").replace("_key", "#_key")
    path.write_text(text + "\n" + third)
    run("create", "Yö")
    fourth = third.replace("Yö", "Uusi")
    path.write_text(path.read_text() + "\n" + fourth)

    edit_shared(server, "Aamu", "Yksi")
    edit_shared(server, "Yö", "Kaksi")
    result = run("pull", "--yes", "--shared=copy", "Aamu")
    assert "Ilta: the text in your file" in result.output
    assert "Yö: a different edit" in result.output
    assert "Uusi: nothing, because it has no _key" in result.output

    path.write_text(path.read_text().replace('"<p>Yksi</p>"', "*target"))
    result = run("pull", ok=False, input="c\ns\n")
    second_question = result.output.split("\nYö: ")[1]
    assert "Ilta: the old text" in second_question


def test_warning_comes_before_the_question(server, path):
    edit_shared(server)
    for activity in server.db.values():
        activity["lockedAt"] = time.time() * 1000
    output = run("pull", ok=False, input="s\n").output
    assert output.index("may be unfinished") < output.index("Choose")


def test_skipped_edit_in_a_block_that_gets_copied(server, path):
    """The copy is not shared any more, but the answer still holds."""
    text = path.read_text().replace(
        "events:\n",
        '  both: &both\n    description:\n      fi: ["<p>Loput</p>", *access]\nevents:\n',
    )
    text = re.sub(r"    description:\n      fi:\n        (?s:.*?)\*access\n", "", text)
    path.write_text(text.replace("<<: *common", "<<: [*common, *both]"))
    run("push", "--yes")
    before = path.read_text()
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = "<p>Muut</p><p>Esteetön</p>"

    result = run("pull", ok=False, input="c\ns\n")
    assert "*access, which 1 other" in result.output
    assert "*both, which 1 other" in result.output
    path.write_text(before)
    run("pull", ok=False, input="o\ns\n")
    assert path.read_text().count("Loput") == 2
    assert path.read_text().count("Esteetön") == 1
    assert "Muut" not in path.read_text()


def test_event_that_inherits_from_the_edited_one_has_no_second_definition(server, path):
    text = path.read_text()
    text = text.replace("# The first one\n  - ", "# The first one\n  - &aamu\n    ")
    path.write_text(text + "\n  - <<: *aamu\n    _key: null\n    title: {fi: Lapsi}\n")
    fi = translations(server, "Aamu")["fi"]
    fi["description"] = JOINED.replace("<p>Kohderyhmä</p>", "")
    run("pull", input="o\n")
    assert path.read_text().count("&target") == 1
    events = YAML(typ="safe").load(path.read_text())["events"]
    assert "<p>Kohderyhmä</p>" not in events[0]["description"]["fi"]
    assert "<p>Kohderyhmä</p>" in events[2]["description"]["fi"]
