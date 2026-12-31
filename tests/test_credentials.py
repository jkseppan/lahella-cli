"""Tests for keeping the login in the keychain and out of auth.yaml."""

import os
import stat
import threading

import keyring
import pytest
from click.testing import CliRunner
from conftest import run
from keyring.backends.fail import Keyring as NoKeyring

from lahella_cli import auth_helper, credentials
from lahella_cli import login as login_module
from lahella_cli.cli import cli

COOKIES = "a@example.com cookies"
PASSWORD = "a@example.com password"
NEW = {"AUTH_TOKEN_x": "new", "REFRESH_TOKEN_x": "r=="}
NEW_TEXT = "AUTH_TOKEN_x=new;REFRESH_TOKEN_x=r=="


@pytest.fixture
def auth(server, tmp_path):
    return tmp_path / "auth.yaml"


@pytest.fixture
def browser(monkeypatch):
    """Replaces the headless browser; returns the attempts to log in."""
    attempts = []

    def login(email, password):
        attempts.append((email, password))
        if password == "wrong":
            raise login_module.LoginFailedError("Login failed.")
        return dict(NEW)

    monkeypatch.setattr(login_module, "login", login)
    return attempts


def no_keychain():
    keyring.set_keyring(NoKeyring())


def break_keychain(monkeypatch, name):
    def fail(*_args):
        raise keyring.errors.KeyringLocked("denied")

    monkeypatch.setattr(type(keyring.get_keyring()), name, fail)


# --- login and logout -----------------------------------------------------


@pytest.mark.parametrize("answer, saved", [("y\n", True), ("n\n", False), ("", False)])
def test_login_saves_in_the_keychain(auth, keychain, browser, answer, saved):
    before = auth.read_text()
    result = run("login", input="secret\n" + answer)
    assert browser == [("a@example.com", "secret")]
    assert "secret" not in result.output
    assert keychain.pop(COOKIES) == NEW_TEXT
    assert keychain == ({PASSWORD: "secret"} if saved else {})
    assert auth.read_text() == before


def test_saved_password_is_used(auth, keychain, browser):
    keychain[PASSWORD] = "saved"
    run("login")
    assert browser == [("a@example.com", "saved")]


def test_changed_password(auth, keychain, browser):
    keychain[PASSWORD] = "wrong"
    before = dict(keychain)
    assert "run `lahella logout` first" in run("login", ok=False).output
    assert keychain == before
    assert "Logged out." in run("logout").output
    assert keychain == {}
    run("login", input="right\n")
    assert browser[-1] == ("a@example.com", "right")


def test_login_without_a_keychain(auth, browser):
    no_keychain()
    before = auth.read_text()
    result = run("login", ok=False, input="secret\n")
    assert "no keychain" in result.output
    assert "--insecure-storage" in result.output
    assert not browser
    assert auth.read_text() == before


def test_insecure_storage(auth, keychain, browser, server):
    no_keychain()
    run("login", "--insecure-storage", input="secret\n")
    assert NEW_TEXT in auth.read_text()
    assert "secret" not in auth.read_text()
    if os.name == "posix":
        assert stat.S_IMODE(auth.stat().st_mode) == 0o600
    run("list")
    server.expired = True
    assert "warning" not in run("list").output
    assert "AUTH_TOKEN=new" in auth.read_text()
    run("login", input="secret\n")  # the choice is remembered
    assert NEW_TEXT in auth.read_text()
    assert "Logged out." in run("logout").output
    assert auth.read_text() == "auth:\n  email: a@example.com\n  group_id: G1\n"
    assert "no keychain" in run("list", ok=False).output


def test_not_logged_in(auth, keychain, server):
    keychain.clear()
    assert "Run `lahella login`" in run("list", ok=False).output
    assert "were not logged in" in run("logout").output
    assert not server.requests


def test_failure_to_save(auth, keychain, browser, monkeypatch):
    before = auth.read_text()
    break_keychain(monkeypatch, "set_password")
    result = run("login", ok=False, input="secret\n")
    assert result.exit_code == 2
    assert "denied" in result.output
    assert auth.read_text() == before


def test_init_asks_for_no_password(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli, ["init"], input="b@example.com\n12\n")
    assert result.exit_code == 0, result.output
    assert "assword" not in result.output
    assert (tmp_path / "auth.yaml").read_text() == (
        "auth:\n  email: b@example.com\n  group_id: '12'\n"
    )


# --- using the login ------------------------------------------------------


def test_refreshed_cookies_go_to_the_keychain(auth, keychain, server):
    before = auth.read_text()
    server.expired = True
    run("list")
    assert keychain == {COOKIES: "AUTH_TOKEN=new"}
    assert auth.read_text() == before


@pytest.mark.parametrize("expired", [False, True])
def test_old_auth_file_is_cleaned(auth, keychain, server, expired):
    keychain[COOKIES] = "AUTH_TOKEN=older"
    auth.write_text(
        "# Mine\nauth:\n  email: a@example.com  # me\n  password: secret\n"
        "  group_id: G1\n  cookies: AUTH_TOKEN=x\n"
    )
    server.expired = expired
    assert "Moved your login" in run("list").stderr
    assert keychain == {COOKIES: f"AUTH_TOKEN={'new' if expired else 'x'}", PASSWORD: "secret"}
    assert auth.read_text() == (
        "# Mine\nauth:\n  email: a@example.com  # me\n  group_id: G1\n"
    )
    assert "Moved" not in run("list").output


@pytest.mark.parametrize("expired", [False, True])
def test_old_auth_file_without_a_keychain(auth, server, expired):
    no_keychain()
    auth.write_text(auth.read_text() + "  cookies: AUTH_TOKEN=x\n")
    server.expired = expired
    assert "still in auth.yaml" in run("list").stderr
    assert f"AUTH_TOKEN={'new' if expired else 'x'}" in auth.read_text()


def test_refresh_that_cannot_be_saved(auth, server, monkeypatch):
    before = auth.read_text()
    break_keychain(monkeypatch, "set_password")
    server.expired = True
    assert "may have to log in again" in run("list").stderr
    assert auth.read_text() == before


def test_denied_access(auth, server, monkeypatch):
    break_keychain(monkeypatch, "get_password")
    result = run("list", ok=False)
    assert result.exit_code == 2
    assert "denied" in result.output
    assert not server.requests


# --- the keychain itself --------------------------------------------------


def check_storage():
    text = "AUTH_TOKEN=" + "ä1.x" * 1000
    assert credentials.load("t cookies") is None
    assert not credentials.delete("t cookies")
    for secret in ("short", text, text[:2500], "short again"):
        credentials.save("t cookies", secret)
        assert credentials.load("t cookies") == secret
    credentials.save("t password", "p")
    assert credentials.delete("t cookies")
    assert credentials.load("t cookies") is None
    assert credentials.load("t password") == "p"
    assert credentials.delete("t password")


@pytest.mark.parametrize("length", [None, 1200])
def test_storage(monkeypatch, keychain, length):
    monkeypatch.setattr(credentials, "MAX_LENGTH", length)
    check_storage()
    assert keychain == {}


@pytest.mark.skipif("LAHELLA_TEST_KEYCHAIN" not in os.environ, reason="uses the real keychain")
def test_storage_in_the_real_keychain(monkeypatch):
    monkeypatch.setattr(credentials, "SERVICE", "lahella-cli-test")
    keyring.core.init_backend()
    print(keyring.get_keyring())
    credentials.check_keychain()
    check_storage()


def test_concurrent_saving(auth, keychain, monkeypatch):
    auth.write_text(auth.read_text() + "  storage: file\n")
    errors = []

    def save(i):
        try:
            auth_helper.save_login({"AUTH_TOKEN": str(i)})
            credentials.save("t", str(i))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=save, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    assert auth_helper.load_auth_config()["cookies"].startswith("AUTH_TOKEN=")
    assert credentials.load("t") in set("01234")
