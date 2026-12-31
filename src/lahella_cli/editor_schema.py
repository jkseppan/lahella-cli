"""The schema file next to the events file, for completion in an editor.

It is written on the user's computer, because it includes the lists of codes
of Lähellä.fi, which are not ours to publish.
"""

import json
from pathlib import Path

from .options import Options
from .validate import SCHEMA
from .yaml_file import write_atomic

SCHEMA_FILE = "lahella-schema.json"


def schema_text(options: Options | None) -> str:
    """The schema as JSON; without options, codes only need to look right."""
    schema = options.add_to(SCHEMA) if options else SCHEMA
    note = {"$comment": "Written by lahella-cli, which also keeps it up to date."}
    return json.dumps({**note, **schema}, indent=2, ensure_ascii=False) + "\n"


def refresh_schema(folder: Path, options: Options) -> None:
    """Update the schema file if there is one and the codes or the format have changed."""
    path = folder / SCHEMA_FILE
    text = schema_text(options)
    if path.exists() and path.read_text(encoding="utf-8") != text:
        write_atomic(path, text)
