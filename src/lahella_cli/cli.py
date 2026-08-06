#!/usr/bin/env python3
"""Unified ``lahella`` command-line interface.

A single click group with subcommands (init, login, auth, list, download,
create, sync) replacing the old collection of ``lahella-*`` scripts.
"""

import json
from pathlib import Path

import click
from ruamel.yaml import YAML

from . import __version__
from . import login as login_module
from .auth_helper import BASE_URL, get_authenticated_session, load_auth_config
from .activity_diff import diff_activities, format_diffs
from .create_course import (
    create_activity,
    upload_image_for_course,
)
from .download_activities import (
    build_yaml_document,
    convert_activity_to_yaml_schema,
    fetch_activity_by_id,
    fetch_all_activities,
    list_activities,
)
from .field_mapping import normalize_text
from .sync_activities import apply_update
from .update_payload import build_payload

AUTH_FILE = Path("auth.yaml")
EVENTS_FILE = Path("events.yaml")

EVENTS_TEMPLATE = """\
# yaml-language-server: $schema=https://jks.iki.fi/schemas/lahella-courses.json
$schema: https://jks.iki.fi/schemas/lahella-courses.json

# Reusable building blocks. Reference them from events with `<<: *anchor`.
defaults:
  location: &common_location
    type: place
    accessibility: [ac_unknow]
    regions: [city/FI/Helsinki]
    address:
      city: Helsinki
      state: Uusimaa
      country: FI

# The API calls are made based on this list. Uncomment and edit the example
# below (or run `lahella download -o events.yaml` to fill it from the server).
events: []
#  - title:
#      fi: Aamujooga
#      en: Morning Yoga
#    summary:
#      fi: '<p dir="ltr">Rauhallista aamujoogaa kaikentasoisille.</p>'
#      en: '<p dir="ltr">Gentle morning yoga for all levels.</p>'
#    description:
#      fi: '<p dir="ltr">Tunnin mittainen aamujooga.</p>'
#      en: '<p dir="ltr">A one-hour morning yoga session.</p>'
#    type: hobby
#    required_locales: [fi, en]
#    categories:
#      themes: [ht_urheilu]
#      formats: [hm_ryhmat]
#      locales: [fi-FI, en]
#    pricing:
#      type: free
#    location:
#      <<: *common_location
#      address:
#        street: Esimerkkikatu 1
#        postal_code: "00100"
#    schedule:
#      start_date: '2026-01-11'
#      end_date: '2026-05-24'
#      timezone: Europe/Helsinki
#      # period: P1W          # every week (P2W = alternate weeks)
#      # exclude: ['2026-02-15']  # skip a single session
#      weekly:
#        - weekday: 2         # Tuesday (1=Monday .. 7=Sunday)
#          start_time: "18:00"
#          end_time: "19:30"
"""


# ---------------------------------------------------------------------------
# Selector resolution
# ---------------------------------------------------------------------------

def _event_titles(event: dict) -> list[str]:
    """Return the non-empty fi/en titles of an event."""
    title = event.get("title") or {}
    return [t for t in (title.get("fi", ""), title.get("en", "")) if t]


def _display_title(event: dict, fallback: str = "Untitled") -> str:
    """A human-friendly title for messages."""
    title = event.get("title") or {}
    return title.get("fi") or title.get("en") or fallback


def format_event_list(events: list[dict]) -> str:
    """Format available events as an indented, numbered list for error messages."""
    if not events:
        return "  (no events defined)"
    lines = []
    for i, event in enumerate(events, 1):
        title = _display_title(event)
        key = event.get("_key")
        suffix = f" [{key}]" if key else ""
        lines.append(f"  {i}. {title}{suffix}")
    return "\n".join(lines)


def resolve_event(events: list[dict], selector: str) -> dict:
    """Resolve a single event from ``events`` given a selector string.

    Tries, in order: exact ``_key`` match, 1-based integer index, exact title
    match (fi/en, case-insensitive), then substring title match. Raises
    ClickException (listing available events) on no match or an ambiguous
    substring match.
    """
    sel = selector.strip()
    available = f"Available events:\n{format_event_list(events)}"

    # 1. Exact _key match
    for event in events:
        if event.get("_key") == sel:
            return event

    # 2. Integer index (1-based)
    if sel.isdigit():
        idx = int(sel) - 1
        if 0 <= idx < len(events):
            return events[idx]
        raise click.ClickException(f"Index {sel} is out of range.\n{available}")

    low = normalize_text(sel)

    # 3. Exact title match (fi or en, case-insensitive)
    exact = [e for e in events if any(normalize_text(t) == low for t in _event_titles(e))]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise click.ClickException(
            f"'{selector}' matches several events by title exactly.\n{available}"
        )

    # 4. Substring title match
    subs = [e for e in events if any(low in normalize_text(t) for t in _event_titles(e))]
    if len(subs) == 1:
        return subs[0]
    if len(subs) > 1:
        raise click.ClickException(
            f"'{selector}' is ambiguous; it matches several events.\n{available}"
        )

    raise click.ClickException(f"No event matches '{selector}'.\n{available}")


def sync_exit_code(n_diffs: int, n_applied: int, had_errors: bool) -> int:
    """Compute the sync exit code.

    0 = no differences, or all applied successfully.
    1 = differences found but not (all) applied.
    2 = errors occurred.
    """
    if had_errors:
        return 2
    if n_diffs == 0:
        return 0
    if n_applied >= n_diffs:
        return 0
    return 1


def _load_events_config(file_: Path) -> tuple[YAML, dict, list[dict]]:
    """Round-trip load an events YAML file, returning (yaml, config, events)."""
    if not file_.exists():
        raise click.ClickException(
            f"Events file not found: {file_}\nRun `lahella init` to create one."
        )
    yaml = YAML()
    with open(file_) as f:
        config = yaml.load(f)
    events = config.get("events") or []
    return yaml, config, events


def _optional_group_id() -> str:
    """Read group_id from auth.yaml if available, else a dry-run placeholder.

    Does not require cookies, so it works offline for `create --dry-run`.
    """
    if AUTH_FILE.exists():
        yaml = YAML()
        with open(AUTH_FILE) as f:
            cfg = yaml.load(f)
        gid = (cfg.get("auth") or {}).get("group_id")
        if gid:
            return gid
    return "DRY_RUN_GROUP_ID"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@click.group()
@click.version_option(version=__version__, prog_name="lahella")
def cli() -> None:
    """Manage Lähellä.fi activity listings from YAML files."""


@cli.command()
def init() -> None:
    """Scaffold a working directory: auth.yaml plus a starter events.yaml."""
    if AUTH_FILE.exists():
        raise click.ClickException(
            f"{AUTH_FILE} already exists; refusing to overwrite it."
        )

    email = click.prompt("Lähellä.fi email")
    group_id = click.prompt(
        "Group ID (find it at https://hallinta.lahella.fi/en-GB/groups)"
    )
    click.echo(
        "Password is optional. If you leave it blank, `lahella login` will "
        "prompt for it and it will not be stored on disk."
    )
    password = click.prompt(
        "Password (optional)", default="", hide_input=True, show_default=False
    )

    auth: dict = {"email": email}
    if password:
        auth["password"] = password
    auth["group_id"] = str(group_id)
    auth["cookies"] = ""

    yaml = YAML()
    with open(AUTH_FILE, "w") as f:
        yaml.dump({"auth": auth}, f)
    click.echo(f"Wrote {AUTH_FILE}")

    if EVENTS_FILE.exists():
        click.echo(f"{EVENTS_FILE} already exists; leaving it untouched.")
    else:
        EVENTS_FILE.write_text(EVENTS_TEMPLATE)
        click.echo(f"Wrote starter {EVENTS_FILE}")

    click.echo("\nNext: run `lahella login`, then edit events.yaml.")


@cli.command()
def login() -> None:
    """Log in via a headless browser and save auth cookies to auth.yaml."""
    email, password = login_module.load_credentials()
    if not email:
        raise click.ClickException("No email set in auth.yaml. Run `lahella init`.")
    if not password:
        password = click.prompt("Password", hide_input=True)
    login_module.login(email, password)


@cli.command()
def auth() -> None:
    """Test authentication, refreshing tokens if they have expired."""
    click.echo("Testing authentication...", err=True)
    session = get_authenticated_session(auto_refresh=True)
    response = session.get(f"{BASE_URL}/v1/activities", params={"limit": 1})
    if response.status_code == 200:
        click.echo("Authentication successful!")
    else:
        raise click.ClickException(
            f"Authentication failed (status {response.status_code}). "
            "Try `lahella login` again."
        )


@cli.command(name="list")
def list_cmd() -> None:
    """List activities currently on the server."""
    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    click.echo(f"Fetching activities for group {auth_cfg['group_id']}...", err=True)
    activities = fetch_all_activities(session, auth_cfg["group_id"])
    list_activities(activities)


@cli.command()
@click.option(
    "-o", "--output",
    type=click.Path(path_type=Path),
    help="Output file (default: stdout).",
)
@click.option(
    "--format", "fmt",
    type=click.Choice(["yaml", "json"]),
    default="yaml",
    show_default=True,
    help="Output format. YAML matches events.yaml; JSON is for debugging.",
)
@click.option(
    "--templates",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="YAML file with defaults/anchors used to deduplicate output.",
)
@click.option("--force", is_flag=True, help="Overwrite an existing output file.")
@click.option("--id", "id_", help="Download a single activity by its _key.")
def download(output: Path | None, fmt: str, templates: Path, force: bool, id_: str | None) -> None:
    """Download activities from the server as YAML (default) or JSON."""
    # Guard runs before any network access so it is safe/cheap to test.
    if output and output.exists() and not force:
        raise click.ClickException(
            f"{output} already exists. Use --force to overwrite it."
        )

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)

    if id_:
        click.echo(f"Fetching activity {id_}...", err=True)
        activities = [fetch_activity_by_id(session, id_)]
    else:
        click.echo(f"Fetching activities for group {auth_cfg['group_id']}...", err=True)
        activities = fetch_all_activities(session, auth_cfg["group_id"])

    click.echo(f"Downloaded {len(activities)} activities.", err=True)

    if fmt == "json":
        text = json.dumps(activities, indent=2, ensure_ascii=False)
    else:
        text = build_yaml_document(activities, templates)

    if output:
        output.write_text(text)
        click.echo(f"Wrote {len(activities)} activities to {output}", err=True)
    else:
        click.echo(text)


@cli.command()
@click.argument("selector")
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.option("--dry-run", is_flag=True, help="Build and print the payload; make no network calls.")
def create(selector: str, file_: Path, dry_run: bool) -> None:
    """Create an activity on the server from a local event.

    On success the returned _key is written back into your events file.
    """
    yaml, config, events = _load_events_config(file_)
    course = resolve_event(events, selector)
    title = _display_title(course)

    if dry_run:
        photo_id = "DRY_RUN_PHOTO_ID" if (course.get("image") or {}).get("path") else None
        payload = build_payload(dict(course), _optional_group_id(), photo_id)
        click.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    session.headers.update({"Referer": f"{BASE_URL}/activities?_key=new&type=hobby"})

    photo_id = None
    image_config = course.get("image") or {}
    if image_config.get("path"):
        image_path = file_.parent / image_config["path"]
        if image_path.exists():
            photo_id = upload_image_for_course(session, auth_cfg, image_path)
        else:
            click.echo(f"Warning: image not found: {image_path}", err=True)

    click.echo(f"Creating activity: {title}...", err=True)
    payload = build_payload(dict(course), auth_cfg["group_id"], photo_id)
    result = create_activity(session, payload)

    key = result.get("_key")
    click.echo(f"Success! Created '{title}' with key {key}")
    click.echo(f"View at: {BASE_URL}/activities?_key={key}")

    # Key writeback: mutate the round-tripped node so anchors/comments survive.
    course["_key"] = key
    if result.get("status"):
        course["_status"] = result["status"]
    with open(file_, "w") as f:
        yaml.dump(config, f)
    click.echo(f"Wrote _key back into {file_} so future syncs match this activity.")


@cli.command()
@click.argument("selector", required=False)
@click.option("--all", "all_", is_flag=True, help="Sync every event that has a _key (the default).")
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.option("--id", "id_", help="Server activity _key to compare a single selector against.")
@click.option("--apply", "apply_", is_flag=True, help="Push LOCAL changes to the server.")
@click.option("--yes", is_flag=True, help="Skip per-item confirmation when applying.")
@click.pass_context
def sync(
    ctx: click.Context,
    selector: str | None,
    all_: bool,
    file_: Path,
    id_: str | None,
    apply_: bool,
    yes: bool,
) -> None:
    """Show how local events differ from the server, and optionally apply them.

    With no SELECTOR, every event that has a _key is compared. Applying a diff
    pushes your LOCAL values up to the server.
    """
    _yaml, _config, events = _load_events_config(file_)

    if selector:
        selected = [resolve_event(events, selector)]
    else:
        selected = [e for e in events if e.get("_key")]
        if not selected:
            click.echo("No local events have a _key yet. Nothing to compare.")
            ctx.exit(0)

    if apply_:
        click.echo("Applying will push LOCAL changes UP to the server.", err=True)

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    group_id = auth_cfg["group_id"]

    n_diffs = 0
    n_applied = 0
    had_errors = False

    for local in selected:
        title = _display_title(local)
        server_key = id_ or local.get("_key")
        if not server_key:
            click.echo(f"{title}: no _key, create it first with `lahella create`.", err=True)
            had_errors = True
            continue

        try:
            server_activity = fetch_activity_by_id(session, server_key)
        except Exception as e:  # report and continue
            click.echo(f"{title}: error fetching - {e}", err=True)
            had_errors = True
            continue

        server_yaml = convert_activity_to_yaml_schema(server_activity)
        diffs = diff_activities(dict(local), server_yaml)

        if not diffs:
            click.echo(f"{title}: no changes")
            continue

        n_diffs += 1
        click.echo(f"\n{title}: {len(diffs)} change(s) (local → server)")
        click.echo(format_diffs(diffs))

        if apply_ and (yes or click.confirm(f"Apply changes to '{title}'?")):
            try:
                apply_update(session, dict(local), server_activity, group_id)
                n_applied += 1
                click.echo("Applied.")
            except Exception as e:  # report and continue
                click.echo(f"Error applying update: {e}", err=True)
                had_errors = True
        elif apply_:
            click.echo("Skipped.")

    ctx.exit(sync_exit_code(n_diffs, n_applied, had_errors))


if __name__ == "__main__":
    cli()
