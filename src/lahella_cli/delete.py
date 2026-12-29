"""
Removing activities from the server, or from public view.

Library functions backing the ``lahella delete`` subcommand.
"""

import json
from datetime import date
from pathlib import Path

import httpx2

from .auth_helper import BASE_URL
from .create_course import checked, update_activity
from .download_activities import last_date
from .push import check_unchanged
from .update_payload import SERVER_ONLY_KEYS
from .yaml_file import write_atomic


def has_ended(activity: dict, today: date) -> bool:
    """Whether every session at every place is in the past."""
    last = last_date(activity)
    return last is not None and last < today


def save_copy(activity: dict, folder: Path) -> Path:
    """Write down everything that the server has about an activity."""
    folder.mkdir(exist_ok=True)
    path = folder / f"{activity['_key']}.json"
    write_atomic(path, json.dumps(activity, indent=2, ensure_ascii=False) + "\n")
    return path


def delete_activity(session: httpx2.Client, activity: dict, group_id: str) -> None:
    """Delete an activity, unless it has changed since it was fetched."""
    check_unchanged(session, activity, group_id)
    checked(session.delete(f"{BASE_URL}/v1/activities/{activity['_key']}"), "deleting")


def unpublish_activity(session: httpx2.Client, activity: dict, group_id: str) -> dict:
    """Turn an activity back into a draft, like the website does; returns what was sent."""
    check_unchanged(session, activity, group_id)
    payload = {k: v for k, v in activity.items() if k not in SERVER_ONLY_KEYS}
    payload |= {"approvedAt": None, "approvedBy": None, "status": "draft"}
    update_activity(session, activity["_key"], payload)
    return payload
