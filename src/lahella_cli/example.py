"""The example file that ``lahella init`` writes."""

from datetime import date, timedelta

from .download_activities import SCHEMA_URL

_TEMPLATE = """\
# yaml-language-server: $schema={schema}
$schema: {schema}

# Reusable building blocks. Reference them from events with `<<: *anchor`.
# Merging is not recursive, so nested parts like the address have their own.
defaults:
  location: &common_location
    type: place
    accessibility: [ac_unknow]
  address: &helsinki
    city: Helsinki
    state: Uusimaa
    country: FI

events:
  - title:
      fi: Aamujooga
      en: Morning yoga
    summary:
      fi: "<p>Rauhallista aamujoogaa kaikentasoisille.</p>"
      en: "<p>Gentle morning yoga for all levels.</p>"
    description:
      fi: "<p>Tunnin mittainen aamujooga.</p>"
      en: "<p>A one-hour morning yoga session.</p>"
    type: hobby
    required_locales: [fi, en]
    categories:
      themes: [ht_urheilu]
      formats: [hm_ryhmat]
      locales: [fi-FI, en]
    demographics:
      age_groups: ["ageGroup/range:18-29", "ageGroup/range:30-64", "ageGroup/range:65-99"]
      gender: [gender/gender]
    pricing:
      type: free
    contacts:
      list:
        - type: www
          value: https://example.com/
    location:
      <<: *common_location
      address:
        <<: *helsinki
        street: Mannerheimintie 1
        postal_code: "00100"
        coordinates: [24.9414, 60.1688]  # longitude, latitude
    schedule:
      start_date: "{start}"
      end_date: "{end}"
      exclude: ["{cancelled}"]  # skip a single session
      # period: P2W  # every second week; P1D without weekly: a continuous period
      weekly:
        - weekday: 2  # Tuesday (1 = Monday, 7 = Sunday)
          start_time: "08:00"
          end_time: "09:00"
"""


def example_events(today: date) -> str:
    """A valid events file with one event, on Tuesdays from about a month from now."""
    start = today + timedelta(days=28 + (1 - today.weekday()) % 7)
    return _TEMPLATE.format(
        schema=SCHEMA_URL,
        start=start,
        end=start + timedelta(weeks=12),
        cancelled=start + timedelta(weeks=5),
    )
