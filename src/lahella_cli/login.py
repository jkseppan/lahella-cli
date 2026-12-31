"""Getting the cookies by filling in the website's login form in a headless browser."""

import time

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from .auth_helper import parse_cookies

__all__ = ["BrowserError", "LoginFailedError", "login"]

LOGIN_URL = "https://hallinta.lahella.fi/login"


class LoginFailedError(Exception):
    pass


def login(email: str, password: str) -> dict:
    """Perform login and return the cookies."""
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
        except Exception as e:
            browser.close()
            raise LoginFailedError(
                "Login failed. Check the email and the password; "
                "it may also be that the website showed a CAPTCHA."
            ) from e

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

        if not cookie_parts:
            raise LoginFailedError("No auth cookies found, so the login may have failed.")
        return parse_cookies(";".join(cookie_parts))
