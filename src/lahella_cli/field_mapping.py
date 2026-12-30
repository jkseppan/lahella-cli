#!/usr/bin/env python3
"""
Declarative field mapping between YAML course format and Lähellä.fi API format.

This module provides bidirectional transformation between the user-friendly YAML
schema (courses.yaml) and the API JSON format used by hallinta.lahella.fi.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Literal, TypedDict, cast
from zoneinfo import ZoneInfo

# ponytail: Lähellä.fi is Finland-only, so a single fixed timezone is used for
# all date<->timestamp conversions. If per-activity timezones are ever needed,
# thread schedule.timezone through these functions instead of using this
# module-level constant.
HELSINKI_TZ = ZoneInfo("Europe/Helsinki")


# =============================================================================
# TYPE DEFINITIONS
# =============================================================================

Direction = Literal["to_api", "from_api"]

LOCALES = ("fi", "en", "sv")


class DemographicsDict(TypedDict):
    """Demographics data from API (from_api direction)."""

    age_groups: list[str]
    gender: list[str]


class AddressDict(TypedDict, total=False):
    """Address data for a channel location."""

    street: str
    postal_code: str
    city: str
    state: str
    country: str
    coordinates: list[float]
    zoom: int


class LocationDict(TypedDict, total=False):
    """Location data for a channel."""

    type: str
    accessibility: list[str]
    address: AddressDict
    summary: dict[str, str]


class ScheduleDict(TypedDict, total=False):
    """Schedule data for a channel.

    Three forms: a weekly recurrence (start_date/end_date/weekly, server event
    type "4"), a one-off event (date/start_time/end_time, server type "1") or a
    continuous period (start_date/end_date/period: P1D, server type "3").
    """

    timezone: str
    start_date: str
    end_date: str
    weekly: list[dict[str, Any]]
    exclude: list[str]
    period: str
    date: str  # one-off events; end_date is then only set for multi-day events
    start_time: str
    end_time: str


class ChannelDataDict(TypedDict, total=False):
    """One place/time combination of an activity."""

    location: LocationDict
    schedule: ScheduleDict
    registration: dict[str, Any]


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


def get_nested(obj: dict, path: str, default: Any = None) -> Any:
    """
    Get a value from a nested dict using dot notation.

    Supports array indexing: "channels[0].type"
    """
    if obj is None:
        return default

    parts = _parse_path(path)
    current = obj

    for part in parts:
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                return default
            current = current[part]
        else:
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]

    return current if current is not None else default


def set_nested(obj: dict, path: str, value: Any) -> None:
    """
    Set a value in a nested dict using dot notation, creating intermediate
    dicts/lists as needed.

    Supports array indexing: "channels[0].type"
    """
    parts = _parse_path(path)
    current: dict | list = obj  # Can be dict or list during traversal

    for i, part in enumerate(parts[:-1]):
        next_part = parts[i + 1]

        if isinstance(part, int):
            assert isinstance(current, list)
            while len(current) <= part:
                current.append({} if not isinstance(next_part, int) else [])
            current = current[part]
        else:
            assert isinstance(current, dict)
            if part not in current:
                current[part] = [] if isinstance(next_part, int) else {}
            current = current[part]

    final_part = parts[-1]
    if isinstance(final_part, int):
        assert isinstance(current, list)
        while len(current) <= final_part:
            current.append(None)
        current[final_part] = value
    else:
        assert isinstance(current, dict)
        current[final_part] = value


def _parse_path(path: str) -> list[str | int]:
    """Parse a dot-notation path with array indices into parts."""
    parts = []
    for segment in path.split("."):
        match = re.match(r"(\w+)\[(\d+)\]", segment)
        if match:
            parts.append(match.group(1))
            parts.append(int(match.group(2)))
        else:
            parts.append(segment)
    return parts


def normalize_text(text: str) -> str:
    """Normalize text for comparison (lowercase, collapse whitespace)."""
    if not text:
        return ""
    return " ".join(text.lower().split())


def extract_html_text(html: str) -> str:
    """
    Extract plain text content from HTML string.

    Uses html.parser to properly handle HTML entities and nested tags.
    Returns normalized text (lowercase, collapsed whitespace).
    """
    if not html:
        return ""

    class TextExtractor(HTMLParser):
        def __init__(self):
            super().__init__()
            self.text_parts = []

        def handle_data(self, data):
            self.text_parts.append(data)

        def handle_entityref(self, name):
            from html.entities import name2codepoint
            if name in name2codepoint:
                self.text_parts.append(chr(name2codepoint[name]))

        def handle_charref(self, name):
            if name.startswith('x'):
                self.text_parts.append(chr(int(name[1:], 16)))
            else:
                self.text_parts.append(chr(int(name)))

    extractor = TextExtractor()
    try:
        extractor.feed(html)
    except Exception:
        # Fallback: just strip tags with regex
        return normalize_text(re.sub(r'<[^>]+>', '', html))

    return normalize_text("".join(extractor.text_parts))


def text_parts(text: Any) -> list[Any]:
    """The parts of a text, which may be a list of texts or of further lists."""
    if not isinstance(text, list):
        return [text]
    return [part for item in text for part in text_parts(item)]


def join_texts(value: Any) -> Any:
    """Copy (a part of) an event so that texts written as lists of parts become one text."""
    if isinstance(value, list):
        return [join_texts(v) for v in value]
    if not isinstance(value, dict):
        return value
    result = {k: join_texts(v) for k, v in value.items()}
    if set(result) <= set(LOCALES):
        for loc, text in result.items():
            parts = text_parts(text)
            if isinstance(text, list) and all(isinstance(p, str) for p in parts):
                result[loc] = "".join(parts)
    return result


_TAG_ALIASES = {"b": "strong", "i": "em"}
_IGNORED_TAGS = {"span", "font"}
_KEPT_ATTRS = {"href", "src"}


def html_tokens(html: str) -> list[tuple]:
    """Reduce HTML to the parts a reader would notice: tags, links and text."""
    if "<" not in html:
        html = f"<p>{html}</p>"

    tokens: list[tuple] = []

    class Tokenizer(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag not in _IGNORED_TAGS:
                kept = tuple(sorted((k, v) for k, v in attrs if k in _KEPT_ATTRS))
                tokens.append(("start", _TAG_ALIASES.get(tag, tag), kept))

        def handle_endtag(self, tag):
            if tag not in _IGNORED_TAGS:
                tokens.append(("end", _TAG_ALIASES.get(tag, tag)))

        def handle_data(self, data):
            if tokens and tokens[-1][0] == "text":
                data = tokens.pop()[1] + data
            tokens.append(("text", data))

    parser = Tokenizer(convert_charrefs=True)
    parser.feed(html)
    parser.close()

    inline = {"a", "strong", "em", "u", "s", "sub", "sup", "code"}
    result = []
    for i, token in enumerate(tokens):
        if token[0] == "text":
            # Whitespace is only meaningful next to other inline content.
            text = re.sub(r"\s+", " ", token[1])
            if i == 0 or tokens[i - 1][1] not in inline:
                text = text.lstrip()
            if i == len(tokens) - 1 or tokens[i + 1][1] not in inline:
                text = text.rstrip()
            if not text:
                continue
            token = ("text", text)
        result.append(token)
    return result


def html_texts_equal(html1: str, html2: str) -> bool:
    """
    Compare two HTML strings by what a reader would notice.

    Ignores presentation-only differences (dir/class/style attributes,
    whitespace between blocks, entity encoding, <b> vs <strong>), but not
    wording, letter case, link targets, emphasis or paragraph structure.
    """
    if not html1 or not html2:
        return not html1 and not html2
    return html1 == html2 or html_tokens(html1) == html_tokens(html2)


# =============================================================================
# TRANSFORMS
# =============================================================================


def date_to_timestamp(date_str: str) -> int:
    """Convert YYYY-MM-DD to milliseconds timestamp (Europe/Helsinki midnight)."""
    if not date_str:
        return 0
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=HELSINKI_TZ)
    return int(dt.timestamp() * 1000)


def timestamp_to_date(ts: int | None) -> str:
    """Convert milliseconds timestamp to YYYY-MM-DD (Europe/Helsinki local date)."""
    if ts is None or ts == 0:
        return ""
    return datetime.fromtimestamp(ts / 1000, tz=HELSINKI_TZ).strftime("%Y-%m-%d")


def datetime_to_timestamp(date_str: str, time_str: str) -> int:
    """Convert YYYY-MM-DD + HH:MM to milliseconds timestamp (Europe/Helsinki)."""
    dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M").replace(
        tzinfo=HELSINKI_TZ
    )
    return int(dt.timestamp() * 1000)


def timestamp_to_time(ts: int | None) -> str:
    """Convert milliseconds timestamp to HH:MM (Europe/Helsinki local time)."""
    if ts is None or ts == 0:
        return ""
    return datetime.fromtimestamp(ts / 1000, tz=HELSINKI_TZ).strftime("%H:%M")


def one_off_schedule(event: dict) -> ScheduleDict:
    """Convert an API single event (type "1") to the YAML one-off schedule form."""
    date = timestamp_to_date(event.get("start"))
    result: ScheduleDict = {
        "date": date,
        "start_time": timestamp_to_time(event.get("start")),
        "end_time": timestamp_to_time(event.get("end")),
        "timezone": event.get("timeZone", "Europe/Helsinki"),
    }
    end_date = timestamp_to_date(event.get("end"))
    if end_date and end_date != date:
        result["end_date"] = end_date
    return result


CONTINUOUS = "P1D"


def continuous_schedule(event: dict) -> ScheduleDict:
    """
    Convert an API continuous period (type "3", "ajanjakso") to its YAML form.

    The website shows and edits only the dates. The stored times are whatever
    the clock said when somebody added the period.
    """
    return {
        "start_date": timestamp_to_date(event.get("start")),
        "end_date": timestamp_to_date(event.get("end")),
        "period": CONTINUOUS,
        "timezone": event.get("timeZone", "Europe/Helsinki"),
    }


def recurrence_to_period(recurrence: dict) -> str:
    """Return the YAML period for an API recurrence.

    The website stores "every second week" as period P1W plus a one-week gap
    (and so on up to every fourth week); the YAML just says P2W.
    """
    period = recurrence.get("period") or "P1W"
    gap = re.fullmatch(r"P(\d+)W", recurrence.get("gap") or "")
    if period == "P1W" and gap:
        return f"P{int(gap.group(1)) + 1}W"
    return period


def period_to_recurrence(period: str) -> dict:
    """Inverse of recurrence_to_period, in the form the website itself writes."""
    weeks = re.fullmatch(r"P(\d+)W", period)
    if weeks and int(weeks.group(1)) > 1:
        return {"period": "P1W", "gap": f"P{int(weeks.group(1)) - 1}W"}
    return {"period": period}


def explicit_regions(course: dict) -> list[str] | None:
    """The regions given in the YAML, or None if there are none given."""
    for regions in (course.get("regions"), get_nested(course, "location.regions")):
        if regions is not None:
            return regions
    lists = [get_nested(ch, "location.regions") for ch in course.get("channels") or []]
    if all(regions is None for regions in lists):
        return None
    return [r for regions in lists for r in regions or []]


def regions_from_address(course: dict) -> list[str]:
    """The cities where an activity takes place."""
    result = []
    for channel in course.get("channels") or [course]:
        address = get_nested(channel, "location.address", {})
        if address.get("city"):
            result.append(f"city/{address.get('country', 'FI')}/{address['city']}")
    return result


class Transforms:
    """Registry of bidirectional transformations."""

    @staticmethod
    def apply(value: Any, transform_name: str | None, direction: str) -> Any:
        """
        Apply a named transform.

        Args:
            value: The value to transform
            transform_name: Name of transform ("date_timestamp", etc.)
            direction: "to_api" or "from_api"
        """
        if transform_name is None or value is None:
            return value

        if transform_name == "date_timestamp":
            if direction == "to_api":
                return date_to_timestamp(value)
            else:
                return timestamp_to_date(value)

        return value


# =============================================================================
# FIELD SPEC
# =============================================================================


@dataclass
class FieldSpec:
    """
    Specification for a single field mapping between YAML and API formats.

    Attributes:
        yaml_path: Dot-notation path in YAML (e.g., "title.fi", "schedule.start_date")
        api_path: Dot-notation path in API JSON (e.g., "traits.translations.fi.name")
        transform: Optional transform name (e.g., "date_timestamp")
        default: Default value if field is missing
        required: Whether field is required for validation
        array_wrap: If True, wrap scalar value in array for API (e.g., pricing -> ["paid"])
    """

    yaml_path: str
    api_path: str
    transform: str | None = None
    default: Any = None
    required: bool = False
    array_wrap: bool = False


# =============================================================================
# FIELD MAPPINGS
# =============================================================================

# Note: These mappings handle "simple" fields. Special cases like channels,
# demographics, and weekly schedules are handled separately in SpecialCases.

FIELD_MAPPINGS = [
    # --- Title & Translations ---
    # Note: Text fields (summary, description, pricing.info) are stored as HTML
    # and passed through without conversion. Use HTML in YAML files.
    # The server accepts a title in any single language, so none is
    # individually required; validate_required checks at least one exists.
    *(
        FieldSpec(f"{field}.{loc}", f"traits.translations.{loc}.{api_field}")
        for field, api_field in (
            ("title", "name"),
            ("summary", "summary"),
            ("description", "description"),
            ("pricing.info", "pricing"),
        )
        for loc in LOCALES
    ),
    # --- Course Metadata ---
    FieldSpec("type", "traits.type", default="hobby"),
    # When missing, defaults to the languages that have a title.
    FieldSpec("required_locales", "traits.requiredLocales"),
    FieldSpec("categories.themes", "traits.theme", default=[]),
    FieldSpec("categories.formats", "traits.format", default=[]),
    FieldSpec("categories.locales", "traits.locale", default=[]),
    # --- Pricing (type only, info handled above) ---
    FieldSpec("pricing.type", "traits.pricing", array_wrap=True, default="paid"),
    # --- Image ---
    # Note: image.path is handled specially (upload), image.id comes from download
    FieldSpec("image.alt", "traits.photoAlt"),
    FieldSpec("image.id", "traits.photo"),
    # --- Server metadata (download only, never sent; see Transformer.yaml_to_api) ---
    FieldSpec("_key", "_key"),
    FieldSpec("_status", "status"),
]

# Mappings for location fields (single-channel mode)
# These apply to traits.channels[0] when there's only one location
LOCATION_MAPPINGS = [
    FieldSpec(
        "location.type", "traits.channels[0].type", array_wrap=True, default="place"
    ),
    FieldSpec(
        "location.accessibility",
        "traits.channels[0].accessibility",
        default=["ac_unknow"],
    ),
    FieldSpec(
        "location.address.street", "traits.channels[0].translations.fi.address.street"
    ),
    FieldSpec(
        "location.address.postal_code",
        "traits.channels[0].translations.fi.address.postalCode",
    ),
    FieldSpec(
        "location.address.city",
        "traits.channels[0].translations.fi.address.city",
    ),
    FieldSpec(
        "location.address.state",
        "traits.channels[0].translations.fi.address.state",
    ),
    FieldSpec(
        "location.address.country",
        "traits.channels[0].translations.fi.address.country",
        default="FI",
    ),
    FieldSpec(
        "location.address.coordinates", "traits.channels[0].map.center.coordinates"
    ),
    FieldSpec("location.address.zoom", "traits.channels[0].map.zoom", default=16),
    *(
        FieldSpec(f"location.summary.{loc}", f"traits.channels[0].translations.{loc}.summary")
        for loc in LOCALES
    ),
    FieldSpec("location.www", "traits.channels[0].www"),
    FieldSpec("location.phone", "traits.channels[0].phone"),
    # Regions go at activity level, not channel level
    # (YAML: location.regions, or top-level regions when there are several channels)
    FieldSpec("location.regions", "traits.region"),
]

# Mappings for schedule (in channel events)
SCHEDULE_MAPPINGS = [
    FieldSpec(
        "schedule.start_date",
        "traits.channels[0].events[0].start",
        "date_timestamp",
    ),
    FieldSpec(
        "schedule.end_date",
        "traits.channels[0].events[0].recurrence.end",
        "date_timestamp",
    ),
    FieldSpec(
        "schedule.timezone",
        "traits.channels[0].events[0].timeZone",
        default="Europe/Helsinki",
    ),
]

# Mappings for registration (in channel)
REGISTRATION_MAPPINGS = [
    FieldSpec(
        "registration.required", "traits.channels[0].registrationRequired", default=False
    ),
    FieldSpec("registration.url", "traits.channels[0].registrationUrl", default=""),
    FieldSpec("registration.email", "traits.channels[0].registrationEmail", default=""),
    FieldSpec("registration.phone", "traits.channels[0].registrationPhone", default=""),
    *(
        FieldSpec(
            f"registration.info.{loc}",
            f"traits.channels[0].translations.{loc}.registration",
        )
        for loc in LOCALES
    ),
]


# =============================================================================
# SPECIAL CASES
# =============================================================================


class SpecialCases:
    """Handlers for complex transformations that can't be expressed as simple mappings."""

    @staticmethod
    def handle_demographics(data: dict, direction: Direction) -> DemographicsDict | list[str]:
        """
        Merge/split age_groups and gender into single demographic array.

        YAML format:
            demographics:
                age_groups: [ageGroup/range:18-29, ...]
                gender: [gender/gender]

        API format:
            traits.demographic: [ageGroup/range:18-29, ..., gender/gender]

        Returns:
            list[str] for to_api direction, DemographicsDict for from_api direction.
        """
        if direction == "to_api":
            demographics = data.get("demographics", {})
            age_groups = list(demographics.get("age_groups", []))
            gender = list(demographics.get("gender", []))
            return age_groups + gender
        else:
            # from_api: split by prefix
            demographic = get_nested(data, "traits.demographic", [])
            return DemographicsDict(
                age_groups=[d for d in demographic if d.startswith("ageGroup/")],
                gender=[d for d in demographic if d.startswith("gender/")],
            )

    @staticmethod
    def handle_weekly_schedule(data: dict, direction: Direction) -> list[dict]:
        """
        Transform weekly schedule between formats.

        YAML format:
            schedule:
                weekly:
                    - weekday: 2
                      start_time: "18:00"
                      end_time: "19:30"

        API format:
            events[0].recurrence.daySpecificTimes:
                - weekday: 2
                  startTime: "18:00"
                  endTime: "19:30"
        """
        if direction == "to_api":
            weekly = get_nested(data, "schedule.weekly", [])
            return [
                {
                    "weekday": w["weekday"],
                    "startTime": w["start_time"],
                    "endTime": w["end_time"],
                }
                for w in weekly
            ]
        else:
            # from_api
            day_times = get_nested(
                data, "traits.channels[0].events[0].recurrence.daySpecificTimes", []
            )
            return [
                {
                    "weekday": dt.get("weekday"),
                    "start_time": dt.get("startTime"),
                    "end_time": dt.get("endTime"),
                }
                for dt in day_times
            ]

    @staticmethod
    def handle_contacts(data: dict, direction: Direction) -> list[dict]:
        """
        Transform contacts, adding UUIDs on create.

        YAML format:
            contacts:
                list:
                    - type: email
                      value: info@example.com
                      description: {fi: "Lisätietoja", en: "Details"}

        API format:
            traits.contacts:
                - id: "uuid"
                  type: email
                  value: info@example.com
                  translations:
                      fi: {description: "Lisätietoja"}
                      en: {description: "Details"}
        """
        if direction == "to_api":
            contacts = get_nested(data, "contacts.list", [])
            result = []
            for contact in contacts:
                desc = contact.get("description", {})
                result.append(
                    {
                        "id": str(uuid.uuid4()),
                        "type": contact["type"],
                        "value": contact["value"],
                        "translations": {
                            "fi": {"description": desc.get("fi", "Lisätietoja")},
                            "en": {"description": desc.get("en", "Details")},
                            "sv": {"description": desc.get("sv", "Detaljer")},
                        },
                    }
                )
            return result
        else:
            # from_api
            contacts = get_nested(data, "traits.contacts", [])
            result = []
            for contact in contacts:
                trans = contact.get("translations") or {}
                desc = {}
                for lang, t in trans.items():
                    if t and t.get("description"):
                        desc[lang] = t["description"]
                entry = {
                    "type": contact.get("type"),
                    "value": contact.get("value"),
                }
                if desc:
                    entry["description"] = desc
                result.append(entry)
            return result

    @staticmethod
    def build_channel_structure(
        location: dict,
        schedule: dict,
        registration: dict,
        opaque_schedules: list[dict] | tuple = (),
    ) -> dict:
        """
        Build a complete channel structure for the API.

        This is used when creating activities - combines location, schedule,
        and registration into the channel format expected by the API.
        """
        try:
            events = [SpecialCases.build_event(schedule)]
        except ValueError:
            if schedule not in opaque_schedules:
                raise
            events = []
        kind = location.get("type", "place")
        address = location.get("address") or {}
        reg_info = registration.get("info") or {}
        has_registration_details = any(
            registration.get(k) for k in ("url", "email", "phone")
        ) or any(reg_info.values())

        translations: dict[str, dict] = {}
        for loc in LOCALES:
            translations[loc] = {
                "summary": (location.get("summary") or {}).get(loc, ""),
                "registration": reg_info.get(loc, ""),
            }
            if kind == "place" or address:
                translations[loc]["address"] = {
                    # The website stores the street in one language only.
                    **({"street": address.get("street", "")} if loc == "fi" else {}),
                    "postalCode": address.get("postal_code", ""),
                    "city": address.get("city", ""),
                    "state": address.get("state", ""),
                    "country": address.get("country", "FI"),
                }

        channel = {
            "id": str(uuid.uuid4()),
            "type": [kind],
            "events": events,
            "translations": translations,
            # Like the website, treat silence as "no registration needed";
            # otherwise a listing would demand registration without saying how.
            "registrationRequired": registration.get(
                "required", has_registration_details
            ),
            "registrationUrl": registration.get("url", ""),
            "registrationEmail": registration.get("email", ""),
            "registrationPhone": registration.get("phone", ""),
        }
        if address.get("coordinates"):
            channel["map"] = {
                "center": {"type": "Point", "coordinates": list(address["coordinates"])},
                "zoom": address.get("zoom", 16),
            }
        if kind == "place" or address:
            channel["accessibility"] = list(location.get("accessibility", ["ac_unknow"]))
        for key in ("www", "phone"):
            if location.get(key):
                channel[key] = location[key]
        return channel

    @staticmethod
    def build_event(schedule: dict) -> dict:
        """Build the API calendar event for a YAML schedule."""
        timezone = schedule.get("timezone", "Europe/Helsinki")
        if schedule.get("date"):
            # One-off event ("tapahtuma"): full start/end datetimes, no recurrence.
            if not schedule.get("start_time") or not schedule.get("end_time"):
                raise ValueError("a one-off schedule needs date, start_time and end_time")
            start = datetime_to_timestamp(schedule["date"], schedule["start_time"])
            end_date = schedule.get("end_date")
            if not end_date:
                end_date = schedule["date"]
                if schedule["end_time"] < schedule["start_time"]:  # past midnight
                    next_day = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
                    end_date = next_day.strftime("%Y-%m-%d")
            return {
                "start": start,
                "end": datetime_to_timestamp(end_date, schedule["end_time"]),
                "timeZone": timezone,
                "type": "1",  # Single event
                "recurrence": {},
            }

        if schedule.get("period") == CONTINUOUS:
            if not schedule.get("start_date") or not schedule.get("end_date"):
                raise ValueError("a continuous period needs start_date and end_date")
            return {
                "start": date_to_timestamp(schedule["start_date"]),
                # Include the whole last day.
                "end": datetime_to_timestamp(schedule["end_date"], "23:59"),
                "timeZone": timezone,
                "type": "3",  # Continuous period
                "recurrence": {"period": CONTINUOUS},
            }

        # Weekly recurring ("säännöllinen toiminta"). The server renders a
        # schedule with no weekly times or no end date as a broken open-ended
        # recurrence (1000 occurrences at garbage times), so refuse to build one.
        if not schedule.get("weekly") or not schedule.get("end_date"):
            raise ValueError(
                "schedule needs either date/start_time/end_time (one-off event), "
                "start_date/end_date/weekly (weekly recurrence) or "
                "start_date/end_date/period: P1D (continuous period)"
            )
        return {
            "start": date_to_timestamp(schedule.get("start_date", "")),
            "timeZone": timezone,
            "type": "4",  # Weekly recurring
            "recurrence": {
                **period_to_recurrence(schedule.get("period", "P1W")),
                "exclude": [
                    date_to_timestamp(d) for d in dict.fromkeys(schedule.get("exclude", []))
                ],
                "end": date_to_timestamp(schedule["end_date"]),
                "daySpecificTimes": SpecialCases.handle_weekly_schedule(
                    {"schedule": schedule}, "to_api"
                ),
            },
        }


# =============================================================================
# TRANSFORMER
# =============================================================================


class Transformer:
    """
    Bidirectional transformer between YAML course format and API format.

    Usage:
        transformer = Transformer()
        api_payload = transformer.yaml_to_api(course_dict)
        yaml_course = transformer.api_to_yaml(api_response)
    """

    def __init__(
        self,
        mappings: list[FieldSpec] | None = None,
        include_location: bool = True,
        include_schedule: bool = True,
        include_registration: bool = True,
    ):
        """
        Initialize transformer with field mappings.

        Args:
            mappings: Custom field mappings (defaults to FIELD_MAPPINGS)
            include_location: Include single-channel location mappings
            include_schedule: Include schedule mappings
            include_registration: Include registration mappings
        """
        self.mappings = list(mappings or FIELD_MAPPINGS)
        if include_location:
            self.mappings.extend(LOCATION_MAPPINGS)
        if include_schedule:
            self.mappings.extend(SCHEDULE_MAPPINGS)
        if include_registration:
            self.mappings.extend(REGISTRATION_MAPPINGS)

    def validate_required(self, course: dict) -> None:
        """
        Validate that all required fields are present.

        Raises:
            ValueError: If required fields are missing
        """
        missing = []
        for spec in self.mappings:
            if spec.required:
                value = get_nested(course, spec.yaml_path)
                if value is None or value == "":
                    missing.append(spec.yaml_path)
        if not any(get_nested(course, f"title.{loc}") for loc in LOCALES):
            missing.append("title (in at least one language)")
        if missing:
            raise ValueError(f"Missing required fields: {', '.join(missing)}")

    def yaml_to_api(
        self,
        course: dict,
        group_id: str | None = None,
        *,
        validate: bool = True,
        opaque_schedules: list[dict] | None = None,
    ) -> dict:
        """
        Convert YAML course to API payload.

        Args:
            course: Course dict from YAML
            group_id: Optional group ID to include in payload
            validate: Refuse a course without a title
            opaque_schedules: Schedules that came from the server in a form the
                YAML cannot fully express. A channel with exactly such a
                schedule gets no events instead of an error, which tells the
                update code to leave the server's own events alone.

        Returns:
            API payload dict ready for POST/PUT
        """
        course = join_texts(course)
        if validate:
            self.validate_required(course)

        result: dict = {"traits": {}}
        if group_id:
            result["group"] = group_id

        for spec in self.mappings:
            # _key and _status describe the server's copy. Sending a stale
            # _status back could silently unpublish an activity.
            if spec.yaml_path.startswith("_") or spec.api_path.startswith("traits.channels"):
                continue
            value = get_nested(course, spec.yaml_path, spec.default)
            if value is None:
                continue

            value = Transforms.apply(value, spec.transform, "to_api")

            if spec.array_wrap and not isinstance(value, list):
                value = [value]

            set_nested(result, spec.api_path, value)

        demographics = SpecialCases.handle_demographics(course, "to_api")
        if demographics:
            set_nested(result, "traits.demographic", demographics)

        contacts = SpecialCases.handle_contacts(course, "to_api")
        if contacts:
            set_nested(result, "traits.contacts", contacts)

        if not get_nested(course, "required_locales"):
            set_nested(
                result,
                "traits.requiredLocales",
                [loc for loc in LOCALES if get_nested(course, f"title.{loc}")],
            )

        channels = course.get("channels") or [course]
        shared_registration = course.get("registration") or {}
        set_nested(
            result,
            "traits.channels",
            [
                SpecialCases.build_channel_structure(
                    ch.get("location") or {},
                    ch.get("schedule") or {},
                    ch.get("registration") or shared_registration,
                    opaque_schedules or [],
                )
                for ch in channels
            ],
        )

        regions = explicit_regions(course)
        if regions is None:
            regions = regions_from_address(course) or None
        if regions is not None:  # an empty list is for national activities
            set_nested(result, "traits.region", list(dict.fromkeys(regions)))

        return result

    def api_to_yaml(self, activity: dict) -> dict:
        """
        Convert API activity response to YAML format.

        Args:
            activity: Activity dict from API response

        Returns:
            Course dict in YAML format
        """
        channels = get_nested(activity, "traits.channels", [])
        channel_specs = [
            s for s in self.mappings if s.api_path.startswith("traits.channels")
        ]
        activity_specs = [s for s in self.mappings if s not in channel_specs]

        result = self._map_from_api(activity, activity_specs)

        # cast() because we know direction is from_api -> returns DemographicsDict
        demographics = cast(
            DemographicsDict, SpecialCases.handle_demographics(activity, "from_api")
        )
        if demographics.get("age_groups") or demographics.get("gender"):
            set_nested(result, "demographics", demographics)

        contacts = SpecialCases.handle_contacts(activity, "from_api")
        if contacts:
            set_nested(result, "contacts.list", contacts)

        if len(channels) > 1:
            # Several places/times: everything channel-specific lives under
            # channels[], and nothing is repeated at the top level.
            location = result.pop("location", {})
            if location.get("regions") is not None:
                result["regions"] = location["regions"]
            result["channels"] = [self._channel_to_yaml(ch, channel_specs) for ch in channels]
        elif channels:
            for key, value in self._channel_to_yaml(channels[0], channel_specs).items():
                result.setdefault(key, {}).update(value)

        return result

    @staticmethod
    def _map_from_api(activity: dict, specs: list[FieldSpec]) -> dict:
        """Apply simple field mappings in the API -> YAML direction."""
        result: dict = {}
        for spec in specs:
            value = get_nested(activity, spec.api_path)
            if value is None:
                continue
            if spec.array_wrap and isinstance(value, list) and len(value) == 1:
                value = value[0]
            value = Transforms.apply(value, spec.transform, "from_api")
            set_nested(result, spec.yaml_path, value)
        return result

    def _channel_to_yaml(self, channel: dict, specs: list[FieldSpec]) -> ChannelDataDict:
        """Convert one API channel to its location/schedule/registration blocks."""
        wrapped = {"traits": {"channels": [channel]}}
        result = self._map_from_api(wrapped, specs)

        event = get_nested(channel, "events[0]") or {}
        if event.get("type") == "1":
            result["schedule"] = one_off_schedule(event)
        elif event.get("type") == "3" and get_nested(event, "recurrence.period") == CONTINUOUS:
            result["schedule"] = continuous_schedule(event)
        elif event:
            weekly = SpecialCases.handle_weekly_schedule(wrapped, "from_api")
            if weekly:
                set_nested(result, "schedule.weekly", weekly)
            recurrence = event.get("recurrence") or {}
            exclude = [timestamp_to_date(ts) for ts in recurrence.get("exclude") or []]
            if exclude:
                set_nested(result, "schedule.exclude", exclude)
            period = recurrence_to_period(recurrence)
            if period != "P1W":
                set_nested(result, "schedule.period", period)

        # Say "no registration" out loud instead of leaving it to defaults.
        if channel:
            registration = result.setdefault("registration", {})
            registration.setdefault("required", False)
        return cast(ChannelDataDict, result)
