"""
Copying edits made on the website into the local events file.

Only the fields that differ are written, so comments, order, quoting and
anchors stay as they are. A value shared through an anchor is never changed
in place: the event gets its own copy, and the other events keep theirs.
"""

import copy
import re
from collections.abc import Callable
from datetime import date
from typing import Any

from ruamel.yaml.comments import CommentedMap, CommentedSeq, merge_attrib
from ruamel.yaml.scalarstring import DoubleQuotedScalarString, ScalarString

from .activity_diff import FieldDiff, values_equal, without_direction
from .download_activities import convert_activity_to_yaml_schema, ensure_anchors_dump, set_merge_key
from .field_mapping import LOCALES, explicit_regions, get_nested, html_tokens
from .update_payload import plan_update
from .validate import plain
from .yaml_file import dump_to_string, parse_round_trip

Same = Callable[[str, Any, Any], bool]

_BLANK = (None, "", [], {})
_PER_PLACE = ("location", "schedule", "registration")


def is_composed(event: dict, path: str) -> bool:
    """Whether a text is written as a list of parts in the file."""
    path = re.sub(r"^channels\[\d+\]\.", "", path)
    return _is_text(path) and any(
        isinstance(get_nested(place, path), list)
        for place in (event, *(event.get("channels") or []))
    )


def _is_text(path: str) -> bool:
    return path.rsplit(".", 1)[-1] in LOCALES


def describe_parts(event: dict, path: str, server_text: str) -> str:
    """Tell which parts of a text the server does not have any more."""
    if m := re.match(r"channels\[(\d+)\]\.(.*)", path):
        channels = event.get("channels") or []
        place = channels[int(m[1]) - 1] if int(m[1]) <= len(channels) else {}
        text = get_nested(place, m[2]) or get_nested(event, m[2])
    else:
        text = get_nested(event, path)
    changed = [
        f"part {i} (*{name})" if name else f"part {i}"
        for i, (part, name) in enumerate(_named_parts(text), 1)
        if not _contains(server_text, str(part))
    ]
    if not changed:
        return "all the parts are still there, but something else or their order differs"
    return f"the server does not have {', '.join(changed)} as such"


def _named_parts(text: Any, name: str | None = None) -> list[tuple[Any, str | None]]:
    name = _anchor(text) or name
    if not isinstance(text, list):
        return [(text, name)]
    return [part for item in text for part in _named_parts(item, name)]


def _contains(whole: str, part: str) -> bool:
    if " ".join(part.split()) in " ".join(without_direction(whole).split()):
        return True
    a, b = html_tokens(whole), html_tokens(part)
    return any(a[i : i + len(b)] == b for i in range(len(a) - len(b) + 1))


def differences(event: dict, activity: dict, group_id: str) -> list[FieldDiff]:
    """What a pull would change; each diff has the server's value as server_value."""
    return plan_update(plain(event), activity, group_id).diffs


def pull_event(text: str, index: int, activity: dict, group_id: str) -> str:
    """
    Return the text of an events file with one event as it is on the server.

    Texts that are put together from parts are left alone, because there is no
    telling which part an edit belongs to, and others may use the same part.

    Raises ValueError if that cannot be done without affecting anything else.
    """
    server = _tidy(convert_activity_to_yaml_schema(activity))
    original = plain(parse_round_trip(text)[1]["events"])

    # Writing everything again exactly is a last resort for differences that
    # looked insignificant one by one.
    diffs: list[FieldDiff] = []
    for same in (_same, _same, _identical):
        yaml, config = parse_round_trip(text)
        event = config["events"][index]
        diffs = _writable(event, differences(event, activity, group_id))
        if not diffs:
            break
        new, keys = _adapt(event, server, diffs)
        _merge(event, new, "", same, keys)
        ensure_anchors_dump(config)
        text = _restore_others(dump_to_string(yaml, config), index, original)
    else:
        event = parse_round_trip(text)[1]["events"][index]
        diffs = _writable(event, differences(event, activity, group_id))
    if diffs:
        paths = ", ".join(d.path for d in diffs)
        raise ValueError(f"cannot write these fields to the file; edit them by hand: {paths}")
    return text


def _writable(event: dict, diffs: list[FieldDiff]) -> list[FieldDiff]:
    return [d for d in diffs if not is_composed(event, d.path)]


def _tidy(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _tidy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_tidy(v) for v in value]
    return without_direction(value) if isinstance(value, str) else value


def _restore_others(text: str, index: int, original: list) -> str:
    """Give events that inherit from the edited one their own copies of the old values."""
    for _ in original:
        yaml, config = parse_round_trip(text)
        events = config["events"]
        changed = [i for i, e in enumerate(events) if i != index and plain(e) != original[i]]
        if not changed:
            return text
        i = changed[0]
        _merge(events[i], original[i], "", _identical, set(events[i]) | set(original[i]))
        ensure_anchors_dump(config)
        text = dump_to_string(yaml, config)
    raise ValueError("other events in the file would change too; edit this one by hand")


def _adapt(event: CommentedMap, server: dict, diffs: list[FieldDiff]) -> tuple[dict, set[str]]:
    """
    Express the server's version the way this event is written.

    Returns it together with the top-level keys that need changes.
    """
    new = copy.deepcopy(server)
    paths = [d.path for d in diffs]
    keys = {re.split(r"[.\[]", path)[0] for path in paths}

    # One place is written at the top level, several places under channels.
    if keys & {"channels", *_PER_PLACE} and ("channels" in event) != ("channels" in new):
        keys |= {"channels", "regions", *_PER_PLACE}
        if "channels" in new:
            event["channels"] = CommentedSeq(
                [CommentedMap({k: _own_copy(event[k]) for k in _PER_PLACE if k in event})]
            )
        else:
            for key, value in event["channels"][0].items():
                event[key] = _own_copy(value)

    shared = event.get("registration")
    if shared and "channels" in new:
        for i, channel in enumerate(new["channels"]):
            channels = event.get("channels") or []
            own = i < len(channels) and "registration" in channels[i]
            if not own and _same("registration", shared, channel.get("registration")):
                channel.pop("registration", None)
        if "registration" not in keys:
            new["registration"] = plain(shared)

    location = new.get("location") or {}
    if explicit_regions(event) is None:
        # They follow the address, so mention them only if nothing else is left.
        if not all(path.endswith("regions") for path in paths):
            new.pop("regions", None)
            location.pop("regions", None)
    elif "regions" in event and "regions" in location:
        new["regions"] = location.pop("regions")
        if "location.regions" in paths:
            keys.add("regions")

    image = event.get("image") or {}
    if image.get("id") and image["id"] == (new.get("image") or {}).get("id"):
        new["image"] |= {k: image[k] for k in ("path", "sha256") if k in image}
    return new, keys


# ---------------------------------------------------------------------------
# Comparing
# ---------------------------------------------------------------------------

def _keeps_parts(path: str, old: Any, new: Any) -> bool:
    return isinstance(old, list) and _is_text(path) and (new is None or isinstance(new, str))


def _identical(path: str, old: Any, new: Any) -> bool:
    if isinstance(old, dict) and isinstance(new, dict):
        return all(
            _identical(f"{path}.{k}" if path else k, old[k], new[k])
            if k in old and k in new
            else _keeps_parts(k, old.get(k), new.get(k))
            for k in {**old, **new}
        )
    return _keeps_parts(path, old, new) or plain(old) == plain(new)


def _same(path: str, old: Any, new: Any) -> bool:
    """Whether two values mean the same, so that the local spelling can stay."""
    if _keeps_parts(path, old, new):
        return True
    if isinstance(old, dict) and new is None:
        new = {}
    if isinstance(new, dict) and old is None:
        old = {}
    if isinstance(old, dict) and isinstance(new, dict):
        return all(
            _same(f"{path}.{k}" if path else k, old.get(k), new.get(k)) for k in {**old, **new}
        )
    if isinstance(old, list) and isinstance(new, list) and any(
        isinstance(x, dict) for x in [*old, *new]
    ):
        return len(old) == len(new) and all(
            _same(f"{path}[1]", a, b) for a, b in zip(old, new, strict=True)
        )
    if isinstance(old, date):
        old = old.isoformat()
    if old in _BLANK and new in _BLANK:
        return True
    return values_equal(path, old, new) or values_equal(path, new, old)


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

def _merge(node: CommentedMap, new: dict, path: str, same: Same, keys: set[str]) -> None:
    """Make the given keys of a mapping equal to those in new, touching nothing else."""
    if path.endswith("address") and any(
        not same(k, node.get(k), new.get(k)) for k in {**node, **new} if k != "zoom"
    ):
        same = _identical  # the map pin belongs to the address

    own = {k for k, _ in node.non_merged_items()}
    old = dict(node.items())
    for key in old:
        below = f"{path}.{key}" if path else key
        if key in keys and new.get(key) is None and not same(below, old[key], None):
            _remove(node, key)
    for key, value in new.items():
        below = f"{path}.{key}" if path else key
        if key not in keys or value is None or same(below, old.get(key), value):
            continue
        node[key] = _changed(old.get(key), value, below, same, private=key in own)


def _changed(old: Any, new: Any, path: str, same: Same, *, private: bool) -> Any:
    """The node to use for a new value: the old one edited, or else a copy of it."""
    private = private and not _anchor(old)
    if isinstance(old, CommentedMap) and isinstance(new, dict):
        if not private and _anchor(old) and all(k in new for k in old):
            result = CommentedMap()
            set_merge_key(result, old)
            for key, value in new.items():
                below = f"{path}.{key}"
                if not same(below, old.get(key), value):
                    result[key] = _changed(old.get(key), value, below, same, private=False)
            return result
        node = old if private else _own_copy(old, flat=True)
        _merge(node, new, path, same, {*node, *new})
        return node
    if isinstance(old, CommentedSeq) and isinstance(new, list):
        node = old if private else _own_copy(old)
        _merge_list(node, new, f"{path}[1]", same)
        return node
    if isinstance(old, date) and isinstance(new, str):
        try:
            return date.fromisoformat(new)
        except ValueError:
            return new
    if isinstance(old, ScalarString) and isinstance(new, str):
        return type(old)(new)
    if isinstance(new, dict):
        node = CommentedMap()
        _merge(node, new, path, same, set(new))
        return node
    if isinstance(new, list):
        node = CommentedSeq()
        _merge_list(node, new, f"{path}[1]", same)
        return node
    if isinstance(new, str) and re.fullmatch(r"\d{1,2}:\d{2}", new):
        return DoubleQuotedScalarString(new)  # YAML 1.1 reads 18:00 as 1080
    return new


def _merge_list(node: CommentedSeq, new: list, path: str, same: Same) -> None:
    # Pair equal items first, and then the rest in order.
    pairs: dict[int, int] = {}
    for j, value in enumerate(new):
        i = next(
            (i for i, x in enumerate(node) if i not in pairs.values() and same(path, x, value)),
            None,
        )
        if i is not None:
            pairs[j] = i
    left = [i for i in range(len(node)) if i not in pairs.values()]
    changed = [j for j in range(len(new)) if j not in pairs]
    for j, i in zip(changed, left, strict=False):
        pairs[j] = i

    items = [
        node[pairs[j]]
        if j in pairs and j not in changed
        else _changed(node[pairs[j]] if j in pairs else None, value, path, same, private=True)
        for j, value in enumerate(new)
    ]
    # Delete one by one, because that moves the comments along.
    for i in sorted(set(range(len(node))) - set(pairs.values()), reverse=True):
        del node[i]
    for j, item in enumerate(items):
        if j >= len(node):
            node.append(item)
        elif node[j] is not item:
            node[j] = item


def _remove(node: CommentedMap, key: str) -> None:
    if key not in {k for k, _ in node.non_merged_items()} or any(
        key in source for source in _sources(node)
    ):
        # YAML cannot take back an inherited value: spell out the others.
        own = {k for k, _ in node.non_merged_items()}
        inherited = {k: v for k, v in node.items() if k not in own}
        delattr(node, merge_attrib)
        for k, value in inherited.items():
            node[k] = _own_copy(value)
    node._ref = []  # ruamel would fail to update the mappings that refer to this one
    del node[key]


def _sources(node: CommentedMap) -> list:
    return list(getattr(node, merge_attrib, None) or [])


def _anchor(node: Any) -> str | None:
    anchor = getattr(node, "anchor", None)
    return anchor.value if anchor else None


def _own_copy(node: Any, flat: bool = False) -> Any:
    """Copy a value without its comments; whatever has an anchor inside is still shared."""
    if _anchor(node) and not flat:
        return node
    if isinstance(node, CommentedMap):
        result: Any = CommentedMap((k, _own_copy(v)) for k, v in node.items())
    elif isinstance(node, CommentedSeq):
        result = CommentedSeq(_own_copy(v) for v in node)
    else:
        return node
    if node.fa.flow_style():
        result.fa.set_flow_style()
    return result
