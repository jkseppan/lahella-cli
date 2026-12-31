"""Tests for adding activities to an existing file with ``download --force``."""

import json

import pytest
from conftest import run
from ruamel.yaml import YAML

FILE = """\
# My courses
defaults:
  address: &hall  # the old hall
    street: 'Katu 2'
    postal_code: "00100"
    city: Helsinki
    state: Uusimaa
    country: FI
    coordinates: [24.9, 60.2]
    zoom: 15
  target: &target "<p>Kohderyhmä</p>"

events:
  # The first one
  - _key: "1"
    title: {fi: Alkeet}   # flow style
    pricing: {type: free}
    description:
      fi:
        - '<p>Oma teksti</p>'
        - *target  # shared

  # Not on the server yet
  - title:
      fi: 'Uusi'
    pricing: {type: free}
"""


@pytest.fixture
def path(server, tmp_path):
    path = tmp_path / "events.yaml"
    path.write_text(FILE)
    del server.db["3"]
    return path


def add(*args, ok=True):
    return run("download", "-o", "events.yaml", "--force", *args, ok=ok)


def test_only_missing_activities_are_added(server, path):
    result = add()
    assert "Added 1 activity to events.yaml:\n  - Joka toinen viikko [2]\n" in result.stderr
    text = path.read_text()
    assert text.startswith(f"{FILE}\n  - title:\n      fi: Joka toinen viikko\n")
    assert text.count("Joka toinen viikko\n") == 1
    assert "<<: *hall" in text or "address: *hall" in text
    assert "Joka toinen viikko: no changes" in run("push", "2", "--dry-run").output

    assert "events.yaml has all the activities already" in add().stderr
    assert path.read_text() == text


def test_one_activity(server, path):
    server.db["7"] = {**server.db["2"], "_key": "7"}
    assert "[7]" in add("--id", "7").stderr
    keys = [e.get("_key") for e in YAML().load(path)["events"]]
    assert keys == ["1", None, "7"]
    assert "has activity 7 already" in add("--id", "7").stderr
    assert "no changes" in run("push", "7", "--dry-run").output


def test_inherited_key_does_not_count(server, path):
    text = FILE.replace('_key: "1"', '&first\n    _key: "2"') + "  - <<: *first\n"
    path.write_text(text)
    assert "[1]" in add().stderr
    assert "[2]" not in path.read_text()


def test_schema_and_gitignore_are_handled_like_before(server, path, tmp_path):
    add()
    assert (tmp_path / "lahella-schema.json").exists()


def test_refused_without_force(server, path):
    result = run("download", "-o", "events.yaml", ok=False)
    assert result.exit_code == 2
    assert "events.yaml already exists. With --force" in result.output
    assert "does not replace" in result.output
    assert path.read_text() == FILE


def test_json_is_overwritten(server, tmp_path):
    path = tmp_path / "x.json"
    path.write_text("old")
    result = run("download", "--format", "json", "-o", "x.json", ok=False)
    assert "Use --force to overwrite it." in result.output
    run("download", "--format", "json", "-o", "x.json", "--force")
    assert len(json.loads(path.read_text())) == 3


@pytest.mark.parametrize(
    "before, after",
    [
        ("events:\n- title: {fi: A}\n", ""),
        ("events:\n- title: {fi: A}\n", "\n# about the defaults\ndefaults: {}\n"),
        ("events:\n  -   title: {fi: A}\n      type: hobby\n", "$schema: x\n"),
        ("events:\n    - title: {fi: A}\n    # - title: {fi: Old}\n", "\n# end\n"),
        ("events:\n  -\n    title: {fi: A}\n", ""),
        ("events: &all\n  - &a\n    title: {fi: A}\n  - <<: *a\n", "\n\n"),
        ("events:\n  - title:\n      fi: |\n        A\n        # B\n", ""),
    ],
)
def test_layout_of_the_file(server, path, before, after):
    path.write_text(before + after)
    old = YAML().load(path)["events"]
    add()
    text = path.read_text()
    assert text.startswith(before)
    assert text.endswith(after)
    events = YAML().load(path)["events"]
    assert events[: len(old)] == old
    assert [e["_key"] for e in events[len(old):]] == ["1", "2"]
    added = text[len(before):].splitlines()[0]
    last_dash = next(x for x in reversed(before.splitlines()) if x.lstrip().startswith("-"))
    assert added.index("-") == last_dash.index("-")
    assert run("push", "--dry-run").output.count("no changes") == 2


def test_file_without_a_final_newline(server, path):
    path.write_text("events:\n  - title: {fi: A}")
    add()
    assert path.read_text().startswith("events:\n  - title: {fi: A}\n  - title:\n      fi: Alkeis")


@pytest.mark.parametrize(
    "before, after",
    [
        ("defaults: {}\nevents: []\n", "defaults: {}\nevents:\n  - title:\n"),
        ("events: []  # none yet\n", "events:  # none yet\n  - title:\n"),
    ],
)
def test_empty_list(server, path, before, after):
    path.write_text(before)
    add()
    assert path.read_text().startswith(after)
    assert run("push", "--dry-run").output.count("no changes") == 2


@pytest.mark.filterwarnings("ignore::ruamel.yaml.error.ReusedAnchorWarning")
def test_anchors_that_are_defined_later_or_again(server, path):
    section = FILE[FILE.index("defaults:"):FILE.index("\nevents:")]
    for text in (
        f"events:\n  - title: {{fi: A}}\n{section}",
        f"{section}events:\n  - title: &hall {{fi: A}}\n",
    ):
        path.write_text(text)
        add()
        assert "*hall" not in path.read_text()
        assert run("push", "--dry-run").output.count("no changes") == 2


@pytest.mark.parametrize(
    "text, message",
    [
        ("events: [{title: {fi: A}}]\n", "is a list in brackets"),
        ("{events: [{title: {fi: A}}]}\n", "is a list in brackets"),
        ("$schema: x\n", "there is no `events:` list"),
        ("events:\n", "should be a list"),
        ("events:\n  - title: {fi: A}\n...\n", "nothing can be added"),
    ],
)
def test_files_that_cannot_be_added_to(server, path, text, message):
    path.write_text(text)
    result = add(ok=False)
    assert result.exit_code == 2
    assert message in result.output
    assert path.read_text() == text


def test_file_edited_during_the_download(server, path):
    server.after_get = lambda _s: path.write_text(FILE + "# mine\n")
    result = add("--id", "2", ok=False)
    assert result.exit_code == 2
    assert "Not saved" in result.output
    assert path.read_text() == FILE + "# mine\n"
