#!/usr/bin/env python3
"""
Create a course listing on lahella.fi using their API.

Library functions backing the ``lahella create`` subcommand. The user must be
authenticated (run ``lahella login``) so that auth cookies are in auth.yaml.
"""

import mimetypes
from pathlib import Path

import httpx


BASE_URL = "https://hallinta.lahella.fi"


def upload_image_for_course(session: httpx.Client, auth: dict, image_path: Path) -> str:
    """Upload an image and return the file ID.

    Raises:
        FileNotFoundError: If image_path does not exist.
        httpx.HTTPStatusError: If the upload fails.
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
    print(f"Uploaded image: {result.get('_key', 'unknown')}")
    return result["_key"]


def create_activity(session: httpx.Client, payload: dict) -> dict:
    """Create the activity via API."""
    url = f"{BASE_URL}/v1/activities"
    headers = {"Content-Type": "application/json"}

    response = session.post(url, json=payload, headers=headers)

    if response.status_code != 200:
        print(f"Error creating activity: {response.status_code}")
        print(response.text)
        response.raise_for_status()

    return response.json()


def update_activity(session: httpx.Client, activity_id: str, payload: dict) -> dict:
    """Update an existing activity via API."""
    url = f"{BASE_URL}/v1/activities/{activity_id}"
    headers = {"Content-Type": "application/json"}

    response = session.put(url, json=payload, headers=headers)

    if response.status_code != 200:
        print(f"Error updating activity: {response.status_code}")
        print(response.text)
        response.raise_for_status()

    return response.json()
