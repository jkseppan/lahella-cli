"""Loading and saving YAML files without mangling them."""

import os
import re
import tempfile
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.util import load_yaml_guess_indent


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
    return _rejoin_alias_comments(text, source) if source else text


def _rejoin_alias_comments(text: str, source: str) -> str:
    """Undo a quirk of ruamel, which moves a comment after an alias to the next line."""
    comments = {
        (m[1].strip(), m[3]): m[2] for m in re.finditer(r"(?m)^(.*\*[\w.-]+)([ \t]+)(#.*)$", source)
    }
    # The alias can have been replaced by a value.
    moved = {comment: space for (_, comment), space in comments.items()}
    for line in source.split("\n"):
        moved.pop(line.strip(), None)
    has_value = re.compile(r"\s*(- |[\w.-]+: )+[^\s|>#]")
    result: list[str] = []
    for line in text.split("\n"):
        space = comments.get((result[-1].strip(), line.strip())) if result else None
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
    _data, indent, offset = load_yaml_guess_indent(text)
    if indent is not None:
        yaml.indent(mapping=2, sequence=indent, offset=offset or 0)
    return yaml, yaml.load(text)


def save_round_trip(yaml: RoundTripYAML, data: Any, path: Path, *, private: bool = False) -> None:
    """Save changes, or raise OSError if the file has been edited since it was loaded."""
    if yaml.text is not None and path.read_text(encoding="utf-8") != yaml.text:
        raise OSError(f"{path} was edited in the meantime")
    text = dump_to_string(yaml, data)
    write_atomic(path, text, private=private)
    yaml.text = text


def replace_text(path: Path, old: str, new: str) -> None:
    """Save a new version of a text, or raise OSError if the file is not the old one."""
    if path.read_text(encoding="utf-8") != old:
        raise OSError(f"{path} was edited in the meantime")
    write_atomic(path, new)
