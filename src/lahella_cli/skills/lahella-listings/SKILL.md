---
name: lahella-listings
description: "Maintains an organisation's activity listings on the Finnish directory Lähellä.fi (lahella.fi) from a YAML file with the lahella command-line tool: downloads the listings, edits events.yaml, validates, creates activities, pushes local edits, pulls edits made on the website, unpublishes and deletes. Use when the user wants to add, change, cancel, hide or remove a course, class, session, hobby group, event or volunteering listing (kurssi, harrastus, tapahtuma, toimintailmoitus) on Lähellä.fi, change its times, price or texts, or sync with edits made on the website, and whenever the working folder has events.yaml next to auth.yaml. Not for changing the source code of lahella-cli, and not for searching Lähellä.fi as a member of the public."
license: MIT
compatibility: "Requires the lahella command (lahella-cli 0.2), git, and the user's own Lähellä.fi login."
metadata:
  version: "0.2.0"
---

# Lähellä.fi listings with `lahella`

For an agent that operates the installed `lahella` command (lahella-cli 0.2) in a human's data folder. It is not about changing the tool's source code.

Terms: an *activity* is a listing on the server. An *event* is its entry in the local file `events.yaml`. The event's `_key` field links the two. A *place* is where and when an activity happens: one `location` with its `schedule`. The *dry run* is `lahella push --dry-run`.

## Rules that prevent damage

1. Run every command in the data folder. `auth.yaml` is read only from the current directory.
2. `push` and `pull` overwrite; they do not merge, and the tool keeps no record of which side is newer. Read the dry run before any `push --yes` or `pull --yes`. Commit `events.yaml` to git only when the dry run exits 0, so that `git diff` always shows the local edits that are not sent yet. An edit that is committed before it is sent looks like a website edit afterwards, and `pull` reverts it.
3. Publishing belongs to the human. `create` makes drafts and no command publishes. `push` keeps the publication status; assume that a push to a published activity is public at once.
4. Logging in belongs to the human. Never handle the password or the cookies, and never print or commit `auth.yaml`.
5. In an event, removing a field removes that content on the server. Change values; remove a field only to remove the thing.
6. The website's editing form saves by itself and can silently overwrite a push. When the tool says an activity is open on the website, follow "Open on the website" below.
7. Deleting cannot be undone. Delete only activities whose `_key` the human approved in the conversation.
8. Run one `lahella` command at a time, and do not edit `events.yaml` while one runs or waits at a prompt.
9. Exit status 1 is not a failure: nothing went wrong, but something is left, such as the differences that the dry run lists. Status 2 is a failure or a refusal. Capture stdout and stderr and read them either way.

If something cannot be done, finish the rest and tell the human what is left and why.

## Start here

In a folder without `auth.yaml` or `events.yaml`, follow [setup.md](setup.md). Otherwise:

```bash
lahella --version                 # expect 0.2.x; if newer: lahella install-skill --force, and read this file again
lahella auth                      # "Authentication successful!"; otherwise see credentials.md
git status --short events.yaml    # uncommitted = local edits not sent yet
lahella push --dry-run            # exit 0 = file and server agree
```

Then determine the case:

| Dry run | `git status` | Case | Do |
|---|---|---|---|
| exit 0 | clean | in sync | "Change events" |
| differences | modified, and every difference is in `git diff` | local edits only | finish them: validate, push, commit |
| differences | clean | website edits, or local edits that were committed too early | check with `git log` (below), then "Pick up website edits" |
| differences | modified, some differences not in `git diff` | both | "Edits on both sides" |

Before pulling with a clean `git status`, run `git log -p -5 -U0 -- events.yaml`. A commit that changed a value from what the server has now to what the file has now is probably a local edit that was committed before it was sent, and `pull` would revert it. If unsure, ask the human which differences are theirs. If only such edits differ, push them. If there are website edits too, run `git reset COMMIT` with the last commit before the unsent edits (not if later commits went to a git remote): the edits show in `git diff` again, and "Edits on both sides" applies.

`Only local (no _key)` and `Only on the server` lines do not affect the exit status. Ask the human about each:

- Only on the server: `lahella download -o events.yaml --force` adds the activities that the file does not have and changes nothing else in it (`--id KEY` for one). Or it should be deleted, or left alone.
- Only local: `create` it, or, if it is the same thing as an activity that is only on the server, link the two: `lahella push "Title" --id KEY --dry-run` shows what the event would change in that activity, and without `--dry-run` it sends that and writes the `_key` into the event.

## Change events

```bash
# edit events.yaml; read yaml-format.md first
lahella validate                  # fix errors; read each schedule line
lahella push --dry-run            # every line must be an edit you made
lahella push --yes                # or: lahella push SELECTOR --yes
lahella push --dry-run            # exit 0
git commit -am "..."
```

- `validate` prints when each event takes place, e.g. `Jokukatu 1 A: Tue 07:30-08:15: 20 session(s), 2027-01-12 to 2027-05-25`. Compare the count and the dates with what was asked for.
- Success per event is `Sent and checked.`. A diff line that you did not make is an edit from the website that `push` would undo: stop, and go to "Edits on both sides".
- A value under an anchor is shared: editing it changes every event that uses it, and the dry run lists each of them.
- Cancel one session: add its date to that event's `schedule.exclude`.
- New season: ask the human which they want. Either change `start_date` and `end_date` (and clear old `exclude` dates) and push, which keeps the same activity; or copy the event and create a new draft.

## Pick up website edits

```bash
lahella pull --yes                # copies edits that belong to one event; sends nothing
lahella validate
lahella push --dry-run            # exit 0
git commit -am "Pull edits made on the website"
```

- `pull --yes` exits 1 with `Left alone; use --shared=change or --shared=copy.` when an edit landed in a shared value or in a text made of parts. Read [sync.md](sync.md) before answering; the answer is usually the human's.
- `Title: error - cannot write these fields to the file; edit them by hand: PATHS` (exit 2): type the website's values for those fields into the file, and confirm with the dry run.

## Edits on both sides

```bash
git stash list                    # must be empty: an old stash would be popped by mistake
git stash push events.yaml        # must say "Saved": sets the local edits aside
lahella pull --yes                # as in "Pick up website edits"
lahella push --dry-run            # must exit 0 before going on
git commit -am "Pull edits made on the website"
git stash pop
lahella validate
lahella push --dry-run            # now the local edits, all of them and nothing else; push, commit
```

- Shortcut: when an event has only website edits, `lahella pull KEY --yes` takes them without a stash. Never for an event that also has local edits: pull reverts them.
- `Left alone; use --shared=...` from the pull: get the human's answer while the stash is set aside. After `--shared=copy`, go on. After `--shared=change`, run `lahella push` for the other events and commit before the pop; do not pull again first, which would undo the change.
- To give up before the commit: `git restore events.yaml && git stash pop` brings the local edits back.
- `git stash pop` reports `CONFLICT` when both sides edited the same line or adjacent lines, and a long text is one line. Between the markers, `Updated upstream` is the website and `Stashed changes` is local. If the edits are independent, write a version with both; if they are to the same thing, ask the human. Remove the markers, then `git restore --staged events.yaml && git stash drop`. Do not commit before that. Do not use `git checkout --ours` or `--theirs`: they take one side for the whole file.
- After the pop, compare the dry run with `git diff`. If both sides edited one shared value and the pull used `--shared=copy`, that event has its own copy now and does not get the local edit: add it by hand.
- If git does not track `events.yaml` (`did not match any file(s)`, `not a git repository`), do not use `stash -u` and do not pull. Type the website's values from the dry run into the file by hand until the dry run shows only the local edits.

## Add an activity

```bash
# add an event without _key to events.yaml
lahella validate "Title"
lahella create "Title"            # one event per run; writes _key into the event
lahella push "Title" --dry-run    # expect "no changes"; commit
```

Give the human the link that `create` prints: they check the pin on the map and publish.

To copy an event: remove `_key`, `_status`, `image.id` and `image.sha256` from the copy; then change the title (two events with one title cannot be selected by title), the address with its `coordinates`, the schedule, and `regions` if the event lists them (a downloaded event does).

If `create` asks `Create another one?`, the server already has an activity with that title that no event is linked to. Usually the fix is to answer no and link the event to that activity with `lahella push "Title" --id KEY`, as the message says.

## Unpublish or delete

```bash
lahella list                      # "N. [KEY] Title (status, ended DATE)"
lahella delete KEY --unpublish --yes    # published → draft
lahella delete KEY --yes                # for good
```

- `--unpublish` hides an activity from the public and keeps it, also when it is in `events.yaml`. The file is not changed, so `_status` there goes stale.
- Deleting refuses an activity whose `_key` is in `events.yaml`: remove the event from the file first. A copy of what the server had goes to `deleted/KEY.json`; no command restores it.
- Without `--yes`, `delete` shows each activity and asks. Use `--yes` only with the `_key`s that the human approved.
- `lahella delete --ended` takes every activity whose dates have passed, also ones that were never in the file. Do not combine it with `--yes`: list the candidates with `lahella list`, and delete the approved ones by `_key`.

## Open on the website

`Title: warning: this seems to be open on the website ...` followed, with `--yes`, by `Title: not sent; run without --yes to decide.`: nothing was sent for that activity.

1. Ask the human to save and close the activity's editing form, and to reload the page before editing there again. If nobody knows who has it open, wait.
2. The tool counts an activity as open for 10 minutes after the website last locked it. Wait, then run the dry run again and read the diff again: it may now contain what the other person saved.
3. Push. Later, run the dry run once more; it must show no changes. A form that was still open somewhere reverts the push at its next save.

Send through the warning (`printf 'y\n' | lahella push "Title"`) only when the human confirms that the form is closed.

## Needs the human

- On the website: registering the organisation, finding the group ID, publishing a draft, checking the pin on the map (also after an address change), and editing what the YAML cannot express (attachments, a second schedule in one place, a session moved to another time).
- In their own terminal: `lahella login`.
- Coordinates: the tool does not look them up, and an address with a street needs `coordinates: [longitude, latitude]`. Ask the human, or take them from another event at the same address. Map services usually show latitude first: swap.

## Reference files

- [setup.md](setup.md): installing, `init`, the first download. Read when the folder is not set up.
- [yaml-format.md](yaml-format.md): read before writing or editing `events.yaml`. What removing a field does, anchors, texts, places, schedules, pictures, codes.
- [sync.md](sync.md): read when `pull` asks about a shared value or a text in parts, or to read a diff. Also what push sends and how concurrent editing is detected.
- [commands.md](commands.md): read when a command fails or asks something. Options, exit statuses, selectors, prompts without a terminal, messages and what to do.
- [credentials.md](credentials.md): read when the login is missing or the keychain cannot be reached.
