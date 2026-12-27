#!/usr/bin/env python3
"""
Show diff between local YAML events and server state, and optionally apply changes.

Library functions backing the ``lahella sync`` subcommand.
"""

import httpx

from .create_course import update_activity
from .update_payload import build_update_payload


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
