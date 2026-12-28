#!/usr/bin/env python3
"""Tests for the unified ``lahella`` CLI (click-based)."""

import json

import pytest
from click.testing import CliRunner

from lahella_cli import __version__
from lahella_cli.cli import cli, resolve_event, sync_exit_code


EVENTS_YAML = """\
events:
  - _key: abc123
    title:
      fi: Joogakurssi
      en: Yoga Course
  - title:
      fi: Taiji-kurssi
      en: Tai Chi Course
  - title:
      fi: Kuntosaliharjoittelu
      en: Gym Training
"""

MINIMAL_EVENT_YAML = """\
events:
  - title:
      fi: Testikurssi
      en: Test Course
    summary:
      fi: '<p dir="ltr">Testi.</p>'
    description:
      fi: '<p dir="ltr">Testikuvaus.</p>'
    type: hobby
    required_locales: [fi]
    categories:
      themes: [ht_urheilu]
      formats: [hm_ryhmat]
      locales: [fi-FI]
    pricing:
      type: free
    location:
      type: place
      accessibility: [ac_unknow]
      regions: [city/FI/Helsinki]
      address:
        coordinates: [24.9, 60.2]
        street: Testikatu 1
        postal_code: "00100"
        city: Helsinki
        state: Uusimaa
        country: FI
    schedule:
      start_date: '2026-01-11'
      end_date: '2026-05-24'
      timezone: Europe/Helsinki
      weekly:
        - weekday: 2
          start_time: "18:00"
          end_time: "19:30"
"""


@pytest.fixture
def events():
    """A list of plain event dicts for resolve_event tests."""
    from ruamel.yaml import YAML

    import io

    yaml = YAML()
    return yaml.load(io.StringIO(EVENTS_YAML))["events"]


# ---------------------------------------------------------------------------
# --version
# ---------------------------------------------------------------------------

def test_version():
    runner = CliRunner()
    result = runner.invoke(cli, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


# ---------------------------------------------------------------------------
# resolve_event
# ---------------------------------------------------------------------------

def test_resolve_by_key(events):
    assert resolve_event(events, "abc123")["title"]["fi"] == "Joogakurssi"


def test_resolve_by_index(events):
    assert resolve_event(events, "2")["title"]["fi"] == "Taiji-kurssi"


def test_resolve_by_exact_title(events):
    assert resolve_event(events, "taiji-kurssi")["title"]["fi"] == "Taiji-kurssi"


def test_resolve_by_exact_title_en(events):
    assert resolve_event(events, "Yoga Course")["title"]["fi"] == "Joogakurssi"


def test_resolve_by_substring(events):
    assert resolve_event(events, "kuntosali")["title"]["fi"] == "Kuntosaliharjoittelu"


def test_resolve_no_match(events):
    import click

    with pytest.raises(click.ClickException) as exc:
        resolve_event(events, "nonexistent")
    assert "No event matches" in str(exc.value)


def test_resolve_ambiguous_substring(events):
    import click

    # "kurssi" appears in several fi titles
    with pytest.raises(click.ClickException) as exc:
        resolve_event(events, "kurssi")
    assert "ambiguous" in str(exc.value).lower()


def test_resolve_index_out_of_range(events):
    import click

    with pytest.raises(click.ClickException):
        resolve_event(events, "99")


# ---------------------------------------------------------------------------
# download overwrite guard (no network)
# ---------------------------------------------------------------------------

def test_download_refuses_overwrite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    existing = tmp_path / "out.yaml"
    existing.write_text("existing content\n")

    runner = CliRunner()
    result = runner.invoke(cli, ["download", "-o", str(existing)])

    assert result.exit_code != 0
    assert "already exists" in result.output
    # Guard ran before any network access, so the file is untouched.
    assert existing.read_text() == "existing content\n"


def test_download_force_passes_guard(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    existing = tmp_path / "out.yaml"
    existing.write_text("existing content\n")

    runner = CliRunner()
    # With --force the guard passes; it then fails later at load_auth_config
    # (no auth.yaml), proving the overwrite guard is not what stopped us.
    result = runner.invoke(cli, ["download", "-o", str(existing), "--force"])
    assert "already exists" not in result.output


# ---------------------------------------------------------------------------
# create --dry-run (no network, no auth.yaml)
# ---------------------------------------------------------------------------

def test_create_dry_run_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "events.yaml").write_text(MINIMAL_EVENT_YAML)
    # Deliberately no auth.yaml present.

    runner = CliRunner()
    result = runner.invoke(cli, ["create", "1", "--dry-run"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["traits"]["translations"]["fi"]["name"] == "Testikurssi"
    # Placeholder group id since there is no auth.yaml.
    assert payload["group"] == "DRY_RUN_GROUP_ID"


def test_create_dry_run_by_title(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "events.yaml").write_text(MINIMAL_EVENT_YAML)

    runner = CliRunner()
    result = runner.invoke(cli, ["create", "Test Course", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Testikurssi" in result.output


# ---------------------------------------------------------------------------
# sync exit-code logic
# ---------------------------------------------------------------------------

def test_sync_exit_code_no_diffs():
    assert sync_exit_code(0, 0, False) == 0


def test_sync_exit_code_diffs_not_applied():
    assert sync_exit_code(3, 0, False) == 1


def test_sync_exit_code_all_applied():
    assert sync_exit_code(3, 3, False) == 0


def test_sync_exit_code_partial_applied():
    assert sync_exit_code(3, 1, False) == 1


def test_sync_exit_code_errors():
    assert sync_exit_code(0, 0, True) == 2
