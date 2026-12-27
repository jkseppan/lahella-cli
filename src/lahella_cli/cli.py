#!/usr/bin/env python3
"""Unified ``lahella`` command-line interface.

A single click group with subcommands (init, login, auth, list, download,
create, sync) replacing the old collection of ``lahella-*`` scripts.
"""

import json
import time
from pathlib import Path
from typing import NoReturn

import click
import httpx
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from . import __version__
from .activity_diff import format_diffs
from .auth_helper import BASE_URL, get_authenticated_session, load_auth_config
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
    report_surprises,
    SCHEMA_URL,
)
from .field_mapping import LOCALES, normalize_text
from .images import PendingImage, pending_image
from .sync_activities import apply_update, verify_update
from .update_payload import build_payload, plan_update
from .validate import describe_schedule, validate_event
from .yaml_file import dump_to_string, load_round_trip, save_round_trip, write_atomic

AUTH_FILE = Path("auth.yaml")
EVENTS_FILE = Path("events.yaml")

# How long the website considers an activity to be in use after opening it.
LOCK_MS = 10 * 60 * 1000

EVENTS_TEMPLATE = f"""\
# yaml-language-server: $schema={SCHEMA_URL}
$schema: {SCHEMA_URL}
"""
EVENTS_TEMPLATE += """\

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
    """Return the non-empty titles of an event, one per language."""
    title = event.get("title")
    if not isinstance(title, dict):
        return []
    return [str(title[loc]) for loc in LOCALES if title.get(loc)]


def own_key(event: dict) -> str | None:
    """
    Return the event's _key, but only if it is written in the event itself.

    A key inherited through a merge (``<<: *other_event``) identifies the
    other event; using it would overwrite that one on the server.
    """
    items = event.non_merged_items() if isinstance(event, CommentedMap) else event.items()
    key = next((v for k, v in items if k == "_key"), None)
    return str(key) if key else None


def _display_title(event: dict, fallback: str = "Untitled") -> str:
    """A human-friendly title for messages."""
    return next(iter(_event_titles(event)), fallback)


def format_event_list(events: list[dict]) -> str:
    """Format available events as an indented, numbered list for error messages."""
    if not events:
        return "  (no events defined)"
    lines = []
    for i, event in enumerate(events, 1):
        title = _display_title(event)
        key = own_key(event)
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
        if own_key(event) == sel:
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
    try:
        yaml, config = load_round_trip(file_)
    except YAMLError as e:
        raise click.ClickException(f"{file_} is not valid YAML: {e}") from e
    events = (config or {}).get("events") or []

    seen: dict[str, str] = {}
    for event in events:
        key = own_key(event)
        if key in seen:
            raise click.ClickException(
                f"'{seen[key]}' and '{_display_title(event)}' both have _key {key}. "
                "If one is a copy, delete its _key."
            )
        if key:
            seen[key] = _display_title(event)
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


def _show_problems(title: str, errors: list[str], warnings: list[str]) -> None:
    for label, messages in (("error", errors), ("warning", warnings)):
        for message in messages:
            click.echo(f"{title}: {label}: {message}", err=True)


def _check_or_abort(event: dict) -> None:
    """Validate an event before creating it."""
    report = validate_event(event)
    _show_problems(_display_title(event), report.errors, report.warnings)
    if report.errors:
        raise click.ClickException("Fix the errors above first; nothing was sent.")


def _find_image(event: dict, file_: Path) -> PendingImage | None:
    try:
        return pending_image(event, file_.parent)
    except ValueError as e:
        raise click.ClickException(str(e)) from e


def _remember_image(event: dict, image: PendingImage, photo_id: str) -> None:
    """Note in the YAML which file the server's picture came from."""
    event["image"]["id"] = photo_id
    event["image"]["sha256"] = image.sha256


def _schedule_lines(event: dict) -> list[str]:
    """Describe when and where an event takes place, one line per place."""
    lines = []
    for channel in event.get("channels") or [event]:
        location = channel.get("location") or {}
        address = location.get("address") or {}
        where = address.get("street") or location.get("www") or location.get("type", "place")
        lines.append(f"  {where}: {describe_schedule(channel['schedule'])}")
    return lines


def _exit(ctx: click.Context, code: int) -> NoReturn:
    ctx.exit(code)
    raise AssertionError("unreachable")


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
    write_atomic(AUTH_FILE, dump_to_string(yaml, {"auth": auth}), private=True)
    click.echo(f"Wrote {AUTH_FILE}")

    # The event files are meant to live in git; the credentials are not.
    gitignore = Path(".gitignore")
    lines = gitignore.read_text().splitlines() if gitignore.exists() else []
    missing = [name for name in ("auth.yaml", "auth.yaml.lock") if name not in lines]
    if missing:
        write_atomic(gitignore, "\n".join([*lines, *missing]) + "\n")
        click.echo(f"Added {', '.join(missing)} to .gitignore")

    if EVENTS_FILE.exists():
        click.echo(f"{EVENTS_FILE} already exists; leaving it untouched.")
    else:
        EVENTS_FILE.write_text(EVENTS_TEMPLATE)
        click.echo(f"Wrote starter {EVENTS_FILE}")

    click.echo("\nNext: run `lahella login`, then edit events.yaml.")


@cli.command()
def login() -> None:
    """Log in via a headless browser and save auth cookies to auth.yaml."""
    from . import login as login_module  # imports Playwright, which is slow

    if not AUTH_FILE.exists():
        raise click.ClickException("No auth.yaml here. Run `lahella init` first.")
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
    report_surprises(activities)

    if fmt == "json":
        text = json.dumps(activities, indent=2, ensure_ascii=False)
    else:
        text = build_yaml_document(activities, templates)

    if output:
        write_atomic(output, text)
        click.echo(f"Wrote {len(activities)} activities to {output}", err=True)
    else:
        click.echo(text)


@cli.command()
@click.argument("selector", required=False)
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.pass_context
def validate(ctx: click.Context, selector: str | None, file_: Path) -> None:
    """Check local events for mistakes, without contacting the server.

    Prints when each event takes place, so that wrong dates stand out. Exits
    with status 1 if there are errors.
    """
    _yaml, _config, events = _load_events_config(file_)
    selected = [resolve_event(events, selector)] if selector else events
    n_errors = 0
    for event in selected:
        title = _display_title(event)
        report = validate_event(event)
        errors = list(report.errors)
        try:
            pending_image(event, file_.parent)
        except ValueError as e:
            errors.append(str(e))
        n_errors += len(errors)
        click.echo(title)
        if not report.errors:
            for line in _schedule_lines(event):
                click.echo(line)
        for label, messages in (("error", errors), ("warning", report.warnings)):
            for message in messages:
                click.echo(f"  {label}: {message}")
    click.echo(f"{len(selected)} event(s), {n_errors} error(s)")
    _exit(ctx, 1 if n_errors else 0)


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

    SELECTOR is an index, a title or part of one. On success the returned _key
    is written back into your events file. New activities start as drafts:
    look them over and publish them on the website.
    """
    yaml, config, events = _load_events_config(file_)
    course = resolve_event(events, selector)
    title = _display_title(course)

    if own_key(course):
        raise click.ClickException(
            f"'{title}' already exists on the server (_key {own_key(course)}). "
            "Use `lahella sync` to update it, or delete the _key to create another copy."
        )
    _check_or_abort(course)
    image = _find_image(course, file_)

    if dry_run:
        if image:
            click.echo(f"Would upload {image.path}", err=True)
        payload = build_payload(
            course, _optional_group_id(), "DRY_RUN_PHOTO_ID" if image else None
        )
        click.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    session.headers.update({"Referer": f"{BASE_URL}/activities?_key=new&type=hobby"})

    photo_id = None
    if image:
        photo_id = upload_image_for_course(session, auth_cfg, image.path)
        _remember_image(course, image, photo_id)

    click.echo(f"Creating activity: {title}...", err=True)
    payload = build_payload(course, auth_cfg["group_id"], photo_id)
    result = create_activity(session, payload)

    key = result.get("_key")
    if not key:
        raise click.ClickException(f"The server did not return a _key: {result}")
    click.echo(f"Success! Created '{title}' with key {key} (status: {result.get('status')})")
    click.echo(f"View and publish at: {BASE_URL}/activities?_key={key}")

    if isinstance(course, CommentedMap):
        course.insert(0, "_key", key)
    else:
        course["_key"] = key
    try:
        save_round_trip(yaml, config, file_)
    except OSError as e:
        raise click.ClickException(
            f"The activity was created, but {file_} could not be updated ({e}). "
            f"Add `_key: '{key}'` to '{title}' by hand; running create again would duplicate it."
        ) from e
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
@click.option("--id", "id_", help="Server _key to use for a SELECTOR that has none of its own.")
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
    pushes your LOCAL values up to the server. The diff lists everything that
    would change; whatever else the server has is left as it is.

    Note that a difference may also come from an edit made on the website.
    Applying then undoes that edit, so read the diff first.

    Exit status: 0 = no differences or all applied, 1 = differences not
    applied, 2 = errors.
    """
    yaml, config, events = _load_events_config(file_)

    if id_ and not selector:
        raise click.ClickException("--id needs a SELECTOR: which local event is it?")
    if selector:
        selected = [resolve_event(events, selector)]
        if id_ and own_key(selected[0]) not in (None, id_):
            raise click.ClickException(
                f"The event's own _key is {own_key(selected[0])}, not {id_}."
            )
    else:
        selected = [e for e in events if own_key(e)]
        if not selected:
            click.echo("No local events have a _key yet. Nothing to compare.")
            _exit(ctx, 0)

    if apply_:
        click.echo("Applying will push LOCAL changes UP to the server.", err=True)

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    group_id = auth_cfg["group_id"]

    n_diffs = 0
    n_applied = 0
    had_errors = False
    fetched = []

    for local in selected:
        title = _display_title(local)
        server_key = id_ or own_key(local)
        if not server_key:
            click.echo(f"{title}: no _key, create it first with `lahella create`.", err=True)
            had_errors = True
            continue

        try:
            server_activity = fetch_activity_by_id(session, server_key)
            fetched.append(server_activity)
            report = validate_event(local)
            # Do not complain about oddities that are already on the server.
            known = validate_event(convert_activity_to_yaml_schema(server_activity))
            errors = [e for e in report.errors if e not in known.errors]
            _show_problems(
                title, errors, [w for w in report.warnings if w not in known.warnings]
            )
            if errors:
                had_errors = True
                continue
            image = pending_image(local, file_.parent)
            preview_id = f"(upload of {image.path})" if image else None
            plan = plan_update(local, server_activity, group_id, preview_id)
        except Exception as e:  # report and continue
            click.echo(f"{title}: error - {e}", err=True)
            had_errors = True
            continue

        if not plan.diffs:
            click.echo(f"{title}: no changes")
            continue

        n_diffs += 1
        click.echo(f"\n{title}: {len(plan.diffs)} change(s) (local → server)")
        click.echo(format_diffs(plan.diffs))
        _show_problems(title, [], plan.warnings)
        if time.time() * 1000 - (server_activity.get("lockedAt") or 0) < LOCK_MS:
            click.echo(
                "  warning: this seems to be open on the website, which saves by itself and "
                "can overwrite your changes. Close it there first.",
                err=True,
            )

        if apply_ and (yes or click.confirm(f"Apply changes to '{title}'?")):
            try:
                latest = fetch_activity_by_id(session, server_key)
                if latest.get("_rev") != server_activity.get("_rev"):
                    click.echo(
                        "It was changed on the website in the meantime; run sync again.",
                        err=True,
                    )
                    had_errors = True
                    continue
                photo_id = None
                if image:
                    photo_id = upload_image_for_course(session, auth_cfg, image.path)
                    _remember_image(local, image, photo_id)
                    save_round_trip(yaml, config, file_)
                apply_update(session, local, server_activity, group_id, photo_id)
                sent = plan_update(local, server_activity, group_id, photo_id).payload
                left, lost = verify_update(session, local, sent, server_key, group_id, photo_id)
            except Exception as e:  # report and continue
                click.echo(f"Error applying update: {e}", err=True)
                had_errors = True
                continue
            if left.diffs or lost:
                had_errors = True
                click.echo("Sent, but the server did not keep everything:", err=True)
                if left.diffs:
                    click.echo(format_diffs(left.diffs), err=True)
                for name in lost:
                    click.echo(f"  missing on the server now: {name}", err=True)
            else:
                n_applied += 1
                click.echo("Applied and checked.")
        elif apply_:
            click.echo("Skipped.")

    report_surprises(fetched)
    if not selector:
        _report_unmatched(session, group_id, events)

    _exit(ctx, sync_exit_code(n_diffs, n_applied, had_errors))


def _report_unmatched(session: httpx.Client, group_id: str, events: list[dict]) -> None:
    """Mention activities that exist only locally or only on the server."""
    for event in events:
        if not own_key(event):
            click.echo(f"Only local (no _key): {_display_title(event)}", err=True)
    keys = {own_key(e) for e in events}
    try:
        remote = fetch_all_activities(session, group_id)
    except Exception as e:  # only informational
        click.echo(f"Could not list the server's activities: {e}", err=True)
        return
    for activity in remote:
        if activity.get("_key") not in keys:
            title = _display_title(convert_activity_to_yaml_schema(activity))
            click.echo(f"Only on the server: {title} [{activity.get('_key')}]", err=True)


if __name__ == "__main__":
    cli()
