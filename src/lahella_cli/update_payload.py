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
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from .activity_diff import FieldDiff, diff_activities
from .field_mapping import (
    SpecialCases,
    Transformer,
    explicit_regions,
    get_nested,
    html_texts_equal,
    recurrence_to_period,
    regions_from_address,
)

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
    # Content that the YAML does not show and that this update would remove.
    losses: list[str] = field(default_factory=list)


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
    Changes that cannot be described that way are reported as losses.

    Raises ValueError if the update is not possible or not trustworthy.
    """
    owner = server_activity.get("group")
    if owner is not None and str(owner) != str(group_id):
        raise ValueError(
            f"the activity belongs to group {owner}, but auth.yaml is for group {group_id}"
        )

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

    # Without regions in the YAML, they follow the address if they did so before.
    if explicit_regions(local) is None:
        current = base["traits"].get("region")
        if set(current or []) != set(regions_from_address(server_yaml)):
            want["traits"].pop("region", None)
            if current is not None:
                want["traits"]["region"] = current

    warnings = _settle_map_pins(want["traits"], base["traits"])
    _refuse_unsupported_schedules(server_traits, base["traits"], want["traits"])

    payload = {
        k: v for k, v in copy.deepcopy(server_activity).items() if k not in SERVER_ONLY_KEYS
    }
    payload.setdefault("group", group_id)
    payload["traits"] = _patch(payload.get("traits") or {}, base["traits"], want["traits"])
    _drop_stale_place_ids(payload["traits"], base["traits"], want["traits"])

    diffs = _diff_payload(payload, server_activity)
    _check_edit_arrived(payload, want, schedules)
    losses = [
        *_moved_hidden_schedules(server_traits, base["traits"], want["traits"]),
        *_undisclosed_changes(server_activity, payload, diffs),
    ]
    return UpdatePlan(payload, diffs, warnings, losses)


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
    """Keep the pin of a place whose coordinates are not given; returns warnings."""
    warnings = []
    by_id = {c["id"]: c for c in base.get("channels", [])}
    for channel in want.get("channels", []):
        old = by_id.get(channel["id"])
        if not old or "map" not in old or not get_nested(channel, "translations.fi.address"):
            continue
        if "map" not in channel:
            channel["map"] = copy.deepcopy(old["map"])
        if _address_changed(channel, old) and old["map"]["center"] == channel["map"]["center"]:
            warnings.append(
                "The address changes but address.coordinates does not, so the pin on the map "
                "stays where it was."
            )
    return warnings


def _refuse_unsupported_schedules(server: dict, base: dict, want: dict) -> None:
    """Editing a schedule that the YAML cannot express would leave both in place."""
    unsupported = {
        c["id"]
        for c, original in zip(base.get("channels", []), server.get("channels") or [], strict=False)
        if original.get("events") and not c["events"]
    }
    for channel in want.get("channels", []):
        if channel["id"] in unsupported and channel["events"]:
            raise ValueError(
                "this type of schedule can only be changed on the website; do that first and "
                "download the activity again"
            )


def _moved_hidden_schedules(server: dict, base: dict, want: dict) -> list[str]:
    """Hidden schedules stay with their place, also when it gets a new address."""
    new = {c["id"]: c for c in want.get("channels", [])}
    result = []
    for old, original in zip(base.get("channels", []), server.get("channels") or [], strict=False):
        events = original.get("events") or []
        recurrence = get_nested(original, "events[0].recurrence", {})
        hidden = (
            len(events) > 1
            or recurrence.get("replacedExcludeDates")
            or recurrence.get("includedDates")
        )
        if hidden and old["id"] in new and _address_changed(old, new[old["id"]]):
            street = get_nested(new[old["id"]], "translations.fi.address.street") or "a new address"
            result.append(f"schedules that the YAML does not show move to {street}")
    return result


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


def _pair(old: list[dict], new: list[dict]) -> dict[int, int]:
    """
    Find out which items of two lists are the same thing; returns positions.

    Channels and contacts have ids. Calendar events and weekly times usually
    have none: identical items belong together, then those on the same weekday,
    and the rest in order.
    """
    if all(x.get("id") for x in (*old, *new)):
        positions = {x["id"]: j for j, x in enumerate(new)}
        return {i: positions[x["id"]] for i, x in enumerate(old) if x["id"] in positions}

    pairs: dict[int, int] = {}

    def is_same_day(a: dict, b: dict) -> bool:
        return a.get("weekday") is not None and a["weekday"] == b.get("weekday")

    for matches in (lambda a, b: a == b, is_same_day, lambda _a, _b: True):
        for i, a in enumerate(old):
            for j, b in enumerate(new):
                if i not in pairs and j not in pairs.values() and matches(a, b):
                    pairs[i] = j
    return pairs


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
            elif (
                key == "recurrence"
                and want[key] != base[key]
                and "daySpecificTimes" not in want[key]
            ):
                # No longer weekly: exceptions to the old recurrence go too.
                result[key] = want[key]
            else:
                patched = _patch(server.get(key), base[key], want[key])
                if patched is not None or key in server:
                    result[key] = patched
        if "daySpecificTimes" in want and recurrence_to_period(base) != recurrence_to_period(want):
            # These two only make sense together.
            for key in ("period", "gap"):
                result.pop(key, None)
                if key in want:
                    result[key] = want[key]
        return result

    if all(_is_list_of_dicts(x) for x in (server, base, want)):
        # base was made from server, so the two correspond by position. Items
        # beyond the end of base are ones that the YAML does not represent.
        pairs = _pair(base, want)
        result = []
        used = set()
        for i, item in enumerate(server):
            if i >= len(base):
                result.append(item)
            elif i in pairs:
                result.append(_patch(item, base[i], want[pairs[i]]))
                used.add(pairs[i])
        return result + [item for j, item in enumerate(want) if j not in used]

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

    empty = (None, "", [], {})  # there is no difference between empty and missing
    return [
        d
        for d in diff_activities(view(payload), view(server_activity))
        if d.local_value not in empty or d.server_value not in empty
    ]


def _check_edit_arrived(payload: dict, want: dict, opaque_schedules: list[dict]) -> None:
    """
    Make sure that the payload really says what the YAML says.

    This cannot fail unless there is a mistake in this program, or the server
    has started to structure its data in a way that it does not expect.
    """
    transformer = Transformer()
    actual = transformer.yaml_to_api(
        transformer.api_to_yaml(payload), validate=False, opaque_schedules=opaque_schedules
    )
    _number_ids(actual["traits"], payload["traits"])

    def simplified(traits: dict) -> dict:
        # Ids matter only for telling the channels apart.
        channels = traits.get("channels", [])
        sent = payload["traits"].get("channels")
        if not sent or not all(c.get("id") for c in sent):
            channels = [{k: v for k, v in c.items() if k != "id"} for c in channels]
        contacts = [{k: v for k, v in c.items() if k != "id"} for c in traits.get("contacts", [])]
        return {**traits, "channels": channels, "contacts": contacts}

    left = list(raw_changes(simplified(want["traits"]), simplified(actual["traits"])))
    if left:
        paths = dict.fromkeys(change.path for change in left)
        raise ValueError(
            "cannot apply the change correctly, so nothing will be sent. "
            f"Please report this as a bug in lahella-cli: {', '.join(paths)}"
        )


# ---------------------------------------------------------------------------
# Comparing whole activities, including what the YAML does not show
# ---------------------------------------------------------------------------


class Change(NamedTuple):
    """One differing value; ``whole_item`` if its list item was added or removed."""

    path: str
    old: Any
    new: Any
    whole_item: bool


def _is_blank(value: Any) -> bool:
    return value is None or value is False or value in ("", [], {})


def raw_changes(old: Any, new: Any, path: str = "", whole_item: bool = False) -> Iterator[Change]:
    """Find all differences between two activities, down to single values."""
    if (_is_blank(old) and _is_blank(new)) or _same(old, new):
        return
    dicts = [isinstance(x, dict) for x in (old, new)]
    lists = [_is_list_of_dicts(x) and bool(x) for x in (old, new)]
    if any(dicts) and all(d or _is_blank(x) for d, x in zip(dicts, (old, new), strict=True)):
        for key in sorted({*(old or {}), *(new or {})}):
            below = f"{path}.{key}" if path else key
            yield from raw_changes((old or {}).get(key), (new or {}).get(key), below, whole_item)
    elif any(lists) and all(x or _is_blank(v) for x, v in zip(lists, (old, new), strict=True)):
        old, new = old or [], new or []
        pairs = _pair(old, new)
        for i, item in enumerate(old):
            other = new[pairs[i]] if i in pairs else None
            yield from raw_changes(item, other, f"{path}[{i + 1}]", whole_item or i not in pairs)
        for j, item in enumerate(new):
            if j not in pairs.values():
                yield from raw_changes(None, item, f"{path}[{j + 1}]", True)
    else:
        yield Change(path, old, new, whole_item)


def _undisclosed_changes(server: dict, payload: dict, diffs: list[FieldDiff]) -> list[str]:
    """Describe the changes in a payload that the diff in YAML terms does not show."""
    result = []
    shown = [re.sub(r"\[\d+\]", "", d.path) for d in diffs]
    current = {k: v for k, v in server.items() if k not in SERVER_ONLY_KEYS}
    for change in raw_changes(current, payload):
        path = change.path.removeprefix("traits.")
        if "externalPlaceIds" in path or path.startswith("group"):
            continue  # belongs to the address, which is shown
        place = re.match(r"channels\[\d+\]", path)
        where = f"{place[0]}: " if place else ""
        if re.search(r"\.events\[(?!1\])\d+\]", path):
            message = f"{where}an additional schedule"
        elif re.search(r"\.(replacedExcludeDates|includedDates)\b", path):
            message = f"{where}sessions with an exceptional time"
        elif _is_in_diff(change, path, shown):
            continue
        else:
            message = path
        if message not in result:
            result.append(message)
    return result


# Where to look for a change to a path below traits in the diff.
_YAML_SECTIONS = [
    (r"demographic", "demographics"),
    (r"region", "regions"),
    (r"contacts", "contacts"),
    (r"channels\.events", "schedule"),
    (r"channels\.registration.*|channels\.translations\.\w+\.registration", "registration"),
    (r"channels\.map\.center", "coordinates"),
    (r"channels\.map\.zoom", "zoom"),
    (r"channels\.translations\.\w+\.address", "address"),
    (r"channels\.translations\.\w+\.summary", "summary"),
    (r"channels", "location"),
]


def _is_in_diff(change: Change, path: str, shown: list[str]) -> bool:
    if not _is_shown(path) and not path.endswith(".recurrence.weekdays"):
        return False  # weekdays: an older, redundant way to say the same
    path = re.sub(r"\[\d+\]", "", path)
    if change.whole_item or (path.startswith("channels.map") and _is_blank(change.new)):
        # Added and removed items are shown as a whole, and a pin only
        # disappears together with its address.
        return any(p.startswith(("channels", "contacts", "schedule", "location")) for p in shown)
    section = next((name for p, name in _YAML_SECTIONS if re.match(rf"({p})\b", path)), None)
    if section:
        return any(section in p.split(".") for p in shown)
    return any(p == _MAPPED[path] or p.startswith(f"{_MAPPED[path]}.") for p in shown)


# Maintained by the server, so they may change in any update.
_SERVER_MANAGED = {
    *("_id", "_key", "_rev", "links", "files", "tags", "user"),
    *("created", "createdBy", "updated", "updatedBy", "lockedAt", "lockedBy"),
}


def problems_after_sending(sent: dict, after: dict, before: dict | None = None) -> list[str]:
    """
    Compare what was sent with what the server has afterwards.

    Values that the server fills in (such as ids) are fine; anything that is
    missing or different, and any additional place or schedule, is not. Nor is
    a value that was there ``before`` and should have been removed.
    """

    def own(activity: dict) -> dict:
        return {k: v for k, v in activity.items() if k not in _SERVER_MANAGED}

    def anywhere(path: str) -> str:
        return re.sub(r"\[\d+\]", "[]", path)

    removed = [
        (anywhere(c.path), c.old) for c in raw_changes(own(before or {}), own(sent))
        if _is_blank(c.new)
    ]
    result = []
    for change in raw_changes(own(sent), own(after)):
        path = change.path.removeprefix("traits.")
        if change.whole_item:
            item = path[: path.rindex("]") + 1]
            message = f"{'missing' if _is_blank(change.new) else 'unexpected'}: {item}"
        elif _is_blank(change.old):
            if change.old is not False and (anywhere(change.path), change.new) not in removed:
                continue
            message = f"{path}: should be empty, now {change.new!r}"
            if change.old is False:
                message = f"{path}: sent False, now {change.new!r}"
        elif _is_blank(change.new):
            message = f"missing: {path}"
        else:
            message = f"{path}: sent {change.old!r}, now {change.new!r}"
        if message not in result:
            result.append(message)
    return result


# ---------------------------------------------------------------------------
# Fields this version does not know
# ---------------------------------------------------------------------------

_KNOWN_TOP = {
    *("kind", "_key", "_id", "_rev", "group", "traits", "links", "files", "tags", "user"),
    *("created", "updated", "deleted", "createdBy", "updatedBy", "status"),
    *("approvedAt", "approvedBy", "lockedAt", "lockedBy"),
}

# Besides the simple fields in Transformer.mappings, these are represented in
# the YAML one way or another.
_SHOWN = re.compile(
    r"demographic|region"
    r"|contacts\[\](\.(id|type|value|translations\.\w+\.description))?"
    r"|channels\[\]\.(id|type|accessibility|www|phone|map\.center\.type)"
    r"|channels\[\]\.map\.(zoom|center\.coordinates)"
    r"|channels\[\]\.registration(Required|Url|Email|Phone)"
    r"|channels\[\]\.translations\.\w+\.(summary|registration|address\.\w+)"
    r"|channels\[\]\.events\[\]\.(id|start|end|type|timeZone)"
    r"|channels\[\]\.events\[\]\.recurrence\.(period|gap|end|exclude)"
    r"|channels\[\]\.events\[\]\.recurrence\.daySpecificTimes\[\]\.(weekday|startTime|endTime)"
)

# Seen in the API but not represented in the YAML. They survive updates; they
# are listed so that anything *not* listed stands out as new.
_HIDDEN = re.compile(
    r"anonymity|currency|price|municipality|state|keywords|attachments"
    r"|visibility(\..*)?"
    r"|registration(Required|Url|Deadline)"
    r"|translations\.\w+\.(registration|keywords)"
    r"|channels\[\]\.(email|region|externalPlaceIds(\..*)?)"
    r"|channels\[\]\.registration(Deadline|AppliesToAllChannels)"
    r"|channels\[\]\.translations\.\w+\.(name|description)"
    r"|channels\[\]\.events\[\]\.recurrence\.(weekdays|count)"
    r"|channels\[\]\.events\[\]\.recurrence\."
    r"(replacedExcludeDates|includedDates)\[\]\.(weekday|date|startTime|endTime)"
)

_MAPPED = {
    re.sub(r"\[\d+\]", "[]", spec.api_path).removeprefix("traits."): spec.yaml_path
    for spec in Transformer().mappings
}


def _is_shown(path: str) -> bool:
    """Whether the YAML represents a path below traits, such as channels[2].type."""
    path = re.sub(r"\[\d+\]", "[]", path)
    return path in _MAPPED or bool(_SHOWN.fullmatch(path))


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
    unknown = _paths({k: v for k, v in activity.items() if k not in _KNOWN_TOP})
    for path in _paths(activity.get("traits") or {}):
        if not _is_shown(path) and not _HIDDEN.fullmatch(path):
            unknown.add(f"traits.{path}")
    return unknown


def _is_expressible(channel: dict) -> bool:
    """Whether the YAML can express the schedule of a channel."""
    schedule = Transformer().api_to_yaml({"traits": {"channels": [channel]}}).get("schedule", {})
    try:
        SpecialCases.build_event(schedule)
    except ValueError:
        return False
    return True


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
    if any(ch.get("events") and not _is_expressible(ch) for ch in channels):
        notes.append("a schedule that can only be edited on the website")
    return notes
