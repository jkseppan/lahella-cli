"""
Copying edits made on the website into the local events file.

Only the fields that differ are written, so comments, order, quoting and
anchors stay as they are. When a value is shared through an anchor, only the
user knows whether an edit is meant for all the events that use it. So the
changes are grouped by anchor, and each group can be made in the shared value,
made in a copy for this event only, or left.
"""

import copy
import functools
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date
from typing import Any

from ruamel.yaml.comments import CommentedMap, CommentedSeq, merge_attrib
from ruamel.yaml.scalarstring import DoubleQuotedScalarString, ScalarString

from .activity_diff import FieldDiff, diff_activities, values_equal, without_direction
from .download_activities import convert_activity_to_yaml_schema, ensure_anchors_dump, set_merge_key
from .field_mapping import LOCALES, explicit_regions, get_nested, join_texts, text_parts
from .parts import split_edit
from .update_payload import plan_update
from .validate import plain
from .yaml_file import dump_to_string, lines_after_stay, parse_round_trip

Same = Callable[[str, Any, Any], bool]

_BLANK = (None, "", [], {})
_PER_PLACE = ("location", "schedule", "registration")


MISSING: Any = object()


@dataclass(frozen=True)
class Edit:
    """
    One step towards the server's version of an event.

    ``where`` is the path in the event, and ``node`` and ``key`` the place in
    the file where the value is written, which can be a shared one.
    """

    where: tuple[Any, ...]
    value: Any  # MISSING to remove it
    node: Any
    key: Any
    # Edits are accepted or left by group: OWN, an anchor, or REWRITE + a path.
    group: str
    is_insertion: bool = False


OWN = ""
REWRITE = "="  # a composed text that has changed too much to keep its parts


@dataclass(frozen=True)
class Change:
    """The edits of one group, for showing to the user."""

    group: str
    diffs: list[FieldDiff]


def _is_text(path: str) -> bool:
    return path.rsplit(".", 1)[-1] in LOCALES


def differences(event: dict, activity: dict, group_id: str) -> list[FieldDiff]:
    """What a pull would change; each diff has the server's value as server_value."""
    return plan_update(plain(event), activity, group_id).diffs


@functools.lru_cache(maxsize=8)
def plain_events(text: str) -> list[dict]:
    """Read the events of a file, for looking only."""
    return plain(parse_round_trip(text)[1]["events"])


def find_changes(text: str, index: int, activity: dict, group_id: str) -> list[Change]:
    """List what a pull would change, separately for each shared value."""
    diffs = differences(plain_events(text)[index], activity, group_id)
    if not diffs:
        return []
    event = parse_round_trip(text)[1]["events"][index]
    new, keys = _adapt(event, _server_version(activity), diffs)
    edits = _find_edits(event, new, keys, _same)
    groups = sorted({e.group for e in edits})
    if all(group == OWN for group in groups):
        return [Change(OWN, diffs)]

    current = plain(event)
    changes = [
        Change(
            group,
            diff_activities(
                join_texts(current),
                join_texts(_apply(current, [e for e in edits if e.group == group])),
            ),
        )
        for group in groups
    ]
    rest = [d for d in diffs if not any(_is_about(e, d) for e in edits)]
    if rest and groups[0] == OWN:
        changes[0].diffs.extend(rest)
    elif rest:
        changes.insert(0, Change(OWN, rest))
    return changes


def change_shared(text: str, index: int, activity: dict, group_id: str, anchor: str) -> str:
    """
    Return the text of an events file with an edit made in a shared value.

    Raises ValueError if the result would not be what the server has.
    """
    yaml, config = parse_round_trip(text)
    event = config["events"][index]
    before = differences(event, activity, group_id)
    had_channels = "channels" in event
    new, keys = _adapt(event, _server_version(activity), before)
    if ("channels" in event) != had_channels:
        raise ValueError("the number of places has changed too")

    edits = [e for e in _find_edits(event, new, keys, _same) if e.group == anchor]
    for edit in _in_order(edits):
        old = edit.node[edit.key] if _has(edit.node, edit.key) else None
        path = _path(edit.where)
        if edit.is_insertion:
            edit.node.insert(edit.key, edit.value)
        elif edit.value is MISSING:
            if isinstance(edit.node, CommentedMap):
                _remove(edit.node, edit.key)
            else:
                del edit.node[edit.key]
        elif _anchor(old) and not isinstance(old, (CommentedMap, CommentedSeq)):
            if not (isinstance(old, ScalarString) and isinstance(edit.value, str)):
                raise ValueError(f"cannot change *{_anchor(old)}")
            _replace_everywhere(config, old, type(old)(edit.value, anchor=_anchor(old)))
        else:
            edit.node[edit.key] = _changed(old, edit.value, path, _same, private=True, shared=True)
    ensure_anchors_dump(config)
    result = dump_to_string(yaml, config)

    after = differences(plain_events(result)[index], activity, group_id)
    if {d.path for d in after} - {d.path for d in before} or any(
        change.group == anchor for change in find_changes(result, index, activity, group_id)
    ):
        raise ValueError("this event uses the shared value in several places")
    return result


def events_that_differ(old: str, new: str) -> list[int]:
    """The positions of the events that are not the same in two versions of a file."""
    if old == new:
        return []
    before, after = (join_texts(plain_events(text)) for text in (old, new))
    return [i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]


def pull_event(
    text: str,
    index: int,
    activity: dict,
    group_id: str,
    leave: Collection[str] = (),
) -> str:
    """
    Return the text of an events file with one event as it is on the server.

    The event gets its own copy of the shared values that have changed. The
    groups of changes in ``leave`` are not made.

    Raises ValueError if that cannot be done without affecting anything else.
    """
    server = _server_version(activity)
    original = plain_events(text)

    def goal(same: Same) -> tuple[dict, set[str], list[Edit]]:
        # Always from the original file: a copy made on the way is not shared,
        # so it no longer shows which group an edit belongs to.
        event = parse_round_trip(source)[1]["events"][index]
        new, keys = _adapt(event, server, differences(event, activity, group_id))
        edits = _find_edits(event, new, keys, same)
        chosen = [e for e in edits if e.group not in leave]
        return _apply(plain(event), chosen), keys, [e for e in edits if e.group in leave]

    source = text
    wanted, _, left = goal(_same)

    # Writing everything again exactly is a last resort for differences that
    # looked insignificant one by one.
    open_diffs: list[FieldDiff] = []
    for same in (_same, _same, _identical, None):
        yaml, config = parse_round_trip(text)
        event = config["events"][index]
        diffs = differences(event, activity, group_id)
        open_diffs = [
            d
            for d in diffs
            if not any(_is_about(e, d) for e in left)
            or not _same("", _at(plain(event), d.path), _at(wanted, d.path))
        ]
        if not open_diffs:
            return text
        if same is None:
            break
        _adapt(event, server, diffs)
        new, keys, _ = goal(same)
        _merge(event, new, "", same, keys)
        ensure_anchors_dump(config)
        text = _restore_others(dump_to_string(yaml, config), index, original)
    paths = ", ".join(d.path for d in open_diffs)
    raise ValueError(f"cannot write these fields to the file; edit them by hand: {paths}")


def _server_version(activity: dict) -> dict:
    return _tidy(convert_activity_to_yaml_schema(activity))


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

def _identical(path: str, old: Any, new: Any) -> bool:
    if isinstance(old, list) and isinstance(new, str) and _is_text(path):
        return _same(path, old, new)
    if isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(
            _identical(f"{path}.{k}" if path else k, old[k], new[k]) for k in old
        )
    return plain(old) == plain(new)


def _same(path: str, old: Any, new: Any) -> bool:
    """Whether two values mean the same, so that the local spelling can stay."""
    if isinstance(old, list) and isinstance(new, str) and _is_text(path):
        old = "".join(str(part) for part in text_parts(old))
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
    if isinstance(old, list) and isinstance(new, list) and _is_text(path):
        return plain(old) == plain(new)  # the parts, and not only the text that they make
    if isinstance(old, date):
        old = old.isoformat()
    if old in _BLANK and new in _BLANK:
        return True
    return values_equal(path, old, new) or values_equal(path, new, old)


# ---------------------------------------------------------------------------
# Finding out where the changes belong
# ---------------------------------------------------------------------------

def _find_edits(event: CommentedMap, new: dict, keys: set[str], same: Same) -> list[Edit]:
    """Divide the change of the given keys into edits at the places that are written."""
    edits: list[Edit] = []

    def visit_map(node: CommentedMap, new: dict, where: tuple, shared: str, same: Same) -> None:
        if where and where[-1] == "address" and any(
            not same(k, node.get(k), new.get(k)) for k in {**node, **new} if k != "zoom"
        ):
            same = _identical  # the map pin belongs to the address
        for key in {**node, **new}:
            if not where and key not in keys:
                continue
            old, value = node.get(key), new.get(key)
            if same(_path((*where, key)), old, value):
                continue
            owner, anchor = _owner(node, key)
            if value is None:
                if key in node and isinstance(old, list) and _is_text(key):
                    visit(owner, key, value, (*where, key), anchor or shared, same)
                elif key in node:
                    edits.append(Edit((*where, key), MISSING, owner, key, anchor or shared))
            else:
                visit(owner, key, value, (*where, key), anchor or shared, same)

    def visit(node: Any, key: Any, new: Any, where: tuple, shared: str, same: Same) -> None:
        old = node[key] if _has(node, key) else None
        shared = _anchor(old) or shared
        path = _path(where)
        if isinstance(old, CommentedSeq) and _is_text(path) and not isinstance(new, list):
            found = _edits_in_parts(node, key, new, where, shared)
            edits.extend(found or [
                Edit(where, MISSING if new is None else new, node, key, REWRITE + path)
            ])
        elif isinstance(old, CommentedMap) and isinstance(new, dict):
            visit_map(old, new, where, shared, same)
        elif (
            isinstance(old, CommentedSeq)
            and isinstance(new, list)
            and any(isinstance(x, dict) for x in new)
            and len(old) == len(new)
            and all(i == j for j, i in _pairs(old, new, f"{path}[1]", same).items())
        ):
            for i, item in enumerate(new):
                if not same(f"{path}[1]", old[i], item):
                    visit(old, i, item, (*where, i), shared, same)
        else:
            edits.append(Edit(where, new, node, key, shared))

    visit_map(event, new, (), _anchor(event) or OWN, same)
    return edits


def _edits_in_parts(
    node: Any, key: Any, new: str | None, where: tuple, shared: str
) -> list[Edit]:
    """The edits of a text that is a list of parts, or none if they cannot be told apart."""
    old = node[key]
    leaves: list[tuple[tuple[int, ...], Any, str]] = []  # position, list, anchor

    def collect(node: CommentedSeq, at: tuple[int, ...], anchor: str) -> None:
        for i, item in enumerate(node):
            below = _anchor(item) or anchor
            if isinstance(item, CommentedSeq):
                collect(item, (*at, i), below)
            else:
                leaves.append(((*at, i), node, below))

    collect(old, (), shared)
    texts = [node[at[-1]] for at, node, _ in leaves]
    if new is None or not all(isinstance(text, str) for text in texts):
        return []
    found = split_edit(texts, [anchor == shared for _, _, anchor in leaves], new)
    if not found:
        return []
    if found[0].kind == "order":
        if any(len(at) > 1 for at, _, _ in leaves):
            return []
        return [Edit(where, [plain(old[p]) for p in found[0].order], node, key, shared)]

    def list_at(at: tuple[int, ...]) -> tuple[Any, str]:
        node, anchor = old, shared
        for i in at:
            node = node[i]
            anchor = _anchor(node) or anchor
        return node, anchor

    edits = []
    gone = {leaves[e.at][0] for e in found if e.kind == "delete"}
    if len(gone) == len(leaves):
        return []
    for edit in found:
        if edit.kind == "set":
            at, node, anchor = leaves[edit.at]
            edits.append(Edit((*where, *at), edit.text, node, at[-1], anchor))
        elif edit.kind == "insert":
            before = leaves[edit.at - 1][0] if edit.at else ()
            after = leaves[edit.at][0] if edit.at < len(leaves) else (len(old),)
            same_list = (a == b for a, b in zip(before, after, strict=False))
            depth = next((n for n, same in enumerate(same_list) if not same), 0)
            node, anchor = list_at(after[:depth])
            spot = after[: depth + 1]
            edits.append(Edit((*where, *spot), edit.text, node, spot[-1], anchor, True))
    for spot in {_highest_gone(at, gone, [leaf[0] for leaf in leaves]) for at in gone}:
        node, anchor = list_at(spot[:-1])
        edits.append(Edit((*where, *spot), MISSING, node, spot[-1], anchor))
    return edits


def _highest_gone(at: tuple, gone: set[tuple], leaves: list[tuple]) -> tuple:
    """The outermost list around a removed part of which nothing is left."""
    while len(at) > 1 and all(x in gone for x in leaves if x[: len(at) - 1] == at[:-1]):
        at = at[:-1]
    return at


def _in_order(edits: list[Edit]) -> list[Edit]:
    """Put first what does not move anything, and then the rest from the end."""
    moving = [e for e in edits if isinstance(e.where[-1], int) and (
        e.is_insertion or e.value is MISSING
    )]
    return [
        *(e for e in edits if e not in moving),
        *sorted(moving, key=lambda e: (e.where, not e.is_insertion), reverse=True),
    ]


def _apply(event: dict, edits: list[Edit]) -> dict:
    """Make edits in a plain copy of an event."""
    event = copy.deepcopy(event)
    for edit in _in_order(edits):
        node: Any = event
        for key in edit.where[:-1]:
            node = node[key]
        key = edit.where[-1]
        if edit.is_insertion:
            node.insert(key, edit.value)
        elif edit.value is MISSING:
            del node[key]
        else:
            node[key] = copy.deepcopy(edit.value)
    return event


def _at(event: dict, path: str) -> Any:
    """The value at the path of a diff, which counts places from one."""
    return get_nested(event, re.sub(r"\[(\d+)\]", lambda m: f"[{int(m[1]) - 1}]", path))


def _path(where: tuple) -> str:
    """The way the diffs write a path; they count places from one."""
    return "".join(f"[{k + 1}]" if isinstance(k, int) else f".{k}" for k in where).lstrip(".")


def _is_about(edit: Edit, diff: FieldDiff) -> bool:
    a, b = _path(edit.where), diff.path
    return a == b or a.startswith((f"{b}.", f"{b}[")) or b.startswith((f"{a}.", f"{a}[")) or (
        a.endswith("regions") and b.endswith("regions")
    )


def _has(node: Any, key: Any) -> bool:
    return key < len(node) if isinstance(node, list) else key in node


def _owner(node: CommentedMap, key: str) -> tuple[CommentedMap, str]:
    """The mapping where an inherited value is written, and the last anchor on the way."""
    if key not in {k for k, _ in node.non_merged_items()}:
        for source in _sources(node):
            if key in source:
                owner, anchor = _owner(source, key)
                return owner, anchor or _anchor(source) or OWN
    return node, OWN


def _replace_everywhere(node: Any, old: Any, new: Any) -> None:
    """Replace a value with an anchor also in all the places that refer to it."""
    seen = set()

    def visit(node: Any) -> None:
        if id(node) in seen or not isinstance(node, (CommentedMap, CommentedSeq)):
            return
        seen.add(id(node))
        items = (
            list(node.non_merged_items())
            if isinstance(node, CommentedMap)
            else list(enumerate(node))
        )
        for source in _sources(node) if isinstance(node, CommentedMap) else ():
            visit(source)
        for key, value in items:
            if value is old:
                node[key] = new
            else:
                visit(value)

    visit(node)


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
    with lines_after_stay(node):
        for key in old:
            below = f"{path}.{key}" if path else key
            if key in keys and new.get(key) is None and not same(below, old[key], None):
                _remove(node, key)
        for key, value in new.items():
            below = f"{path}.{key}" if path else key
            if key not in keys or value is None or same(below, old.get(key), value):
                continue
            node[key] = _changed(old.get(key), value, below, same, private=key in own)


def _changed(
    old: Any, new: Any, path: str, same: Same, *, private: bool, shared: bool = False
) -> Any:
    """
    The node to use for a new value: the old one edited, or else a copy of it.

    With ``shared`` it is edited even if others refer to it.
    """
    private = private and (shared or not _anchor(old))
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
        node = old if private else _own_copy(old, flat=True)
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
    # A value from another reading of the file would define its anchor again.
    if isinstance(new, ScalarString):
        return type(new)(new)
    if _anchor(new) and isinstance(new, (int, float)):
        return type(new)(new)
    return new


def _pairs(node: CommentedSeq, new: list, path: str, same: Same) -> dict[int, int]:
    """Pair equal items of two lists first, and then the rest in order."""
    pairs: dict[int, int] = {}
    for j, value in enumerate(new):
        i = next(
            (i for i, x in enumerate(node) if i not in pairs.values() and same(path, x, value)),
            None,
        )
        if i is not None:
            pairs[j] = i
    left = [i for i in range(len(node)) if i not in pairs.values()]
    pairs.update(zip([j for j in range(len(new)) if j not in pairs], left, strict=False))
    return pairs


def _merge_list(node: CommentedSeq, new: list, path: str, same: Same) -> None:
    pairs = _pairs(node, new, path, same)
    changed = [
        j for j, value in enumerate(new) if j not in pairs or not same(path, node[pairs[j]], value)
    ]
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
