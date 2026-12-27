"""Loading and saving YAML files without mangling them."""

import os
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
    return stream.getvalue()


def load_round_trip(path: Path) -> tuple[YAML, Any]:
    """Load a YAML file so that it can be saved with minimal changes.

    Returns a YAML instance set up with the file's own quoting and indentation.
    """
    text = path.read_text(encoding="utf-8")
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 1_000_000  # never re-wrap long HTML texts
    _data, indent, offset = load_yaml_guess_indent(text)
    if indent is not None:
        yaml.indent(mapping=2, sequence=indent, offset=offset or 0)
    return yaml, yaml.load(text)


def save_round_trip(yaml: YAML, data: Any, path: Path, *, private: bool = False) -> None:
    write_atomic(path, dump_to_string(yaml, data), private=private)
