"""
The codes that Lähellä.fi offers for themes, regions and so on.

The lists belong to Lähellä.fi, so they are not part of this package. They are
fetched from the public integration API and kept in a file on this computer.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import click
import httpx2

from . import __version__
from .yaml_file import write_atomic

METADATA_URL = "https://www.lahella.fi/v1/integration/metadata"
CACHE_FILE = Path(click.get_app_dir("lahella-cli")) / "options.json"
MAX_AGE = 7 * 24 * 60 * 60

# Which of the server's lists make up each definition in schema.json.
_SOURCES = {
    "theme": ("hobbyTheme", "supportTheme", "voluntaryTheme"),
    "format": ("hobbyFormat", "supportFormat", "voluntaryFormat"),
    "localeOption": ("locale",),
    "accessibilityOption": ("accessibility",),
    "gender": ("gender",),
    "regionOption": ("country", "state", "city"),
}

# What the user calls them.
NAMES = {
    "themes": "theme",
    "formats": "format",
    "locales": "localeOption",
    "accessibility": "accessibilityOption",
    "gender": "gender",
    "regions": "regionOption",
}


class OptionsUnavailableError(Exception):
    """The lists cannot be fetched, and there is no earlier copy."""


@dataclass(frozen=True)
class Options:
    """Labels by code, for each definition in schema.json."""

    labels: dict[str, dict[str, str]]

    def add_to(self, schema: dict) -> dict:
        """A copy of schema.json that allows only these codes."""
        definitions = dict(schema["$defs"])
        for name, labels in self.labels.items():
            rest = {k: v for k, v in definitions[name].items() if k != "pattern"}
            definitions[name] = {**rest, "enum": list(labels)}
        return {**schema, "$defs": definitions}

    def changes_since(self, old: Options) -> list[str]:
        result = []
        for name, definition in NAMES.items():
            now, before = self.labels[definition], old.labels.get(definition, {})
            for verb, codes in (("added", now.keys() - before), ("removed", before.keys() - now)):
                if codes:
                    result.append(f"{verb} {name}: {', '.join(sorted(codes))}")
        return result


def _parse(metadata: dict) -> Options:
    """Raises KeyError, TypeError or ValueError if the metadata is not as expected."""

    def code(kind: str, option: dict) -> str:
        match kind:
            case "gender":
                return f"gender/{option['value']}"
            case "country" | "state" | "city":
                parts = [option["country"]] if kind == "country" else [
                    option["country"], option[kind]
                ]
                return "/".join([kind, *parts])
            case _:
                return option["value"]

    labels = {
        name: {
            code(kind, option): str(option.get("label", "")).strip()
            for kind in kinds
            for option in metadata["options"][kind]
        }
        for name, kinds in _SOURCES.items()
    }
    empty = [name for name, codes in labels.items() if not codes]
    if empty:
        raise ValueError(f"nothing in {', '.join(empty)}")
    return Options(labels)


def _download() -> dict:
    headers = {
        "User-Agent": f"lahella-cli/{__version__} (+https://github.com/jkseppan/lahella-cli)"
    }
    with httpx2.Client(headers=headers, timeout=20) as client:
        return client.get(METADATA_URL).raise_for_status().json()


def _read_cache() -> tuple[Options, float] | None:
    try:
        cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if cache["labels"].keys() != _SOURCES.keys():
            return None
        return Options(cache["labels"]), time.time() - cache["fetched"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def load_options(max_age: float = MAX_AGE) -> Options:
    """
    Get the lists, from the saved copy if it is recent enough.

    Without a connection an older copy will do. Changes since the previous
    copy are reported on stderr. Raises OptionsUnavailableError if there is
    neither a connection nor a copy.
    """
    cached = _read_cache()
    if cached and 0 <= cached[1] < max_age:
        return cached[0]
    try:
        options = _parse(_download())
    except (httpx2.HTTPError, ValueError, KeyError, TypeError) as e:
        if cached:
            days = max(0, int(cached[1] // 86400))
            print(
                f"Note: could not fetch the options from Lähellä.fi ({e or type(e).__name__}); "
                f"using a copy from {days} day(s) ago.",
                file=sys.stderr,
            )
            return cached[0]
        raise OptionsUnavailableError(str(e) or type(e).__name__) from e

    if cached:
        for change in options.changes_since(cached[0]):
            print(f"Note: Lähellä.fi has {change}", file=sys.stderr)
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"fetched": time.time(), "labels": options.labels}, ensure_ascii=False)
        write_atomic(CACHE_FILE, text)
    except OSError as e:
        print(f"Note: could not save the options: {e}", file=sys.stderr)
    return options
