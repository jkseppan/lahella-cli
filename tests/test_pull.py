"""Tests for copying the server's version into the local file."""

import copy
import time

import pytest
from conftest import run
from ruamel.yaml import YAML

from lahella_cli.activity_diff import FieldDiff, format_diffs, format_menu, format_question

FILE = """\
defaults:
  common: &common
    type: hobby
    required_locales: [fi]
    categories:
      themes: [ht_urheilu]
      formats: [hm_ryhmat]
      locales: [fi-FI]
    demographics:
      age_groups: ["ageGroup/range:18-29"]
      gender: [gender/gender]
    pricing: {type: free}
    registration: {required: false}
  hall: &hall
    type: place
    address:
      street: Katu 1
      postal_code: "00100"
      city: Helsinki
      state: Uusimaa
      country: FI
      coordinates: [24.9, 60.1]
      zoom: 16
  text: &text  # used by both
    fi: "<p>Yhteinen kuvaus</p>"

events:
  # The first one
  - <<: *common
    title:
      fi: Aamu  # early
    summary: {fi: "<p>Tiivistelmä</p>"}
    description: *text
    location: *hall
    schedule:
      start_date: "2027-01-12"
      end_date: "2027-04-27"
      weekly:
        - {weekday: 2, start_time: "08:00", end_time: "09:00"}  # Tuesday

  # The second one
  - <<: *common
    title:
      fi: Ilta
    summary: {fi: "<p>Tiivistelmä</p>"}
    description: *text
    location: *hall
    schedule:
      start_date: "2027-01-12"
      end_date: "2027-04-27"
      weekly:
        - {weekday: 2, start_time: "18:00", end_time: "19:00"}
"""


@pytest.fixture
def created(server, tmp_path):
    """The file above with both events on the server; returns its path."""
    server.db.clear()
    path = tmp_path / "events.yaml"
    path.write_text(FILE)
    run("create", "Aamu")
    run("create", "Ilta")
    assert "no changes" in run("push", "--dry-run").output
    server.requests.clear()
    return path


def traits(server, key="100"):
    server.db[key]["_rev"] += "x"
    return server.db[key]["traits"]


def changed_lines(before, after):
    old, new = before.splitlines(), after.splitlines()
    return [x.strip() for x in old if x not in new], [x.strip() for x in new if x not in old]


def pull(path, *args):
    """Pull everything; returns the lines that went away and those that are new."""
    before = path.read_text()
    run("pull", "--yes", "--shared=copy", *args)
    run("validate")
    after = path.read_text()
    assert run("push", "--dry-run").output.count("no changes") == 2
    return changed_lines(before, after)


def test_only_the_edited_field_changes(server, created):
    traits(server)["translations"]["fi"]["name"] = "Aamutaiji"
    assert pull(created) == (["fi: Aamu  # early"], ["fi: Aamutaiji # early"])
    assert not server.writes()


def test_shared_text_stays_shared_for_the_others(server, created):
    traits(server)["translations"]["fi"]["description"] = "<p>Oma kuvaus</p>"
    removed, added = pull(created)
    assert removed == []  # "description: *text" is still there for the other event
    assert added == ["description:", "<<: *text", 'fi: "<p>Oma kuvaus</p>"']
    events = YAML().load(created.read_text())["events"]
    assert [e["description"]["fi"] for e in events] == [
        "<p>Oma kuvaus</p>", "<p>Yhteinen kuvaus</p>"
    ]


def test_inherited_fields_and_lists(server, created):
    t = traits(server)
    t["theme"] = ["ht_urheilu", "ht_hyvinvointi"]
    t["channels"][0]["translations"]["fi"]["address"]["street"] = "Katu 7"
    t["channels"][0]["events"][0]["recurrence"]["exclude"] = [1803852000000]
    pull(created)
    first, second = YAML().load(created.read_text())["events"]
    assert first["categories"]["themes"] == ["ht_urheilu", "ht_hyvinvointi"]
    assert second["categories"]["themes"] == ["ht_urheilu"]
    assert first["location"]["address"]["street"] == "Katu 7"
    assert second["location"]["address"]["street"] == "Katu 1"
    assert first["schedule"]["exclude"] == ["2027-03-01"]
    assert "# Tuesday" in created.read_text()


def next_event_follows_its_comment(text):
    lines = text.splitlines()
    at = lines.index("  # The second one")
    return lines[at - 1] == "" and lines[at + 1] == "  - _key: '101'"


def test_a_new_field_in_the_last_block_stays_above_the_next_comment(server, created):
    traits(server)["channels"][0]["events"][0]["recurrence"]["exclude"] = [1803852000000]
    removed, _ = pull(created)
    assert removed == []
    assert next_event_follows_its_comment(created.read_text())
    assert "# Tuesday\n      exclude:" in created.read_text()


def test_a_new_field_of_the_event_stays_above_the_next_comment(server, created):
    traits(server)["channels"][0]["translations"]["fi"]["registration"] = "<p>Tule vaan</p>"
    removed, _ = pull(created)
    assert removed == []
    assert next_event_follows_its_comment(created.read_text())


def test_removing_the_last_field_keeps_the_next_comment(server, created):
    traits(server)["channels"][0]["events"][0]["recurrence"]["exclude"] = [1803852000000]
    pull(created)
    traits(server)["channels"][0]["events"][0]["recurrence"]["exclude"] = []
    pull(created)
    assert "exclude" not in created.read_text()
    assert next_event_follows_its_comment(created.read_text())
    assert "# Tuesday\n\n  # The second one" in created.read_text()


def test_a_second_place_and_back(server, created):
    original = created.read_text()
    t = traits(server)
    second = copy.deepcopy(t["channels"][0])
    second["id"] = "other"
    second["translations"]["fi"]["address"]["street"] = "Katu 9"
    t["channels"].append(second)
    pull(created)
    event = YAML().load(created.read_text())["events"][0]
    assert [c["location"]["address"]["street"] for c in event["channels"]] == ["Katu 1", "Katu 9"]
    assert "location" not in event

    traits(server)["channels"].pop()
    pull(created)
    events = YAML().load(created.read_text())["events"]
    assert "channels" not in events[0]
    assert events[0] == YAML().load(original)["events"][0]


def test_events_that_inherit_from_the_edited_one(server, created):
    text = created.read_text()
    start = text.index("- ", text.index("# The first one"))
    text = f"{text[:start]}- &a\n    {text[start + 2:]}"
    text += "\n  - <<: *a\n    title: {fi: Lapsi}\n"
    created.write_text(text)
    traits(server)["translations"]["fi"]["summary"] = "<p>Uusi</p>"
    pull(created)
    summaries = [e["summary"]["fi"] for e in YAML().load(created.read_text())["events"]]
    assert summaries == ["<p>Uusi</p>", "<p>Tiivistelmä</p>", "<p>Tiivistelmä</p>"]


def test_new_picture_on_the_website(server, created):
    image = created.parent / "a.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    title = "    title:\n      fi: Aamu"
    text = created.read_text().replace(title, "    image: {path: a.png}\n" + title)
    created.write_text(text)
    run("pull", "--yes")  # has nothing to say about a picture that is not sent yet
    assert created.read_text() == text
    run("push", "--yes")
    assert "sha256" in created.read_text()
    traits(server)["photo"] = "from-the-website"
    pull(created)
    assert YAML().load(created.read_text())["events"][0]["image"] == {"id": "from-the-website"}


def test_leaves_out_editor_markup_but_not_links(server, created):
    traits(server)["translations"]["fi"]["summary"] = (
        '<p dir="ltr">Katso <a href="https://a.example" dir="ltr">sivut</a></p>'
    )
    pull(created)
    event = YAML().load(created.read_text())["events"][0]
    assert event["summary"]["fi"] == '<p>Katso <a href="https://a.example">sivut</a></p>'


def test_warns_about_unfinished_edits(server, created):
    traits(server)["translations"]["fi"]["name"] = "Aamuta"
    server.db["100"]["lockedAt"] = time.time() * 1000
    assert "may be unfinished" in run("pull", "--yes").output


def test_asks_first(server, created):
    before = created.read_text()
    traits(server)["translations"]["fi"]["name"] = "Aamutaiji"
    result = run("pull", ok=False, input="n\n")
    assert result.exit_code == 1
    assert 'server: "Aamutaiji"' in result.output
    assert created.read_text() == before


def test_event_without_a_key(server, tmp_path):
    path = tmp_path / "events.yaml"
    path.write_text(FILE)
    assert "has no _key" in run("pull", "Aamu", ok=False).output


def test_does_not_overwrite_a_file_edited_meanwhile(server, created):
    traits(server)["translations"]["fi"]["name"] = "Aamutaiji"
    server.after_get = lambda _s: created.write_text(created.read_text() + "# mine\n")
    assert "edited in the meantime" in run("pull", "Aamu", "--yes", ok=False).output
    assert "Aamutaiji" not in created.read_text()


# --- showing the differences ----------------------------------------------


def show(old, new, **kwargs):
    diff = FieldDiff(path="description.fi", local_value=new, server_value=old)
    return format_diffs([diff], **{"color": False, **kwargs})


LONG = "<p>Tervetuloa mukaan harjoittelemaan rauhallista taijia aamuisin kuudelta.</p>"


def test_adjacent_words_are_shown_together():
    assert "[-harjoittelemaan rauhallista-] {+tekemään reipasta+} taijia" in show(
        LONG, LONG.replace("harjoittelemaan rauhallista", "tekemään reipasta")
    )


def test_editor_markup_is_not_shown_as_a_change():
    result = show(LONG.replace("<p>", '<p dir="ltr">'), LONG.replace("Tervetuloa", "Tule"))
    assert "<p>[-Tervetuloa-] {+Tule+} mukaan" in result
    assert "ltr" not in result


def test_changes_in_paragraphs_and_links_are_shown():
    assert "{+<p></p>+}" in show(LONG, "<p></p>" + LONG)
    old = LONG.replace("taijia", '<a href="https://a.example">taijia</a>')
    result = " ".join(show(old, old.replace("a.example", "b.example")).split())
    assert '[-<a href="https://a.example">-] {+<a href="https://b.example">+}' in result


def test_colours_continue_over_line_breaks():
    lines = show(LONG, " ".join([LONG] * 4), color=True).splitlines()[1:]
    assert len(lines) > 3
    for line in lines:
        assert line.count("\033[32m") + line.count("\033[31m") == line.count("\033[0m")


def test_menu_stands_out():
    choices = {"c": "change it", "s": "skip"}
    assert format_menu(choices, color=False) == "    c  change it\n    s  skip"
    assert "\033[1m\033[35mc\033[0m  \033[1mchange it\033[0m" in format_menu(choices, color=True)


def test_questions_stand_out():
    assert format_question("Copy?", "[y/N]", color=False) == "Copy? [y/N]"
    assert format_question("Copy?", "[y/N]", color=True) == (
        "\033[1mCopy?\033[0m \033[1m\033[35m[y/N]\033[0m"
    )


def test_direction():
    assert "[-Tule-] {+Tervetuloa+}" in show(
        LONG, LONG.replace("Tervetuloa", "Tule"), to_local=True
    )


def test_command_summaries_fit():
    output = run("--help").output
    assert "pull" in output
    assert "..." not in output.split("Commands:")[1]
