#!/usr/bin/env python3
"""
Push one local event to the server and check that the server kept it.

Library functions backing the ``lahella sync`` subcommand.
"""

import httpx

from .create_course import update_activity
from .download_activities import fetch_activity_by_id
from .update_payload import UpdatePlan, missing_after_update, plan_update


def apply_update(
    session: httpx.Client,
    local: dict,
    server_activity: dict,
    group_id: str,
    new_photo_id: str | None = None,
) -> dict:
    """
    Apply local changes to server.

    Args:
        session: Authenticated HTTP client
        local: Local event dict from YAML
        server_activity: Current server activity (raw API format)
        group_id: Group ID for the payload
        new_photo_id: ID of a newly uploaded picture, if any

    Returns:
        API response from update
    """
    activity_id = server_activity.get("_key")
    if not activity_id:
        raise ValueError("No activity ID found in server data")

    plan = plan_update(local, server_activity, group_id, new_photo_id)
    return update_activity(session, activity_id, plan.payload)


def verify_update(
    session: httpx.Client,
    local: dict,
    sent: dict,
    activity_id: str,
    group_id: str,
    new_photo_id: str | None = None,
) -> tuple[UpdatePlan, list[str]]:
    """
    Fetch the activity again after an update.

    Returns the plan for a further update (its diffs should be empty) and the
    fields that were sent but are now missing from the server.
    """
    after = fetch_activity_by_id(session, activity_id)
    plan = plan_update(local, after, group_id, new_photo_id)
    return plan, missing_after_update(sent, after)
