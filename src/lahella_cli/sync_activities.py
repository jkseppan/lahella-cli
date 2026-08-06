#!/usr/bin/env python3
"""
Show diff between local YAML events and server state, and optionally apply changes.

Library functions backing the ``lahella sync`` subcommand.
"""

import sys
from pathlib import Path

from ruamel.yaml import YAML

import httpx

from .create_course import update_activity
from .field_mapping import normalize_text
from .update_payload import build_update_payload


EVENTS_FILE = Path("events.yaml")


def load_local_events(events_file: Path = EVENTS_FILE) -> list[dict]:
    """Load events from local YAML file."""
    if not events_file.exists():
        print(f"Events file not found: {events_file}", file=sys.stderr)
        sys.exit(1)

    yaml = YAML()
    with open(events_file) as f:
        config = yaml.load(f)

    events = config.get("events", [])
    return [dict(e) for e in events]


def find_local_by_key(events: list[dict], key: str) -> dict | None:
    """Find a local event by its _key."""
    for event in events:
        if event.get("_key") == key:
            return event
    return None


def find_local_by_title(events: list[dict], title: str) -> dict | None:
    """Find a local event by title (partial match, case-insensitive)."""
    title_lower = normalize_text(title)
    for event in events:
        event_title = event.get("title", {})
        fi_title = normalize_text(event_title.get("fi", ""))
        en_title = normalize_text(event_title.get("en", ""))
        if title_lower in fi_title or title_lower in en_title:
            return event
    return None


def find_server_by_title(
    activities: list[dict], title: str
) -> dict | None:
    """Find a server activity by title (partial match)."""
    title_lower = normalize_text(title)
    for activity in activities:
        traits = activity.get("traits", {})
        translations = traits.get("translations", {})
        fi_name = normalize_text(translations.get("fi", {}).get("name", ""))
        en_name = normalize_text(translations.get("en", {}).get("name", ""))
        if title_lower in fi_name or title_lower in en_name:
            return activity
    return None


def apply_update(
    session: httpx.Client,
    local: dict,
    server_activity: dict,
    group_id: str,
) -> dict:
    """
    Apply local changes to server.

    Args:
        session: Authenticated HTTP client
        local: Local event dict from YAML
        server_activity: Current server activity (raw API format)
        group_id: Group ID for the payload

    Returns:
        API response from update
    """
    activity_id = local.get("_key") or server_activity.get("_key")
    if not activity_id:
        raise ValueError("No activity ID found in local or server data")

    payload = build_update_payload(local, server_activity, group_id)
    return update_activity(session, activity_id, payload)
