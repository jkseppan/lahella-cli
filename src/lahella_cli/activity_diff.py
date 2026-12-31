"""
Finding and showing the differences between two versions of an activity.

The same content can come back from the website with different HTML or in a
different order, so only what makes a difference to a reader counts.
"""

import difflib
import os
import re
import sys
import textwrap
from dataclasses import dataclass
from typing import Any

from .field_mapping import (
    html_texts_equal,
    FIELD_MAPPINGS,
    REGISTRATION_MAPPINGS,
    LOCATION_MAPPINGS,
    SCHEDULE_MAPPINGS,
    LOCALES,
)


@dataclass
class FieldDiff:
    """Represents a difference in a single field between local and server state."""

    path: str
    local_value: Any
    server_value: Any

    def __str__(self) -> str:
        return f"{self.path}: {self.server_value!r} -> {self.local_value!r}"


HTML_FIELDS = {
    f"{field}.{loc}"
    for field in (
        "summary",
        "description",
        "pricing.info",
        "registration.info",
        "location.summary",
    )
    for loc in LOCALES
}

# Lists whose order means nothing.
SET_FIELDS = {
    "categories.themes",
    "categories.formats",
    "categories.locales",
    "demographics.age_groups",
    "demographics.gender",
    "location.regions",
    "location.accessibility",
    "regions",
    "schedule.exclude",
}

# In activities with several places the same fields sit below "channels[n].".
_CHANNEL_PREFIX = re.compile(r"^channels\[\d+\]\.")


def _build_default_values() -> dict[str, Any]:
    """
    Build a mapping from YAML field paths to their default values.

    Returns a dict like {"registration.required": True, "pricing.type": "paid", ...}
    """
    defaults = {}
    all_mappings = (
        FIELD_MAPPINGS + REGISTRATION_MAPPINGS + LOCATION_MAPPINGS + SCHEDULE_MAPPINGS
    )
    for mapping in all_mappings:
        if mapping.default is not None:
            defaults[mapping.yaml_path] = mapping.default
    return defaults


DEFAULT_VALUES = _build_default_values()


def values_equal(
    path: str, local_val: Any, server_val: Any
) -> bool:
    """
    Compare two values at the given path.

    A value missing from the YAML means its default, because that is what
    would be sent.
    """
    path = _CHANNEL_PREFIX.sub("", path)
    if local_val is None and path in DEFAULT_VALUES:
        local_val = DEFAULT_VALUES[path]

    if local_val == server_val:
        return True

    if path in HTML_FIELDS:
        local_str = local_val if isinstance(local_val, str) else ""
        server_str = server_val if isinstance(server_val, str) else ""
        return html_texts_equal(local_str, server_str)

    if path in SET_FIELDS and isinstance(local_val, list) and isinstance(server_val, list):
        return set(local_val) == set(server_val)

    return False


def _flatten_dict(d: dict, prefix: str = "") -> dict[str, Any]:
    """
    Flatten a nested dict into dot-notation paths.

    Example:
        {"a": {"b": 1, "c": 2}} -> {"a.b": 1, "a.c": 2}
    """
    result = {}
    for key, value in d.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(_flatten_dict(value, path))
        else:
            result[path] = value
    return result


# These describe the copy on the server and are never sent.
IGNORED_FIELDS = {
    "_key",
    "_status",
}

# The website works these out from the address, so their absence from the YAML
# is not an edit.
SERVER_GENERATED_SUFFIXES = {
    ".coordinates",
    ".zoom",
}


def _is_server_generated_field(path: str) -> bool:
    """Check if a field path matches a server-generated field pattern."""
    return any(path.endswith(suffix) for suffix in SERVER_GENERATED_SUFFIXES)


def _strip_server_only_fields(local_obj: Any, server_obj: Any) -> tuple[Any, Any]:
    """
    Strip server-generated fields from server that don't exist in local.

    Returns (local_stripped, server_stripped) where server has coordinates/zoom
    removed only if local doesn't have them.
    """
    if isinstance(local_obj, dict) and isinstance(server_obj, dict):
        local_result = {}
        server_result = {}
        all_keys = set(local_obj.keys()) | set(server_obj.keys())

        for key in all_keys:
            local_val = local_obj.get(key)
            server_val = server_obj.get(key)

            if key in ("coordinates", "zoom") and key not in local_obj:
                continue

            if local_val is not None and server_val is not None:
                local_stripped, server_stripped = _strip_server_only_fields(
                    local_val, server_val
                )
                local_result[key] = local_stripped
                server_result[key] = server_stripped
            elif local_val is not None:
                local_result[key] = local_val
            elif server_val is not None:
                server_result[key] = server_val

        return local_result, server_result

    if isinstance(local_obj, list) and isinstance(server_obj, list):
        if len(local_obj) != len(server_obj):
            return local_obj, server_obj
        local_result = []
        server_result = []
        for local_item, server_item in zip(local_obj, server_obj, strict=False):
            l_stripped, s_stripped = _strip_server_only_fields(local_item, server_item)
            local_result.append(l_stripped)
            server_result.append(s_stripped)
        return local_result, server_result

    return local_obj, server_obj


def diff_activities(
    local: dict,
    server: dict,
    ignore_metadata: bool = True,
) -> list[FieldDiff]:
    """
    Compare local and server activity and return list of differences.

    Args:
        local: Activity dict from local YAML
        server: Activity dict from server
        ignore_metadata: If True, ignore _key, _status fields

    Returns:
        List of FieldDiff objects describing each difference
    """
    diffs: list[FieldDiff] = []

    local_stripped, server_stripped = _strip_server_only_fields(local, server)

    local_flat = _flatten_dict(local_stripped)
    server_flat = _flatten_dict(server_stripped)

    all_paths = set(local_flat.keys()) | set(server_flat.keys())

    for path in sorted(all_paths):
        if ignore_metadata and path in IGNORED_FIELDS:
            continue

        local_val = local_flat.get(path)
        server_val = server_flat.get(path)

        if local_val is None and _is_server_generated_field(path):
            continue

        if not values_equal(path, local_val, server_val):
            diffs.append(FieldDiff(
                path=path,
                local_value=local_val,
                server_value=server_val,
            ))

    # The server knows nothing about local files. With the same id, the picture
    # has been uploaded already.
    local_image_id = local_flat.get("image.id")
    server_image_id = server_flat.get("image.id")
    if local_image_id and server_image_id and local_image_id == server_image_id:
        diffs = [d for d in diffs if d.path != "image.path"]

    return diffs


_RESET = "\033[0m"
_BOLD = "\033[1m"
_CYAN = "\033[36m"
_GREEN = "\033[32m"
_RED = "\033[31m"
_MAGENTA = "\033[35m"

# In texts longer than this it is hard to spot a change, so only the changed
# words are marked instead of showing both versions.
SHORT_VALUE_THRESHOLD = 60

# Together with the indentation, this fits in a terminal of 100 columns.
_DIFF_WRAP_WIDTH = 94



def _should_use_color(color: bool | None) -> bool:
    """Resolve the effective color setting: explicit override, else auto-detect."""
    if color is not None:
        return color
    if os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def _colorize(text: str, code: str, enabled: bool) -> str:
    """Wrap text in an ANSI color code, unless coloring is disabled."""
    if not enabled or not code:
        return text
    return f"{code}{text}{_RESET}"


def format_menu(choices: dict[str, str], color: bool | None = None) -> str:
    """List the keys that can be pressed, in a colour that the diffs do not use."""
    enabled = _should_use_color(color)
    return "\n".join(
        f"    {_colorize(key, _BOLD + _MAGENTA, enabled)}  {_colorize(text, _BOLD, enabled)}"
        for key, text in choices.items()
    )


def format_question(text: str, keys: str, color: bool | None = None) -> str:
    """A question in the style of the menu."""
    enabled = _should_use_color(color)
    return f"{_colorize(text, _BOLD, enabled)} {_colorize(keys, _BOLD + _MAGENTA, enabled)}"


def format_diffs(
    diffs: list[FieldDiff], color: bool | None = None, *, to_local: bool = False
) -> str:
    """
    Format a list of diffs for display to users.

    Args:
        diffs: List of FieldDiff objects, as produced by diff_activities().
        color: True/False force colorized output on/off. None (default)
            auto-detects based on sys.stdout.isatty() (and respects the
            NO_COLOR environment variable).
        to_local: Show how the local values would change to those of the
            server (as in pull), instead of the other way round (as in push).

    Returns a human-readable string showing what changes.
    """
    if not diffs:
        return "No changes detected."

    enabled = _should_use_color(color)
    lines = []
    labels = ("local", "server") if to_local else ("server", "local")
    for diff in diffs:
        path_str = _colorize(diff.path, _BOLD + _CYAN, enabled)
        old, new = diff.server_value, diff.local_value
        if to_local:
            old, new = new, old
        if old is None:
            marker = _colorize("+", _GREEN, enabled)
            value = _colorize(_format_value(new), _GREEN, enabled)
            lines.append(f"  {marker} {path_str}: {value}")
        elif new is None:
            marker = _colorize("-", _RED, enabled)
            value = _colorize(_format_value(old), _RED, enabled)
            lines.append(f"  {marker} {path_str}: {value}")
        else:
            marker = _colorize("~", _CYAN, enabled)
            lines.append(f"  {marker} {path_str}:")
            lines.extend(_format_changed_value(old, new, labels, enabled))

    return "\n".join(lines)


def _format_changed_value(
    old: Any, new: Any, labels: tuple[str, str], enabled: bool
) -> list[str]:
    """Render the body of a '~' (changed) diff entry, choosing the best display form."""
    if (
        isinstance(old, str)
        and isinstance(new, str)
        and (len(old) > SHORT_VALUE_THRESHOLD or len(new) > SHORT_VALUE_THRESHOLD)
    ):
        return _format_text_diff(old, new, enabled)

    if isinstance(old, list) and isinstance(new, list):
        list_diff = _format_list_diff(old, new, enabled)
        if list_diff is not None:
            return list_diff

    width = max(map(len, labels)) + 1
    return [
        f"      {label + ':':{width}} {_colorize(_format_value(value), color, enabled)}"
        for label, value, color in zip(labels, (old, new), (_RED, _GREEN), strict=True)
    ]


def _format_list_diff(
    old: list, new: list, enabled: bool
) -> list[str] | None:
    """
    Render list diffs as one-per-line added/removed entries (set difference).

    Returns None if that is not possible, because the items are not hashable
    or only their order differs.
    """
    try:
        new_set = set(new)
        old_set = set(old)
    except TypeError:
        return None

    removed = [v for v in old if v not in new_set]
    added = [v for v in new if v not in old_set]

    if not removed and not added:
        return None

    lines = []
    for value in removed:
        marker = _colorize("-", _RED, enabled)
        lines.append(f"      {marker} {_colorize(repr(value), _RED, enabled)}")
    for value in added:
        marker = _colorize("+", _GREEN, enabled)
        lines.append(f"      {marker} {_colorize(repr(value), _GREEN, enabled)}")
    return lines


# Unchanged stretches shorter than this are shown as part of the change around them.
_MIN_COMMON_WORDS = 3
# Replacements longer than this put the old and new text on separate lines.
_LONG_CHANGE_WORDS = 8

_DEL, _INS, _END_DEL, _END_INS = "\x01", "\x02", "\x03", "\x04"
_MARKS = {_DEL: "[-", _INS: "{+", _END_DEL: "-]", _END_INS: "+}"}


def without_direction(html: str) -> str:
    """Drop the dir="ltr" that the website's editor adds to everything."""
    return re.sub(r'(<\w+(?:\s[^<>]*?)?)\s+dir="ltr"(?=[\s>])', r"\1", html)


def _text_tokens(text: str) -> list[str]:
    """
    Split a text into words and HTML tags, each with the space that follows it.

    Leaves out the editor's dir="ltr", which makes no difference to a reader.
    Paragraphs and list items end with a line break.
    """
    text = re.sub(r"\s+", " ", without_direction(text))
    text = re.sub(r"(</(?:p|li|ul|ol|h\d)>|<(?:ul|ol)>|<br ?/?>)\s*(?!</li>|$)", r"\1\n", text)
    return re.findall(r"<[^>]*>\s*|[^\s<]+\s*|<", text)


def _is_word(token: str) -> bool:
    return not token.startswith("<")


def _changes(old: list[str], new: list[str]) -> list[tuple[list[str], list[str], bool]]:
    """Align two texts into (old, new, is_changed) stretches, without tiny common ones."""
    matcher = difflib.SequenceMatcher(
        None, [t.strip() for t in old], [t.strip() for t in new], autojunk=False
    )
    result: list[tuple[list[str], list[str], bool]] = []
    opcodes = matcher.get_opcodes()
    for n, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        words = sum(map(_is_word, old[i1:i2]))
        between_changes = 0 < n < len(opcodes) - 1
        changed = tag != "equal" or (between_changes and words < _MIN_COMMON_WORDS)
        if result and changed and result[-1][2]:
            result[-1][0].extend(old[i1:i2])
            result[-1][1].extend(new[j1:j2])
        else:
            result.append((old[i1:i2], new[j1:j2], changed))
    return result


def _without_unchanged(paragraphs: list[str]) -> list[str]:
    """Shorten stretches of paragraphs where nothing has changed."""
    result: list[str] = []
    unchanged: list[str] = []
    in_change = False
    for paragraph in [*paragraphs, None]:
        if paragraph is not None and not in_change and not any(m in paragraph for m in _MARKS):
            unchanged.append(paragraph)
            continue
        result += ["…"] if sum(map(len, unchanged)) > _DIFF_WRAP_WIDTH else unchanged
        unchanged = []
        if paragraph is not None:
            result.append(paragraph)
            last = max(paragraph.rfind(m) for m in _MARKS)
            in_change = paragraph[last] in (_DEL, _INS) if last >= 0 else in_change
    return result


def _format_text_diff(old_text: str, new_text: str, enabled: bool) -> list[str]:
    """
    Render an inline diff between two long text values.

    Deletions are shown as [-old words-] in red, insertions as {+new words+}
    in green. Only paragraphs with changes are shown, soft-wrapped to a
    readable width.
    """
    old, new = _text_tokens(old_text), _text_tokens(new_text)
    if [t.strip() for t in old] == [t.strip() for t in new]:
        old, new = [old_text], [new_text]  # it is the markup that differs

    text = ""
    for before, after, changed in _changes(old, new):
        if not changed:
            text += "".join(after)
            continue
        is_long = max(len(before), len(after)) > _LONG_CHANGE_WORDS and before and after
        if is_long and text and not text.endswith("\n"):
            text += "\n"
        for tokens, start, end in ((before, _DEL, _END_DEL), (after, _INS, _END_INS)):
            part = "".join(tokens)
            if not part:
                continue
            body = part.rstrip()
            text += start + body + end
            text += "\n" if is_long else (part[len(body):] or (" " if tokens is before else ""))

    lines = []
    color = ""
    for paragraph in _without_unchanged(text.splitlines()):
        for wrapped in textwrap.wrap(
            paragraph, width=_DIFF_WRAP_WIDTH, break_long_words=False, break_on_hyphens=False
        ):
            line = color
            for char in wrapped:
                if char in (_DEL, _INS):
                    color = (_RED if char == _DEL else _GREEN) if enabled else ""
                    line += color + _MARKS[char]
                elif char in (_END_DEL, _END_INS):
                    line += _MARKS[char] + (_RESET if enabled else "")
                    color = ""
                else:
                    line += char
            lines.append(f"      {line}{_RESET if color else ''}")
    return lines


def _format_value(value: Any) -> str:
    """Format a value for display, truncating long strings."""
    if value is None:
        return "(none)"
    if isinstance(value, str):
        if len(value) > 60:
            return f'"{value[:57]}..."'
        return f'"{value}"'
    if isinstance(value, list):
        return repr(value)
    return repr(value)
