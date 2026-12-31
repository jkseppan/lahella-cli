"""Checking events before anything is sent to the server.

The server accepts all sorts of nonsense, and an LLM editing the YAML will
sooner or later produce some, so mistakes are caught here.
"""

import difflib
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from importlib import resources
from itertools import pairwise
from typing import Any

from jsonschema import Draft7Validator

from .field_mapping import (
    CONTINUOUS,
    LOCALES,
    explicit_regions,
    extract_html_text,
    get_nested,
    join_texts,
    regions_from_address,
    text_parts,
)
from .options import Options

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


def plain(value: Any) -> Any:
    """Turn ruamel's containers (including merge keys) into plain ones."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def _load_schema() -> dict:
    text = resources.files(__package__).joinpath("schema.json").read_text(encoding="utf-8")
    return json.loads(text)


SCHEMA = _load_schema()


def _event_validator(options: Options | None) -> Any:
    schema = options.add_to(SCHEMA) if options else SCHEMA
    return Draft7Validator({"$ref": "#/$defs/event", "$defs": schema["$defs"]})


def _suggest(word: Any, options: list) -> str:
    codes = [str(o) for o in options]
    language = str(word).partition("-")[0]
    # Some languages have a country in their code and some do not. By its letters,
    # fi is closer to fisl than to fi-FI, and sv-SE to se-SE, which is another language.
    close = (
        [c for c in codes if c.startswith(f"{word}-")]
        or [c for c in codes if c == language]
        or difflib.get_close_matches(str(word), codes, n=1, cutoff=0.6)
    )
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
        case "type" if "string" in error.validator_value and not isinstance(value, list):
            return [f"{where}: {value} is not text; put it in quotes"]
        case "type" if where.endswith(("title", "summary", "description", "info")):
            return [f"{where}: needs a language, like {{fi: ...}}"]
        case "type":
            return [f"{where}: should be of type {error.validator_value}, not {value!r}"]
        case "oneOf":
            return [
                f"{where}: needs either date, start_time and end_time (one-off event), "
                "start_date, end_date and weekly (weekly activity), or start_date, end_date "
                "and period: P1D without weekly or exclude (continuous period)"
            ]
        case "pattern":
            last = where.rsplit("_", 1)[-1].rsplit(".", 1)[-1]
            hint = _PATTERN_HINTS.get(last) or ", ".join(schema.get("examples", []))
            suffix = f"; expected something like {hint}" if hint else ""
            return [f"{where}: {value!r} has the wrong form{suffix}"]
        case "required":
            missing = [k for k in error.validator_value if k not in value]
            others = ", ".join(k for k in missing if k != "pricing")
            messages = [f"{where}: missing {others}"] if others else []
            if "pricing" in missing:
                messages.append("pricing: missing; set type: free or type: paid")
            return messages
        case _:
            return [f"{where}: {error.message}"]


def sessions(schedule: dict) -> list[date]:
    """List the dates on which a (valid) schedule has sessions."""
    if schedule.get("date"):
        return [date.fromisoformat(schedule["date"])]
    start = date.fromisoformat(schedule["start_date"])
    end = date.fromisoformat(schedule["end_date"])
    if schedule.get("period") == CONTINUOUS:
        return [start + timedelta(days=n) for n in range((end - start).days + 1)]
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
    if schedule.get("period") == CONTINUOUS:
        return f"continuously, {schedule['start_date']} to {schedule['end_date']}"
    times = ", ".join(
        f"{WEEKDAYS[w['weekday'] - 1]} {w['start_time']}-{w['end_time']}"
        for w in schedule["weekly"]
    )
    days = sessions(schedule)
    if not days:
        return f"{times}: no sessions"
    per_weekday = Counter(w["weekday"] for w in schedule["weekly"])
    count = sum(per_weekday[day.isoweekday()] for day in days)
    return f"{times}: {count} session(s), {days[0]} to {days[-1]}"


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
_PHONE = re.compile(r"\+?[\d\s()./–-]+")
_HOST = re.compile(r"[^\s/@:.]+(\.[^\s/@:.]+)+(:\d+)?([/?#]\S*)?")


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _check_link(kind: str, value: Any, where: str, report: Report) -> None:
    """Check a web address, e-mail address or phone number."""
    value = str(value)
    if not value:
        return
    if kind == "www":
        rest = re.sub(r"^https?://", "", value, flags=re.IGNORECASE)
        if not _HOST.fullmatch(rest):
            report.errors.append(f"{where}: {value!r} is not a web address")
        elif rest == value:
            report.warnings.append(f"{where}: {value!r} should start with https://")
    elif kind == "email" and not _EMAIL.fullmatch(value):
        report.errors.append(f"{where}: {value!r} is not an e-mail address")
    elif kind == "phone":
        if "@" in value or len(re.sub(r"\D", "", value)) < 3:
            report.errors.append(f"{where}: {value!r} is not a phone number")
        elif not _PHONE.fullmatch(value):
            report.warnings.append(f"{where}: {value!r} is more than a phone number")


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


def _is_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _check_schedule(schedule: dict, where: str, report: Report) -> None:
    dates = [schedule[k] for k in ("date", "start_date", "end_date") if schedule.get(k)]
    wrong = [d for d in [*dates, *schedule.get("exclude", [])] if not _is_date(d)]
    if wrong:
        report.errors.append(f"{where}: there is no such date as {', '.join(wrong)}")
        return
    try:
        days = sessions(schedule)
        without_exclusions = sessions({**schedule, "exclude": []})
    except (ValueError, OverflowError) as e:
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
    for w in schedule.get("weekly", []):
        if w["end_time"] == "00:00" and w["start_time"] != "00:00":
            report.warnings.append(f"{where}: lasts until midnight")
        elif w["end_time"] <= w["start_time"]:
            report.errors.append(f"{where}: end_time {w['end_time']} is not after start_time")
    for i, a in enumerate(schedule.get("weekly", [])):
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


def validate_event(event: dict, options: Options | None = None) -> Report:
    """
    Check one event from the YAML file.

    Without options, themes and other codes only need to look right.
    """
    event = plain(event)
    report = Report()
    malformed = set()
    found = _event_validator(options).iter_errors(event)
    for error in sorted(found, key=lambda e: str(e.absolute_path)):
        # There is a separate error for each missing field, but one message about them all.
        report.errors += [m for m in _describe(error) if m not in report.errors]
        malformed.add(tuple(error.absolute_path))
    _check_parts(event, "", report)
    event = join_texts(event)

    def is_sound(*path: str | int) -> bool:
        """Whether the checks below can assume the right structure at a path."""
        return not any(p[: len(path)] == path for p in malformed)

    def under(value: Any, *path: str | int) -> dict:
        """The dictionary at a path, or an empty one if there is something wrong with it."""
        return _dict(value) if is_sound(*path) else {}

    kind = event.get("type", "hobby")
    if is_sound("type") and is_sound("categories"):
        for name in ("themes", "formats"):
            for code in get_nested(event, f"categories.{name}", []):
                if not code.startswith(TYPE_PREFIXES[kind]):
                    report.errors.append(
                        f"categories.{name}: {code} does not belong to type {kind}"
                    )

    if event.get("channels") and (event.get("location") or event.get("schedule")):
        report.errors.append(
            "use either location and schedule, or channels, not both "
            "(only channels would be sent)"
        )
    for loc, title in under(event.get("title"), "title").items():
        if not title.strip():
            report.errors.append(f"title.{loc}: empty")
    if is_sound("contacts"):
        for i, contact in enumerate(get_nested(event, "contacts.list", []), 1):
            _check_link(contact["type"], contact["value"], f"contacts.list[{i}].value", report)

    channels = event.get("channels") or [event]
    for i, channel in enumerate(channels if isinstance(channels, list) else []):
        if isinstance(channel, dict):
            path = ("channels", i) if event.get("channels") else ()
            _check_channel(event, channel, path, under, report)
    if options and all(is_sound(name) for name in ("regions", "location", "channels")):
        _check_derived_regions(event, options, report)

    pricing = under(event.get("pricing"), "pricing")
    texts = {k: under(event.get(k), k) for k in ("title", "summary", "description")}
    texts["pricing"] = pricing
    locales = event.get("required_locales") if is_sound("required_locales") else None
    _check_texts(texts, locales or [], report)
    if pricing.get("type") == "paid" and not pricing.get("info"):
        report.warnings.append("pricing: paid, but info does not say how much")
    return report


def _check_parts(value: Any, path: str, report: Report) -> None:
    """Warn about words that run together where two parts of a text meet."""
    if isinstance(value, dict):
        for key, item in value.items():
            _check_parts(item, f"{path}.{key}" if path else key, report)
    elif isinstance(value, list) and path.rsplit(".", 1)[-1] in LOCALES:
        parts = text_parts(value)
        for i, (a, b) in enumerate(pairwise(parts), 1):
            if not (isinstance(a, str) and isinstance(b, str)):
                continue
            if re.search(r"[^\s>]\0[^\s<]", f"{a}\0{b}"):
                report.warnings.append(f"{path}: parts {i} and {i + 1} meet without a space")
    elif isinstance(value, list):
        for i, item in enumerate(value, 1):
            _check_parts(item, f"{path}[{i}]", report)


def _check_channel(
    event: dict, channel: dict, path: tuple, under: Callable[..., dict], report: Report
) -> None:
    prefix = f"channels[{path[1] + 1}]." if path else ""
    location = _dict(channel.get("location"))
    if location.get("type", "place") == "place" and not location.get("address"):
        report.errors.append(f"{prefix}location: missing address")
    address = under(location.get("address"), *path, "location", "address", "coordinates")
    _check_address(address, f"{prefix}location.address", report)
    _check_link("www", location.get("www") or "", f"{prefix}location.www", report)
    _check_link("phone", location.get("phone") or "", f"{prefix}location.phone", report)

    if not channel.get("schedule"):
        report.errors.append(f"{prefix}schedule: missing")
    elif schedule := under(channel["schedule"], *path, "schedule"):
        _check_schedule(schedule, f"{prefix}schedule", report)

    registration = _dict(channel.get("registration") or event.get("registration"))
    for name, link in (("url", "www"), ("email", "email"), ("phone", "phone")):
        _check_link(link, registration.get(name) or "", f"{prefix}registration.{name}", report)
    if registration.get("required") and not any(
        registration.get(k) for k in ("url", "email", "phone", "info")
    ):
        report.warnings.append(f"{prefix}registration: required, but no way to register")


def _check_derived_regions(event: dict, options: Options, report: Report) -> None:
    if explicit_regions(event) is not None:
        return
    known = options.labels["regionOption"]
    for i, channel in enumerate(event.get("channels") or [event], 1):
        prefix = f"channels[{i}]." if event.get("channels") else ""
        for region in regions_from_address(channel):
            if region not in known:
                city = channel["location"]["address"]["city"]
                report.warnings.append(
                    f"{prefix}location.address.city: {city!r} gives the region {region}, "
                    "which Lähellä.fi does not have; spell the city as in "
                    "`lahella options regions`, or set regions"
                )


def _check_texts(texts: dict[str, dict], required_locales: list[str], report: Report) -> None:
    for loc in required_locales:
        needed = ("title", "summary", "description")
        missing = [k for k in needed if not texts[k].get(loc)]
        if missing:
            report.warnings.append(
                f"required_locales has {loc}, but {', '.join(missing)} has no {loc} text; "
                "the website will not let you publish"
            )
    for name, limit in MAX_LENGTHS.items():
        for loc in LOCALES:
            text = get_nested(texts, f"{name}.{loc}", "")
            length = len(extract_html_text(text))
            if length > limit:
                report.warnings.append(
                    f"{name}.{loc}: {length} characters; the website allows {limit}"
                )


def new_problems(messages: list[str], known: list[str]) -> list[str]:
    """Leave out the known messages, wherever in a list they now are."""

    def anywhere(message: str) -> str:
        return re.sub(r"(channels|list)\[\d+\]", r"\1[]", message)

    left = Counter(map(anywhere, known))
    result = []
    for message in messages:
        if left[anywhere(message)] > 0:
            left[anywhere(message)] -= 1
        else:
            result.append(message)
    return result
