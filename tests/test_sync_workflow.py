"""End-to-end tests of the CLI against a small stateful fake server."""

import copy
import json
import re
import stat
import time

import httpx2
import pytest
from click.testing import CliRunner
from ruamel.yaml import YAML

from lahella_cli import auth_helper
from lahella_cli.cli import cli
from lahella_cli.download_activities import convert_activity_to_yaml_schema
from lahella_cli.field_mapping import SpecialCases, date_to_timestamp, datetime_to_timestamp
from lahella_cli.update_payload import SERVER_ONLY_KEYS, plan_update, unknown_fields
from lahella_cli.validate import sessions, validate_event


def weekly_event(weekday=2, **recurrence):
    return {
        "start": date_to_timestamp("2027-01-12"),
        "timeZone": "Europe/Helsinki",
        "type": "4",
        "recurrence": {
            "period": "P1W",
            "exclude": [],
            "end": date_to_timestamp("2027-05-04"),
            "daySpecificTimes": [
                {"weekday": weekday, "startTime": "18:00", "endTime": "19:30"}
            ],
            **recurrence,
        },
    }


def channel(id_, street, event, **fields):
    address = {"postalCode": "00100", "city": "Helsinki", "country": "FI"}
    return {
        "id": id_,
        "type": ["place"],
        "accessibility": ["ac_unknow"],
        "events": [event],
        "externalPlaceIds": {"GoogleMaps": f"place-{id_}"},
        "map": {"center": {"type": "Point", "coordinates": [24.9, 60.2]}, "zoom": 15},
        "translations": {
            "fi": {"summary": "", "address": {**address, "street": street, "state": "Uusimaa"}},
            "sv": {"summary": "", "address": {**address, "state": "Nyland"}},
        },
        **fields,
    }


def activity(key, title, channels):
    """An activity as the website might have saved it, unmapped fields included."""
    return {
        "_key": key,
        "_id": f"activities/{key}",
        "_rev": "rev-0",
        "status": "published",
        "approvedAt": 1700000000000,
        "group": "G1",
        "traits": {
            "type": "hobby",
            "theme": ["ht_urheilu"],
            "format": ["hm_ryhmat"],
            "locale": ["fi-FI"],
            "demographic": ["ageGroup/range:18-29", "gender/gender"],
            "pricing": ["free"],
            "region": ["city/FI/Helsinki"],
            "requiredLocales": ["fi", "sv"],
            "photo": "photo-1",
            "attachments": ["file-1"],
            "visibility": {"end": 1900000000000},
            "translations": {
                "fi": {
                    "name": title,
                    "summary": "<p>Tiivistelmä</p>",
                    "description": '<p>Katso <a href="https://old.example">sivut</a></p>',
                },
                "sv": {"name": f"{title} sv", "summary": "S", "description": "D"},
            },
            "contacts": [
                {
                    "id": "contact-1",
                    "type": "email",
                    "value": "info@example.com",
                    "translations": {
                        "fi": {"description": "Lisätietoja"},
                        "en": {"description": "Details"},
                        "sv": {"description": "Mera info"},
                    },
                }
            ],
            "channels": channels,
        },
    }


class FakeServer:
    """Keeps activities in memory; PUT replaces the whole document."""

    def __init__(self):
        simple = channel("c1", "Katu 1", weekly_event())
        simple["events"].append(weekly_event(weekday=6))
        self.db = {
            "1": activity("1", "Alkeiskurssi", [simple]),
            "2": activity("2", "Joka toinen viikko", [
                channel("c2", "Katu 2", weekly_event(gap="P1W"), registrationPhone="+358 1")
            ]),
            "3": activity("3", "Kaksi paikkaa", [
                channel("c3", "Katu 3", weekly_event(1), registrationRequired=True,
                        registrationUrl="https://a.example"),
                channel("c4", "Katu 4", weekly_event(5), registrationRequired=True,
                        registrationUrl="https://b.example"),
            ]),
        }
        self.requests = []
        self.user_agents = set()
        self.expired = False
        self.ignore_updates = False
        self.after_get = None

    def __call__(self, request):
        assert request.url.host == "hallinta.lahella.fi"
        self.user_agents.add(request.headers["user-agent"])
        body = request.read()
        method, path = request.method, request.url.path
        self.requests.append((method, path, body))
        if path == "/api/v1/auth/token":
            self.expired = False
            return httpx2.Response(200, json={"status": "Success"},
                                  headers={"set-cookie": "AUTH_TOKEN=new; Path=/"})
        if self.expired:
            return httpx2.Response(401, json={})
        if path == "/v1/files":
            return httpx2.Response(200, json={"_key": f"photo-{len(self.requests)}"})
        if path == "/v1/activities":
            if method == "GET":
                return httpx2.Response(200, json={"items": list(self.db.values())})
            key = str(100 + len(self.db))
            self.db[key] = {**json.loads(body), "_key": key, "_id": f"activities/{key}",
                            "_rev": "rev-0", "status": "draft"}
            return httpx2.Response(200, json=self.db[key])
        key = path.rsplit("/", 1)[1]
        if method == "PUT" and not self.ignore_updates:
            old = self.db[key]
            self.db[key] = {**json.loads(body), "_key": key, "_id": old["_id"],
                            "_rev": old["_rev"] + "+"}
        response = httpx2.Response(200, json=copy.deepcopy(self.db[key]))
        if self.after_get and method == "GET":
            self.after_get(self)
        return response

    def writes(self):
        return [r for r in self.requests if r[0] in ("PUT", "POST")]


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    auth = tmp_path / "auth.yaml"
    auth.write_text("auth:\n  email: a@example.com\n  group_id: G1\n  cookies: AUTH_TOKEN=x\n")
    monkeypatch.setattr(auth_helper, "AUTH_FILE", auth)
    monkeypatch.setattr(auth_helper, "AUTH_LOCK_FILE", tmp_path / "auth.yaml.lock")
    fake = FakeServer()
    real = httpx2.Client
    monkeypatch.setattr(
        httpx2, "Client", lambda **kw: real(transport=httpx2.MockTransport(fake), **kw)
    )
    return fake


def run(*args, ok=True):
    result = CliRunner().invoke(cli, args)
    if ok:
        assert result.exit_code == 0, result.output
    return result


@pytest.fixture
def events(server, tmp_path):
    """events.yaml as downloaded; returns the path."""
    run("download", "-o", "events.yaml")
    server.requests.clear()
    return tmp_path / "events.yaml"


def replace(path, old, new, count=1):
    text = path.read_text()
    assert text.count(old) >= 1, f"{old!r} not in file"
    path.write_text(text.replace(old, new, count))


def without_rev(activity):
    return {k: v for k, v in activity.items() if k != "_rev"}


# --- updating -------------------------------------------------------------


def test_unedited_download_changes_nothing(server, events):
    result = run("sync", "--apply", "--yes")
    assert result.output.count("no changes") == 3
    assert not server.writes()


def test_unedited_payload_is_the_server_object(server):
    for original in server.db.values():
        plan = plan_update(convert_activity_to_yaml_schema(original), original, "G1")
        assert plan.payload == {k: v for k, v in original.items() if k not in SERVER_ONLY_KEYS}
        assert plan.diffs == []


def test_text_edit_changes_only_that_text(server, events):
    before = copy.deepcopy(server.db)
    replace(events, "https://old.example", "https://new.example", count=99)
    result = run("sync", "--apply", "--yes")
    assert result.output.count("Applied and checked.") == 3
    for key, old in before.items():
        fi = old["traits"]["translations"]["fi"]
        fi["description"] = fi["description"].replace("old", "new")
        assert without_rev(server.db[key]) == without_rev(old)


def test_diff_lists_everything_that_is_sent(server, events):
    replace(events, "street: Katu 1", "street: Uusikatu 9")
    result = run("sync", "Alkeiskurssi", ok=False)
    assert result.exit_code == 1
    assert "1 change(s)" in result.output
    assert "pin on the map stays" in result.output
    CliRunner().invoke(cli, ["sync", "Alkeiskurssi", "--apply"], input="y\n")
    changed = server.db["1"]["traits"]["channels"][0]
    assert changed["translations"]["fi"]["address"]["street"] == "Uusikatu 9"
    assert "externalPlaceIds" not in changed  # belonged to the old address
    assert len(changed["events"]) == 2


def test_stale_status_is_not_sent(server, events):
    replace(events, "_status: published", "_status: draft", count=99)
    replace(events, "Alkeiskurssi\n", "Uusi nimi\n")
    run("sync", "Uusi nimi", "--apply", "--yes")
    assert server.db["1"]["status"] == "published"


def test_gap_is_shown_as_period(server, events):
    event = YAML().load(events)["events"][1]
    assert event["schedule"]["period"] == "P2W"
    replace(events, "Joka toinen viikko\n", "Joka 2. viikko\n")
    run("sync", "Joka 2.", "--apply", "--yes")
    recurrence = server.db["2"]["traits"]["channels"][0]["events"][0]["recurrence"]
    assert (recurrence["period"], recurrence["gap"]) == ("P1W", "P1W")


def test_places_keep_identity_and_registration(server, events):
    yaml = YAML()
    config = yaml.load(events)
    event = config["events"][2]
    assert "schedule" not in event
    assert "location" not in event
    event["channels"].reverse()
    event["channels"][0]["registration"]["url"] = "https://b2.example"
    yaml.dump(config, events)
    result = run("sync", "Kaksi paikkaa", "--apply", "--yes")
    assert "channels[2].registration.url" in result.output
    assert "1 change(s)" in result.output
    channels = {c["id"]: c for c in server.db["3"]["traits"]["channels"]}
    assert channels["c3"]["registrationUrl"] == "https://a.example"
    assert channels["c4"]["registrationUrl"] == "https://b2.example"
    assert channels["c4"]["translations"]["fi"]["address"]["street"] == "Katu 4"


def test_adding_a_place(server, events):
    yaml = YAML()
    config = yaml.load(events)
    event = config["events"][2]
    new = copy.deepcopy(event["channels"][0])
    new["location"]["address"]["street"] = "Katu 5"
    event["channels"].insert(0, new)
    yaml.dump(config, events)
    run("sync", "Kaksi paikkaa", "--apply", "--yes")
    streets = {
        c["id"]: c["translations"]["fi"]["address"]["street"]
        for c in server.db["3"]["traits"]["channels"]
    }
    assert streets["c3"] == "Katu 3"
    assert streets["c4"] == "Katu 4"
    assert sorted(streets.values()) == ["Katu 3", "Katu 4", "Katu 5"]


def test_unsupported_schedule_survives_other_edits(server):
    original = server.db["1"]
    original["traits"]["channels"][0]["events"] = [
        {"type": "2", "start": 1, "end": 2, "recurrence": {"period": "P1W"}}
    ]
    local = convert_activity_to_yaml_schema(original)
    local["title"]["fi"] = "Uusi"
    plan = plan_update(local, original, "G1")
    assert [d.path for d in plan.diffs] == ["title.fi"]
    assert plan.payload["traits"]["channels"] == original["traits"]["channels"]
    local["schedule"]["start_date"] = "2027-02-01"
    with pytest.raises(ValueError, match="schedule needs"):
        plan_update(local, original, "G1")


def test_update_the_server_ignores_is_reported(server, events):
    server.ignore_updates = True
    replace(events, "Alkeiskurssi\n", "Uusi nimi\n")
    result = run("sync", "Uusi nimi", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "did not keep everything" in result.output
    assert "sent 'Uusi nimi', now 'Alkeiskurssi'" in result.output


@pytest.mark.parametrize(
    "change",
    [
        {"_rev": "rev-changed"},
        {"_rev": None, "status": "draft"},
        {"lockedAt": time.time() * 1000},
    ],
)
def test_website_edit_during_review_stops_the_update(server, events, change):
    replace(events, "Alkeiskurssi\n", "Uusi nimi\n")
    server.after_get = lambda s: s.db["1"].update(**change)
    result = run("sync", "Uusi nimi", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "in the meantime" in result.output
    assert not server.writes()


def test_open_on_the_website_needs_a_decision(server, events):
    server.db["1"]["lockedAt"] = time.time() * 1000
    replace(events, "Alkeiskurssi\n", "Uusi nimi\n")
    result = run("sync", "Uusi nimi", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "open on the website" in result.output
    assert not server.writes()
    result = CliRunner().invoke(cli, ["sync", "Uusi nimi", "--apply"], input="y\n")
    assert "Applied and checked." in result.output


def test_other_organisation_is_refused(server, events):
    server.db["1"]["group"] = "G2"
    result = run("sync", "1", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "belongs to group G2" in result.output


def edit(path, change):
    """Apply a function to the first event in the file."""
    yaml = YAML()
    config = yaml.load(path)
    change(config["events"][0])
    yaml.dump(config, path)


def test_event_ids_do_not_duplicate_the_schedule(server, events):
    server.db["1"]["traits"]["channels"][0]["events"] = [{**weekly_event(), "id": "e1"}]
    edit(events, lambda e: e["schedule"].update(exclude=["2027-01-19"]))
    result = run("sync", "1", "--apply", "--yes")
    assert "schedule.exclude" in result.output
    [event] = server.db["1"]["traits"]["channels"][0]["events"]
    assert event["id"] == "e1"
    assert event["recurrence"]["exclude"]


def test_hidden_content_is_removed_only_by_hand(server, events):
    recurrence = server.db["1"]["traits"]["channels"][0]["events"][0]["recurrence"]
    recurrence["includedDates"] = [
        {"weekday": 3, "date": "2027-01-20", "startTime": "10:00", "endTime": "11:00"}
    ]

    def make_one_off(event):
        event["schedule"].clear()
        event["schedule"].update(date="2027-02-01", start_time="18:00", end_time="19:00")

    edit(events, make_one_off)
    result = run("sync", "1", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "sessions with an exceptional time" in result.output
    assert not server.writes()
    result = CliRunner().invoke(cli, ["sync", "1", "--apply"], input="y\n")
    assert "Applied and checked." in result.output
    assert server.db["1"]["traits"]["channels"][0]["events"][0]["recurrence"] == {}


def test_removing_a_place_with_a_hidden_schedule(server, events):
    server.db["3"]["traits"]["channels"][0]["events"].append(weekly_event(weekday=6))
    yaml = YAML()
    config = yaml.load(events)
    config["events"][2]["channels"].pop(0)
    yaml.dump(config, events)
    result = run("sync", "Kaksi paikkaa", "--apply", "--yes", ok=False)
    assert "additional schedule" in result.output
    assert not server.writes()


@pytest.mark.parametrize(
    "damage",
    [
        lambda t: t["channels"][0]["events"].pop(),
        lambda t: t["channels"][0]["events"].append(weekly_event(weekday=7)),
        lambda t: t["channels"][0]["events"][0]["recurrence"].update(period="P2W"),
        lambda t: t.pop("contacts"),
        lambda t: t.update(attachments=[]),
    ],
)
def test_anything_the_server_changes_is_reported(server, events, damage):
    replace(events, "Alkeiskurssi\n", "Uusi nimi\n")
    real_call = FakeServer.__call__

    def call(request):
        response = real_call(server, request)
        if request.method == "PUT":
            damage(server.db["1"]["traits"])
        return response

    server.after_get = None
    FakeServer.__call__, saved = lambda _self, request: call(request), real_call
    try:
        result = run("sync", "Uusi nimi", "--apply", "--yes", ok=False)
    finally:
        FakeServer.__call__ = saved
    assert result.exit_code == 2
    assert "did not keep everything" in result.output


@pytest.mark.parametrize(
    "remove",
    [
        lambda e: e["title"].pop("sv"),
        lambda e: e["schedule"].pop("exclude"),
        lambda e: e["schedule"].pop("period"),
        lambda e: e["registration"].update(required=False),
        lambda e: e["contacts"].update(list=[]),
        lambda e: e["demographics"].pop("gender"),
    ],
)
def test_removals_the_server_ignores_are_reported(server, tmp_path, remove):
    place = server.db["1"]["traits"]["channels"][0]
    place["registrationRequired"] = True
    place["events"][0]["recurrence"].update(gap="P1W", exclude=[date_to_timestamp("2027-01-19")])
    run("download", "-o", "events.yaml")
    edit(tmp_path / "events.yaml", remove)
    server.ignore_updates = True
    result = run("sync", "1", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "did not keep everything" in result.output
    server.ignore_updates = False
    assert "Applied and checked." in run("sync", "1", "--apply", "--yes").output


def test_moving_the_pin_is_shown_and_sent(server, events):
    edit(events, lambda e: e["location"]["address"].update(coordinates=[25.0, 60.3]))
    assert "location.address.coordinates" in run("sync", "1", ok=False).output
    run("sync", "1", "--apply", "--yes")
    place = server.db["1"]["traits"]["channels"][0]
    assert place["map"]["center"]["coordinates"] == [25.0, 60.3]
    assert "no changes" in run("sync", "1").output


def test_old_errors_do_not_hide_new_ones(server, tmp_path):
    _first, second = server.db["3"]["traits"]["channels"]
    second["events"] = [{"type": "2", "start": 1, "end": 2, "recurrence": {"period": "P1W"}}]
    server.db["3"]["traits"]["contacts"][0].update(type="phone", value="12")
    server.db = {"3": server.db["3"]}
    path = tmp_path / "events.yaml"
    run("download", "-o", "events.yaml")
    # An old error at a new position is still an old error.
    edit(path, lambda e: e["contacts"]["list"].insert(0, {"type": "phone", "value": "+358 9 1"}))
    run("sync", "1", "--apply", "--yes")

    def break_first_place(event):
        event["channels"][0]["registration"]["url"] = "oops"
        event["channels"][0]["location"]["address"]["coordinates"] = [60.2, 24.9]
        event["channels"][0]["schedule"]["start_date"] = "2028-01-01"

    server.requests.clear()
    edit(path, break_first_place)
    output = run("sync", "1", "--apply", "--yes", ok=False).output
    for message in ("not a web address", "longitude comes first", "before start_date"):
        assert message in output
    assert not server.writes()


def test_place_becomes_an_online_course(server, events):
    def change(event):
        event["location"] = {"type": "online", "www": "https://online.example/"}

    server.db["1"]["traits"]["channels"][0]["events"].pop()
    edit(events, change)
    assert "Applied and checked." in run("sync", "1", "--apply", "--yes").output
    place = server.db["1"]["traits"]["channels"][0]
    assert place["type"] == ["online"]
    assert "map" not in place


def test_hidden_schedule_does_not_move_unnoticed(server, events):
    edit(events, lambda e: e["location"]["address"].update(street="Muu 1", city="Espoo"))
    result = run("sync", "1", "--apply", "--yes", ok=False)
    assert "does not show move to Muu 1" in result.output
    assert not server.writes()


@pytest.mark.parametrize("old", [{"period": "P2W"}, {"period": "P2W", "gap": None}, {"gap": "P1W"}])
@pytest.mark.parametrize("new", ["P1W", "P3W"])
def test_period_can_be_changed_from_any_form(old, new):
    original = activity("1", "A", [channel("c", "Katu 1", weekly_event(**old))])
    local = convert_activity_to_yaml_schema(original)
    local["schedule"]["period"] = new
    plan = plan_update(local, original, "G1")
    assert [d.path for d in plan.diffs] == ["schedule.period"]
    changed = {**original, "traits": plan.payload["traits"]}
    assert convert_activity_to_yaml_schema(changed)["schedule"].get("period", "P1W") == new


def test_incomplete_opening_hours_are_left_to_the_website():
    event = {"type": "2", "start": 1, "end": 2, "recurrence": {"period": "P1W"}}
    original = activity("1", "A", [channel("c", "Katu 1", event)])
    local = convert_activity_to_yaml_schema(original)
    local["schedule"] = {"date": "2027-02-01", "start_time": "18:00", "end_time": "19:00"}
    with pytest.raises(ValueError, match="only be changed on the website"):
        plan_update(local, original, "G1")


def test_empty_and_missing_are_the_same(server, events):
    server.db["1"]["traits"].update(photoAlt="", region=[])
    edit(events, lambda e: (e.pop("image", None), e["location"].pop("regions")))
    assert "no changes" in run("sync", "1").output


# --- continuous periods ("ajanjakso") ---------------------------------------


def at(day, time):
    return datetime_to_timestamp(day, time)


def continuous_event(**fields):
    """As the website writes it: the times are when somebody clicked."""
    empty = {"count": None, "daySpecificTimes": [], "end": None, "exclude": [], "gap": None}
    return {
        "type": "3",
        "start": at("2027-01-11", "14:31"),
        "end": at("2027-05-31", "14:31"),
        "timeZone": "Europe/Helsinki",
        "recurrence": {**empty, "period": "P1D"},
        **fields,
    }


@pytest.fixture
def continuous(server, tmp_path):
    server.db["1"]["traits"]["channels"][0]["events"] = [continuous_event()]
    server.db = {"1": server.db["1"]}
    result = run("download", "-o", "events.yaml")
    assert "only be edited on the website" not in result.output
    server.requests.clear()
    return tmp_path / "events.yaml"


def test_continuous_period_round_trip(server, continuous):
    [event] = YAML().load(continuous)["events"]
    assert event["schedule"] == {
        "start_date": "2027-01-11", "end_date": "2027-05-31", "period": "P1D",
        "timezone": "Europe/Helsinki",
    }
    assert "continuously, 2027-01-11 to 2027-05-31" in run("validate").output
    assert "no changes" in run("sync").output


def test_continuous_period_can_be_extended(server, continuous):
    edit(continuous, lambda e: e["schedule"].update(end_date="2027-08-31"))
    result = run("sync", "--apply", "--yes")
    assert "schedule.end_date" in result.output
    assert "1 change(s)" in result.output
    [event] = server.db["1"]["traits"]["channels"][0]["events"]
    assert event == continuous_event(end=at("2027-08-31", "23:59"))


WEEKLY = {
    "start_date": "2027-01-12", "end_date": "2027-05-04",
    "weekly": [{"weekday": 2, "start_time": "18:00", "end_time": "19:30"}],
}
ONE_OFF = {"date": "2027-02-01", "start_time": "18:00", "end_time": "19:00"}
CONTINUOUS = {"start_date": "2027-01-01", "end_date": "2027-05-31", "period": "P1D"}


@pytest.mark.parametrize("new", [WEEKLY, ONE_OFF, CONTINUOUS])
@pytest.mark.parametrize("old", [WEEKLY, ONE_OFF, CONTINUOUS])
def test_schedule_type_can_be_changed(server, new_events, old, new):
    edit(new_events, lambda e: e.update(schedule=old))
    run("create", "1")
    edit(new_events, lambda e: e.update(schedule=new))
    result = run("sync", "1", "--apply", "--yes")
    if old != new:
        assert "Applied and checked." in result.output
    [event] = server.db["103"]["traits"]["channels"][0]["events"]
    assert event == SpecialCases.build_event(new)


def test_becoming_continuous_removes_exceptional_sessions_only_by_hand(server, events):
    [event, _] = server.db["1"]["traits"]["channels"][0]["events"]
    server.db["1"]["traits"]["channels"][0]["events"] = [event]
    event["recurrence"]["replacedExcludeDates"] = [
        {"weekday": 3, "date": "2027-01-20", "startTime": "10:00", "endTime": "11:00"}
    ]
    edit(events, lambda e: e.update(schedule=CONTINUOUS))
    result = run("sync", "1", "--apply", "--yes", ok=False)
    assert "sessions with an exceptional time" in result.output
    assert not server.writes()


@pytest.mark.parametrize(
    ("schedule", "message"),
    [
        ({**WEEKLY, "period": "P1D"}, "needs either"),
        ({**CONTINUOUS, "exclude": ["2027-02-01"]}, "needs either"),
        ({"start_date": "2027-01-01", "end_date": "2027-05-31"}, "needs either"),
        ({"start_date": "2027-01-01", "period": "P1D"}, "needs either"),
        ({**CONTINUOUS, "end_date": "2026-12-31"}, "end_date is before start_date"),
        ({**CONTINUOUS, "end_date": "2027-02-30"}, "no such date as 2027-02-30"),
    ],
)
def test_mistakes_in_continuous_periods(new_events, schedule, message):
    edit(new_events, lambda e: e.update(schedule=schedule))
    assert message in run("validate", ok=False).output


def test_regions_are_not_guessed_when_they_are_known(server, events):
    server.db["1"]["traits"]["region"] = []  # the whole country
    edit(events, lambda e: e["location"].pop("regions"))
    assert "no changes" in run("sync", "1").output
    edit(events, lambda e: e["location"]["address"].update(city="Espoo"))
    assert "region" not in run("sync", "1", ok=False).output
    server.db["1"]["traits"]["region"] = ["city/FI/Helsinki"]  # follows the address
    assert "location.regions" in run("sync", "1", ok=False).output


def test_file_edited_during_sync_is_not_overwritten(server, new_events, tmp_path):
    run("create", "1")
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 another picture")
    edited = new_events.read_text() + "# edited\n"
    server.after_get = lambda _s: new_events.write_text(edited)
    assert "edited in the meantime" in run("sync", "1", "--apply", "--yes", ok=False).output
    assert new_events.read_text() == edited


def test_new_items_are_sent_and_checked_with_the_same_ids(server, events):
    edit(events, lambda e: e["contacts"]["list"].append({"type": "phone", "value": "+358 9 1"}))
    assert "Applied and checked." in run("sync", "1", "--apply", "--yes").output
    assert len(server.db["1"]["traits"]["contacts"]) == 2


@pytest.mark.parametrize("body", [{}, [], {"items": None}, {"items": [{}]},
                                  {"items": [], "hasMore": True},
                                  {"status": "Failure", "message": "Out of order"}])
def test_strange_answers_do_not_pass_for_a_backup(server, tmp_path, monkeypatch, body):
    monkeypatch.setattr(FakeServer, "__call__", lambda _s, _r: httpx2.Response(200, json=body))
    result = run("download", "--format", "json", "-o", "backup.json", ok=False)
    assert result.exit_code != 0
    assert "server" in result.output
    assert not (tmp_path / "backup.json").exists()


def test_failure_in_body_is_an_error(server, events, monkeypatch):
    replace(events, "Alkeiskurssi\n", "Uusi nimi\n")
    server.db["1"]["kind"] = "Activity"
    real_call = FakeServer.__call__

    def failing(self, request):
        if request.method == "PUT":
            return httpx2.Response(200, json={"status": "Failure", "message": "Resource is locked"})
        return real_call(self, request)

    monkeypatch.setattr(FakeServer, "__call__", failing)
    result = run("sync", "Uusi nimi", "--apply", "--yes", ok=False)
    assert result.exit_code == 2
    assert "Resource is locked" in result.output


def test_one_broken_activity_does_not_stop_the_rest(server, events):
    server.db["1"]["traits"]["channels"][0]["events"][0]["start"] = "2027-01-12T00:00:00Z"
    result = run("sync", ok=False)
    assert result.exit_code == 2
    assert result.output.count("no changes") == 2


# --- keys -----------------------------------------------------------------


def test_inherited_key_is_not_used(server, events):
    text = events.read_text().replace("  - title:", "  - &first\n    title:", 1)
    events.write_text(text + "  - <<: *first\n    title:\n      fi: Kopio\n")
    result = run("sync")
    assert "Only local (no _key): Kopio" in result.output
    run("create", "Kopio")
    assert server.db["1"]["traits"]["translations"]["fi"]["name"] == "Alkeiskurssi"
    assert len(server.db) == 4


def test_duplicate_keys_are_refused(events):
    replace(events, "_key: '2'", "_key: '1'")
    result = run("sync", ok=False)
    assert "both have _key 1" in result.output


def test_create_refuses_existing_key(server, events):
    result = run("create", "1", ok=False)
    assert "already exists" in result.output
    assert not server.writes()


def test_id_must_match(events):
    assert run("sync", "--id", "2", ok=False).exit_code == 1
    assert "own _key is 1" in run("sync", "Alkeis", "--id", "2", ok=False).output


# --- creating -------------------------------------------------------------

NEW_EVENTS = """\
# My courses
events:
- title: {fi: Uusi kurssi}   # flow style
  summary: {fi: '<p>Lyhyesti</p>'}
  description: {fi: '<p>Pitkästi</p>'}
  categories: {themes: [ht_urheilu], formats: [hm_ryhmat], locales: [fi-FI]}
  pricing: {type: free}
  image: {path: photo.jpg, alt: Kuva}
  location:
    address:
      street: Katu 1
      postal_code: "02100"
      city: Espoo
      state: Uusimaa
      coordinates: [24.7, 60.2]
  schedule:
    start_date: "2027-01-12"
    end_date: "2027-05-04"
    weekly:
      - {weekday: 2, start_time: "18:00", end_time: "19:30"}
"""


@pytest.fixture
def new_events(server, tmp_path):
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 fake picture")
    path = tmp_path / "events.yaml"
    path.write_text(NEW_EVENTS)
    return path


def test_create_then_sync_is_clean(server, new_events):
    result = run("create", "1")
    created = server.db["103"]
    traits = created["traits"]
    assert "status: draft" in result.output
    assert traits["region"] == ["city/FI/Espoo"]
    assert traits["requiredLocales"] == ["fi"]
    assert traits["channels"][0]["registrationRequired"] is False
    assert run("sync", "1").output.startswith("Uusi kurssi: no changes")


def test_create_keeps_file_formatting(server, new_events):
    run("create", "1")
    old, new = NEW_EVENTS.splitlines(), new_events.read_text().splitlines()
    assert "# My courses" in new
    assert len(set(old) - set(new)) <= 3, "\n".join(new)
    assert any('start_date: "2027-01-12"' in line for line in new)


def test_changed_picture_is_uploaded_once(server, new_events, tmp_path):
    run("create", "1")
    first = server.db["103"]["traits"]["photo"]
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 another picture")
    assert "upload of" in run("sync", "1", ok=False).output
    run("sync", "1", "--apply", "--yes")
    assert server.db["103"]["traits"]["photo"] != first
    assert "no changes" in run("sync", "1").output


def test_create_asks_about_the_same_title(server, new_events):
    server.db["7"] = activity("7", "Uusi kurssi", [])
    assert "_key 7" in run("create", "1", ok=False).output
    assert not server.writes()
    result = CliRunner().invoke(cli, ["create", "1"], input="y\n")
    assert result.exit_code == 0, result.output


def test_lost_connection_during_create(server, new_events, monkeypatch):
    real_call = FakeServer.__call__

    def failing(self, request):
        if request.method == "POST" and request.url.path == "/v1/activities":
            raise httpx2.ReadTimeout("timed out")
        return real_call(self, request)

    monkeypatch.setattr(FakeServer, "__call__", failing)
    assert "may or may not" in run("create", "1", ok=False).output


@pytest.mark.parametrize("path", ["auth.yaml", "missing.jpg", "fake.jpg"])
def test_only_pictures_are_uploaded(server, new_events, tmp_path, path):
    (tmp_path / "fake.jpg").write_text("not a picture")
    replace(new_events, "photo.jpg", path)
    result = run("create", "1", ok=False)
    assert result.exit_code == 1
    assert not server.writes()


def test_dry_run_names_the_picture(server, new_events):
    assert "Would upload photo.jpg" in run("create", "1", "--dry-run").output


# --- download -------------------------------------------------------------


def test_token_refresh_does_not_pollute_output(server):
    server.expired = True
    result = run("download", "--format", "json")
    assert len(json.loads(result.stdout)) == 3


def test_requests_identify_the_tool(server):
    run("list")
    assert server.user_agents
    assert all(ua.startswith("lahella-cli/") for ua in server.user_agents)


def test_templates_never_add_content(server, tmp_path):
    (tmp_path / "events.yaml").write_text(
        "defaults:\n"
        "  pricing: &pricing\n    type: free\n    info: {fi: '<p>99 euroa</p>'}\n"
        "  location: &location\n    type: place\n    accessibility: [ac_unknow]\n"
        "    www: https://extra.example\n"
        "  text: &text\n    fi: '<p>Katso <a href=\"https://other.example\">sivut</a></p>'\n"
        "    sv: D\n"
        "  registration: &registration\n    required: false\n"
        "events: []\n"
    )
    run("download", "-o", "fresh.yaml")
    text = (tmp_path / "fresh.yaml").read_text()
    for foreign in ("99 euroa", "extra.example", "other.example"):
        assert text.count(foreign) == 1  # only in the defaults section
    assert "*registration" in text
    assert run("sync", "--file", "fresh.yaml").output.count("no changes") == 3


def test_times_are_quoted(events):
    assert re.search(r'start_time: "18:00"', events.read_text())


def test_downloads_validate(events):
    for event in YAML().load(events)["events"]:
        assert validate_event(event).errors == []


def test_unknown_fields_are_reported(server):
    assert all(unknown_fields(a) == set() for a in server.db.values())
    server.db["1"]["traits"]["channels"][0]["events"][0]["mood"] = "calm"
    server.db["1"]["newThing"] = {"x": 1}
    result = run("download")
    assert "traits.channels[].events[].mood (1 activities)" in result.stderr
    assert "newThing.x" in result.stderr


# --- init -----------------------------------------------------------------


def test_init_protects_credentials(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".gitignore").write_text("*.log\n")
    CliRunner().invoke(cli, ["init"], input="a@example.com\n1\n\n")
    assert stat.S_IMODE((tmp_path / "auth.yaml").stat().st_mode) == 0o600
    assert (tmp_path / ".gitignore").read_text() == "*.log\nauth.yaml\nauth.yaml.lock\n"
    assert run("validate", "--strict", "--file", "example.yaml").output.endswith(
        "1 event(s), 0 error(s), 0 warning(s)\n"
    )
    assert not (tmp_path / "events.yaml").exists()  # so that download can write it


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("description:", "descripton:", "did you mean 'description'"),
        ("weekday: 2", "weekday: 0", "weekday"),
        ("weekday: 2", "weekday: tiistai", "weekday"),
        ('"2027-01-12"', "2027-01-12", "put it in quotes"),
        ('"02100"', "02100", "put it in quotes"),
        ('"18:00"', '"18.00"', "wrong form"),
        ("ht_urheilu", "ht_urheily", "did you mean 'ht_urheilu'"),
        ("ht_urheilu", "tt_asuminen", "does not belong to type hobby"),
        ("title: {fi: Uusi kurssi}", "title: Uusi kurssi", "needs a language"),
        ('    end_date: "2027-05-04"\n', "", "needs either date"),
        ("2027-05-04", "2027-01-01", "before start_date"),
        ('"19:30"', '"17:30"', "not after start_time"),
        ("      city: Espoo\n", "", "missing city"),
        ("      coordinates: [24.7, 60.2]\n", "", "missing coordinates"),
        ("[24.7, 60.2]", "[60.2, 24.7]", "longitude comes first"),
        ("2027-05-04", "2027-02-31", "no such date as 2027-02-31"),
        ("{fi: Uusi kurssi}", "{fi: ' '}", "title.fi: empty"),
        ("  location:", "  registration: {url: oops}\n  location:", "not a web address"),
        ("  location:", "  registration: {email: a.example.com}\n  location:", "not an e-mail"),
        ("  location:", "  registration: {phone: soita}\n  location:", "not a phone number"),
        ("  schedule:\n", "  schedule:\n    timezone: UTC\n", "Europe/Helsinki"),
    ],
)
def test_common_mistakes_stop_create(server, new_events, old, new, message):
    replace(new_events, old, new)
    result = run("create", "1", ok=False)
    assert result.exit_code == 1
    assert message in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert not server.writes()


def test_exclude_without_session_warns(new_events):
    replace(new_events, "    weekly:", '    exclude: ["2027-02-14"]\n    weekly:')
    assert "exclude 2027-02-14 (Sun) has no session" in run("validate").output


def test_long_texts_are_noticed(new_events):
    replace(new_events, "{type: free}", f"{{type: free, info: {{fi: {'a' * 501}}}}}")
    replace(new_events, "Pitkästi", "b" * 2501)
    output = run("validate").output
    assert "pricing.info.fi: 501 characters" in output
    assert "description.fi: 2501 characters" in output


def test_empty_regions_mean_the_whole_country(new_events):
    replace(new_events, "  location:\n", "  location:\n    regions: []\n")
    payload = json.loads(run("create", "1", "--dry-run").stdout)
    assert payload["traits"]["region"] == []


def test_unusual_but_possible_values_are_accepted(new_events):
    replace(new_events, '"19:30"', '"00:00"')
    replace(new_events, "  location:", "  registration: {url: HTTPS://a.example/b, "
            "phone: 040–123 4567 (ma-pe)}\n  location:")
    assert "2 warning(s)" in run("validate").output


def test_sessions_follow_calendar_weeks():
    """Same dates as the website computes for a Sunday start and every second week."""
    schedule = {
        "start_date": "2026-01-11",
        "end_date": "2026-02-28",
        "period": "P2W",
        "weekly": [{"weekday": 3, "start_time": "18:00", "end_time": "19:30"}],
    }
    assert [str(d) for d in sessions(schedule)] == ["2026-01-21", "2026-02-04", "2026-02-18"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "the file is empty"),
        ("- a\n", "expected `events:`"),
        ("evnets: []\n", "did you mean 'events'"),
        ("defaults: {}\n", "there is no `events:` list"),
        ("events:\n", "should be a list"),
        ("events: 5\n", "should be a list"),
        ("events: {a: 1}\n", "should be a list"),
        ("events: [5]\n", "events[1] should have fields"),
        ("events: [\n", "not valid YAML"),
    ],
)
def test_malformed_files_get_a_clean_error(server, tmp_path, text, message):
    (tmp_path / "events.yaml").write_text(text)
    for command in (("validate",), ("sync",), ("create", "1")):
        result = run(*command, ok=False)
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert message in result.output


@pytest.mark.parametrize(
    ("start", "end", "end_date", "message"),
    [
        ("19:00", "18:00", "2027-02-01", "before start_time on the same day"),
        ("18:00", "18:00", "2027-02-01", "starts and ends at"),
        ("18:00", "19:00", "2027-01-31", "end_date is before date"),
        ("18:00", "17:00", "2027-02-02", None),
    ],
)
def test_one_off_events_last_a_positive_time(start, end, end_date, message):
    report = validate_event({"title": {"fi": "A"}, "schedule": {
        "date": "2027-02-01", "start_time": start, "end_time": end, "end_date": end_date}})
    found = [e for e in report.errors if e.startswith("schedule")]
    assert found == [] if message is None else message in found[0]


def test_strict_validation_fails_on_warnings(new_events):
    replace(new_events, "    weekly:", '    exclude: ["2027-02-14"]\n    weekly:')
    assert run("validate").exit_code == 0
    assert run("validate", "--strict", ok=False).exit_code == 1
