#!/usr/bin/env python3
"""
Create a course listing on lahella.fi using their API.

Library functions backing the ``lahella create`` subcommand. The user must be
authenticated (run ``lahella login``) so that auth cookies are in auth.yaml.
"""

import mimetypes
import sys
from pathlib import Path

import httpx2


BASE_URL = "https://hallinta.lahella.fi"


def upload_image_for_course(session: httpx2.Client, auth: dict, image_path: Path) -> str:
    """Upload an image and return the file ID.

    Raises:
        FileNotFoundError: If image_path does not exist.
        httpx2.HTTPStatusError: If the upload fails.
    """
    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    group_id = auth["group_id"]
    url = f"{BASE_URL}/v1/files"
    params = {
        "group": group_id,
        "cacheControl": "public, max-age=3600, s-maxage=3600",
    }

    mime_type = mimetypes.guess_type(image_path)[0] or "image/jpeg"

    with open(image_path, "rb") as f:
        files = {"file": (image_path.name, f, mime_type)}
        response = session.post(url, params=params, files=files)

    response.raise_for_status()
    result = response.json()
    print(f"Uploaded {image_path} as {result.get('_key', 'unknown')}", file=sys.stderr)
    return result["_key"]


class ServerRefusedError(Exception):
    """The server did not accept a request."""


def _checked(response: httpx2.Response, action: str) -> dict:
    """Return the response body, or raise if the server reports a problem.

    Like the website, also look for a failure reported in the body: the API
    can answer with {"kind": "Status", "status": "Failure"}.
    """
    if response.status_code != 200:
        print(f"Error {action} activity: {response.status_code}", file=sys.stderr)
        print(response.text, file=sys.stderr)
        response.raise_for_status()
    result = response.json()
    if result.get("status") in ("Failure", "Timeout"):
        raise ServerRefusedError(result.get("message") or result["status"])
    return result


def create_activity(session: httpx2.Client, payload: dict) -> dict:
    """Create the activity via API."""
    response = session.post(f"{BASE_URL}/v1/activities", json=payload)
    return _checked(response, "creating")


def update_activity(session: httpx2.Client, activity_id: str, payload: dict) -> dict:
    """Update an existing activity via API."""
    response = session.put(f"{BASE_URL}/v1/activities/{activity_id}", json=payload)
    return _checked(response, "updating")
