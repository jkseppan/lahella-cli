"""
Finding out which part of a text an edit belongs to.

A text that is put together from parts comes back from the website as one
string. The parts that are still there show where the others begin and end.
Where an edit could belong to either of two parts, it goes to one that is not
shared, so that nothing else changes by accident.
"""

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from .field_mapping import html_texts_equal, html_tokens


@dataclass(frozen=True)
class PartEdit:
    kind: Literal["set", "delete", "insert", "order"]
    at: int = 0  # position of the part, or of the one to insert before
    text: str = ""
    order: tuple[int, ...] = ()


@dataclass(frozen=True)
class _Change:
    """Tokens i1:i2 of the old text become tokens j1:j2 of the new one."""

    i1: int
    i2: int
    j1: int
    j2: int


def split_edit(parts: Sequence[str], own: Sequence[bool], new: str) -> list[PartEdit] | None:
    """
    Express the change from the joined parts to a new text as edits of parts.

    ``own`` tells which parts are not shared. Returns None if there is no
    dependable way to divide the change.
    """
    if html_texts_equal("".join(parts), new):
        return []
    if order := _new_order(parts, new):
        return [PartEdit("order", order=order)]

    tokens = [_tokenize(part) for part in parts]
    old = [t for part in tokens for t in part]
    starts = [0]
    for part in tokens:
        starts.append(starts[-1] + len(part))
    new_tokens = _tokenize(new)

    texts: list[list[str]] = [list(part) for part in tokens]
    added: dict[int, str] = {}
    for change in _align(tokens, starts, old, new_tokens):
        change = _slide(change, old, new_tokens, starts, own)
        text = "".join(new_tokens[change.j1 : change.j2])
        inside = [
            p for p in range(len(parts)) if starts[p] < change.i2 and change.i1 < starts[p + 1]
        ]
        if change.i1 == change.i2:
            inside = [p for p in range(len(parts)) if starts[p] < change.i1 < starts[p + 1]]
            if not inside:
                before = max(p for p in range(len(parts) + 1) if starts[p] == change.i1)
                if before > 0 and own[before - 1]:
                    texts[before - 1].append(text)
                elif before < len(parts) and own[before]:
                    texts[before].insert(0, text)
                    # Keep the positions of the other tokens.
                    texts[before][0:2] = ["".join(texts[before][0:2])]
                else:
                    added[before] = added.get(before, "") + text
                continue
        if len(inside) > 1 and text and not all(own[p] for p in inside):
            return None
        for p in inside:
            i1 = max(change.i1, starts[p]) - starts[p]
            i2 = min(change.i2, starts[p + 1]) - starts[p]
            if i1 == i2:
                texts[p][i1] = text + texts[p][i1]
            else:
                texts[p][i1:i2] = [text, *[""] * (i2 - i1 - 1)]
            text = ""

    results = ["".join(t) for t in texts]
    for p, part in enumerate(parts):
        if not own[p] and results[p].strip() and results[p] != part and not _has_words(part):
            # An empty paragraph that others use too is not where a new text belongs.
            added[p] = added.get(p, "") + results[p]
            results[p] = ""
    cleaned = [
        a if b.strip() and html_texts_equal(a, b) else b
        for a, b in zip(parts, results, strict=True)
    ]
    for candidate in (cleaned, results):
        joined = "".join(
            added.get(i, "") + (candidate[i] if i < len(candidate) else "")
            for i in range(len(candidate) + 1)
        )
        if html_texts_equal(joined, new):
            break
    else:
        return None
    return [
        *(PartEdit("insert", at, text) for at, text in added.items()),
        *(
            PartEdit("set", i, b) if b.strip() else PartEdit("delete", i)
            for i, (a, b) in enumerate(zip(parts, candidate, strict=True))
            if a != b
        ),
    ]


def _has_words(html: str) -> bool:
    return any(token[0] == "text" for token in html_tokens(html))


def _tokenize(text: str) -> list[str]:
    return re.findall(r"<[^>]*>|\s+|[^\s<]+|<", text)


def _key(token: str) -> str:
    """What must be the same in two tokens for them to be the same."""
    if token.isspace():
        return " "
    if token.startswith("<"):
        found = html_tokens(token)
        return repr(found[0]) if found else token
    return token


def _new_order(parts: Sequence[str], new: str) -> tuple[int, ...]:
    """The order in which the same parts make the new text, or () if they do not."""
    if len(parts) < 2 or not all(part.lstrip().startswith("<") for part in parts):
        return ()
    wanted = html_tokens(new)
    keys = [html_tokens(part) for part in parts]
    if sum(map(len, keys)) != len(wanted):
        return ()
    order: list[int] = []
    at = 0
    while at < len(wanted):
        # The longest one that fits, and of equal ones the first.
        fitting = [
            p
            for p in range(len(parts))
            if p not in order and keys[p] and wanted[at : at + len(keys[p])] == keys[p]
        ]
        if not fitting:
            return ()
        best = max(fitting, key=lambda p: len(keys[p]))
        order.append(best)
        at += len(keys[best])
    return tuple(order) if len(order) == len(parts) and order != sorted(order) else ()


def _align(
    parts: list[list[str]], starts: list[int], old: list[str], new: list[str]
) -> list[_Change]:
    old_keys, new_keys = [_key(t) for t in old], [_key(t) for t in new]

    # Parts that are unchanged, longest first because those are found with certainty.
    fixed: list[tuple[int, int, int, int]] = []
    for p in sorted(range(len(parts)), key=lambda p: -len(parts[p])):
        i1, i2 = starts[p], starts[p + 1]
        while i1 < i2 and old_keys[i1] == " ":
            i1 += 1
        while i1 < i2 and old_keys[i2 - 1] == " ":
            i2 -= 1
        if i1 == i2:
            continue
        low = max((f[3] for f in fixed if f[1] <= i1), default=0)
        high = min((f[2] for f in fixed if f[0] >= i2), default=len(new))
        size = i2 - i1
        found = [
            j for j in range(low, high - size + 1) if new_keys[j : j + size] == old_keys[i1:i2]
        ]
        if len(found) == 1:
            fixed.append((i1, i2, found[0], found[0] + size))

    changes = []
    i, j = 0, 0
    for i1, i2, j1, j2 in [*sorted(fixed), (len(old), len(old), len(new), len(new))]:
        matcher = difflib.SequenceMatcher(None, old_keys[i:i1], new_keys[j:j1], autojunk=False)
        changes += [
            _Change(i + a1, i + a2, j + b1, j + b2)
            for tag, a1, a2, b1, b2 in matcher.get_opcodes()
            if tag != "equal"
        ]
        i, j = i2, j2
    return changes


def _slide(
    change: _Change, old: list[str], new: list[str], starts: list[int], own: Sequence[bool]
) -> _Change:
    """
    Choose between equal ways to describe an insertion or a deletion.

    Adding a paragraph can look like adding "text</p><p>" inside the next one.
    """
    if change.i1 != change.i2 and change.j1 != change.j2:
        return change
    is_insertion = change.i1 == change.i2
    tokens, first, last = (
        (new, change.j1, change.j2) if is_insertion else (old, change.i1, change.i2)
    )

    def moved(d: int) -> _Change:
        return _Change(change.i1 + d, change.i2 + d, change.j1 + d, change.j2 + d)

    candidates = [0]
    for step in (-1, 1):
        d = 0
        while True:
            # The token that leaves one end of the range must equal the one that enters.
            enters, leaves = (first + d - 1, last + d - 1) if d <= 0 and step < 0 else (
                last + d, first + d
            )
            i, j = (
                (change.i1 + d - 1, change.j1 + d - 1)
                if step < 0
                else (change.i2 + d, change.j2 + d)
            )
            if not (0 <= i < len(old) and 0 <= j < len(new) and 0 <= enters < len(tokens)):
                break
            if _key(tokens[enters]) != _key(tokens[leaves]) or _key(old[i]) != _key(new[j]):
                break
            d += step
            candidates.append(d)

    def score(d: int) -> tuple:
        c = moved(d)
        span = tokens[first + d : last + d]
        whole = span[0].startswith("<") and not span[0].startswith("</") and (
            span[-1].startswith("</")
        )
        if is_insertion:
            at_boundary = c.i1 in starts
            is_own = any(
                own[p] and starts[p] <= c.i1 <= starts[p + 1] for p in range(len(own))
            )
            return (at_boundary, is_own, whole, -abs(d))
        parts = [p for p in range(len(own)) if starts[p] < c.i2 and c.i1 < starts[p + 1]]
        return (
            c.i1 in starts and c.i2 in starts,
            all(own[p] for p in parts),
            len(parts) == 1,
            whole,
            -abs(d),
        )

    return moved(max(candidates, key=score))
