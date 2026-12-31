"""Tests for deleting and unpublishing activities."""

import copy
import json
import time
from datetime import date

import pytest
from conftest import run

from lahella_cli.download_activities import last_date

OLD = 1600000000000  # September 2020


@pytest.fixture
def old(server):
    """Activity 1 has ended; 2 and 3 have dates in the future."""
    for key, activity in server.db.items():
        for channel in activity["traits"]["channels"]:
            for event in channel["events"]:
                event["recurrence"]["end"] = OLD if key == "1" else 4000000000000
    return server


def test_deletes_after_saving_a_copy(server, tmp_path):
    before = copy.deepcopy(server.db["1"])
    result = run("delete", "1", input="y\n")
    assert "Alkeiskurssi [1]" in result.output
    assert "Deleted and checked: 1" in result.output
    assert set(server.db) == {"2", "3"}
    assert json.loads((tmp_path / "deleted" / "1.json").read_text()) == before


@pytest.fixture
def empty_file(server, tmp_path):
    """An events file with none of the activities, so that all of them may be deleted."""
    (tmp_path / "events.yaml").write_text("events: []\n", encoding="utf-8")


@pytest.mark.parametrize("args", [["1"], ["1", "--unpublish"], ["--ended"]])
@pytest.mark.parametrize("answer", ["n\n", ""])
def test_nothing_happens_without_a_yes(old, args, answer):
    assert run("delete", *args, ok=False, input=answer).exit_code == 1
    assert not old.writes()


@pytest.mark.parametrize("args", [["1"], ["--ended"]])
def test_yes_asks_nothing(old, empty_file, tmp_path, args):
    before = copy.deepcopy(old.db["1"])
    result = run("delete", *args, "--yes")
    assert "[y/N]" not in result.output
    assert "Alkeiskurssi [1]\n  published, last date 2020-09-13" in result.output
    assert "Deleted and checked: 1" in result.output
    assert set(old.db) == {"2", "3"}
    assert json.loads((tmp_path / "deleted" / "1.json").read_text()) == before


@pytest.mark.parametrize("args", [["1"], ["--ended"]])
def test_yes_deletes_only_when_it_knows_what_the_file_has(old, args):
    result = run("delete", *args, "--yes", ok=False)
    assert result.exit_code == 2
    assert "there is no events.yaml here" in result.output
    assert "--file" in result.output
    assert not old.writes()


@pytest.mark.parametrize("args", [["1"], ["--ended"]])
def test_yes_unpublishes(old, args):
    result = run("delete", *args, "--unpublish", "--yes")
    assert "[y/N]" not in result.output
    assert "Unpublished and checked." in result.output
    assert [a["status"] for a in old.db.values()] == ["draft", "published", "published"]


@pytest.mark.parametrize("args", [["1"], ["--ended"], ["1", "--unpublish"]])
def test_open_on_the_website_needs_a_decision(old, empty_file, args):
    old.db["1"]["lockedAt"] = time.time() * 1000
    result = run("delete", *args, "--yes", ok=False)
    assert result.exit_code == 2
    assert "Alkeiskurssi: left alone; run without --yes to decide.\n" in result.stderr
    assert not old.writes()
    run("delete", *args, input="y\n")
    assert old.writes()


def test_yes_goes_on_after_an_open_activity(server, empty_file):
    server.db["1"]["lockedAt"] = time.time() * 1000
    assert run("delete", "1", "2", "--yes", ok=False).exit_code == 2
    assert set(server.db) == {"1", "3"}


def test_yes_does_not_delete_what_is_in_the_file(server, events):
    result = run("delete", "1", "--yes", ok=False)
    assert result.exit_code == 2
    assert "left alone, because it is in events.yaml" in result.output
    assert not server.writes()


def test_only_exact_keys(server):
    for args in (["Alkeiskurssi"], ["1/../2"], [], ["1", "--ended"]):
        assert run("delete", *args, ok=False, input="y\n").exit_code == 2
    assert run("delete", "999", ok=False, input="y\n").exit_code == 2
    assert not server.writes()


def test_ended(old):
    result = run("delete", "--ended", input="y\n" * 5)
    assert result.output.count("Delete this for good?") == 1
    assert set(old.db) == {"2", "3"}
    assert "nothing that has ended" in run("delete", "--ended").output


def test_last_date_covers_all_places_and_sessions(server):
    activity = server.db["3"]
    first, second = [c["events"][0] for c in activity["traits"]["channels"]]
    first["recurrence"]["end"] = OLD
    assert last_date(activity) == date(2027, 5, 4)
    second["recurrence"].pop("end")
    assert last_date(activity) is None
    second.update(type="1", start=OLD, end=OLD + 3 * 86400000, recurrence={})
    assert last_date(activity) == date(2020, 9, 16)
    activity["traits"]["channels"] = []
    assert last_date(activity) is None


def test_activities_in_the_file_are_left_alone(old, events):
    result = run("delete", "1", ok=False, input="y\n")
    assert result.exit_code == 2
    assert "1: left alone, because it is in events.yaml." in result.output
    assert "Delete this" not in run("delete", "--ended", input="y\n").output
    assert not old.writes()


def test_unpublish_activity_in_the_file(server, events):
    before = events.read_bytes()
    result = run("delete", "1", "--unpublish", input="y\n")
    assert "Unpublish this?" in result.output
    assert "Unpublished and checked." in result.output
    assert server.db["1"]["status"] == "draft"
    assert events.read_bytes() == before

    server.requests.clear()
    run("push")
    assert not server.writes()
    assert server.db["1"]["status"] == "draft"


def test_unpublish_ended_activity_in_the_file(old, events):
    result = run("delete", "--ended", "--unpublish", ok=False, input="n\n")
    assert result.output.count("Unpublish this?") == 1
    assert result.exit_code == 1
    assert not old.writes()
    run("delete", "--ended", "--unpublish", input="y\n")
    assert [a["status"] for a in old.db.values()] == ["draft", "published", "published"]
    result = run("delete", "--ended", "--unpublish")
    assert result.output == "There is nothing published that has ended.\n"


def test_unpublish_does_not_need_the_file(server):
    note = "still have in a file"
    assert note in run("delete", "1", ok=False, input="n\n").output
    assert note not in run("delete", "1", "--unpublish", ok=False, input="n\n").output
    run("delete", "1", "--unpublish", "--file", "other.yaml", input="y\n")
    assert server.db["1"]["status"] == "draft"


def test_missing_file(server):
    assert run("delete", "1", "--file", "other.yaml", ok=False, input="y\n").exit_code == 2
    assert not server.writes()


def test_other_organisation(server):
    server.db["1"]["group"] = "G2"
    assert "belongs to group G2" in run("delete", "1", ok=False, input="y\n").output
    assert not server.writes()


def test_edited_while_deciding(server):
    def edit(fake):
        fake.after_get = None
        fake.db["1"]["_rev"] = "newer"

    server.after_get = edit
    result = run("delete", "1", ok=False, input="y\n")
    assert "in the meantime" in result.output
    assert not server.writes()


def test_server_that_does_not_delete(server):
    server.ignore_deletes = True
    result = run("delete", "1", ok=False, input="y\n")
    assert result.exit_code == 2
    assert "still on the server" in result.output
    server.db["1"]["deleted"] = time.time() * 1000
    assert "Deleted and checked: 1" in run("delete", "1", input="y\n").output


def test_unpublish(server):
    before = copy.deepcopy(server.db["1"])
    assert "Unpublished and checked." in run("delete", "1", "--unpublish", input="y\n").output
    after = server.db["1"]
    assert after["status"] == "draft"
    assert after["approvedAt"] is None
    assert after["traits"] == before["traits"]
    n = len(server.writes())
    assert "nothing to do" in run("delete", "1", "--unpublish").output
    assert len(server.writes()) == n


def test_failed_unpublish_is_noticed(server):
    server.ignore_updates = True
    result = run("delete", "1", "--unpublish", ok=False, input="y\n")
    assert result.exit_code == 2
    assert "not draft" in result.output


def test_list_tells_what_has_ended(old, capsys):
    output = run("list").output
    assert "(published, ended 2020-09-13)" in output
    assert output.count("ended") == 1
