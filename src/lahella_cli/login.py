#!/usr/bin/env python3
"""
Automate login to hallinta.lahella.fi and update auth.yaml with fresh cookies.

Used by the ``lahella login`` subcommand.
"""

import sys
import time
from pathlib import Path

from ruamel.yaml import YAML
from playwright.sync_api import sync_playwright


AUTH_FILE = Path.cwd() / "auth.yaml"
LOGIN_URL = "https://hallinta.lahella.fi/login"


def load_credentials() -> tuple[str | None, str | None]:
    """Load email and password from auth.yaml.

    Returns (email, password); either may be None if not set in the file.
    The password is optional here: ``lahella login`` prompts for it when
    missing so it never has to be stored on disk.
    """
    yaml = YAML()
    with open(AUTH_FILE) as f:
        config = yaml.load(f)
    auth = config.get("auth", {})
    return auth.get("email"), auth.get("password")


def update_cookies(cookies: str) -> None:
    """Update the cookies in auth.yaml."""
    yaml = YAML()
    yaml.preserve_quotes = True
    with open(AUTH_FILE) as f:
        config = yaml.load(f)

    config["auth"]["cookies"] = cookies

    with open(AUTH_FILE, "w") as f:
        yaml.dump(config, f)

    print(f"Updated {AUTH_FILE}")


def login(email: str, password: str) -> None:
    """Perform login and extract cookies, writing them to auth.yaml."""
    print(f"Logging in as {email}...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()

        page.goto(LOGIN_URL)
        page.wait_for_load_state("networkidle")

        page.fill('input[name="username"]', email)
        page.fill('input[name="password"]', password)
        page.click('button[type="submit"]')

        try:
            page.wait_for_url(lambda url: "login" not in url, timeout=30000)
            print("Login successful!")
        except Exception:
            print("Login failed - check credentials or CAPTCHA might have triggered")
            browser.close()
            sys.exit(1)

        # Allow time for tokens to be stored
        time.sleep(1)

        cookies = context.cookies()

        cookie_parts = []
        for cookie in cookies:
            name = cookie["name"]
            if "AUTH_TOKEN" in name or "REFRESH_TOKEN" in name or "EXP_" in name:
                cookie_parts.append(f"{name}={cookie['value']}")

        if not cookie_parts:
            # Tokens may be in localStorage instead of cookies
            storage = page.evaluate("() => Object.entries(localStorage)")
            for key, value in storage:
                if "AUTH_TOKEN" in key or "REFRESH_TOKEN" in key or "EXP_" in key:
                    cookie_parts.append(f"{key}={value}")

        browser.close()

        if cookie_parts:
            cookie_str = ";".join(cookie_parts)
            update_cookies(cookie_str)
            print("Cookies extracted and saved!")
        else:
            print("Warning: No auth cookies found. Login may have failed.")
            sys.exit(1)
