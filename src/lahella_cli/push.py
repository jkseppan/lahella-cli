"""
Sending an update safely.

The API replaces the whole activity without asking whether somebody else has
edited it, and may drop or change what it is sent. So the activity is fetched
once more just before an update, and again afterwards.
"""

import time

import httpx2

from .create_course import update_activity
from .download_activities import fetch_activity_by_id
from .update_payload import UpdatePlan, problems_after_sending

# How long the website considers an activity to be in use after opening it.
LOCK_MS = 10 * 60 * 1000


class ChangedMeanwhileError(Exception):
    """The activity was edited, or opened for editing, after the update was planned."""


def fetch_own_activity(session: httpx2.Client, activity_id: str, group_id: str) -> dict:
    """Fetch an activity, making sure that it belongs to the right organisation."""
    activity = fetch_activity_by_id(session, activity_id)
    owner = activity.get("group")
    if str(owner) != str(group_id):
        raise ValueError(
            f"the activity belongs to group {owner or '(unknown)'}, "
            f"but auth.yaml is for group {group_id}"
        )
    return activity


def is_open_on_website(activity: dict) -> bool:
    return time.time() * 1000 - (activity.get("lockedAt") or 0) < LOCK_MS


def _revision(activity: dict) -> object:
    """What must not change between planning and sending."""
    return activity.get("_rev") or {
        k: v for k, v in activity.items() if k not in ("lockedAt", "lockedBy")
    }


def check_unchanged(session: httpx2.Client, activity: dict, group_id: str) -> None:
    """
    Raise ChangedMeanwhileError if an activity is not what it was when fetched.

    The API has no conditional updates, so call this as late as possible.
    """
    latest = fetch_own_activity(session, activity["_key"], group_id)
    newly_opened = is_open_on_website(latest) and not is_open_on_website(activity)
    if newly_opened or _revision(latest) != _revision(activity):
        raise ChangedMeanwhileError


def apply_plan(
    session: httpx2.Client, plan: UpdatePlan, server_activity: dict, group_id: str
) -> dict:
    """
    Send exactly the payload in the plan, unless the activity has changed.

    Call this only after everything else, such as uploads, is done.
    """
    check_unchanged(session, server_activity, group_id)
    return update_activity(session, server_activity["_key"], plan.payload)


def check_result(
    session: httpx2.Client, sent: dict, before: dict, activity_id: str, group_id: str
) -> list[str]:
    """Fetch the activity again and list what differs from what was sent."""
    after = fetch_own_activity(session, activity_id, group_id)
    return problems_after_sending(sent, after, before)
