"""Loading and saving YAML files without mangling them."""

import os
import re
import tempfile
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq, merge_attrib
from ruamel.yaml.error import CommentMark
from ruamel.yaml.scalarstring import FoldedScalarString, LiteralScalarString
from ruamel.yaml.tokens import (
    BlockEndToken,
    BlockEntryToken,
    BlockMappingStartToken,
    BlockSequenceStartToken,
    CommentToken,
)


def write_atomic(path: Path, text: str, *, private: bool = False) -> None:
    """Replace a file's content in one step, so a crash never leaves half a file.

    An existing file keeps its permissions; ``private`` restricts it to the owner.
    """
    path = path.resolve()  # write through symlinks instead of replacing them
    if private:
        mode = 0o600
    elif path.exists():
        mode = path.stat().st_mode & 0o777
    else:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def dump_to_string(yaml: YAML, data: Any) -> str:
    import io

    stream = io.StringIO()
    yaml.dump(data, stream)
    text = stream.getvalue()
    source = getattr(yaml, "text", None)
    return _rejoin_comments(text, source) if source else text


def _rejoin_comments(text: str, source: str) -> str:
    """Undo a quirk of ruamel, which moves comments after aliases and anchors to the next line."""

    def without_dash(line: str) -> str:
        # A new first key takes over the dash of a list item.
        return line.strip().removeprefix("- ")

    comments = {
        (without_dash(m[1]), m[3]): m[2]
        for m in re.finditer(r"(?m)^(.*[*&][\w.-]+)([ \t]+)(#.*)$", source)
    }
    # The alias can have been replaced by a value.
    moved = {comment: space for (_, comment), space in comments.items()}
    for line in source.split("\n"):
        moved.pop(line.strip(), None)
    has_value = re.compile(r"\s*(- |[\w.-]+: )+[^\s|>#]")
    result: list[str] = []
    for line in text.split("\n"):
        space = comments.get((without_dash(result[-1]), line.strip())) if result else None
        if result and not space and has_value.match(result[-1]):
            space = moved.get(line.strip())
        if space:
            result[-1] += space + line.strip()
        else:
            result.append(line)
    return "\n".join(result)


class RoundTripYAML(YAML):
    """Remembers what it has read, to notice if someone else edits the file."""

    text: str | None = None


def load_round_trip(path: Path) -> tuple[RoundTripYAML, Any]:
    """Load a YAML file so that it can be saved with minimal changes.

    Returns a YAML instance set up with the file's own quoting and indentation.
    """
    return parse_round_trip(path.read_text(encoding="utf-8"))


def parse_round_trip(text: str) -> tuple[RoundTripYAML, Any]:
    """Like load_round_trip, for a text that has been read already."""
    yaml = RoundTripYAML()
    yaml.text = text
    yaml.preserve_quotes = True
    yaml.width = 1_000_000  # never re-wrap long HTML texts
    if indentation := list_indentation(text):
        sequence, offset = indentation
        yaml.indent(mapping=2, sequence=sequence, offset=offset)
    return yaml, yaml.load(text)


def list_indentation(text: str) -> tuple[int, int] | None:
    """How far the items and the dashes of most lists are from the key above them.

    ruamel has load_yaml_guess_indent for this, but it only recognizes a list
    below a line that ends in a colon, not below ``key: &anchor``.
    """
    found: Counter[tuple[int, int]] = Counter()
    blocks: list[BlockMappingStartToken | BlockSequenceStartToken | None] = [None]
    dash: BlockEntryToken | None = None
    for token in YAML(typ="safe", pure=True).scan(text):
        if dash and token.start_mark.column > dash.start_mark.column:
            # A list whose dashes are level with the key does not start a block.
            is_indented = isinstance(blocks[-1], BlockSequenceStartToken)
            parent = blocks[-2] if is_indented else blocks[-1]
            if isinstance(parent, BlockMappingStartToken):
                key_column = parent.start_mark.column
                found[
                    token.start_mark.column - key_column, dash.start_mark.column - key_column
                ] += 1
        dash = token if isinstance(token, BlockEntryToken) else None
        if isinstance(token, (BlockMappingStartToken, BlockSequenceStartToken)):
            blocks.append(token)
        elif isinstance(token, BlockEndToken):
            blocks.pop()
    return found.most_common(1)[0][0] if found else None


_COMMENT_SLOT = {CommentedMap: 2, CommentedSeq: 0}


def _is_anchored(value: Any) -> bool:
    anchor = value.yaml_anchor() if hasattr(value, "yaml_anchor") else None
    return anchor is not None and anchor.value is not None


def _is_written_here(container: Any, value: Any) -> bool:
    """Whether a value is a block of lines in its container: not an alias, not in brackets."""
    if not isinstance(value, (CommentedMap, CommentedSeq)) or not value:
        return False
    if value.fa.flow_style() is True:
        return False
    if not _is_anchored(value):
        return True
    # An alias is the same object as the value that has the anchor, which is written earlier.
    here, there = container.lc.line, value.lc.line
    return here is not None and there is not None and there >= here


def _last_leaf(node: Any) -> tuple[Any, Any] | None:
    """The container and key of the last line of a mapping or list.

    That is where ruamel keeps the blank lines and comments that follow the
    node, although they are in front of whatever comes next. None if they are
    kept elsewhere, as they are after a value with an anchor: all the places
    that use it share one comment, the one where it is defined.
    """
    if isinstance(node, CommentedMap):
        own = [key for key, _ in node.non_merged_items()]
        merge = getattr(node, merge_attrib, None)
        if not own or (merge and merge.merge_pos >= len(own)):
            return None
        key: Any = own[-1]
    elif isinstance(node, CommentedSeq) and node:
        key = len(node) - 1
    else:
        return None
    if _is_written_here(node, node[key]):
        return _last_leaf(node[key])
    return None if _is_anchored(node[key]) else (node, key)


def _slot(leaf: tuple[Any, Any]) -> tuple[list, int] | None:
    container, key = leaf
    slots = container.ca.items.get(key)
    return (slots, _COMMENT_SLOT[type(container)]) if slots else None


@contextmanager
def lines_after_stay(node: Any) -> Generator[None, None, None]:
    """Keep the blank lines and comments after a mapping or list where they are.

    ruamel attaches them to the last line of the node, so they would move
    along with it, or vanish, when something is added to the end or the last
    line is removed. They are taken off for the time of the change, which
    also keeps a block inside this one from moving them a second time.
    """
    before = _last_leaf(node)
    found = _slot(before) if before else None
    comment: CommentToken | None = found[0][found[1]] if found else None
    if before is None or found is None or comment is None:
        yield
        return
    original = comment.value
    if isinstance(before[0][before[1]], (LiteralScalarString, FoldedScalarString)):
        # Its text already ends the line, so the comment starts on a line of its own.
        same_line, following = "", " " * comment.start_mark.column + original
    else:
        same_line, _, following = original.partition("\n")
    if not following:
        yield
        return
    if same_line:
        comment.value = f"{same_line}\n"
    else:
        found[0][found[1]] = None

    yield

    after = _last_leaf(node)
    if after is None:
        # Nowhere to put them at the end, so they stay with the line that had them.
        container, key = before
        there = key in container if isinstance(container, dict) else key < len(container)
        after = before if there else None
    if after is None:
        return
    if after[0] is before[0] and after[1] == before[1]:
        slots = after[0].ca.items.setdefault(after[1], [None, None, None, None])
        comment.value = original
        slots[_COMMENT_SLOT[type(after[0])]] = comment
        return
    there = _slot(after)
    if there and there[0][there[1]] is not None:
        existing = there[0][there[1]]
        existing.value = existing.value.rstrip("\n") + f"\n{following}"
        return
    slots = after[0].ca.items.setdefault(after[1], [None, None, None, None])
    slots[_COMMENT_SLOT[type(after[0])]] = CommentToken(f"\n{following}", CommentMark(0), None)


def append_keys(mapping: CommentedMap, values: dict[str, Any]) -> None:
    """Set some keys of a mapping, adding the new ones at its end."""
    with lines_after_stay(mapping):
        mapping.update(values)


def ensure_anchors_dump(obj: Any) -> None:
    """Keep the names of all anchors, even of those that are not used any more."""
    if getattr(obj, "anchor", None) and obj.anchor.value:
        obj.yaml_set_anchor(obj.anchor.value, always_dump=True)
    if isinstance(obj, dict):
        for value in obj.values():
            ensure_anchors_dump(value)
    elif isinstance(obj, list):
        for item in obj:
            ensure_anchors_dump(item)


def save_round_trip(yaml: RoundTripYAML, data: Any, path: Path, *, private: bool = False) -> None:
    """Save changes, or raise OSError if the file has been edited since it was loaded."""
    if yaml.text is not None and path.read_text(encoding="utf-8") != yaml.text:
        raise OSError(f"{path} was edited in the meantime")
    ensure_anchors_dump(data)
    text = dump_to_string(yaml, data)
    write_atomic(path, text, private=private)
    yaml.text = text


def replace_text(path: Path, old: str, new: str) -> None:
    """Save a new version of a text, or raise OSError if the file is not the old one."""
    if path.read_text(encoding="utf-8") != old:
        raise OSError(f"{path} was edited in the meantime")
    write_atomic(path, new)
