"""
Tests for the defaults section of a download: it is the user's own text.
"""

import pytest
from ruamel.yaml import YAML

from conftest import FakeServer, run
from lahella_cli.download_activities import build_yaml_document

LOCATION = """\
defaults:
  # The hall
  address: &hall
    street: 'Katu 1'
    postal_code: "00100"  # not a number
    city: Helsinki
    state: Uusimaa
    country: FI

  schedule: &mornings
    start_date: "2027-01-11"
    end_date: '2027-05-04'
    start_time: "07:30"

  languages: &languages
    # most common first
    - "fi"
    - sv
  email: &email "info@example.com"
"""

EVENTS = """\
events: []
"""


@pytest.fixture
def activities():
    return list(FakeServer().db.values())


@pytest.fixture
def download(tmp_path, activities):
    """Returns the document for a template with the given text."""

    def build(template: str) -> str:
        path = tmp_path / "events.yaml"
        path.write_text(template, encoding="utf-8")
        return build_yaml_document(activities, path)

    return build


def defaults_part(document: str) -> str:
    return document[document.index("defaults:"):document.index("\nevents:") + 1]


def test_defaults_are_copied_verbatim(download):
    document = download(LOCATION + "\n" + EVENTS)

    assert defaults_part(document) == LOCATION + "\n"
    config = YAML().load(document)
    assert config["defaults"]["schedule"]["start_time"] == "07:30"
    assert len(config["events"]) == 3


def test_events_reuse_the_anchors(download):
    document = download(LOCATION + "\n" + EVENTS)

    assert "<<: *hall" in document
    event = YAML().load(document)["events"][0]
    assert event["location"]["address"]["postal_code"] == "00100"


@pytest.mark.parametrize(
    "defaults",
    [
        "defaults:\n    a: &a\n        b: \"1\"\n        c:\n        - 'x'\n",
        "defaults:\n  a:    1\n  bcd:  2 # aligned\n",
        "defaults:\n  text: \"one\n    two\"\n  html: |\n    <p>one</p>\n    <p>two</p>\n",
        "defaults:\n  end: &end 2027-05-04\n  count: &count 5\n  same: *end\n",
        "defaults:\n  langs: &langs [fi, \"sv\"]\n  same: *langs  # reused\n",
        "defaults:\n  a: [fi, sv]\n  # trailing comment\n\n# about the events\n",
        "defaults:\n  a: \"line\u2028separator\"\n  b: 'c'\n",
    ],
    ids=["indentation", "alignment", "multiline", "scalar-anchors", "alias-comment",
         "trailing-comment", "unicode-line-separator"],
)
def test_layout_survives(download, defaults):
    assert defaults_part(download(defaults + EVENTS)) == defaults


@pytest.mark.parametrize(
    "defaults", ["defaults:\n", "defaults:\n  # nothing yet\n\n", "defaults: {}\n", "defaults: ~\n"]
)
def test_empty_defaults_fit_the_schema(download, defaults):
    assert defaults_part(download(defaults + EVENTS)) == "defaults: {}\n"


def test_second_download_changes_nothing(download):
    first = download(LOCATION + "\n" + EVENTS)

    assert download(first) == first


def test_defaults_at_the_end_of_the_file_without_newline(download):
    document = download(EVENTS + LOCATION.rstrip("\n"))

    assert defaults_part(document) == LOCATION


def test_anchor_from_outside_the_defaults_is_still_defined(download):
    document = download(
        'shared: &shared\n  start_time: "07:30"\n'
        "defaults:\n  schedule: *shared\n" + EVENTS
    )

    assert '  schedule: &shared\n    start_time: "07:30"\n' in document
    assert YAML().load(document)["defaults"]["schedule"]["start_time"] == "07:30"


@pytest.mark.filterwarnings("ignore::ruamel.yaml.error.ReusedAnchorWarning")
def test_defaults_survive_when_an_event_is_spelled_out(download, activities):
    defaults = LOCATION + """\
  other: &hall
    street: "Katu 9"
"""
    document = download(defaults + EVENTS)

    assert defaults_part(document) == defaults
    assert "*hall" not in document
    event = YAML().load(document)["events"][0]
    assert event["location"]["address"]["street"] == "Katu 1"


def test_forced_download_keeps_the_defaults_in_the_file(server, tmp_path):
    path = tmp_path / "events.yaml"
    path.write_text(LOCATION + "\n" + EVENTS, encoding="utf-8")

    run("download", "-o", "events.yaml", "--force")

    assert defaults_part(path.read_text(encoding="utf-8")) == LOCATION + "\n"
