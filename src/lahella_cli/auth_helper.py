#!/usr/bin/env python3
"""
Shared authentication helper for lahella.fi automation.

Handles token refresh and session management.
"""

import sys
from pathlib import Path

import httpx2
from filelock import FileLock
from ruamel.yaml import YAML

from . import __version__
from .yaml_file import load_round_trip, save_round_trip


AUTH_FILE = Path.cwd() / "auth.yaml"
AUTH_LOCK_FILE = AUTH_FILE.with_suffix(".yaml.lock")
BASE_URL = "https://hallinta.lahella.fi"


def load_auth_config() -> dict:
    """Load auth configuration from auth.yaml."""
    if not AUTH_FILE.exists():
        print(f"Error: {AUTH_FILE} not found", file=sys.stderr)
        sys.exit(1)

    yaml = YAML()
    with open(AUTH_FILE) as f:
        config = yaml.load(f)

    auth = config.get("auth", {})
    if not auth.get("cookies"):
        print("Error: No cookies found in auth.yaml", file=sys.stderr)
        print("Run `lahella login` first to authenticate.", file=sys.stderr)
        sys.exit(1)

    return auth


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


def update_cookies_in_file(cookies: dict) -> None:
    """Update the cookies in auth.yaml.

    Uses file locking to prevent race conditions when multiple processes
    try to update the file concurrently.
    """
    with FileLock(AUTH_LOCK_FILE, timeout=10):
        yaml, config = load_round_trip(AUTH_FILE)
        config["auth"]["cookies"] = cookies_to_string(cookies)
        save_round_trip(yaml, config, AUTH_FILE, private=True)

    print("Updated cookies in auth.yaml", file=sys.stderr)


def try_refresh_token(session: httpx2.Client) -> bool:
    """
    Attempt to refresh the auth token using the refresh token.
    Returns True if successful, False otherwise.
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

                if updated_cookies:
                    update_cookies_in_file(updated_cookies)

                return True

        print(f"Token refresh failed: {response.status_code}", file=sys.stderr)
        return False

    except Exception as e:
        print(f"Error refreshing token: {e}", file=sys.stderr)
        return False


def get_authenticated_session(auto_refresh: bool = True) -> httpx2.Client:
    """
    Get an authenticated httpx2.Client session.

    Args:
        auto_refresh: If True, will attempt to refresh token if auth fails

    Returns:
        Authenticated httpx2.Client session
    """
    auth_config = load_auth_config()
    cookies = parse_cookies(auth_config["cookies"])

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

            if response.status_code == 401:
                print("Auth token expired, attempting refresh...", file=sys.stderr)
                if try_refresh_token(session):
                    auth_config = load_auth_config()
                    cookies = parse_cookies(auth_config["cookies"])
                    session.cookies.clear()
                    session.cookies.update(cookies)
                else:
                    print("Please run `lahella login` to re-authenticate.", file=sys.stderr)
                    sys.exit(1)
        except Exception as e:
            print(f"Warning: Could not test authentication: {e}", file=sys.stderr)

    return session
