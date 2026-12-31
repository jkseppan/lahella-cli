# How `push` and `pull` decide

Read when `pull` asks about a shared value or a text in parts, or to read a diff. Contents:

- [Reading a diff](#reading-a-diff)
- [What push sends](#what-push-sends)
- [What pull writes](#what-pull-writes)
- [Shared values](#shared-values)
- [Texts in parts](#texts-in-parts)
- [Concurrent editing](#concurrent-editing)

Both commands compare the file as it is now with the server as it is now, and compute the same differences. `push` makes the server match the file; `pull` makes the file match the server. An event is matched to its activity by a `_key` written in the event itself.

## Reading a diff

```
Ilta: 1 change(s) (local → server)        push; pull prints (server → local)
  ~ title.fi:                              changed, short value
      server: "Aamu"
      local:  "Aamujumppa"
  ~ description.fi:                        changed, long text: inline word diff
      <p>Our club was founded in [-1987.-] {+1985.+}</p>
  + path: value                            added
  - path: value                            removed
```

- `[-x-]` is what the target loses and `{+y+}` what it gets. For push the target is the server; for pull it is the file. So when the dry run is used to preview a pull, read the marks the other way round.
- A removal can also show as a `~` change to an empty value or to a default, e.g. `~ registration.url:` with `local: ""`.
- Places are counted from 1: `channels[2].registration.url`.
- What does not count as a difference is listed in [yaml-format.md](yaml-format.md).

## What push sends

The body is the server's own copy of the activity with only the difference between "the server's copy as YAML" and "your YAML" applied. So everything that the YAML cannot express stays as the server has it, and everything in the diff is what changes. Each field that the YAML can express and the event omits is removed or reset; the list is under "A missing field is an edit" in [yaml-format.md](yaml-format.md).

- A picture whose file differs from `image.sha256`, or that has no `image.id`, shows as `(upload of PATH)`. After confirmation push uploads it and writes `image.id` and `image.sha256` into the events file.
- Problems that the server's copy already has do not block a push; new errors do (`Title: error: ...`).
- After sending, push fetches the activity again and compares: `Sent and checked.`
- A refusal or error for one event does not stop the others.

## What pull writes

- Nothing is sent. For each event pull shows the diff, asks, writes, and prints `Saved in events.yaml.`. The file is saved after each event.
- Within one event, pull takes all of the event's own differences or none.
- Only the values that differ are rewritten; comments, key order, anchors and aliases stay. The website editor's `dir="ltr"` is dropped from texts that pull writes.
- pull does not validate. Run `lahella validate` afterwards.
- `Title: error - cannot write these fields to the file; edit them by hand: PATHS`: copy the server's values for those paths into the YAML yourself, then confirm with the dry run.

## Shared values

An edit that lands in a value reached through an anchor (`*name` or `<<: *name`) is a separate question, because only the human knows whether it was meant for every event that uses the value:

```
  This is in *club, which 1 other event(s) use. The website has:
    - Ilta: the text in your file, without this edit
    c  change *club for all of them
    o  only this event: replace *club with a copy
    s  skip
Choose (c, o, s):
```

| Answer | Flag | Effect on the file |
|---|---|---|
| `c` change | `--shared=change` | The anchored value itself is edited; every event that uses it changes locally. |
| `o` copy | `--shared=copy` | Only this event changes: its alias is replaced by a literal copy with the edit. |
| `s` skip | default with `--yes` | Nothing is written for this value; the difference stays; exit 1. |

`--shared` gives one answer to every such question of the run, with or without `--yes`. When different questions need different answers, run pull once per event (`lahella pull SELECTOR --shared=...`) or have the human run it and answer. An anchor that no other event uses is edited in place without a question. `This is in *x, which is used in several places.` means the value cannot be changed in place: only copy or skip are offered.

The line for each other event says what the website has for it:

| State | Meaning | Do |
|---|---|---|
| `the same edit` | That event has the same change on the website. | `change`. |
| `the text in your file, without this edit` | Only this event was edited on the website. | Ask the human: for all (`change`, then push) or only here (`copy`). |
| `a different edit` | That event has another website edit in the same value. | Both cannot hold; ask the human. `--shared=change` refuses. |
| `the old text, because your last change is not there yet` | You changed this value for all earlier in this run. | `change` again would overwrite that answer. Usually `copy` or `skip`; ask. |
| `nothing, because it has no _key` | That event is not on the server yet. | Only the file changes for it. |
| `could not be checked` | Fetching or comparing that event failed. | Run the dry run for that event to see why before choosing `change`. |

After a change for all, pull ends with `The website still has the old version of what you changed for all, in:` and a list of events. For those the file is now newer than the website, and another pull would see that as a website edit back to the old text and offer to undo it. So the next command is `lahella push`. Its diff for each listed event should contain only the shared change.

## Texts in parts

`summary`, `description`, `pricing.info`, `registration.info` and `location.summary` can be, per language, a list of strings and aliases, joined with nothing between them. The website returns one string, and pull divides an edit between the parts:

- An edit inside one part changes that part: an own part directly, a shared part as a shared-value question.
- New text exactly at a boundary goes to a neighbouring own part. Between two shared parts, or after a last shared part, it becomes a new list item of the event.
- A part whose text is gone is removed from the event's list. Removing a shared paragraph on the website removes only this event's alias, without a question.
- An edit that crosses a boundary where a shared part is involved, such as two paragraphs merged into one, cannot be divided: `This text is a list of parts, but the edit cannot be divided between them.` The choices are `o` (replace the whole list with the website's text: the event then shares nothing in that text) or `s` (skip, and edit the file by hand). `--shared=copy` answers `o`.
- `Title: error - this event has edits of its own next to a shared value that you just changed; edit it by hand`: copy this event's edit from its dry-run diff into its own part by hand until the diff shows only the shared change, then push.

Example (only the relevant fields are shown). Two events share `*club`; Aamu is edited on the website.

```yaml
defaults:
  club: &club "<p>Our club was founded in 1987.</p>"
events:
  - _key: '100'
    title: {fi: Aamu}
    description:
      fi:
        - "<p>Gentle stretches to wake up the body.</p>"
        - *club
  - _key: '101'
    title: {fi: Ilta}
    description:
      fi:
        - "<p>Strength and forms for regulars.</p>"
        - *club
```

1. Website: `Gentle` → `Slow`. `lahella pull --yes` rewrites Aamu's own part. Exit 0.
2. Website: `1987` → `1985`. `lahella pull --yes` prints the question and `Left alone; use --shared=change or --shared=copy.`; exit 1.
   - With `--shared=change` the `&club` line changes, and `lahella push` then sends `[-1987.-] {+1985.+}` to Ilta.
   - With `--shared=copy` Aamu's `- *club` becomes a literal string with 1985; `&club` and Ilta are untouched.
3. Website: the two paragraphs merged into one. `lahella pull --yes` skips it, exit 1. Replacing the list would end Aamu's use of `*club`. Usually better: ask the human whether the paragraphs should really be one, edit the YAML by hand, push.

To keep pull simple, make every part one or more whole blocks (`<p>…</p>`, `<ul>…</ul>`), keep event-specific wording in its own part, and suggest to people who edit on the website that they do not merge a paragraph with its neighbour.

## Concurrent editing

The server replaces a whole activity on every save, and the website's editing form saves by itself with its own copy of the whole activity. A form that was opened before a push therefore writes the old values back over it, and nothing warns either side.

- The tool counts an activity as open on the website while the server's lock on it is less than 10 minutes old. A tab left open longer may no longer count, so the absence of the warning proves nothing.
- `push` and `delete` warn; with `--yes` they refuse. `pull` warns that the texts may be unfinished and continues.
- Just before sending, `push` and `delete` fetch the activity again and refuse if it changed or was opened since the diff was made (`... in the meantime`).

What to do is under "Open on the website" in [SKILL.md](SKILL.md).

`events.yaml` has no lock. A command reads it once at the start and refuses to write if it has changed since.
