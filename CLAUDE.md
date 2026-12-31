# lahella-cli: notes for agents working on the source

lahella-cli is a Python command-line tool, `lahella`, that keeps an organisation's activity listings on Lähellä.fi in step with a YAML file that people maintain by hand (`events.yaml`). It uses the undocumented API behind the website's own form. `README.md` is the user documentation, in Finnish; code, messages and commit messages are in English.

Read on demand:

- How the tool is meant to be used (commands, workflows, the YAML format, credentials): [src/lahella_cli/skills/lahella-listings/SKILL.md](src/lahella_cli/skills/lahella-listings/SKILL.md) and the files it links to. `lahella install-skill` copies that folder into a user's data folder, so it is part of the package: its metadata version must match the package's major and minor version. Read before changing what a command does or says.
- What is known about the API (requests, the activity object, schedules, codes, rich text): [docs/api-notes.md](docs/api-notes.md). Read before changing `field_mapping.py`, `update_payload.py` or a request.

## The principle not to break

The tool edits other people's live listings and a file they wrote by hand. The API replaces a whole activity on every update and does not notice that somebody else has edited it meanwhile. So every change goes out as the smallest difference, is shown before it is sent, and is checked afterwards; and a local file is rewritten without disturbing what the edit does not concern. Where each guarantee lives:

| Guarantee | Read before touching |
|---|---|
| An update is the server's own copy of the activity with only the local edit applied, so whatever the YAML cannot express, or this version has never seen, survives. | `update_payload.py` (`plan_update`) |
| The diff is worked out from the body that will be sent, so it lists everything that changes. A change it cannot show is a "loss", which `--yes` does not send. | `update_payload.py`, `activity_diff.py`, `push` in `cli.py` |
| Right before a write the activity is fetched again; the write is refused if it was edited, or opened on the website, in the meantime. | `push.py` (`check_unchanged`), used also by `delete.py` |
| After a write the activity is fetched once more and compared with what was sent. Creating and deleting check their results too. | `push.py` (`check_result`), `update_payload.py` (`problems_after_sending`) |
| Nothing publishes. `_status` is never sent, because a stale one could unpublish an activity. | `field_mapping.py` (`Transformer.yaml_to_api`) |
| Mistakes are caught before sending; the server accepts nonsense. | `validate.py` |
| Pull writes only the values that differ, in the file's own quoting and indentation, and keeps comments, order, anchors and aliases. The result is compared with the server's version before it is saved. | `pull.py`, `parts.py` (texts made of parts) |
| An edit that lands in a value shared through an anchor would change other events, so only the user decides: change it for all, give this event a copy, or skip. | `pull.py`, `_choose_shared` in `cli.py` |
| A file is replaced in one step. The events file and `auth.yaml` are not saved at all if they changed since they were read. | `yaml_file.py` |
| A copy of everything the server has is saved before an activity is deleted. | `delete.py` |

A change in these modules needs a test showing that the guarantee still holds. The existing ones are mostly in `tests/test_workflow.py`, `tests/test_pull.py`, `tests/test_composed.py` and `tests/test_delete.py`.

## Commands

```bash
just check          # ruff, then pytest and ty; about 20 seconds
just lint           # uv run ruff check        (just fix adds --fix)
just pytest         # uv run pytest -v
just typecheck      # uv run ty check
uv run pytest tests/test_pull.py -k shared     # a part of the tests
uv run lahella --help                          # the CLI from the source tree
uv build && scripts/smoke-test.sh dist/*.whl   # the built package in a fresh environment, as CI does
```

- `uv run ty check` also looks into agent worktrees under `.claude/worktrees/`, where the exclusion of `tests/test_*.py` does not apply. If its errors point there, they are not yours: run `uv run ty check --exclude .claude/`.
- CI (`.github/workflows/test.yml`) runs lint, types, tests, a build and the smoke test on Linux with Python 3.12 and 3.15, and the tests on macOS and Windows, there also against the real keychain (`LAHELLA_TEST_KEYCHAIN=1`). The local environment is Python 3.15 (`.python-version`), so anything newer than 3.12 passes here and fails in CI.
- CI installs with `--locked`: after changing dependencies in `pyproject.toml`, run `uv lock` and include `uv.lock`.
- After changing the version of a GitHub Action, run `gh actions-lock`; CI checks `.github/workflows/actions.lock`.
- Releasing, only when the user asks: `scripts/bump-version.sh X.Y.Z` refuses if tracked files have uncommitted changes, writes the version to `pyproject.toml` and `src/lahella_cli/__init__.py`, runs `uv sync`, commits and tags `vX.Y.Z`. It does not push. Publishing a GitHub release of that tag runs `.github/workflows/publish.yml`, which checks that the tag matches the version, tests, builds, smoke-tests and uploads to PyPI.

## Conventions

Code:

- Comments say why, never what, and nothing about earlier versions or the task at hand. If code needs a comment about what it does, rename or restructure instead. Good: `# Windows allows 2560 bytes for an entry, and keyring needs two for a character.` Section headers for navigation are fine.
- Types: `Literal` for fixed strings (`Direction` in `field_mapping.py`), `TypedDict` for nested structures, `cast()` where you know more than the checker, a `NoReturn` helper after an exit (`_exit` in `cli.py`). `ty` checks `src/` and `tests/conftest.py`, not `tests/test_*.py`.
- HTTP is `httpx2`, the maintained fork of httpx with the same API: `httpx2.Client`, `httpx2.HTTPError`. Do not add `httpx`.
- `cli.py` has the options, questions, messages and exit statuses. What a command does to files and to the server goes in the other modules, so that it can be tested without a terminal.
- Files: pass `encoding="utf-8"` to every read (Windows has another default). Write through `write_atomic` or `save_round_trip` in `yaml_file.py`. Use `filelock` where several processes may write the same thing, as `auth_helper.py` and `credentials.py` do. The events file has no lock; a save is refused if the file has changed.
- Dates and times are in Europe/Helsinki through `HELSINKI_TZ` in `field_mapping.py`, never in the computer's time zone.
- The login lives in the system keychain (`credentials.py`, `auth_helper.py`); `auth.yaml` normally has only the e-mail and the group id.

The YAML format:

- A change to the format touches `field_mapping.py` (the `FieldSpec` tables and `SpecialCases`, which work in both directions), `src/lahella_cli/schema.json`, `validate.py` for what a schema cannot say, and `example.py`, whose output must stay valid. Always update `schema.json`: it validates the user's file and is their documentation in the editor.
- An API field handled outside the `FieldSpec` tables also needs a line in `_SHOWN` in `update_payload.py`, and one that the YAML leaves out a line in `_HIDDEN`. Otherwise the user is told that the server sent an unknown field.
- Do not add lists of Lähellä.fi's codes (themes, regions and so on) to the package: they are not ours to publish. `schema.json` has only the form of a code; `options.py` fetches the lists at run time, and `editor_schema.py` writes `lahella-schema.json` with them next to the user's events file.

Output:

- Results and diffs go to stdout; notes, warnings and errors to stderr (`click.echo(..., err=True)`), because stdout may be parsed or redirected.
- A problem with one event is reported and the command goes on to the next. `push`, `pull` and `delete` exit through `exit_code` in `cli.py`: 0 nothing left to do, 1 differences left, 2 errors.
- Messages are in plain English. They name the event by its title, say what happened and what the user can do next: `"{title}: not sent; run without --yes to decide."`
- A command's docstring is its `--help` text; the first line must fit in the list of commands.

Tests:

- Work test-first: a failing test, the least code that passes it, then tidy up. Run `just check` before calling a change done.
- No test may reach Lähellä.fi, the real keychain or the user's files. `tests/conftest.py` sees to it: autouse fixtures replace the download of codes and the keychain; the `server` fixture puts an in-memory `FakeServer` behind `httpx2.MockTransport` and moves to a temporary folder with its own `auth.yaml`; `events` gives an `events.yaml` as downloaded; `run(...)` invokes the CLI and expects exit status 0 unless `ok=False`.
- `FakeServer` can misbehave on request (`ignore_updates`, `ignore_deletes`, `expired`, `after_get` for an edit that arrives in the middle). Use these to test a safety check; do not mock the check.
- Prefer tests that go through the CLI and are named after the behaviour: `test_stale_status_is_not_sent`. `tests/test_api.py` is older and uses `httpx_mock` of pytest-httpx.
- Guard what only one system has, as the existing tests do: `os.name == "posix"` for file permissions.

Commit messages: an imperative subject, and a body that says what changes for the user and why.

## Safety

This checkout is also the owner's working folder for their own organisation.

- `auth.yaml` (ignored by git), `events.yaml`, `deleted/` and the other untracked files in the repository root (`*.yaml`, `*.toml`, `*.json`, notes) are the owner's data, not fixtures. Do not edit, move, delete or commit them, do not use them as test data, and do not open them unless the user points you to one. Stage files by name, never with `git add -A`.
- For the same reason `uv run lahella ...` in the repository root acts on the real account. Do not run a command that logs in or uses the login (`login`, `logout`, `auth`, `list`, `download`, `create` without `--dry-run`, `push`, `pull`, `delete`) unless the user asks for it. To try something, write a test with the `server` fixture, or work in an empty folder: `uv run --project <path to this checkout> lahella ...` runs the source tree from anywhere, and `scripts/smoke-test.sh` shows a sequence that needs no login (`init`, `validate`, `create --dry-run`).
- Never read or print `auth.yaml` or the keychain entries of the service `lahella-cli`: they hold the session cookies and possibly the password. `auth.yaml.example` shows the format. Keep cookies and passwords out of logs, test data and commits.
- Do not commit, tag, push or release unless the user asks.

Test event for live API testing (safe to modify, do not publish):
- Event ID: `128867852579`
- Use for testing PUT/update operations on production server
- Do not touch other events!

Use it only when the user asks for a test against the live server.
