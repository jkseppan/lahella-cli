#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "httpx",
# ]
# ///
"""Refresh the value lists in schema.json from Lähellä.fi's public metadata.

Run it now and then, and look at `git diff`: any change means that Lähellä.fi
has added, renamed or removed options. No login needed.
"""

import json
from pathlib import Path

import httpx

METADATA_URL = "https://www.lahella.fi/v1/integration/metadata"
SCHEMA = Path(__file__).parent.parent / "src/lahella_cli/schema.json"

options = httpx.get(METADATA_URL, timeout=60).raise_for_status().json()["options"]


def values(*names: str) -> list[str]:
    return [o["value"] for name in names for o in options[name]]


enums = {
    "theme": values("hobbyTheme", "supportTheme", "voluntaryTheme"),
    "format": values("hobbyFormat", "supportFormat", "voluntaryFormat"),
    "localeOption": values("locale"),
    "accessibilityOption": values("accessibility"),
    "pricingType": values("pricing"),
    "gender": [f"gender/{v}" for v in values("gender")],
    "regionOption": [
        "country/FI",
        *(f"state/{o['country']}/{o['state']}" for o in options["state"]),
        *(f"city/{o['country']}/{o['city']}" for o in options["city"]),
    ],
}

schema = json.loads(SCHEMA.read_text())
for name, enum in enums.items():
    old = set(schema["$defs"][name].get("enum", []))
    for label, changed in (("new", set(enum) - old), ("gone", old - set(enum))):
        if changed:
            print(f"{name}: {label}: {', '.join(sorted(changed))}")
    schema["$defs"][name]["enum"] = enum
SCHEMA.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n")
