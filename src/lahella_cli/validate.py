"""Checking events before anything is sent to the server.

The server accepts all sorts of nonsense, and an LLM editing the YAML will
sooner or later produce some, so mistakes are caught here.
"""

import difflib
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from importlib import resources
from typing import Any

from jsonschema import Draft7Validator

from .field_mapping import LOCALES, extract_html_text, get_nested

# Text lengths the website's form allows, counted without markup.
MAX_LENGTHS = {"title": 60, "summary": 150, "description": 2500, "pricing.info": 500}

TYPE_PREFIXES = {"hobby": "h", "support": "t", "voluntary": "v"}

# By the last word of the field name.
_PATTERN_HINTS = {
    "time": '"18:00"',
    "date": "'2027-01-31'",
    "code": '"00100"',
    "path": "photo.jpg",
}

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass
class Report:
    """Errors stop an upload; warnings are only shown."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _plain(value: Any) -> Any:
    """Turn ruamel's containers (including merge keys) into plain ones."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _load_schema() -> dict:
    text = resources.files(__package__).joinpath("schema.json").read_text(encoding="utf-8")
    return json.loads(text)


SCHEMA = _load_schema()
_EVENT_VALIDATOR: Any = Draft7Validator({"$ref": "#/$defs/event", "$defs": SCHEMA["$defs"]})


def _suggest(word: Any, options: list) -> str:
    close = difflib.get_close_matches(str(word), [str(o) for o in options], n=1, cutoff=0.6)
    if close:
        return f"; did you mean {close[0]!r}?"
    if len(options) <= 12:
        return f"; expected one of: {', '.join(map(str, options))}"
    return ""


def _describe(error: Any) -> list[str]:
    where = ""
    for part in error.absolute_path:
        where += f"[{part + 1}]" if isinstance(part, int) else f".{part}"
    where = where.lstrip(".") or "event"
    value = error.instance
    schema = error.schema

    match error.validator:
        case "additionalProperties":
            known = list(schema["properties"])
            return [
                f"{where}: unknown field {key!r}{_suggest(key, known)}"
                for key in value
                if key not in known
            ]
        case "enum":
            return [f"{where}: {value!r} is not allowed{_suggest(value, error.validator_value)}"]
        case "type" if error.validator_value == "string" and not isinstance(value, (dict, list)):
            return [f"{where}: {value} is not text; put it in quotes"]
        case "type" if where.endswith(("title", "summary", "description", "info")):
            return [f"{where}: needs a language, like {{fi: ...}}"]
        case "type":
            return [f"{where}: should be of type {error.validator_value}, not {value!r}"]
        case "oneOf":
            return [
                f"{where}: needs either date, start_time and end_time (one-off event) "
                "or start_date, end_date and weekly (weekly activity)"
            ]
        case "pattern":
            last = where.rsplit("_", 1)[-1].rsplit(".", 1)[-1]
            hint = _PATTERN_HINTS.get(last) or ", ".join(schema.get("examples", []))
            suffix = f"; expected something like {hint}" if hint else ""
            return [f"{where}: {value!r} has the wrong form{suffix}"]
        case "required":
            missing = [k for k in error.validator_value if k not in value]
            return [f"{where}: missing {', '.join(missing)}"]
        case _:
            return [f"{where}: {error.message}"]


def sessions(schedule: dict) -> list[date]:
    """List the dates on which a (valid) schedule has sessions."""
    if schedule.get("date"):
        return [date.fromisoformat(schedule["date"])]
    start = date.fromisoformat(schedule["start_date"])
    end = date.fromisoformat(schedule["end_date"])
    step = timedelta(weeks=int(schedule.get("period", "P1W")[1:-1]))
    excluded = {date.fromisoformat(d) for d in schedule.get("exclude", [])}
    weekdays = sorted({w["weekday"] for w in schedule["weekly"]})
    result = []
    monday = start - timedelta(days=start.weekday())  # "every n weeks" counts calendar weeks
    while monday <= end:
        for weekday in weekdays:
            day = monday + timedelta(days=weekday - 1)
            if start <= day <= end and day not in excluded:
                result.append(day)
        monday += step
    return result


def describe_schedule(schedule: dict) -> str:
    """One line for humans: what will actually be on the calendar."""
    if schedule.get("date"):
        return f"{schedule['date']} {schedule['start_time']}-{schedule['end_time']}"
    times = ", ".join(
        f"{WEEKDAYS[w['weekday'] - 1]} {w['start_time']}-{w['end_time']}"
        for w in schedule["weekly"]
    )
    days = sessions(schedule)
    if not days:
        return f"{times}: no sessions"
    return f"{times}: {len(days)} session(s), {days[0]} to {days[-1]}"


def check_document(config: Any) -> list[str]:
    """Check the overall structure of an events file; returns the problems."""
    known = list(SCHEMA["properties"])
    if not isinstance(config, dict):
        return ["the file is empty" if config is None else "expected `events:` at the top level"]
    problems = [
        f"unknown field {key!r} at the top level{_suggest(key, known)}"
        for key in config
        if key not in known
    ]
    if "events" not in config:
        return [*problems, "there is no `events:` list"]
    events = config["events"]
    if not isinstance(events, list):
        return [*problems, "`events:` should be a list, with each event starting with a dash"]
    problems += [
        f"events[{i}] should have fields like `title:`, not {event!r}"
        for i, event in enumerate(events, 1)
        if not isinstance(event, dict)
    ]
    return problems


_EMAIL = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[^@\s.,;]+")
_PHONE = re.compile(r"\+?[\d\s()./-]+")
_HOST = re.compile(r"[^\s/@:.]+(\.[^\s/@:.]+)+(:\d+)?([/?#]\S*)?")


def _check_link(kind: str, value: Any, where: str, report: Report) -> None:
    """Check a web address, e-mail address or phone number."""
    value = str(value)
    if not value:
        return
    if kind == "www":
        rest = re.sub(r"^https?://", "", value)
        if not _HOST.fullmatch(rest):
            report.errors.append(f"{where}: {value!r} is not a web address")
        elif rest == value:
            report.warnings.append(f"{where}: {value!r} should start with https://")
    elif kind == "email" and not _EMAIL.fullmatch(value):
        report.errors.append(f"{where}: {value!r} is not an e-mail address")
    elif kind == "phone" and not (
        _PHONE.fullmatch(value) and len(re.sub(r"\D", "", value)) >= 3
    ):
        report.errors.append(f"{where}: {value!r} is not a phone number")


def _check_address(address: dict, where: str, report: Report) -> None:
    coordinates = address.get("coordinates")
    if not coordinates:
        if address.get("street"):
            report.errors.append(
                f"{where}: missing coordinates: [longitude, latitude], for the pin on the map"
            )
        return
    longitude, latitude = coordinates
    if 19 <= latitude <= 32 and 59 <= longitude <= 71:
        report.errors.append(f"{where}.coordinates: longitude comes first, then latitude")
    elif not (19 <= longitude <= 32 and 59 <= latitude <= 71):
        report.warnings.append(f"{where}.coordinates: {coordinates} is not in Finland")


def _check_schedule(schedule: dict, where: str, report: Report) -> None:
    try:
        days = sessions(schedule)
        without_exclusions = sessions({**schedule, "exclude": []})
        if schedule.get("end_date"):
            date.fromisoformat(schedule["end_date"])  # is it a real date?
    except ValueError as e:
        report.errors.append(f"{where}: {e}")
        return
    if schedule.get("date"):
        last = schedule.get("end_date", schedule["date"])
        if last < schedule["date"]:
            report.errors.append(f"{where}: end_date is before date")
        elif schedule["end_time"] == schedule["start_time"] and last == schedule["date"]:
            report.errors.append(f"{where}: starts and ends at {schedule['start_time']}")
        elif schedule["end_time"] < schedule["start_time"] and "end_date" not in schedule:
            report.warnings.append(f"{where}: ends after midnight, on the following day")
        elif schedule["end_time"] < schedule["start_time"] and last == schedule["date"]:
            report.errors.append(f"{where}: end_time is before start_time on the same day")
        if last < date.today().isoformat():
            report.warnings.append(f"{where}: already over")
        return
    if schedule["end_date"] < schedule["start_date"]:
        report.errors.append(f"{where}: end_date is before start_date")
        return
    for w in schedule["weekly"]:
        if w["end_time"] <= w["start_time"]:
            report.errors.append(f"{where}: end_time {w['end_time']} is not after start_time")
    for i, a in enumerate(schedule["weekly"]):
        for b in schedule["weekly"][i + 1 :]:
            if (
                a["weekday"] == b["weekday"]
                and a["start_time"] < b["end_time"]
                and b["start_time"] < a["end_time"]
            ):
                report.warnings.append(
                    f"{where}: overlapping times on {WEEKDAYS[a['weekday'] - 1]}, "
                    f"{a['start_time']}-{a['end_time']} and {b['start_time']}-{b['end_time']}"
                )
    if not days:
        report.errors.append(f"{where}: no sessions between start_date and end_date")
    elif days[-1] < date.today():
        report.warnings.append(f"{where}: already over")
    for d in schedule.get("exclude", []):
        if date.fromisoformat(d) not in without_exclusions:
            weekday = WEEKDAYS[date.fromisoformat(d).weekday()]
            report.warnings.append(f"{where}: exclude {d} ({weekday}) has no session to cancel")


def validate_event(event: dict) -> Report:
    """Check one event from the YAML file."""
    event = _plain(event)
    report = Report()
    for error in sorted(_EVENT_VALIDATOR.iter_errors(event), key=lambda e: str(e.absolute_path)):
        report.errors += _describe(error)
    if report.errors:
        return report  # the checks below assume the right structure

    kind = event.get("type", "hobby")
    for name in ("themes", "formats"):
        for code in get_nested(event, f"categories.{name}", []):
            if not code.startswith(TYPE_PREFIXES[kind]):
                report.errors.append(f"categories.{name}: {code} does not belong to type {kind}")

    if event.get("channels") and (event.get("location") or event.get("schedule")):
        report.errors.append(
            "use either location and schedule, or channels, not both "
            "(only channels would be sent)"
        )
    for loc, title in event["title"].items():
        if not title.strip():
            report.errors.append(f"title.{loc}: empty")
    for i, contact in enumerate(get_nested(event, "contacts.list", []), 1):
        _check_link(contact["type"], contact["value"], f"contacts.list[{i}].value", report)
    channels = event.get("channels") or [event]
    for i, channel in enumerate(channels, 1):
        prefix = f"channels[{i}]." if event.get("channels") else ""
        location = channel.get("location") or {}
        if location.get("type", "place") == "place" and not location.get("address"):
            report.errors.append(f"{prefix}location: missing address")
        _check_address(location.get("address") or {}, f"{prefix}location.address", report)
        _check_link("www", location.get("www") or "", f"{prefix}location.www", report)
        _check_link("phone", location.get("phone") or "", f"{prefix}location.phone", report)
        if not channel.get("schedule"):
            report.errors.append(f"{prefix}schedule: missing")
        else:
            _check_schedule(channel["schedule"], f"{prefix}schedule", report)
        registration = channel.get("registration") or event.get("registration") or {}
        for name, link in (("url", "www"), ("email", "email"), ("phone", "phone")):
            _check_link(link, registration.get(name) or "", f"{prefix}registration.{name}", report)
        if registration.get("required") and not any(
            registration.get(k) for k in ("url", "email", "phone", "info")
        ):
            report.warnings.append(f"{prefix}registration: required, but no way to register")

    for loc in event.get("required_locales") or []:
        needed = ("title", "summary", "description")
        missing = [k for k in needed if not get_nested(event, f"{k}.{loc}")]
        if missing:
            report.warnings.append(
                f"required_locales has {loc}, but {', '.join(missing)} has no {loc} text; "
                "the website will not let you publish"
            )
    for name, limit in MAX_LENGTHS.items():
        for loc in LOCALES:
            length = len(extract_html_text(get_nested(event, f"{name}.{loc}", "")))
            if length > limit:
                report.warnings.append(
                    f"{name}.{loc}: {length} characters; the website allows {limit}"
                )
    if get_nested(event, "pricing.type") == "paid" and not get_nested(event, "pricing.info"):
        report.warnings.append("pricing: paid, but info does not say how much")
    return report
