"""Shared fixtures: no test may depend on Lähellä.fi or on the user's own files."""

import copy
import json

import httpx2
import keyring
import pytest
from click.testing import CliRunner

from keyring.backend import KeyringBackend
from lahella_cli import auth_helper, credentials, options
from lahella_cli.cli import cli
from lahella_cli.field_mapping import date_to_timestamp


def _values(*codes):
    return [{"value": code, "label": f"Label of {code}"} for code in codes]


METADATA = {
    "options": {
        "hobbyTheme": _values("ht_urheilu", "ht_hyvinvointi", "ht_kulttuuri"),
        "supportTheme": _values("tt_asuminen"),
        "voluntaryTheme": _values("vt_ensiapu"),
        "hobbyFormat": _values("hm_ryhmat", "hm_harrastukset"),
        "supportFormat": _values("tm_vertaistuki"),
        "voluntaryFormat": _values("vm_vertaistuki"),
        "locale": _values("fisl", "fi-FI", "sv", "en", "se-SE"),
        "accessibility": _values("ac_unknow", "ac_parking"),
        "gender": _values("gender", "male", "female", "other"),
        "country": [{"country": "FI", "label": "Suomi"}],
        "state": [{"country": "FI", "state": "Uusimaa", "label": "Uusimaa"}],
        "city": [
            {"country": "FI", "state": "Uusimaa", "city": city, "label": city}
            for city in ("Helsinki", "Espoo", "Vantaa")
        ],
    }
}


@pytest.fixture(autouse=True)
def options_cache(tmp_path_factory, monkeypatch):
    """Serve a few options instead of the real ones; returns the cache file."""
    path = tmp_path_factory.mktemp("cache") / "lahella-cli" / "options.json"
    monkeypatch.setattr(options, "CACHE_FILE", path)
    monkeypatch.setattr(options, "_download", lambda: METADATA)
    return path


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
        self.ignore_deletes = False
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
        if key not in self.db:
            return httpx2.Response(404, json={"status": "Failure", "message": "Not found"})
        if method == "DELETE":
            activity = self.db[key] if self.ignore_deletes else self.db.pop(key)
            return httpx2.Response(200, json=activity)
        if method == "PUT" and not self.ignore_updates:
            old = self.db[key]
            self.db[key] = {**json.loads(body), "_key": key, "_id": old["_id"],
                            "_rev": old["_rev"] + "+"}
        response = httpx2.Response(200, json=copy.deepcopy(self.db[key]))
        if self.after_get and method == "GET":
            self.after_get(self)
        return response

    def writes(self):
        return [r for r in self.requests if r[0] in ("PUT", "POST", "DELETE")]


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.entries = {}

    def get_password(self, service, username):
        return self.entries.get(username)

    def set_password(self, service, username, password):
        self.entries[username] = password

    def delete_password(self, service, username):
        del self.entries[username]


@pytest.fixture(autouse=True)
def keychain(tmp_path_factory, monkeypatch):
    """Protects the real keychain from the tests; returns the entries of a fake one."""
    monkeypatch.setattr(credentials, "LOCK_FILE", tmp_path_factory.mktemp("lock") / "lock")
    real = keyring.get_keyring()
    fake = MemoryKeyring()
    keyring.set_keyring(fake)
    yield fake.entries
    keyring.set_keyring(real)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    auth = tmp_path / "auth.yaml"
    auth.write_text("auth:\n  email: a@example.com\n  group_id: G1\n")
    keyring.set_password(credentials.SERVICE, "a@example.com cookies", "AUTH_TOKEN=x")
    monkeypatch.setattr(auth_helper, "AUTH_FILE", auth)
    monkeypatch.setattr(auth_helper, "AUTH_LOCK_FILE", tmp_path / "auth.yaml.lock")
    fake = FakeServer()
    real = httpx2.Client
    monkeypatch.setattr(
        httpx2, "Client", lambda **kw: real(transport=httpx2.MockTransport(fake), **kw)
    )
    return fake


def run(*args, ok=True, **kwargs):
    result = CliRunner().invoke(cli, args, **kwargs)
    if ok:
        assert result.exit_code == 0, result.output
    return result


@pytest.fixture
def events(server, tmp_path):
    """events.yaml as downloaded; returns the path."""
    run("download", "-o", "events.yaml")
    server.requests.clear()
    return tmp_path / "events.yaml"
