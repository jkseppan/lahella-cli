"""
The ``lahella`` command: options, questions, messages and exit statuses.

What the commands do to files and to the server is in the other modules, so
that it can be used and tested without a terminal.
"""

import json
import re
import subprocess
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, NoReturn

import click
import httpx2
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from . import __version__
from .activity_diff import format_diffs, format_menu, format_question
from .auth_helper import (
    BASE_URL,
    forget_login,
    get_authenticated_session,
    load_auth_config,
    load_login,
    save_login,
    save_password,
    uses_file,
)
from .create_course import (
    ServerRefusedError,
    create_activity,
    upload_image_for_course,
)
from .credentials import CredentialError, check_keychain
from .delete import delete_activity, has_ended, save_copy, unpublish_activity
from .download_activities import (
    add_to_document,
    build_yaml_document,
    convert_activity_to_yaml_schema,
    fetch_activity_by_id,
    fetch_all_activities,
    get_activity_status,
    last_date,
    list_activities,
    report_surprises,
)
from .editor_schema import SCHEMA_FILE, refresh_schema, schema_text
from .errors import CommandError
from .example import example_events
from .field_mapping import LOCALES, normalize_text
from .images import PendingImage, pending_image
from .options import NAMES, Options, OptionsUnavailableError, load_options
from .pull import (
    OWN,
    REWRITE,
    Change,
    change_shared,
    differences,
    events_that_differ,
    find_changes,
    plain_events,
    pull_event,
)
from .skill_install import (
    SKILL_NAME,
    SKILLS_DIRS,
    Assistant,
    SkillDiffersError,
    install_skill,
)
from .push import (
    ChangedMeanwhileError,
    apply_plan,
    check_result,
    fetch_own_activity,
    is_open_on_website,
)
from .update_payload import build_payload, plan_update, problems_after_sending
from .validate import check_document, describe_schedule, new_problems, validate_event
from .yaml_file import (
    RoundTripYAML,
    append_keys,
    dump_to_string,
    load_round_trip,
    replace_text,
    save_round_trip,
    write_atomic,
)

AUTH_FILE = Path("auth.yaml")
EVENTS_FILE = Path("events.yaml")

EXAMPLE_FILE = Path("example.yaml")
DELETED_FOLDER = Path("deleted")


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

    Tries, in order: exact ``_key``, 1-based index, exact title in any language,
    part of a title. The exact ones come first so that every event can be
    selected, even if its title is a part of another one's. Raises
    CommandError if nothing matches, or several events do.
    """
    sel = selector.strip()
    available = f"Available events:\n{format_event_list(events)}"

    for event in events:
        if own_key(event) == sel:
            return event

    if sel.isdigit():
        idx = int(sel) - 1
        if 0 <= idx < len(events):
            return events[idx]
        raise CommandError(f"Index {sel} is out of range.\n{available}")

    low = normalize_text(sel)

    exact = [e for e in events if any(normalize_text(t) == low for t in _event_titles(e))]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise CommandError(
            f"'{selector}' matches several events by title exactly.\n{available}"
        )

    subs = [e for e in events if any(low in normalize_text(t) for t in _event_titles(e))]
    if len(subs) == 1:
        return subs[0]
    if len(subs) > 1:
        raise CommandError(
            f"'{selector}' is ambiguous; it matches several events.\n{available}"
        )

    raise CommandError(f"No event matches '{selector}'.\n{available}")


def exit_code(n_diffs: int, n_sent: int, had_errors: bool) -> int:
    """Compute the exit code of push, pull and delete.

    0 = everything asked for was done, or there was nothing to do.
    1 = nothing went wrong, but something was left undone.
    2 = something went wrong or was refused, like after a CommandError.
    """
    if had_errors:
        return 2
    if n_diffs == 0:
        return 0
    if n_sent >= n_diffs:
        return 0
    return 1


def _load_events_config(file_: Path) -> tuple[RoundTripYAML, dict, list[dict]]:
    """Round-trip load an events YAML file, returning (yaml, config, events)."""
    if not file_.exists():
        raise CommandError(
            f"Events file not found: {file_}\nCreate it with `lahella download -o {file_}`, "
            f"or start from the {EXAMPLE_FILE} that `lahella init` writes."
        )
    try:
        yaml, config = load_round_trip(file_)
    except (YAMLError, UnicodeDecodeError) as e:
        raise CommandError(f"{file_} is not valid YAML: {e}") from e
    problems = check_document(config)
    if problems:
        raise CommandError("\n".join(f"{file_}: {p}" for p in problems))
    events = config["events"]

    seen: dict[str, str] = {}
    for event in events:
        key = own_key(event)
        if key in seen:
            raise CommandError(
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
    auth_cfg = load_auth_config() if AUTH_FILE.exists() else {}
    return auth_cfg.get("group_id") or "DRY_RUN_GROUP_ID"


def _show_problems(title: str, errors: list[str], warnings: list[str]) -> None:
    for label, messages in (("error", errors), ("warning", warnings)):
        for message in messages:
            click.echo(f"{title}: {label}: {message}", err=True)


def _load_options(file_: Path) -> Options | None:
    """Get the lists of themes and so on, or None (with a warning) if that fails."""
    try:
        options = load_options()
    except OptionsUnavailableError as e:
        click.echo(
            f"warning: could not fetch the options from Lähellä.fi ({e}), so themes, regions "
            "and other codes are not checked",
            err=True,
        )
        return None
    try:
        refresh_schema(file_.parent, options)
    except (OSError, UnicodeDecodeError) as e:
        click.echo(f"warning: could not update {SCHEMA_FILE}: {e}", err=True)
    return options


def _check_or_abort(event: dict, file_: Path) -> None:
    """Validate an event before creating it."""
    report = validate_event(event, _load_options(file_))
    _show_problems(_display_title(event), report.errors, report.warnings)
    if report.errors:
        raise CommandError("Fix the errors above first; nothing was sent.")


def _find_image(event: dict, file_: Path) -> PendingImage | None:
    try:
        return pending_image(event, file_.parent)
    except ValueError as e:
        raise CommandError(str(e)) from e


def _remember_image(event: dict, image: PendingImage, photo_id: str) -> None:
    """Note in the YAML which file the server's picture came from."""
    append_keys(event["image"], {"id": photo_id, "sha256": image.sha256})


def _write_key(
    yaml: RoundTripYAML, config: dict, event: dict, key: str, file_: Path
) -> None:
    """Link an event in the file to an activity, or raise OSError."""
    if isinstance(event, CommentedMap):
        event.insert(0, "_key", key)
    else:
        event["_key"] = key
    save_round_trip(yaml, config, file_)
    click.echo(f"Wrote _key back into {file_} so that push and pull find this activity.")


def _link(yaml: RoundTripYAML, config: dict, event: dict, key: str, file_: Path) -> bool:
    """Like _write_key, but with a message if that fails; returns whether it worked."""
    try:
        _write_key(yaml, config, event, key, file_)
    except OSError as e:
        title = _display_title(event)
        click.echo(
            f"{title}: {file_} could not be updated ({e}). "
            f"Add `_key: '{key}'` to '{title}' by hand.",
            err=True,
        )
        return False
    return True


def _schedule_lines(event: dict) -> list[str]:
    """Describe when and where an event takes place, one line per place."""
    lines = []
    for channel in event.get("channels") or [event]:
        location = channel.get("location") or {}
        address = location.get("address") or {}
        where = address.get("street") or location.get("www") or location.get("type", "place")
        lines.append(f"  {where}: {describe_schedule(channel['schedule'])}")
    return lines


def _fetch(function: Callable, *args) -> Any:
    """Call a function that gets something from the server, with a readable error."""
    try:
        return function(*args)
    except (httpx2.HTTPError, ValueError, TypeError) as e:
        raise CommandError(f"Could not get the listings from the server: {e}") from e


def _confirm_new_title(
    session: httpx2.Client, group_id: str, course: dict, events: list[dict]
) -> None:
    """Ask before creating something that seems to be on the server already."""
    linked = {own_key(e) for e in events}
    titles = {normalize_text(t) for t in _event_titles(course)}
    for activity in _fetch(fetch_all_activities, session, group_id):
        if str(activity["_key"]) in linked:
            continue
        found = titles & {normalize_text(t) for t in _event_titles(_titles_only(activity))}
        if found:
            click.echo(
                f"The server already has '{found.pop()}' (_key {activity['_key']}), which is not "
                "in this file. An earlier create may have been interrupted. To use that "
                "activity for this event, answer no and run "
                f"`lahella push SELECTOR --id {activity['_key']}`.",
                err=True,
            )
            _confirm("Create another one?", abort=True)


def _confirm(question: str, abort: bool = False) -> bool:
    return click.confirm(format_question(question, "[y/N]"), abort=abort, show_default=False)


def _titles_only(activity: dict) -> dict:
    translations = activity["traits"].get("translations") or {}
    return {"title": {loc: (t or {}).get("name") for loc, t in translations.items()}}


def _show_differences(problems: list[str]) -> None:
    click.echo("The server did not keep everything as sent:", err=True)
    for problem in problems:
        click.echo(f"  {problem}", err=True)


def _exit(ctx: click.Context, code: int) -> NoReturn:
    ctx.exit(code)
    raise AssertionError("unreachable")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class _Commands(click.Group):
    """Turns failures that a command does not handle itself into messages."""

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except BrokenPipeError:  # click handles this one
            raise
        except (httpx2.HTTPError, json.JSONDecodeError, ServerRefusedError, OSError) as e:
            raise CommandError(str(e) or type(e).__name__) from e


@click.group(cls=_Commands)
@click.version_option(version=__version__, prog_name="lahella")
def cli() -> None:
    """Manage Lähellä.fi activity listings from YAML files.

    Exit status of all commands: 0 = everything was done or there was nothing
    to do, 1 = something was left undone, for example because you answered no,
    2 = something went wrong or was refused.
    """


def _git_succeeds(folder: Path, *args: str) -> bool:
    try:
        result = subprocess.run(["git", *args], cwd=folder, capture_output=True)
    except OSError:  # there is no git
        return False
    return result.returncode == 0


def _ignore(folder: Path, *names: str) -> None:
    """Keep files out of git, unless it ignores them already, maybe because of a folder above."""
    gitignore = folder / ".gitignore"
    lines = gitignore.read_text(encoding="utf-8").splitlines() if gitignore.exists() else []
    missing = [
        name
        for name in names
        if name not in lines and not _git_succeeds(folder, "check-ignore", "-q", name)
    ]
    if missing:
        write_atomic(gitignore, "\n".join([*lines, *missing]) + "\n")
        click.echo(f"Added {', '.join(missing)} to {gitignore}", err=True)


def _write_schema(folder: Path) -> None:
    """Write the schema that the events file refers to."""
    try:
        options = load_options()
    except OptionsUnavailableError as e:
        options = None
        click.echo(
            f"warning: could not fetch the options from Lähellä.fi ({e}), so {SCHEMA_FILE} "
            "has no themes, regions or other codes; `lahella validate` adds them later",
            err=True,
        )
    write_atomic(folder / SCHEMA_FILE, schema_text(options))
    click.echo(f"Wrote {folder / SCHEMA_FILE}", err=True)


@cli.command()
def init() -> None:
    """Set up a folder with auth.yaml and an example.yaml."""
    if AUTH_FILE.exists():
        raise CommandError(
            f"{AUTH_FILE} already exists; refusing to overwrite it."
        )

    email = click.prompt("Lähellä.fi email")
    group_id = click.prompt(
        "Group ID (find it at https://hallinta.lahella.fi/en-GB/groups)"
    )
    auth = {"email": email.strip(), "group_id": str(group_id).strip()}

    yaml = YAML()
    write_atomic(AUTH_FILE, dump_to_string(yaml, {"auth": auth}), private=True)
    click.echo(f"Wrote {AUTH_FILE}")

    # The event files are meant to live in git, but not the credentials, or the
    # codes of Lähellä.fi.
    _ignore(Path(), str(AUTH_FILE), f"{AUTH_FILE}.lock", SCHEMA_FILE)
    _write_schema(Path())

    if EXAMPLE_FILE.exists():
        click.echo(f"{EXAMPLE_FILE} already exists; leaving it untouched.")
    else:
        write_atomic(EXAMPLE_FILE, example_events(date.today()))
        click.echo(f"Wrote {EXAMPLE_FILE}")

    click.echo(
        "\nNext: run `lahella login`. If you already have listings, get them with\n"
        f"`lahella download -o {EVENTS_FILE}`. Otherwise copy {EXAMPLE_FILE} to {EVENTS_FILE}\n"
        "and edit it. To let an AI assistant do the editing, give it the instructions\n"
        "with `lahella install-skill`."
    )


@cli.command()
@click.option(
    "--insecure-storage",
    is_flag=True,
    help="Save the cookies in auth.yaml, for systems with no keychain.",
)
def login(insecure_storage: bool) -> None:
    """Log in with a headless browser and save the cookies.

    The cookies go to the system keychain, and so does the password if you
    want. All folders that have the same email in auth.yaml share them.
    """
    from . import login as login_module  # imports Playwright, which is slow

    if not AUTH_FILE.exists():
        raise CommandError("No auth.yaml here. Run `lahella init` first.")
    auth_cfg = load_auth_config()
    email = auth_cfg.get("email")
    if not email:
        raise CommandError("No email set in auth.yaml. Run `lahella init`.")
    in_file = insecure_storage or uses_file(auth_cfg)
    try:
        if in_file:
            password = auth_cfg.get("password")
        else:
            check_keychain()
            password = load_login(auth_cfg, "password")
    except CredentialError as e:
        raise CommandError(
            f"{e}. With --insecure-storage the cookies are saved in {AUTH_FILE}, where "
            "other programs can read them."
        ) from e

    is_new = not password
    if not password:
        password = click.prompt("Password", hide_input=True)
    try:
        cookies = login_module.login(str(email), str(password))
        save_login(cookies, in_file=in_file)
    except login_module.LoginFailedError as e:
        hint = "" if is_new else " If you have changed the password, run `lahella logout` first."
        raise CommandError(f"{e}{hint}") from e
    except login_module.BrowserError as e:
        raise CommandError(f"The browser failed: {e}") from e
    except CredentialError as e:
        raise CommandError(f"You are not logged in: {e}") from e
    click.echo(f"Saved the login in {AUTH_FILE if in_file else 'the system keychain'}.")

    if is_new and not in_file:
        try:
            if _confirm("Save also the password there, for the next time?"):
                save_password(auth_cfg, password)
        except click.Abort:
            click.echo()  # there is nobody to ask
        except CredentialError as e:
            raise CommandError(f"The password was not saved: {e}") from e


@cli.command()
def logout() -> None:
    """Remove your cookies and password from this computer.

    This logs out also the other folders that have the same email in
    auth.yaml. The email and the group ID stay in the file.
    """
    try:
        found = forget_login()
    except CredentialError as e:
        raise CommandError(str(e)) from e
    click.echo("Logged out." if found else "You were not logged in.")


@cli.command()
def auth() -> None:
    """Test the login, renewing it if it has expired."""
    click.echo("Testing authentication...", err=True)
    session = get_authenticated_session(auto_refresh=True)
    response = session.get(f"{BASE_URL}/v1/activities", params={"limit": 1})
    if response.status_code == 200:
        click.echo("Authentication successful!")
    else:
        raise CommandError(
            f"Authentication failed (status {response.status_code}). "
            "Try `lahella login` again."
        )


@cli.command(name="list")
def list_cmd() -> None:
    """List activities currently on the server."""
    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    click.echo(f"Fetching activities for group {auth_cfg['group_id']}...", err=True)
    activities = _fetch(fetch_all_activities, session, auth_cfg["group_id"])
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
    help="YAML file with defaults/anchors used to deduplicate output. With --force, an "
    "existing output file uses its own.",
)
@click.option("--force", is_flag=True, help=(
    "Add to an existing output file the activities that it does not have. Nothing else in it "
    "changes. With --format json, overwrite the file."
))
@click.option("--id", "id_", help="Download a single activity by its _key.")
def download(output: Path | None, fmt: str, templates: Path, force: bool, id_: str | None) -> None:
    """Download activities from the server as YAML or JSON.

    An existing YAML file is never replaced. With --force, the activities
    whose _key is not in the file are added at the end of its events. To
    refresh the events that are in the file, use `lahella pull`.
    """
    # Before the download, so that nobody waits for it in vain.
    existing = None
    if output and output.exists():
        if fmt == "json":
            if not force:
                raise CommandError(f"{output} already exists. Use --force to overwrite it.")
        elif not force:
            raise CommandError(
                f"{output} already exists. With --force, the activities that it does not have "
                "are added to it; that does not replace the file."
            )
        else:
            existing = _load_events_config(output)

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)

    if id_:
        click.echo(f"Fetching activity {id_}...", err=True)
        activities = [_fetch(fetch_activity_by_id, session, id_)]
    else:
        click.echo(f"Fetching activities for group {auth_cfg['group_id']}...", err=True)
        activities = _fetch(fetch_all_activities, session, auth_cfg["group_id"])

    click.echo(f"Downloaded {len(activities)} activities.", err=True)
    if output and existing:
        yaml, _config, events = existing
        _add_activities(output, yaml.text or "", events, activities, id_)
        _write_schema_for(output)
        return
    report_surprises(activities)

    if fmt == "json":
        text = json.dumps(activities, indent=2, ensure_ascii=False)
    elif output:
        text = build_yaml_document(activities, templates, SCHEMA_FILE)
    else:
        text = build_yaml_document(activities, templates)

    if output:
        write_atomic(output, text)
        if fmt == "yaml":
            _write_schema_for(output)
        click.echo(f"Wrote {len(activities)} activities to {output}", err=True)
    else:
        click.echo(text)


def _write_schema_for(events_file: Path) -> None:
    folder = events_file.parent
    if _git_succeeds(folder, "rev-parse", "--is-inside-work-tree"):
        _ignore(folder, SCHEMA_FILE)
    _write_schema(folder)


def _add_activities(
    file_: Path, text: str, events: list[dict], activities: list[dict], id_: str | None
) -> None:
    """Add to an events file with the given text the activities that it does not have."""
    keys = {own_key(event) for event in events}
    new = [a for a in activities if str(a["_key"]) not in keys]
    if not new:
        what = f"activity {id_}" if id_ else "all the activities"
        click.echo(f"{file_} has {what} already; nothing was added.", err=True)
        return
    report_surprises(new)
    try:
        new_text = add_to_document(text, new, file_)
    except ValueError as e:
        raise CommandError(f"{file_}: {e}") from e
    try:
        replace_text(file_, text, new_text)
    except OSError as e:
        raise CommandError(f"Not saved: {e}. Run download again.") from e
    click.echo(
        f"Added {len(new)} {'activity' if len(new) == 1 else 'activities'} to {file_}:", err=True
    )
    for activity in new:
        click.echo(f"  - {_display_title(_titles_only(activity))} [{activity['_key']}]", err=True)


@cli.command()
@click.argument("selector", required=False)
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.option("--strict", is_flag=True, help="Treat warnings as errors.")
@click.pass_context
def validate(ctx: click.Context, selector: str | None, file_: Path, strict: bool) -> None:
    """Check local events for mistakes, without logging in.

    Prints when each event takes place, so that wrong dates stand out.

    Exit status: 0 = no errors, 1 = there are errors, or with --strict
    warnings, 2 = the check could not be made, for example because there is no
    such file or event.
    """
    _yaml, _config, events = _load_events_config(file_)
    selected = [resolve_event(events, selector)] if selector else events
    options = _load_options(file_)
    n_errors = 0
    n_warnings = 0 if options else 1
    for event in selected:
        title = _display_title(event)
        report = validate_event(event, options)
        errors = list(report.errors)
        try:
            pending_image(event, file_.parent)
        except ValueError as e:
            errors.append(str(e))
        n_errors += len(errors)
        n_warnings += len(report.warnings)
        click.echo(title)
        if not report.errors:
            for line in _schedule_lines(event):
                click.echo(line)
        for label, messages in (("error", errors), ("warning", report.warnings)):
            for message in messages:
                click.echo(f"  {label}: {message}")
    if not selected:
        click.echo(f"There are no events in {file_} yet.")
    else:
        click.echo(
            f"{len(selected)} event(s), {n_errors} error(s), {n_warnings} warning(s)"
        )
    _exit(ctx, 1 if n_errors or (strict and n_warnings) else 0)


def _fresh_options() -> Options:
    try:
        return load_options(max_age=0)
    except OptionsUnavailableError as e:
        raise CommandError(f"Could not fetch the options from Lähellä.fi: {e}") from e


@cli.command("options")
@click.argument("kind", type=click.Choice(list(NAMES)), required=False)
@click.option("--search", metavar="TEXT", help="Show only codes or labels with this text.")
def options_cmd(kind: str | None, search: str | None) -> None:
    """List the codes for themes, regions and so on.

    They come from the public API of Lähellä.fi. The labels are in Finnish.
    """
    options = _fresh_options()
    text = normalize_text(search or "")
    for name in [kind] if kind else NAMES:
        found = {
            code: label
            for code, label in options.labels[NAMES[name]].items()
            if text in normalize_text(code) or text in normalize_text(label)
        }
        if not kind:
            if not found:
                continue
            click.echo(f"{name}:")
        width = max((len(code) for code in found), default=0)
        for code, label in found.items():
            click.echo(f"{'' if kind else '  '}{code:{width}}  {label}")


@cli.command("schema")
@click.option(
    "-o", "--output", type=click.Path(dir_okay=False, path_type=Path), help="File to write."
)
def schema_cmd(output: Path | None) -> None:
    """Write a JSON schema for completion in an editor.

    It includes all the codes that Lähellä.fi offers at the moment. `init`
    and `download -o` write it already, as lahella-schema.json.

    To use it with another events file, start that file with
    `# yaml-language-server: $schema=FILE`.
    """
    text = schema_text(_fresh_options())
    if output:
        write_atomic(output, text)
        click.echo(f"Wrote {output}")
    else:
        click.echo(text, nl=False)


@cli.command()
@click.argument("selector")
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.option("--dry-run", is_flag=True, help="Print the payload; send nothing and need no login.")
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
        raise CommandError(
            f"'{title}' already exists on the server (_key {own_key(course)}). "
            "Use `lahella push` to update it, or delete the _key to create another copy."
        )
    _check_or_abort(course, file_)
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
    _confirm_new_title(session, auth_cfg["group_id"], course, events)

    photo_id = None
    if image:
        photo_id = upload_image_for_course(session, auth_cfg, image.path)
        _remember_image(course, image, photo_id)

    click.echo(f"Creating activity: {title}...", err=True)
    payload = build_payload(course, auth_cfg["group_id"], photo_id)
    try:
        result = create_activity(session, payload)
    except httpx2.TransportError as e:
        raise CommandError(
            f"The connection failed ({e}), so the activity may or may not have been "
            "created. Run `lahella list` before you try again."
        ) from e

    key = result.get("_key")
    if not key:
        raise CommandError(f"The server did not return a _key: {result}")
    click.echo(f"Success! Created '{title}' with key {key} (status: {result.get('status')})")
    click.echo(f"View and publish at: {BASE_URL}/activities?_key={key}")

    try:
        _write_key(yaml, config, course, key, file_)
    except OSError as e:
        raise CommandError(
            f"The activity was created, but {file_} could not be updated ({e}). "
            f"Add `_key: '{key}'` to '{title}' by hand; running create again would duplicate it."
        ) from e

    try:
        problems = check_result(session, payload, {}, str(key), auth_cfg["group_id"])
    except Exception as e:
        raise CommandError(
            f"The activity was created, but checking it failed ({e}). Look at it on the website."
        ) from e
    if problems:
        _show_differences(problems)
        raise CommandError(
            "The activity was created, but not quite as sent. Look at it on the website."
        )


@cli.command()
@click.argument("selector", required=False)
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.option(
    "--id", "id_", metavar="KEY",
    help="Link the event, which has no _key yet, to this activity on the server.",
)
@click.option("--dry-run", is_flag=True, help="Only show the differences.")
@click.option("--yes", is_flag=True, help="Skip per-item confirmation.")
@click.pass_context
def push(
    ctx: click.Context,
    selector: str | None,
    file_: Path,
    id_: str | None,
    dry_run: bool,
    yes: bool,
) -> None:
    """Send edits made in your events file to the server.

    With no SELECTOR, every event that has a _key is compared. The differences
    are shown before anything is sent. They list everything that would change;
    whatever else the server has is left as it is.

    This replaces the SERVER's values, also those that somebody has edited on
    the website, so read the diff first. To copy such edits to your file
    instead, use `lahella pull`.

    With --id, an event that has no _key is linked to an activity that is
    already on the server: the event is sent there, and KEY is written into
    your events file as its _key.

    Exit status: 0 = no differences or all sent, 1 = differences not sent,
    2 = errors.
    """
    yaml, config, events = _load_events_config(file_)

    if id_ and not selector:
        raise CommandError("--id needs a SELECTOR: which local event is it?")
    if selector:
        selected = [resolve_event(events, selector)]
        if id_ and own_key(selected[0]) not in (None, id_):
            raise CommandError(
                f"The event's own _key is {own_key(selected[0])}, not {id_}."
            )
        linked = next((e for e in events if id_ and own_key(e) == id_), None)
        if linked is not None and linked is not selected[0]:
            raise CommandError(
                f"'{_display_title(linked)}' already has _key {id_} in {file_}."
            )
    else:
        selected = [e for e in events if own_key(e)]
        if not selected:
            click.echo("No local events have a _key yet. Nothing to compare.")
            _exit(ctx, 0)

    auth_cfg = load_auth_config()
    session = get_authenticated_session(auto_refresh=True)
    group_id = auth_cfg["group_id"]

    n_diffs = 0
    n_sent = 0
    had_errors = False
    unchanged: list[dict] = []
    options = _load_options(file_)

    for local in selected:
        title = _display_title(local)
        server_key = id_ or own_key(local)
        if not server_key:
            click.echo(f"{title}: no _key, create it first with `lahella create`.", err=True)
            had_errors = True
            continue

        try:
            server_activity = fetch_own_activity(session, server_key, group_id)
            report = validate_event(local, options)
            # Do not complain about oddities that are already on the server.
            known = validate_event(convert_activity_to_yaml_schema(server_activity), options)
            errors = new_problems(report.errors, known.errors)
            _show_problems(title, errors, new_problems(report.warnings, known.warnings))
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

        if not plan.diffs and not plan.losses:
            click.echo(f"{title}: no changes")
            unchanged.append(server_activity)
            if not own_key(local) and not dry_run:
                had_errors = not _link(yaml, config, local, server_key, file_)
            continue

        n_diffs += 1
        click.echo(f"\n{title}: {len(plan.diffs)} change(s) (local → server)")
        click.echo(format_diffs(plan.diffs))
        report_surprises([server_activity])
        _show_problems(title, [], plan.warnings)
        for loss in plan.losses:
            click.echo(f"{title}: this also removes or changes something hidden: {loss}", err=True)
        is_open = is_open_on_website(server_activity)
        if is_open:
            click.echo(
                f"{title}: warning: this seems to be open on the website, which saves by "
                "itself and can overwrite your changes. Close it there first.",
                err=True,
            )

        if dry_run:
            continue
        if yes and (plan.losses or is_open):
            click.echo(f"{title}: not sent; run without --yes to decide.", err=True)
            had_errors = True
            continue
        if not yes and not _confirm(f"Send these to '{title}' on the server?"):
            click.echo("Skipped.")
            continue

        try:
            if image:
                photo_id = upload_image_for_course(session, auth_cfg, image.path)
                plan.payload["traits"]["photo"] = photo_id
                _remember_image(local, image, photo_id)
                save_round_trip(yaml, config, file_)
            apply_plan(session, plan, server_activity, group_id)
        except ChangedMeanwhileError:
            click.echo(
                f"{title}: not sent; it was edited or opened on the website in the meantime. "
                "Run push again.",
                err=True,
            )
            had_errors = True
            continue
        except Exception as e:  # report and continue
            click.echo(f"{title}: error sending the update: {e}", err=True)
            had_errors = True
            continue

        # Before the check, because the activity is the event's own even if that fails.
        if not own_key(local) and not _link(yaml, config, local, server_key, file_):
            had_errors = True

        try:
            problems = check_result(session, plan.payload, server_activity, server_key, group_id)
        except Exception as e:  # report and continue
            click.echo(f"{title}: sent, but checking the result failed: {e}", err=True)
            had_errors = True
            continue
        if problems:
            _show_differences(problems)
            had_errors = True
        else:
            n_sent += 1
            click.echo("Sent and checked.")

    if n_diffs > n_sent and not had_errors:
        click.echo(
            f"\nTo copy the server's version to {file_} instead, use `lahella pull`.", err=True
        )
    report_surprises(unchanged)
    if not selector:
        _report_unmatched(session, group_id, events)

    _exit(ctx, exit_code(n_diffs, n_sent, had_errors))


class _Pull:
    """
    The state of one pull.

    After a change to a shared text, the other events that use it look as if
    they had been edited on the website, although it is the file that is
    newer. So every event is also compared with the file as it was at first.
    """

    def __init__(self, text: str, events: list[dict], session: httpx2.Client, group_id: str):
        self.text = self.original = text
        self.events = events
        self.session = session
        self.group_id = group_id
        self.to_push: set[int] = set()
        self._activities: dict[int, dict] = {}

    def activity(self, index: int) -> dict:
        if index not in self._activities:
            key = str(own_key(self.events[index]))
            self._activities[index] = fetch_own_activity(self.session, key, self.group_id)
        return self._activities[index]

    def title(self, index: int) -> str:
        return _display_title(self.events[index])

    def differs(self, index: int, text: str) -> bool:
        return bool(differences(plain_events(text)[index], self.activity(index), self.group_id))

    def changes(self, index: int) -> list[Change]:
        """What somebody has edited on the website."""
        if not self.differs(index, self.original):
            return []
        found = find_changes(self.text, index, self.activity(index), self.group_id)
        caused_here = self._caused_here(found, index)
        return [change for change in found if change.group not in caused_here]

    def _caused_here(self, found: list[Change], index: int) -> set[str]:
        if self.text == self.original or not found:
            return set()
        before = find_changes(self.original, index, self.activity(index), self.group_id)
        now, then = ({change.group for change in changes} for changes in (found, before))
        caused = now - then
        if OWN in then - now or (then and any(group.startswith(REWRITE) for group in caused)):
            raise ValueError(
                "this event has edits of its own next to a shared value that you just changed; "
                "edit it by hand"
            )
        return caused

    def apply(self, index: int, shared: list[str], leave: set[str]) -> str:
        """The file with an event's changes, made in the given shared values or in copies."""
        activity = self.activity(index)
        text = self.text
        for anchor in shared:
            text = change_shared(text, index, activity, self.group_id, anchor)
        found = find_changes(text, index, activity, self.group_id)
        return pull_event(
            text, index, activity, self.group_id, leave | self._caused_here(found, index)
        )

    def other_events(self, index: int, anchor: str) -> tuple[str | None, dict[int, str]]:
        """
        Find out what changing a shared value would do.

        Returns the new text, or None if the value cannot be changed, and the
        other events that would change, with what the website has for them.
        """
        try:
            text = change_shared(self.text, index, self.activity(index), self.group_id, anchor)
        except ValueError:
            return None, {}
        return text, {
            i: self._state(i, anchor, text)
            for i in events_that_differ(self.text, text)
            if i != index
        }

    def _state(self, index: int, anchor: str, new_text: str) -> str:
        if not own_key(self.events[index]):
            return NOT_THERE
        try:
            activity = self.activity(index)

            def is_edited(text: str) -> bool:
                found = find_changes(text, index, activity, self.group_id)
                return any(change.group == anchor for change in found)

            if not is_edited(self.text):
                return AS_IN_FILE
            if self.text != self.original and not is_edited(self.original):
                return OUTDATED
            return DIFFERENT if is_edited(new_text) else SAME_EDIT
        except Exception:  # the question can be asked without knowing this
            return UNKNOWN


SAME_EDIT = "the same edit"
AS_IN_FILE = "the text in your file, without this edit"
DIFFERENT = "a different edit"
OUTDATED = "the old text, because your last change is not there yet"
NOT_THERE = "nothing, because it has no _key"
UNKNOWN = "could not be checked"


def _choose(
    run: _Pull, index: int, changes: list[Change], file_: Path, shared: str | None, yes: bool
) -> dict[str, str]:
    """Show the changes of an event, and get "change", "copy" or "skip" for each group."""
    choices = {}
    questions = []
    for change in changes:
        if change.group != OWN and not change.group.startswith(REWRITE):
            new_text, others = run.other_events(index, change.group)
            if new_text and not others:
                choices[change.group] = "change"  # in place, because nobody else uses it
                continue
            questions.append((change, new_text, others))
        elif change.group == OWN:
            choices[OWN] = "copy"
        else:
            questions.append((change, None, {}))

    if choices:
        for change in changes:
            if change.group in choices:
                click.echo(format_diffs(change.diffs, to_local=True))
        if not yes and not _confirm(f"Copy these to '{run.title(index)}' in {file_}?"):
            choices = dict.fromkeys(choices, "skip")
    for change, new_text, others in questions:
        choices[change.group] = _choose_shared(run, change, new_text, others, shared, yes)
    return choices


def _choose_shared(
    run: _Pull,
    change: Change,
    new_text: str | None,
    others: dict[int, str],
    shared: str | None,
    yes: bool,
) -> str:
    click.echo(format_diffs(change.diffs, to_local=True))
    if change.group.startswith(REWRITE):
        click.echo(
            "  This text is a list of parts, but the edit cannot be divided between them."
        )
        if yes or shared:
            return "copy" if shared == "copy" else "skip"
        return _ask({
            "o": "replace the whole list with the text of the website",
            "s": "skip, and edit the file by hand",
        })

    name = f"*{change.group}"
    if new_text:
        click.echo(f"  This is in {name}, which {len(others)} other event(s) use. The website has:")
        for i, state in others.items():
            click.echo(f"    - {run.title(i)}: {state}")
    else:
        click.echo(f"  This is in {name}, which is used in several places.")

    if yes or shared:
        if shared == "change" and (not new_text or DIFFERENT in others.values()):
            click.echo(f"  Left alone: {name} cannot be changed without asking you.")
            return "skip"
        if not shared:
            click.echo("  Left alone; use --shared=change or --shared=copy.")
        return shared or "skip"

    choices = {"o": f"only this event: replace {name} with a copy", "s": "skip"}
    if new_text:
        choices = {"c": f"change {name} for all of them", **choices}
    return _ask(choices)


def _ask(choices: dict[str, str]) -> str:
    click.echo(format_menu(choices))
    answer = click.prompt("Choose", type=click.Choice(list(choices)))
    return {"c": "change", "o": "copy", "s": "skip"}[answer]


@cli.command()
@click.argument("selector", required=False)
@click.option(
    "--file", "file_",
    type=click.Path(exists=True, path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file.",
)
@click.option("--yes", is_flag=True, help="Skip per-item confirmation.")
@click.option(
    "--shared",
    type=click.Choice(["change", "copy"]),
    help="What to do with edits in shared values, instead of asking.",
)
@click.pass_context
def pull(
    ctx: click.Context, selector: str | None, file_: Path, yes: bool, shared: str | None
) -> None:
    """Copy edits made on the website to your events file.

    With no SELECTOR, every event that has a _key is compared. Only the fields
    that differ are written; the rest of the file stays as it is.

    If an edit is in something that other events use too through an anchor,
    you can change it for all of them, or give this event its own copy. After
    a change for all, run `lahella push` to send it to the others.

    This replaces your LOCAL values, also those that you have edited but not
    sent yet, so read the diff first. Nothing is sent to the server.

    Exit status: 0 = no differences or all copied, 1 = differences not
    copied, 2 = errors.
    """
    yaml, _config, events = _load_events_config(file_)
    selected = [resolve_event(events, selector)] if selector else [e for e in events if own_key(e)]
    if not selected:
        click.echo("No local events have a _key yet. Nothing to compare.")
        _exit(ctx, 0)
    if not own_key(selected[0]):
        raise CommandError(
            f"'{_display_title(selected[0])}' has no _key, so it has no counterpart on the server."
        )

    group_id = load_auth_config()["group_id"]
    session = get_authenticated_session(auto_refresh=True)
    run = _Pull(yaml.text or "", events, session, group_id)
    n_diffs = 0
    n_copied = 0
    had_errors = False

    for event in selected:
        title = _display_title(event)
        index = next(i for i, e in enumerate(events) if e is event)
        try:
            changes = run.changes(index)
            if not changes:
                click.echo(f"{title}: no changes")
                continue
            run.apply(index, [], set())  # to fail before asking anything
        except Exception as e:  # report and continue
            click.echo(f"{title}: error - {e}", err=True)
            had_errors = True
            continue

        n_diffs += 1
        activity = run.activity(index)
        n_changes = sum(len(change.diffs) for change in changes)
        click.echo(f"\n{title}: {n_changes} change(s) (server → local)")
        report_surprises([activity])
        if is_open_on_website(activity):
            click.echo(
                f"{title}: warning: this seems to be open on the website, which saves by "
                "itself, so the texts may be unfinished.",
                err=True,
            )

        choices = _choose(run, index, changes, file_, shared, yes)
        skipped = {group for group, choice in choices.items() if choice == "skip"}
        if len(skipped) == len(choices):
            click.echo("Skipped.")
            continue

        to_change = [group for group, choice in choices.items() if choice == "change"]
        try:
            new_text = run.apply(index, to_change, skipped)
        except ValueError as e:
            click.echo(f"{title}: error - {e}", err=True)
            had_errors = True
            continue
        try:
            replace_text(file_, run.text, new_text)
        except OSError as e:
            raise CommandError(f"Not saved: {e}. Run pull again.") from e
        run.to_push |= set(events_that_differ(run.text, new_text)) - {index}
        run.text = new_text
        n_copied += not skipped
        click.echo(f"Saved in {file_}.")

    _remind_to_push(run)
    if not selector:
        _report_unmatched(session, group_id, events)
    _exit(ctx, exit_code(n_diffs, n_copied, had_errors))


def _remind_to_push(run: _Pull) -> None:
    """Name the events for which the website now has an older version of a shared value."""
    titles = []
    for i in sorted(run.to_push):
        if own_key(run.events[i]):
            try:
                is_old = run.differs(i, run.text)
            except Exception:  # better to mention one too many
                is_old = True
            if is_old:
                titles.append(run.title(i))
    if titles:
        click.echo("\nThe website still has the old version of what you changed for all, in:")
        for title in titles:
            click.echo(f"  - {title}")
        click.echo("Run `lahella push` before you pull again, or pull will offer to undo it.")


@cli.command()
@click.argument("keys", metavar="[KEY]...", nargs=-1)
@click.option("--ended", is_flag=True, help="Go through all activities whose dates have passed.")
@click.option("--unpublish", is_flag=True, help="Turn them into drafts instead of deleting.")
@click.option("--yes", is_flag=True, help="Skip per-item confirmation.")
@click.option(
    "--file", "file_",
    type=click.Path(path_type=Path),
    default=EVENTS_FILE,
    show_default=True,
    help="Local events YAML file; activities in it are not deleted. Not used with --unpublish.",
)
@click.pass_context
def delete(
    ctx: click.Context,
    keys: tuple[str, ...],
    ended: bool,
    unpublish: bool,
    yes: bool,
    file_: Path,
) -> None:
    """Delete activities from the server.

    KEY is the number that `lahella list` shows in brackets. Each activity is
    shown first, and nothing happens to it without your confirmation, unless
    you give --yes. Even then an activity that seems to be open on the website
    is left alone, and nothing is deleted if there is no events file to tell
    which activities you still have.

    Deleting cannot be undone. A copy of everything that the server had is
    saved in the folder "deleted", but an activity created again from it gets
    a new key and address. Activities that are still in your events file are
    not deleted.

    With --unpublish the activity stays on the server as a draft, which you
    can edit and publish again. This works also for activities that are in
    your events file; the file is not changed.

    Exit status: 0 = all done or nothing to do, 1 = some were skipped,
    2 = errors.
    """
    if bool(keys) == ended:
        raise click.UsageError("Give either the keys of activities or --ended.")
    for key in keys:
        if not re.fullmatch(r"[0-9]+", key):
            raise click.UsageError(f"{key!r} is not a key; `lahella list` shows them.")

    protected: set[str | None] = set()
    if unpublish:
        pass  # a draft still has its key, so the events file stays valid
    elif file_.exists() or file_ != EVENTS_FILE:
        protected = {own_key(event) for event in _load_events_config(file_)[2]}
    elif yes:
        raise CommandError(
            f"Nothing was deleted: there is no {file_} here, so this cannot tell which "
            "activities you still have in a file. Name the file with --file, or run "
            "without --yes."
        )
    else:
        click.echo(
            f"Note: there is no {file_} here, so this cannot tell which activities you "
            "still have in a file. Use --file to name it.",
            err=True,
        )

    group_id = load_auth_config()["group_id"]
    session = get_authenticated_session(auto_refresh=True)
    if ended:
        activities = _fetch(fetch_all_activities, session, group_id)
        keys = tuple(
            str(a["_key"])
            for a in activities
            if has_ended(a, date.today()) and not (unpublish and a.get("status") != "published")
        )
        if not keys:
            published = "published " if unpublish else ""
            click.echo(f"There is nothing {published}that has ended.")

    n_done = 0
    had_errors = False
    deleted: dict[str, str] = {}
    keys = tuple(dict.fromkeys(keys))
    for key in keys:
        if key in protected:
            click.echo(f"{key}: left alone, because it is in {file_}.", err=True)
            had_errors = had_errors or not ended
            n_done += ended
            continue
        try:
            activity = fetch_own_activity(session, key, group_id)
        except Exception as e:  # report and continue
            click.echo(f"{key}: error - {e}", err=True)
            had_errors = True
            continue

        title = _display_title(_titles_only(activity))
        status = get_activity_status(activity)
        click.echo(f"\n{title} [{key}]")
        click.echo(f"  {status}, last date {last_date(activity) or 'unknown'}")
        if unpublish and status != "published":
            click.echo("  It is not published, so there is nothing to do.")
            n_done += 1
            continue
        is_open = is_open_on_website(activity)
        if is_open:
            click.echo("  warning: this seems to be open on the website", err=True)
        if yes and is_open:
            click.echo(f"{title}: left alone; run without --yes to decide.", err=True)
            had_errors = True
            continue
        if not yes and not _confirm("Unpublish this?" if unpublish else "Delete this for good?"):
            click.echo("Skipped.")
            continue

        try:
            if unpublish:
                sent = unpublish_activity(session, activity, group_id)
                after = fetch_own_activity(session, key, group_id)
                problems = problems_after_sending(sent, after, activity)
                if after.get("status") != "draft":
                    problems.append(f"the status is {after.get('status')}, not draft")
                if problems:
                    _show_differences(problems)
                    had_errors = True
                    continue
                click.echo("Unpublished and checked.")
            else:
                click.echo(f"Saved a copy in {save_copy(activity, DELETED_FOLDER)}.")
                delete_activity(session, activity, group_id)
                deleted[key] = title
        except ChangedMeanwhileError:
            click.echo(
                f"{title}: left alone; it was edited or opened on the website in the meantime.",
                err=True,
            )
            had_errors = True
            continue
        except Exception as e:  # report and continue
            click.echo(
                f"{title}: error - {e}\nCheck with `lahella list` what became of it.", err=True
            )
            had_errors = True
            continue
        n_done += 1

    if deleted:
        left = {
            str(a["_key"])
            for a in _fetch(fetch_all_activities, session, group_id)
            if not a.get("deleted")
        }
        for key in deleted.keys() & left:
            click.echo(f"{deleted[key]} [{key}]: still on the server!", err=True)
            had_errors = True
        click.echo(f"\nDeleted and checked: {len(deleted.keys() - left)}")

    _exit(ctx, exit_code(len(keys), n_done, had_errors))


@cli.command("install-skill")
@click.option("--claude", is_flag=True, help="Only into .claude/skills, for Claude Code.")
@click.option(
    "--agents", is_flag=True, help="Only into .agents/skills, for Codex and other assistants."
)
@click.option(
    "--force", is_flag=True, help="Replace files of the skill that differ from this version."
)
@click.pass_context
def install_skill_command(ctx: click.Context, claude: bool, agents: bool, force: bool) -> None:
    """Give an AI assistant the instructions for this tool.

    Copies the skill "lahella-listings" from this version of lahella-cli into
    the current folder: into .claude/skills, where Claude Code looks for
    skills, and into .agents/skills, where Codex and other assistants look.
    With --claude or --agents, only into that one. The skill tells an
    assistant how to maintain your listings with `lahella`: the workflows,
    the format of the events file, and what to leave to you.

    Run this in the folder that has your events file, and start the assistant
    there. Needs no login.

    After upgrading lahella-cli, run it again with --force to get the new
    version of the skill. Without --force, files of the skill that differ
    from this version are left as they are, in case you changed them. Other
    files in the folder are never touched.
    """
    wanted: dict[Assistant, bool] = {"claude": claude, "agents": agents}
    had_errors = False
    for name in [n for n in SKILLS_DIRS if wanted[n]] or list(SKILLS_DIRS):
        folder = SKILLS_DIRS[name] / SKILL_NAME
        shown = folder.as_posix()
        try:
            result = install_skill(folder, force=force)
        except SkillDiffersError as e:
            verb = "differs" if len(e.names) == 1 else "differ"
            click.echo(
                f"{shown}: not changed, because {', '.join(e.names)} {verb} from this "
                "version of the skill. Run with --force to replace.",
                err=True,
            )
            had_errors = True
            continue
        if result.replaced:
            click.echo(f"Updated the skill in {shown}: {', '.join(result.written)}.")
        elif result.written:
            click.echo(f"Installed the skill in {shown}.")
        else:
            click.echo(f"{shown} is up to date.")
        if result.extra:
            click.echo(
                f"Note: {shown} also has {', '.join(result.extra)}, "
                "not part of the skill and left alone.",
                err=True,
            )
    _exit(ctx, 2 if had_errors else 0)


def _report_unmatched(session: httpx2.Client, group_id: str, events: list[dict]) -> None:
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
