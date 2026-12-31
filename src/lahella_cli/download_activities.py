"""
Fetching activities from the server and writing them as YAML.

Values that are the same as an anchor in the user's own file become references
to it, because the point of the YAML is to say shared things only once.
"""

import re
import sys
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq, merge_attrib
from ruamel.yaml.error import YAMLError
from ruamel.yaml.mergevalue import MergeValue
from ruamel.yaml.nodes import MappingNode, SequenceNode
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from . import __version__
from .auth_helper import BASE_URL
from .activity_diff import diff_activities
from .field_mapping import (
    LOCALES,
    Transformer,
    get_nested,
    html_texts_equal,
    timestamp_to_date,
)
from .update_payload import hidden_content, unknown_fields
from .validate import plain
from .yaml_file import dump_to_string, ensure_anchors_dump, list_indentation

EVENTS_FILE = Path("events.yaml")
SCHEMA_URL = (
    "https://raw.githubusercontent.com/jkseppan/lahella-cli/"
    f"v{__version__}/src/lahella_cli/schema.json"
)


def _section_span(text: str, key: str) -> tuple[int, int] | None:
    """Where a top-level key and its value are in a YAML text, up to the next key."""
    root = YAML().compose(text)
    if not isinstance(root, MappingNode) or root.flow_style:
        return None
    starts = {key_node.value: key_node.start_mark.index for key_node, _ in root.value}
    if key not in starts:
        return None
    start = starts[key]
    return start, min((s for s in starts.values() if s > start), default=len(text))


def _restore_defaults(text: str, original: str | None) -> str:
    """Replace the defaults section by the user's own text.

    A YAML dump normalizes the layout, and loses some comments and anchor names.
    """
    span = _section_span(text, "defaults")
    if original is None or span is None:
        return text
    start, end = span
    if not original.endswith("\n"):
        original += "\n"
    restored = text[:start] + original + text[end:]
    try:
        YAML().load(restored)
    except YAMLError:
        # The section can depend on the rest of its file, such as an anchor above it.
        return text
    return restored


class TemplateMatcher:
    """Matches downloaded data against templates from events.yaml."""

    def __init__(self, events_file: Path = EVENTS_FILE):
        self.defaults = {}
        self.anchors: dict[str, CommentedMap] = {}
        self.events_key: str = "events"
        self._template_defaults: CommentedMap | None = None
        self.defaults_text: str | None = None
        self._load_defaults(events_file)

    def _load_defaults(self, events_file: Path) -> None:
        """Load defaults section from events.yaml."""
        if not events_file.exists():
            return

        yaml = YAML()
        yaml.preserve_quotes = True
        text = events_file.read_text(encoding="utf-8")
        config = yaml.load(text)

        defaults = (config or {}).get("defaults") or CommentedMap()
        self.defaults = defaults
        self._template_defaults = defaults
        if defaults and (span := _section_span(text, "defaults")):
            self.defaults_text = text[slice(*span)]

        self._extract_all_anchors(defaults)

    def get_template_defaults(self) -> CommentedMap:
        """Return the template's defaults structure for use in output."""
        if self._template_defaults is None:
            return CommentedMap()
        ensure_anchors_dump(self._template_defaults)
        return self._template_defaults

    def _get_anchor_name(self, obj) -> str | None:
        """Get the anchor name from a ruamel.yaml object if it has one."""
        if hasattr(obj, 'anchor') and obj.anchor and obj.anchor.value:
            return obj.anchor.value
        return None

    def _extract_all_anchors(self, obj, path: str = "") -> None:
        """Collect all anchors below a node by name."""
        anchor_name = self._get_anchor_name(obj)
        if anchor_name:
            self.anchors[anchor_name] = obj

        if isinstance(obj, dict):
            for key, value in obj.items():
                new_path = f"{path}.{key}" if path else key
                self._extract_all_anchors(value, new_path)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                new_path = f"{path}[{i}]"
                self._extract_all_anchors(item, new_path)

    def _texts_match(self, text1: str | dict, text2: str | dict) -> bool:
        """
        Check if two text values match.

        For HTML strings, compares the extracted text content, ignoring
        HTML structure differences (tag attributes, whitespace between tags).
        For dicts (translations), compares each language key.
        """
        if isinstance(text1, dict) and isinstance(text2, dict):
            return set(text1) == set(text2) and all(
                self._texts_match(text1[lang], text2[lang]) for lang in text1
            )
        elif isinstance(text1, str) and isinstance(text2, str):
            if "<" in text1 or "<" in text2:
                return html_texts_equal(text1, text2)
            return text1 == text2
        return False

    def _values_match(self, val1, val2) -> bool:
        """Check if two values match (deep comparison)."""
        if isinstance(val1, dict) and isinstance(val2, dict):
            if set(val1.keys()) != set(val2.keys()):
                return False
            return all(self._values_match(val1[k], val2[k]) for k in val1)
        if isinstance(val1, (list, CommentedSeq)) and isinstance(val2, (list, CommentedSeq)):
            if len(val1) != len(val2):
                return False
            try:
                return sorted(val1) == sorted(val2)
            except TypeError:
                # Dictionaries have no order to sort by. This is quadratic, but
                # the lists are short.
                used = [False] * len(val2)
                for item1 in val1:
                    for i, item2 in enumerate(val2):
                        if not used[i] and self._values_match(item1, item2):
                            used[i] = True
                            break
                    else:
                        return False
                return True
        return val1 == val2

    def try_match_any_anchor(self, value) -> CommentedMap | None:
        """
        Try to match value against any known anchor.

        Returns the anchor object if a match is found, None otherwise.
        """
        if not isinstance(value, dict) or not value:
            return None

        # Check if this looks like translatable text (has language keys)
        is_text = set(value) <= {"fi", "en", "sv"}

        for _anchor_name, anchor_obj in self.anchors.items():
            if not isinstance(anchor_obj, dict):
                continue

            if is_text:
                if self._texts_match(value, anchor_obj):
                    return anchor_obj
            else:
                if self._values_match(value, anchor_obj):
                    return anchor_obj

        return None

    def apply_anchors(self, obj):
        """
        Recursively walk an object and replace matching values with anchor refs.

        Returns a new object with anchor references where matches are found.
        Preserves merge keys (<<: *anchor) from the original object.
        """
        if isinstance(obj, dict):
            result = CommentedMap()
            if hasattr(obj, merge_attrib):
                setattr(result, merge_attrib, getattr(obj, merge_attrib))
            for key, value in obj.items():
                anchor_obj = self.try_match_any_anchor(value)
                if anchor_obj is not None:
                    result[key] = anchor_obj
                elif isinstance(value, (dict, list)):
                    result[key] = self.apply_anchors(value)
                else:
                    result[key] = value
            return result
        elif isinstance(obj, list):
            result = CommentedSeq()
            for item in obj:
                anchor_obj = self.try_match_any_anchor(item)
                if anchor_obj is not None:
                    result.append(anchor_obj)
                elif isinstance(item, (dict, list)):
                    result.append(self.apply_anchors(item))
                else:
                    result.append(item)
            return result
        return obj

    def find_partial_match(
            self, obj: dict, skip_fields: set | None = None
    ) -> tuple[CommentedMap | None, dict, set]:
        """
        Find the best anchor for partial matching (merge key usage).

        Returns (anchor_object, overrides, matched_fields) or (None, {}, set()).

        An anchor is a candidate if:
        1. If anchor has 'type', obj must have matching 'type'
        2. Using the merge key provides net benefit (matches > overrides)
        """
        if not isinstance(obj, dict) or not obj:
            return None, {}, set()

        if skip_fields is None:
            skip_fields = set()

        # Skip text-like objects (only have language keys)
        if set(obj.keys()) <= {"fi", "en", "sv"}:
            return None, {}, set()

        best_anchor = None
        best_overrides = {}
        best_matched = set()
        best_score = 0

        for _anchor_name, anchor_obj in self.anchors.items():
            if not isinstance(anchor_obj, dict):
                continue

            # Skip text-like anchors
            if set(anchor_obj.keys()) <= {"fi", "en", "sv"}:
                continue

            # Another type of place or activity needs other fields.
            if "type" in anchor_obj and obj.get("type") != anchor_obj.get("type"):
                continue

            if any(key not in obj for key in anchor_obj):
                # YAML has no way to remove a merged field, so using this
                # anchor would add something the activity does not have.
                continue

            matched, overrides = self._calculate_partial_match(obj, anchor_obj, skip_fields)
            score = len(matched) - len(overrides)

            if score > best_score:
                best_score = score
                best_anchor = anchor_obj
                best_overrides = overrides
                best_matched = matched

        if best_score > 0:
            return best_anchor, best_overrides, best_matched
        return None, {}, set()

    def _calculate_partial_match(
            self, obj: dict, anchor: dict, skip_fields: set
    ) -> tuple[set, dict]:
        """
        Calculate which fields match and which need overriding.

        Returns (matched_fields, overrides_dict).
        Only counts as match if field exists in BOTH anchor and obj with same value.
        """
        matched = set()
        overrides = {}

        for key, anchor_val in anchor.items():
            if key in skip_fields:
                continue
            if self._values_match(obj.get(key), anchor_val):
                matched.add(key)
            else:
                overrides[key] = obj[key]

        return matched, overrides

    def apply_partial_matching(self, obj, skip_fields: tuple | None = None):
        """
        Recursively apply merge keys for partial matches throughout object tree.

        Skip_fields are preserved in output but not considered for matching.
        """
        if skip_fields is None:
            skip_fields = ("_key", "_status", "title")

        if isinstance(obj, dict):
            anchor, overrides, matched = self.find_partial_match(obj, set(skip_fields))

            if anchor is not None:
                result = CommentedMap()

                for key in skip_fields:
                    if key in obj:
                        result[key] = obj[key]

                set_merge_key(result, anchor)

                for key, value in overrides.items():
                    if isinstance(value, (dict, list)):
                        result[key] = self.apply_partial_matching(value, skip_fields=())
                    else:
                        result[key] = value

                for key in obj:
                    if key in skip_fields or key in matched or key in overrides:
                        continue
                    value = obj[key]
                    if isinstance(value, (dict, list)):
                        result[key] = self.apply_partial_matching(value, skip_fields=())
                    else:
                        result[key] = value

                return result

            result = CommentedMap()
            if hasattr(obj, merge_attrib):
                setattr(result, merge_attrib, getattr(obj, merge_attrib))
            for key, value in obj.items():
                if isinstance(value, (dict, list)):
                    result[key] = self.apply_partial_matching(value, skip_fields=())
                else:
                    result[key] = value
            return result

        elif isinstance(obj, list):
            result = CommentedSeq()
            for item in obj:
                if isinstance(item, (dict, list)):
                    result.append(self.apply_partial_matching(item, skip_fields=()))
                else:
                    result.append(item)
            return result

        return obj


def fetch_activities(session, group_id: str, limit: int = 100, skip: int = 0) -> dict:
    """Fetch activities from the API with pagination."""
    url = f"{BASE_URL}/v1/activities"
    params = {
        "groups[0]": group_id,
        "links[groups]": "true",
        "total": "true",
        "limit": limit,
        "skip": skip,
        "text": "",
    }

    response = session.get(url, params=params)
    response.raise_for_status()
    return _json_object(response)


def _json_object(response) -> dict:
    """The response body, or ValueError if it is not what the API should return."""
    result = response.json()
    if not isinstance(result, dict):
        raise TypeError("unexpected answer from the server: not a JSON object")
    if result.get("status") in ("Failure", "Timeout"):
        raise ValueError(f"the server reports: {result.get('message') or result['status']}")
    return result


def fetch_all_activities(session, group_id: str) -> list:
    """
    Fetch all activities with automatic pagination.

    Raises ValueError if the answer does not make sense, so that a problem on
    the server cannot pass for an organisation without activities.
    """
    all_items: list[dict] = []
    limit = 100

    while True:
        result = fetch_activities(session, group_id, limit=limit, skip=len(all_items))
        items = result.get("items")
        if not isinstance(items, list) or not all(
            isinstance(x, dict) and x.get("_key") for x in items
        ):
            raise ValueError("unexpected answer from the server: no list of activities")
        all_items.extend(items)

        if not result.get("hasMore", False):
            break
        if not items:
            raise ValueError("unexpected answer from the server: the list ends too early")
        print(f"Fetched {len(all_items)} activities...", file=sys.stderr)

    if len({x["_key"] for x in all_items}) != len(all_items):
        raise ValueError("the server listed the same activity twice; try again")
    return all_items


def fetch_activity_by_id(session, activity_id: str) -> dict:
    """Fetch a single activity by ID."""
    url = f"{BASE_URL}/v1/activities/{activity_id}"
    params = {"links[files]": "true"}

    response = session.get(url, params=params)
    response.raise_for_status()
    activity = _json_object(response)
    if str(activity.get("_key")) != str(activity_id) or not isinstance(
        activity.get("traits"), dict
    ):
        raise ValueError(f"unexpected answer from the server: not activity {activity_id}")
    return activity


def convert_activity_to_yaml_schema(activity: dict) -> dict:
    """Convert API activity response to our YAML schema format using Transformer."""
    transformer = Transformer()
    return transformer.api_to_yaml(activity)


def get_activity_status(activity: dict) -> str:
    """Get a human-readable status for an activity."""
    status = activity.get("status")
    if status:
        return status

    tags = activity.get("tags", {})
    visibility = tags.get("visibility", {})
    vis_start = visibility.get("start", 0)
    vis_end = visibility.get("end", 0)

    now_ms = datetime.now().timestamp() * 1000

    if vis_end and vis_end < now_ms:
        return "expired"
    elif vis_start and vis_start > now_ms:
        return "pending"
    else:
        return "unknown"


def last_date(activity: dict) -> date | None:
    """The date of the last session at any place, or None if it is not known."""
    days = []
    for channel in get_nested(activity, "traits.channels", []):
        for event in channel.get("events") or []:
            ends = [event.get("end"), (event.get("recurrence") or {}).get("end")]
            if (event.get("recurrence") or {}).get("daySpecificTimes"):
                ends = ends[1:]  # the other one is not used in weekly activities
            known = [timestamp_to_date(end) for end in ends if end]
            if not known:
                return None
            days.append(max(known))
    return date.fromisoformat(max(days)) if days else None


def list_activities(activities: list) -> None:
    """Print a summary list of activities."""
    print(f"Found {len(activities)} activities:\n")
    for i, activity in enumerate(activities, 1):
        key = activity.get("_key", "?")
        status = get_activity_status(activity)
        traits = activity.get("traits", {})
        translations = traits.get("translations", {})
        name = next(
            (n for loc in LOCALES if (n := translations.get(loc, {}).get("name"))), "Untitled"
        )
        last = last_date(activity)
        ended = f", ended {last}" if last and last < date.today() else ""
        print(f"  {i}. [{key}] {name} ({status}{ended})")


def set_merge_key(target: CommentedMap, source: CommentedMap, position: int = 0) -> None:
    """Set a merge key (<<: *anchor) on a CommentedMap."""
    mv = MergeValue()
    mv.merge_pos = position
    mv.append(source)
    setattr(target, merge_attrib, mv)


def apply_template_matching(events: list, matcher: TemplateMatcher) -> tuple[CommentedMap, list]:
    """
    Apply template matching to events and return structure with anchors/aliases.

    Returns:
        (defaults_section, events_list) - defaults with anchors, events with aliases
    """
    defaults = matcher.get_template_defaults()
    processed_events = CommentedSeq()

    for event in events:
        # Merge keys first: they need the plain values that aliases would replace.
        cm = matcher.apply_partial_matching(event)
        cm = matcher.apply_anchors(cm)
        processed_events.append(cm)

    return defaults, processed_events


def _quote_times(obj):
    """Quote HH:MM strings: YAML 1.1 parsers (PyYAML) read bare 18:00 as 1080."""
    if isinstance(obj, dict):
        return {k: _quote_times(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_quote_times(v) for v in obj]
    if isinstance(obj, str) and re.fullmatch(r"\d{1,2}:\d{2}", obj):
        return DoubleQuotedScalarString(obj)
    return obj


def build_yaml_document(activities: list, templates: Path, schema: str = SCHEMA_URL) -> str:
    """Convert activities to an events file, with a link to a schema for editors."""
    matcher = TemplateMatcher(templates)

    def assemble(defaults: CommentedMap, events: list) -> str:
        result = CommentedMap()
        result["$schema"] = schema
        result.yaml_set_start_comment(f"yaml-language-server: $schema={schema}")
        result["defaults"] = defaults
        result[matcher.events_key] = events
        return _restore_defaults(_dump(result, 4, 2), matcher.defaults_text)

    return _write_events(activities, matcher, assemble)


def add_to_document(text: str, activities: list, file: Path) -> str:
    """
    Return the text of an events file with activities added at the end of its events.

    The rest of the text stays as it is, except that an empty list loses its
    brackets. Raises ValueError if that cannot be done.
    """
    matcher = TemplateMatcher(file)
    place = _end_of_events(text)
    indent = " " * place.dash
    separator = "\n" if place.is_spaced else ""
    sequence, offset = list_indentation(text) or (4, 2)

    def assemble(defaults: CommentedMap, events: list) -> str:
        document = _dump(CommentedMap(defaults=defaults, events=events), sequence, offset)
        start, end = _section_span(document, "events") or (0, 0)
        lines = []
        for line in document[start:end].rstrip("\n").split("\n")[1:]:
            indentation, rest = line[:sequence], line[sequence:]
            if indentation.strip() == "-":
                lines.append(f"{separator}{indent}{'-'.ljust(place.content - place.dash)}{rest}")
            else:
                lines.append(rest and " " * place.content + rest)
        return place.before + "".join(f"{line}\n" for line in lines) + place.after

    result = _write_events(activities, matcher, assemble)
    problem = "nothing can be added to `events:` without changing something else; do it by hand"
    try:
        before, after = (plain(YAML().load(t)) for t in (text, result))
    except YAMLError as e:
        raise ValueError(problem) from e
    n_old = len(before["events"])
    added = after["events"][n_old:]
    after["events"] = after["events"][:n_old]
    if before != after or len(added) != len(activities) or any(
        diff_activities(copy, convert_activity_to_yaml_schema(activity))
        for copy, activity in zip(added, activities, strict=True)
    ):
        raise ValueError(problem)
    return result


class _Place(NamedTuple):
    """Where and how to add an event to a file."""

    before: str
    after: str
    dash: int  # column
    content: int  # column
    is_spaced: bool  # whether there are blank lines between the events


def _end_of_events(text: str) -> _Place:
    """Find the place for a new event, or raise ValueError if there is none."""
    in_brackets = (
        "`events:` is a list in brackets; write each event on lines of its own, starting "
        "with a dash, so that more can be added"
    )
    root = YAML().compose(text)
    if not isinstance(root, MappingNode):
        raise ValueError("there is no `events:` list")  # noqa: TRY004
    span = _section_span(text, "events")
    node = next((value for key, value in root.value if key.value == "events"), None)
    if span is None or not isinstance(node, SequenceNode):
        raise ValueError(in_brackets)
    start, end = span
    if not start < node.start_mark.index < end:
        raise ValueError("`events:` refers to a list elsewhere, so nothing can be added to it")

    if node.flow_style:
        if node.value:
            raise ValueError(in_brackets)
        before = text[: node.start_mark.index].rstrip(" ")
        end -= node.end_mark.index - len(before)
        text = before + text[node.end_mark.index :]
        sequence, dash = list_indentation(text) or (4, 2)
        content = sequence
        is_spaced = False
    else:
        item = node.value[-1].start_mark
        position = text.rindex("-", 0, item.index)
        dash = position - (text.rfind("\n", 0, position) + 1)
        content = item.column if item.index - position == item.column - dash else dash + 2
        is_spaced = len(node.value) > 1 and bool(
            re.search(r"\n[ \t]*\n([ \t]*#.*\n)*[ \t]*\Z", text[:position])
        )

    lines = text[start:end].split("\n")
    # Blank lines and comments at the margin belong to what comes next.
    while not lines[-1].strip() or lines[-1].startswith("#"):
        lines.pop()
    head = text[:start] + "\n".join(lines)
    return _Place(f"{head}\n", text[len(head) + 1 :], dash, content, is_spaced)


def _dump(document: CommentedMap, sequence: int, offset: int) -> str:
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.width = 1_000_000
    yaml.indent(mapping=2, sequence=sequence, offset=offset)
    return dump_to_string(yaml, document)


def _write_events(
    activities: list, matcher: TemplateMatcher, assemble: Callable[[CommentedMap, list], str]
) -> str:
    """
    Express activities with the templates, as the last events of a document.

    ``assemble`` makes the text from the defaults and the events. Templates are
    only a convenience, so the result is read back, and any event that does not
    come back exactly as the server has it is spelled out.
    """
    events = [_quote_times(convert_activity_to_yaml_schema(a)) for a in activities]
    defaults, processed_events = apply_template_matching(events, matcher)
    text = assemble(defaults, processed_events)
    try:
        reloaded = (YAML().load(text)[matcher.events_key] or [])[-len(events) :]
    except YAMLError:  # an anchor can be defined only after the events
        reloaded = [{}] * len(events)
    changed = False
    for i, (event, copy) in enumerate(zip(events, reloaded, strict=True)):
        if diff_activities(copy, event):
            processed_events[i] = event
            changed = True
    return assemble(defaults, processed_events) if changed else text


def report_surprises(activities: list) -> None:
    """Tell the user (on stderr) what the YAML leaves out."""
    unknown: dict[str, int] = {}
    for activity in activities:
        for name in unknown_fields(activity):
            unknown[name] = unknown.get(name, 0) + 1
        notes = hidden_content(activity)
        if notes:
            print(
                f"Note: {activity.get('_key')} has {'; '.join(notes)}. "
                "Not in the YAML. Kept when you push, unless you remove the place "
                "or change the type of schedule.",
                file=sys.stderr,
            )
    if unknown:
        print(
            "Note: the server sent fields that this version does not know; "
            "Lähellä.fi may have changed its data model. They are kept when you push:",
            file=sys.stderr,
        )
        for name, count in sorted(unknown.items()):
            print(f"  {name} ({count} activities)", file=sys.stderr)
