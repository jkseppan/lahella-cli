#!/usr/bin/env python3
"""
Build API payloads for creating and updating activities.

Creating builds a payload from the YAML alone. Updating starts from the
activity as the server has it and changes only what the YAML edit changes,
which is also how the website's own form works. Whatever the YAML cannot
express (or this version has never heard of) is therefore left alone.
"""

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from .activity_diff import FieldDiff, diff_activities
from .field_mapping import Transformer, get_nested, html_texts_equal

# What the website's form removes from the fetched activity before its PUT.
SERVER_ONLY_KEYS = ("_id", "_key", "_rev", "links")

_ADDRESS_KEYS = ("street", "postalCode", "city", "country")


def build_payload(local: dict, group_id: str, photo_id: str | None = None) -> dict:
    """
    Build the API payload for creating an activity from local YAML.

    Args:
        local: Activity dict from local YAML
        group_id: Group ID to include in payload
        photo_id: Uploaded photo ID. If None, uses image.id from local.
    """
    payload = Transformer().yaml_to_api(local, group_id=group_id)
    if photo_id:
        payload["traits"]["photo"] = photo_id
    return payload


@dataclass
class UpdatePlan:
    """What an update would send, and how that differs from the server."""

    payload: dict
    diffs: list[FieldDiff]
    warnings: list[str] = field(default_factory=list)


def plan_update(
    local: dict,
    server_activity: dict,
    group_id: str,
    new_photo_id: str | None = None,
) -> UpdatePlan:
    """
    Work out the PUT body for a local edit.

    Both the server's activity and the local YAML are run through the same
    YAML -> API conversion; only the difference between the two is applied to
    the server's own object. The reported diffs compare the server's activity
    with the resulting payload, so they describe exactly what will be sent.
    """
    transformer = Transformer()
    server_yaml = transformer.api_to_yaml(server_activity)
    schedules = [
        ch.get("schedule") or {} for ch in server_yaml.get("channels") or [server_yaml]
    ]
    base = transformer.yaml_to_api(
        server_yaml, group_id, validate=False, opaque_schedules=schedules
    )
    want = transformer.yaml_to_api(local, group_id, opaque_schedules=schedules)

    server_traits = server_activity.get("traits") or {}
    _number_ids(base["traits"], server_traits)
    _match_channel_ids(want["traits"], base["traits"])
    _match_contact_ids(want["traits"], base["traits"])

    # An image block without an id (or no image block at all) means "leave the
    # picture alone", not "remove it".
    if "image" not in local and base["traits"].get("photoAlt"):
        want["traits"]["photoAlt"] = base["traits"]["photoAlt"]
    photo = new_photo_id or want["traits"].get("photo") or base["traits"].get("photo")
    if photo:
        want["traits"]["photo"] = photo

    warnings = _settle_map_pins(want["traits"], base["traits"])

    payload = {
        k: v for k, v in copy.deepcopy(server_activity).items() if k not in SERVER_ONLY_KEYS
    }
    payload.setdefault("group", group_id)
    payload["traits"] = _patch(payload.get("traits") or {}, base["traits"], want["traits"])
    _drop_stale_place_ids(payload["traits"], base["traits"], want["traits"])

    return UpdatePlan(payload, _diff_payload(payload, server_activity), warnings)


def build_update_payload(
    local: dict,
    server_activity: dict,
    group_id: str,
    new_photo_id: str | None = None,
) -> dict:
    """Build only the PUT body of plan_update()."""
    return plan_update(local, server_activity, group_id, new_photo_id).payload


# ---------------------------------------------------------------------------
# Matching channels and contacts between YAML and server
# ---------------------------------------------------------------------------


def _number_ids(base: dict, server: dict) -> None:
    """Give base's channels and contacts the ids of the server items they came from."""
    for name in ("channels", "contacts"):
        for item, original in zip(base.get(name, []), server.get(name) or [], strict=False):
            if original.get("id"):
                item["id"] = original["id"]


def _match_channel_ids(want: dict, base: dict) -> None:
    """
    Pair each wanted channel with the server channel it most resembles.

    The YAML has no channel ids, so reordering or inserting places must not
    shift one place's identity onto another.
    """

    def features(channel: dict) -> dict[str, Any]:
        address = get_nested(channel, "translations.fi.address", {})
        event = get_nested(channel, "events[0]", {})
        return {
            "place": tuple(address.get(k) for k in _ADDRESS_KEYS),
            "times": repr(get_nested(event, "recurrence.daySpecificTimes", [])),
            "start": event.get("start"),
            "url": channel.get("registrationUrl"),
            "type": channel.get("type"),
            "all": {k: v for k, v in channel.items() if k != "id"},
        }

    weights = {"all": 20, "place": 5, "times": 4, "start": 2, "url": 2, "type": 1}
    wanted, existing = want.get("channels", []), base.get("channels", [])
    w_features = [features(c) for c in wanted]
    e_features = [features(c) for c in existing]
    pairs = sorted(
        (
            (
                -sum(n for k, n in weights.items() if w_features[i][k] == e_features[j][k]),
                abs(i - j),
                i,
                j,
            )
            for i in range(len(wanted))
            for j in range(len(existing))
        ),
    )
    used_w: set[int] = set()
    used_e: set[int] = set()
    for _score, _distance, i, j in pairs:
        if i not in used_w and j not in used_e:
            wanted[i]["id"] = existing[j]["id"]
            used_w.add(i)
            used_e.add(j)


def _match_contact_ids(want: dict, base: dict) -> None:
    """Reuse contact ids from the server, matching by type and value."""
    available: dict[tuple, list[str]] = {}
    for contact in base.get("contacts", []):
        available.setdefault((contact["type"], contact["value"]), []).append(contact["id"])
    for contact in want.get("contacts", []):
        ids = available.get((contact["type"], contact["value"]))
        if ids:
            contact["id"] = ids.pop(0)


def _settle_map_pins(want: dict, base: dict) -> list[str]:
    """
    Decide what to send for map coordinates; returns warnings.

    Coordinates belong to the address: as long as that is unchanged the
    server's pin stays, whatever (possibly outdated) numbers the YAML holds.
    """
    warnings = []
    by_id = {c["id"]: c for c in base.get("channels", [])}
    for channel in want.get("channels", []):
        old = by_id.get(channel["id"])
        if not old or "map" not in old or "map" not in channel:
            continue
        if not get_nested(channel, "translations.fi.address.street"):
            continue  # no street: the pin is placed by hand
        pin_moved = old["map"]["center"] != channel["map"]["center"]
        if not _address_changed(channel, old):
            channel["map"]["center"] = old["map"]["center"]
        elif not pin_moved:
            warnings.append(
                "The address changes but address.coordinates does not. "
                "Check the map pin on the website afterwards."
            )
    return warnings


def _address_changed(a: dict, b: dict) -> bool:
    path = "translations.fi.address"
    first, second = get_nested(a, path, {}), get_nested(b, path, {})
    return any(first.get(k) != second.get(k) for k in _ADDRESS_KEYS)


def _drop_stale_place_ids(traits: dict, base: dict, want: dict) -> None:
    """Forget the Google place of a channel whose address has changed."""
    old = {c["id"]: c for c in base.get("channels", [])}
    new = {c["id"]: c for c in want.get("channels", [])}
    for channel in traits.get("channels") or []:
        key = channel.get("id")
        if key in old and key in new and _address_changed(old[key], new[key]):
            channel.pop("externalPlaceIds", None)


# ---------------------------------------------------------------------------
# Applying an edit to the server's object
# ---------------------------------------------------------------------------


def _same(a: Any, b: Any) -> bool:
    """Equality that ignores HTML noise and the order of plain value lists."""
    if a == b:
        return True
    if isinstance(a, str) and isinstance(b, str) and ("<" in a or "<" in b):
        return html_texts_equal(a, b)
    if isinstance(a, list) and isinstance(b, list):
        plain = all(isinstance(x, (str, int, float)) for x in (*a, *b))
        return plain and sorted(map(str, a)) == sorted(map(str, b))
    return False


def _is_list_of_dicts(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(x, dict) for x in value)


def _by_id(items: list[dict]) -> dict[Any, dict]:
    """Index list items by id where they have one, otherwise by position."""
    return {item.get("id") or i: item for i, item in enumerate(items)}


def _patch(server: Any, base: Any, want: Any) -> Any:
    """Apply the edit base -> want to server, leaving everything else as it is."""
    if _same(base, want):
        return server

    if all(isinstance(x, dict) for x in (server, base, want)):
        result = dict(server)
        for key in base.keys() | want.keys():
            if key not in want:
                result.pop(key, None)
            elif key not in base:
                result[key] = want[key]
            else:
                patched = _patch(server.get(key), base[key], want[key])
                if patched is not None or key in server:
                    result[key] = patched
        return result

    if all(_is_list_of_dicts(x) for x in (server, base, want)):
        s, b, w = _by_id(server), _by_id(base), _by_id(want)
        # Items the YAML never represented (not in b) are kept.
        kept = [
            _patch(item, b[key], w[key]) if key in w and key in b else w.get(key, item)
            for key, item in s.items()
            if key in w or key not in b
        ]
        return kept + [item for key, item in w.items() if key not in s]

    return want


def _diff_payload(payload: dict, server_activity: dict) -> list[FieldDiff]:
    """Describe in YAML terms how a payload differs from the server's activity."""
    ids: list = []
    for activity in (server_activity, payload):
        for i, channel in enumerate(get_nested(activity, "traits.channels", [])):
            key = channel.get("id") or i
            if key not in ids:
                ids.append(key)

    transformer = Transformer()

    def view(activity: dict) -> dict:
        channels = get_nested(activity, "traits.channels", [])
        if len(ids) < 2:
            return transformer.api_to_yaml(activity)
        traits = {k: v for k, v in activity["traits"].items() if k != "channels"}
        result = transformer.api_to_yaml({**activity, "traits": traits})
        if "location" in result:
            result["regions"] = result.pop("location").get("regions")
        for i, channel in enumerate(channels):
            n = ids.index(channel.get("id") or i) + 1
            single = transformer.api_to_yaml({"traits": {"channels": [channel]}})
            result[f"channels[{n}]"] = single
        return result

    return diff_activities(view(payload), view(server_activity))


# ---------------------------------------------------------------------------
# Fields this version does not know
# ---------------------------------------------------------------------------

# Paths seen in the API that the YAML does not represent. They survive updates;
# they are listed so that anything *not* listed stands out as new.
_UNMAPPED_TOP = {
    *("kind", "_key", "_id", "_rev", "group", "traits", "links", "files", "tags", "user"),
    *("created", "updated", "deleted", "createdBy", "updatedBy", "status"),
    *("approvedAt", "approvedBy", "lockedAt", "lockedBy"),
}
_UNMAPPED_TRAITS = [
    re.compile(p)
    for p in (
        r"anonymity|currency|price|municipality|state|keywords|attachments",
        r"visibility(\..*)?",
        r"registration(Required|Url|Deadline)",
        r"translations\.\w+\.(registration|keywords)",
        r"contacts\[\]\.(id|translations\.\w+\.description)",
        r"channels\[\]\.(id|email|region|externalPlaceIds(\..*)?|map\.center\.type)",
        r"channels\[\]\.registration(Deadline|AppliesToAllChannels)",
        r"channels\[\]\.translations\.\w+\.(name|description)",
        r"channels\[\]\.translations\.\w+\.address\.\w+",
        r"channels\[\]\.events\[\]\.(id|start|end|type|timeZone)",
        r"channels\[\]\.events\[\]\.recurrence\.(period|gap|end|exclude|weekdays|count)",
        r"channels\[\]\.events\[\]\.recurrence\."
        r"(daySpecificTimes|replacedExcludeDates|includedDates)\[\]\.(weekday|date|startTime|endTime)",
    )
]


def _paths(value: Any, prefix: str = "") -> set[str]:
    """Dotted paths of all non-empty leaves, with list positions as []."""
    if isinstance(value, dict):
        return {p for k, v in value.items() for p in _paths(v, f"{prefix}.{k}" if prefix else k)}
    if isinstance(value, list) and any(isinstance(x, (dict, list)) for x in value):
        return {p for v in value for p in _paths(v, f"{prefix}[]")}
    return set() if value in (None, "", [], {}) else {prefix}


def unknown_fields(activity: dict) -> set[str]:
    """
    Fields in a server activity that this version has never heard of.

    A non-empty result usually means Lähellä.fi has extended its data model.
    """
    mapped = {
        re.sub(r"\[\d+\]", "[]", spec.api_path).removeprefix("traits.")
        for spec in Transformer().mappings
    } | {"demographic", "contacts[].type", "contacts[].value"}
    unknown = _paths({k: v for k, v in activity.items() if k not in _UNMAPPED_TOP})
    for path in _paths(activity.get("traits") or {}):
        if path not in mapped and not any(p.fullmatch(path) for p in _UNMAPPED_TRAITS):
            unknown.add(f"traits.{path}")
    return unknown


def hidden_content(activity: dict) -> list[str]:
    """Visible content of an activity that the YAML leaves out (kept on update)."""
    notes = []
    channels = get_nested(activity, "traits.channels", [])
    extra = sum(max(len(ch.get("events") or []) - 1, 0) for ch in channels)
    if extra:
        notes.append(f"{extra} additional schedule(s) in the same place")
    moved = sum(
        len(get_nested(ev, "recurrence.replacedExcludeDates", []))
        + len(get_nested(ev, "recurrence.includedDates", []))
        for ch in channels
        for ev in ch.get("events") or []
    )
    if moved:
        notes.append(f"{moved} session(s) with an exceptional time")
    if get_nested(activity, "traits.attachments", []):
        notes.append("attachments")
    kinds = {ev.get("type") for ch in channels for ev in ch.get("events") or []} - {"1", "4"}
    if kinds:
        notes.append("a schedule type that can only be edited on the website")
    return notes


def missing_after_update(sent: dict, after: dict) -> list[str]:
    """Kinds of fields that were sent in an update but that the server dropped."""
    return sorted(_paths(sent.get("traits") or {}) - _paths(after.get("traits") or {}))
