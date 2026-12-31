# Commands, exit statuses, prompts, messages

Read when a command fails or asks something.

## Commands

`--file` defaults to `events.yaml`. `auth.yaml` and `deleted/` are always in the current directory; pictures and `lahella-schema.json` are looked for next to the events file.

| Command | Arguments and options | Writes |
|---|---|---|
| `init` | none; asks the e-mail and the group ID | `auth.yaml` (refuses if it exists), `.gitignore`, `lahella-schema.json`, `example.yaml` |
| `login` | `--insecure-storage` | the login, in the system keychain |
| `auth` | none | nothing; tests the login |
| `list` | none | nothing. stdout `  N. [KEY] Title (status[, ended DATE])` |
| `download` | `-o FILE`, `--format yaml\|json`, `--templates FILE`, `--force`, `--id KEY` | stdout, or FILE (for YAML also `lahella-schema.json` beside it). An existing FILE is refused; with `--force` the activities that it does not have are added at the end of its `events:` and nothing else changes. |
| `validate` | `[SELECTOR]`, `--file`, `--strict` | nothing; report on stdout |
| `options` | `[themes\|formats\|locales\|accessibility\|gender\|regions]`, `--search TEXT` | nothing |
| `create` | `SELECTOR`, `--file`, `--dry-run` | the server; `_key`, `image.id`, `image.sha256` into the events file |
| `push` | `[SELECTOR]`, `--file`, `--dry-run`, `--yes`, `--id KEY` | the server; the events file after a picture upload, and with `--id`, which links an event without `_key` to activity KEY and writes the `_key` |
| `pull` | `[SELECTOR]`, `--file`, `--yes`, `--shared change\|copy` | the events file only |
| `delete` | `KEY...` or `--ended` (exactly one), `--unpublish`, `--yes`, `--file` | the server; `deleted/KEY.json` before each deletion |
| `install-skill` | `--claude`, `--agents`, `--force` | this skill, into `.claude/skills` and `.agents/skills` of the current directory |

`login`, `auth`, `list`, `download`, `create`, `push`, `pull` and `delete` need the login. Results and diffs go to stdout; warnings, notes and per-event errors go to stderr.

## Exit statuses

| Status | Meaning |
|---|---|
| 0 | Everything asked for was done, or there was nothing to do. |
| 1 | Nothing went wrong, but something is left: the dry run listed differences; a question was answered no or got no answer (`Aborted!`); `pull` left shared values alone; `validate` found errors (with `--strict` also warnings). |
| 2 | Something went wrong or was refused: any `Error: ...` (file, selector, login, server), an event that failed or was refused in `push`, `pull` or `delete` (the other events were still handled), or a usage error. |

## Selectors

`validate`, `create`, `push` and `pull` take one SELECTOR, tried in this order: the exact `_key` of an event in the file; a number, as the 1-based position in the file's `events:` list; an exact title in fi, en or sv; part of a title. Several matches are an error that lists the events. Prefer the `_key`, or the exact title for an event that has none.

- The numbers in `lahella list` are positions in the server's list, not selector positions.
- `Index 128867852579 is out of range.` means that no event in the file has that `_key`.
- `delete` and `download --id` take a `_key`, never a selector.
- Without SELECTOR, `push` and `pull` handle every event that has a `_key`, and `validate` checks all events.

## Prompts without a terminal

Confirmation prompts read standard input. With no input, a prompt prints `Aborted!` and the command exits 1; what was already sent or saved stays. An empty line means no.

| Prompt | Command | Answered by |
|---|---|---|
| `Lähellä.fi email`, `Group ID (...)` | `init` | two lines on stdin |
| `Password` | `login` | the human, in their own terminal; it does not read stdin |
| `Create another one? [y/N]` | `create` | stdin only |
| `Send these to 'Title' on the server? [y/N]` | `push` | `--yes` |
| `Copy these to 'Title' in FILE? [y/N]` | `pull` | `--yes` |
| `Choose (c, o, s)` | `pull` | `--shared=change` or `--shared=copy`; see [sync.md](sync.md) |
| `Delete this for good? [y/N]`, `Unpublish this? [y/N]` | `delete` | `--yes` |

- `--yes` does not send through a risk. `push --yes` refuses when the update would change something that the diff cannot show, and when the activity is open on the website; `delete --yes` refuses when it is open, and deletes nothing if there is no events file to tell which activities are still in use (name it with `--file`). Both then exit 2. `pull --yes` leaves shared values alone and exits 1.
- Piped answers are used in the order the questions come, not matched to activities, and an activity that fails or is skipped asks nothing. So pipe at most one answer, to a command that names exactly one event or `_key`. Never pipe `yes`.
- Use `delete --yes` only for a `_key` that the human approved, and not with `--ended`.

## Messages and what to do

| Message | Do |
|---|---|
| ``You are not logged in. Run `lahella login`.``, `Token refresh failed: N`, anything about the keychain | See [credentials.md](credentials.md). |
| `Title: warning: this seems to be open on the website, ...` | "Open on the website" in [SKILL.md](SKILL.md). |
| `Title: not sent; it was edited or opened on the website in the meantime. Run push again.` | Run the dry run again and read the new diff first: it may now show somebody else's edit. |
| `The server did not keep everything as sent:` + lines such as `translations.fi.name: sent 'X', now 'Y'` | Do not resend blindly. The lines name the server's fields. Run `lahella push SELECTOR --dry-run` to see the present difference, and report it. After `create`, do not create again: the `_key` is already in the file. |
| `Title: this also removes or changes something hidden: ...` | The update would change content that the YAML cannot show. The human decides. |
| `Title: error - this type of schedule can only be changed on the website; do that first and download the activity again` | Leave that schedule as downloaded; the human edits it on the website. |
| `The address changes but address.coordinates does not, so the pin on the map stays where it was.` | Update `coordinates` too. |
| `Only on the server: Title [KEY]` | No event has that `_key`. Ask the human: add it to the file (`lahella download --id KEY -o events.yaml --force`), delete it, or leave it. |
| `Only local (no _key): Title` | The event is not linked to an activity. `create` it, or link it to an existing activity with `lahella push "Title" --id KEY`. |
| `Note: KEY has ... Not in the YAML. Kept when you push, unless you remove the place or change the type of schedule.` | Nothing, unless you are removing that place or changing that schedule: then the human decides. |
| `Note: the server sent fields that this version does not know; ...` | Tell the human; the tool may need an update. Do not add the fields to the YAML. |
| `The connection failed (...), so the activity may or may not have been created.` | Run `lahella list`. If the activity is there, link the event to it with `lahella push "Title" --id KEY`. Do not run `create` again first. |
| `The activity was created, but FILE could not be updated ...`; ``Title: FILE could not be updated (...). Add `_key: 'KEY'` to 'Title' by hand.`` | Add the printed `_key` to the event at once, as its first field; another `create` would duplicate the activity. |
| `FILE already exists. With --force, the activities that it does not have are added to it; that does not replace the file.` | `download -o` does not refresh a file. Use `pull` for that, and `--force` to add what is only on the server. |
| `Title: left alone; run without --yes to decide.` | `delete --yes` met an activity that is open on the website: "Open on the website" in [SKILL.md](SKILL.md). |
| `Error: Not saved: FILE was edited in the meantime. Run pull again.` | Something else wrote the file during the command. Run `pull` again. |
| `KEY: left alone, because it is in events.yaml.` | Deleting protects activities that the file still lists. Remove the event from the file first, or use `--unpublish`. |
