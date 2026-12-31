"""
Tests for the exit statuses: 0 = done, 1 = something is left, 2 = something went wrong.
"""

import httpx2
import keyring
import pytest
from conftest import FakeServer, run
from keyring.backends.fail import Keyring as NoKeyring
from playwright.sync_api import Error as BrowserError
from test_workflow import NEW_EVENTS

from lahella_cli import login as login_module
from lahella_cli import options


def rename(path):
    path.write_text(path.read_text().replace("Alkeiskurssi\n", "Uusi nimi\n"))


def answering(monkeypatch, method, path, answer):
    """Make the server answer one kind of request in another way."""
    real_call = FakeServer.__call__

    def call(self, request):
        if (request.method, request.url.path) == (method, path):
            return answer()
        return real_call(self, request)

    monkeypatch.setattr(FakeServer, "__call__", call)


def no_connection():
    raise httpx2.ConnectError("no network")


def failure(status):
    return lambda: httpx2.Response(status, json={"message": "Out of order"})


def assert_refused(result, message="Error: "):
    assert result.exit_code == 2
    assert message in result.output
    assert isinstance(result.exception, SystemExit)  # and not a traceback


@pytest.fixture
def new_events(server, tmp_path):
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 fake picture")
    path = tmp_path / "new.yaml"
    path.write_text(NEW_EVENTS)
    return path


CREATE = ("create", "1", "--file", "new.yaml")


# --- 0 --------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    ["validate", "push", "push --dry-run", "pull", "delete --ended", "auth", "list", "logout",
     "options", "--help"],
)
def test_nothing_to_do(server, events, command):
    assert run(*command.split()).exit_code == 0


def test_everything_done(server, events):
    rename(events)
    assert run("push", "--yes").exit_code == 0
    server.db["1"]["traits"]["translations"]["fi"]["name"] = "Muu nimi"
    assert run("pull", "--yes").exit_code == 0
    assert run("delete", "1", "--unpublish", "--yes").exit_code == 0


# --- 1 --------------------------------------------------------------------


@pytest.mark.parametrize(
    "command, answer",
    [("push --dry-run", ""), ("push", "n\n"), ("push", ""), ("pull", "n\n"), ("pull", ""),
     ("delete 1 --unpublish", "n\n"), ("delete 1 --unpublish", "")],
)
def test_left_undone(server, events, command, answer):
    rename(events)
    result = run(*command.split(), ok=False, input=answer)
    assert result.exit_code == 1
    assert "Error" not in result.output
    assert not server.writes()


@pytest.mark.parametrize("answer", ["n\n", ""])
def test_not_created_twice(server, new_events, answer):
    server.db["1"]["traits"]["translations"]["fi"]["name"] = "Uusi kurssi"
    result = run(*CREATE, ok=False, input=answer)
    assert result.exit_code == 1
    assert "Aborted!" in result.output
    assert "push SELECTOR --id 1" in result.output, "how to use the existing activity"


def test_login_without_a_password(server):
    assert run("login", ok=False, input="").exit_code == 1


def test_validation_problems(server, new_events):
    command = ("validate", "--file", "new.yaml")
    new_events.write_text(NEW_EVENTS.replace("Lyhyesti", "a" * 151))
    assert run(*command).exit_code == 0
    assert run(*command, "--strict", ok=False).exit_code == 1
    new_events.write_text(NEW_EVENTS.replace("ht_urheilu", "ht_urheily"))
    assert run(*command, ok=False).exit_code == 1


# --- 2 --------------------------------------------------------------------


@pytest.mark.parametrize(
    "command, message",
    [
        ("validate --file missing.yaml", "Events file not found"),
        ("push --file broken.yaml", "is not valid YAML"),
        ("validate --file .", "Error: "),  # a folder
        ("validate 99", "out of range"),
        ("push nothing", "No event matches"),
        ("pull a", "is ambiguous"),
        ("push --id 1", "--id needs a SELECTOR"),
        ("create 1", "already exists on the server"),
        ("download -o events.yaml", "already exists"),
        ("download -o missing/new.yaml", "Error: "),
        ("download --id 999", "Could not get the listings"),
        ("delete 1 --file missing.yaml", "Events file not found"),
        ("delete 1", "it is in events.yaml"),
        ("delete", "Give either"),
        ("delete Alkeiskurssi", "is not a key"),
        ("push --nonsense", "--nonsense"),
        ("init", "refusing to overwrite"),
    ],
)
def test_refused(server, events, tmp_path, command, message):
    (tmp_path / "broken.yaml").write_text("events: [\n")
    assert_refused(run(*command.split(), ok=False), message)


@pytest.mark.parametrize(
    "command",
    ["auth", "list", "download", "push", "pull", "delete 1 --file empty.yaml",
     "create 1 --file new.yaml"],
)
@pytest.mark.parametrize(
    "problem, message",
    [
        ("no file", "auth.yaml not found"),
        ("broken file", "auth.yaml is not valid YAML"),
        ("no login", "Error: You are not logged in. Run `lahella login`."),
        ("no keychain", "Error: this system has no keychain"),
        ("no refresh", "Error: Please run `lahella login` to re-authenticate."),
    ],
)
def test_no_access(server, events, new_events, tmp_path, monkeypatch, command, problem, message):
    (tmp_path / "empty.yaml").write_text("events: []\n")
    match problem:
        case "no file":
            (tmp_path / "auth.yaml").unlink()
        case "broken file":
            (tmp_path / "auth.yaml").write_text("auth: {password: secret\n")
        case "no login":
            run("logout")
        case "no keychain":
            keyring.set_keyring(NoKeyring())
        case "no refresh":
            server.expired = True
            answering(monkeypatch, "POST", "/api/v1/auth/token", failure(401))
    result = run(*command.split(), ok=False)
    assert_refused(result, message)
    assert "secret" not in result.output


@pytest.mark.parametrize("answer", [no_connection, failure(500)])
@pytest.mark.parametrize("command", ["auth", "list", "download", "delete --ended"])
def test_server_out_of_order(server, monkeypatch, command, answer):
    answering(monkeypatch, "GET", "/v1/activities", answer)
    assert_refused(run(*command.split(), ok=False))


@pytest.mark.parametrize(
    "path, answer",
    [
        ("/v1/files", no_connection),
        ("/v1/files", failure(500)),
        ("/v1/activities", no_connection),
        ("/v1/activities", failure(500)),
        ("/v1/activities",
         lambda: httpx2.Response(200, json={"status": "Failure", "message": "Out of order"})),
        ("/v1/activities", lambda: httpx2.Response(200, text="<html>")),
        ("/v1/activities", lambda: httpx2.Response(200, json={})),
    ],
)
def test_failure_to_create(server, new_events, monkeypatch, path, answer):
    answering(monkeypatch, "POST", path, answer)
    assert_refused(run(*CREATE, ok=False))


@pytest.mark.parametrize(
    "damage", [lambda db: db["103"]["traits"].pop("theme", None), lambda db: db.pop("103")]
)
def test_created_but(server, new_events, monkeypatch, damage):
    real_call = FakeServer.__call__

    def call(request):
        response = real_call(server, request)
        if request.method == "POST" and request.url.path == "/v1/activities":
            damage(server.db)
        return response

    monkeypatch.setattr(FakeServer, "__call__", lambda _self, request: call(request))
    assert_refused(run(*CREATE, ok=False), "Error: The activity was created, but")


@pytest.mark.parametrize("command", ["push --yes", "pull --yes", "delete 1 --unpublish --yes"])
def test_failed_event(server, events, command):
    rename(events)
    server.db["1"]["group"] = "G2"
    assert_refused(run(*command.split(), ok=False), "belongs to group G2")


@pytest.mark.parametrize("command", ["options", "schema"])
def test_no_options(monkeypatch, command):
    monkeypatch.setattr(options, "_download", no_connection)
    assert_refused(run(command, ok=False), "Error: Could not fetch the options")


@pytest.mark.parametrize(
    "error, message",
    [
        (login_module.LoginFailedError("Login failed."), "Error: Login failed."),
        (BrowserError("Executable doesn't exist"), "Error: The browser failed: Executable"),
    ],
)
def test_failed_login(server, monkeypatch, error, message):
    def login(_email, _password):
        raise error

    monkeypatch.setattr(login_module, "login", login)
    assert_refused(run("login", ok=False, input="secret\n"), message)
