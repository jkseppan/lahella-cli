"""
The user's login: where it is kept, and how it is renewed.

The access token expires quickly. A session therefore starts by trying it out,
and if necessary gets a new one with the refresh token.
"""

import sys
from collections.abc import Callable
from pathlib import Path

import httpx2
from filelock import FileLock
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from . import __version__, credentials
from .credentials import CredentialError
from .errors import CommandError
from .yaml_file import load_round_trip, save_round_trip


AUTH_FILE = Path.cwd() / "auth.yaml"
AUTH_LOCK_FILE = AUTH_FILE.with_suffix(".yaml.lock")
BASE_URL = "https://hallinta.lahella.fi"


def load_auth_config() -> dict:
    """Load auth configuration from auth.yaml; the login itself is usually in the keychain."""
    if not AUTH_FILE.exists():
        raise CommandError(f"{AUTH_FILE} not found")

    yaml = YAML()
    try:
        with open(AUTH_FILE, encoding="utf-8") as f:
            config = yaml.load(f)
    except YAMLError:  # its message would show a part of the file, maybe the password
        raise CommandError(f"{AUTH_FILE} is not valid YAML") from None
    return (config or {}).get("auth") or {}


def uses_file(auth: dict) -> bool:
    """Whether the user has chosen to keep the login in auth.yaml."""
    return auth.get("storage") == "file"


def _secret_name(auth: dict, kind: str) -> str:
    email = str(auth.get("email") or "").strip()
    if not email:
        raise CredentialError("auth.yaml has no email")
    return f"{email} {kind}"


def load_login(auth: dict, kind: str) -> str | None:
    """
    Get the "cookies" or the "password".

    What is in auth.yaml comes first: it is there because the user wants so, or
    has just put it there, or because lahella-cli 0.1 kept it there.
    """
    if auth.get(kind) or uses_file(auth):
        return auth.get(kind) or None
    return credentials.load(_secret_name(auth, kind))


def _edit_auth_file(edit: Callable[[dict], object]) -> None:
    """Change auth.yaml, letting only one process in at a time."""
    with FileLock(AUTH_LOCK_FILE, timeout=10):
        yaml, config = load_round_trip(AUTH_FILE)
        edit(config["auth"])
        save_round_trip(yaml, config, AUTH_FILE, private=True)


def save_login(cookies: dict, *, in_file: bool = False) -> None:
    """
    Save the cookies in the keychain, and move there also what is in auth.yaml.

    Raises CredentialError, and leaves auth.yaml alone, if that is not possible.
    """
    auth = load_auth_config()
    text = cookies_to_string(cookies)
    if in_file or uses_file(auth):
        _edit_auth_file(lambda auth: auth.update(storage="file", cookies=text))
        return

    credentials.save(_secret_name(auth, "cookies"), text)
    if auth.get("password"):
        save_password(auth, str(auth["password"]))
    if auth.get("cookies") or auth.get("password"):
        _edit_auth_file(_clear)
        print("Moved your login from auth.yaml to the system keychain", file=sys.stderr)


def save_password(auth: dict, password: str) -> None:
    credentials.save(_secret_name(auth, "password"), password)


def _clear(auth: dict) -> bool:
    found = [bool(auth.pop(key, None)) for key in ("cookies", "password", "storage")]
    return any(found)


def forget_login() -> bool:
    """Remove the login from this computer; returns whether there was one."""
    auth = load_auth_config()
    in_file = any(auth.get(k) for k in ("cookies", "password", "storage"))
    if in_file:
        _edit_auth_file(_clear)
    try:
        found = [
            credentials.delete(_secret_name(auth, kind)) for kind in ("cookies", "password")
        ]
    except CredentialError:
        if uses_file(auth):  # probably because there is no keychain
            return True
        raise
    return in_file or any(found)


def _save_or_warn(cookies: dict, auth: dict) -> None:
    """Save cookies that work, without disturbing the command that is using them."""
    try:
        save_login(cookies)
    except CredentialError as e:
        if auth.get("cookies"):
            # They are in the file already, so this makes nothing worse.
            _edit_auth_file(lambda auth: auth.update(cookies=cookies_to_string(cookies)))
            print(
                f"warning: your login is still in auth.yaml: {e}. "
                "To keep it there, run `lahella login --insecure-storage`.",
                file=sys.stderr,
            )
        else:
            print(f"warning: you may have to log in again next time: {e}", file=sys.stderr)


def parse_cookies(cookie_string: str) -> dict:
    """Parse cookie string into dict."""
    cookies = {}
    if cookie_string:
        for item in cookie_string.split(";"):
            item = item.strip()
            if "=" in item:
                key, value = item.split("=", 1)
                cookies[key.strip()] = value.strip()
    return cookies


def cookies_to_string(cookies: dict) -> str:
    """Convert cookies dict back to string format."""
    return ";".join(f"{k}={v}" for k, v in cookies.items())


def try_refresh_token(session: httpx2.Client) -> dict | None:
    """
    Attempt to refresh the auth token using the refresh token.
    Returns the new cookies if successful, None otherwise.
    """
    url = f"{BASE_URL}/api/v1/auth/token"

    try:
        response = session.post(
            url,
            json={"grant_type": "refresh_token"},
            headers={
                "Content-Type": "application/json",
                "Origin": BASE_URL,
                "Referer": f"{BASE_URL}/login",
            }
        )

        if response.status_code == 200:
            result = response.json()
            if result.get("status") == "Success":
                print("Token refreshed successfully", file=sys.stderr)

                updated_cookies = {}
                for cookie in session.cookies.jar:
                    if any(x in cookie.name for x in ["AUTH_TOKEN", "REFRESH_TOKEN", "EXP_"]):
                        updated_cookies[cookie.name] = cookie.value

                return updated_cookies

        print(f"Token refresh failed: {response.status_code}", file=sys.stderr)
        return None

    except Exception as e:
        print(f"Error refreshing token: {e}", file=sys.stderr)
        return None


def get_authenticated_session(auto_refresh: bool = True) -> httpx2.Client:
    """
    Open a session with the user's cookies, or raise CommandError.

    Without auto_refresh the cookies are not tried out.
    """
    auth_config = load_auth_config()
    try:
        saved = load_login(auth_config, "cookies")
    except CredentialError as e:
        raise CommandError(str(e)) from e
    if not saved:
        raise CommandError("You are not logged in. Run `lahella login`.")
    cookies = parse_cookies(saved)

    session = httpx2.Client(timeout=60.0)
    session.cookies.update(cookies)
    session.headers.update({
        "User-Agent": f"lahella-cli/{__version__} (+https://github.com/jkseppan/lahella-cli)",
        "Origin": BASE_URL,
    })

    if auto_refresh:
        test_url = f"{BASE_URL}/v1/activities"
        try:
            response = session.get(test_url, params={"limit": 1})

        except httpx2.HTTPError as e:
            print(f"Warning: Could not test authentication: {e}", file=sys.stderr)
            return session

        if response.status_code == 401:
            print("Auth token expired, attempting refresh...", file=sys.stderr)
            new_cookies = try_refresh_token(session)
            if not new_cookies:
                raise CommandError("Please run `lahella login` to re-authenticate.")
            session.cookies.clear()
            session.cookies.update(new_cookies)
            _save_or_warn(new_cookies, auth_config)
        elif response.status_code == 200 and not uses_file(auth_config) and (
            auth_config.get("cookies") or auth_config.get("password")
        ):
            _save_or_warn(cookies, auth_config)

    return session
