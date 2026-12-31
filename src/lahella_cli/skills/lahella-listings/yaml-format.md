# The events file

Read before writing or editing `events.yaml`. The list of fields, with types and descriptions, is in `lahella-schema.json` next to the events file: read that instead of guessing a field name. This file covers what the schema cannot say. Contents:

- [Layout](#layout)
- [Fields the tool writes](#fields-the-tool-writes)
- [A missing field is an edit](#a-missing-field-is-an-edit)
- [Anchors and merges](#anchors-and-merges)
- [Texts](#texts)
- [Places](#places)
- [Schedules](#schedules)
- [Categories, audience, price](#categories-audience-price)
- [Registration, contacts, picture](#registration-contacts-picture)
- [Codes and validation](#codes-and-validation)
- [Examples](#examples)

## Layout

```yaml
# yaml-language-server: $schema=lahella-schema.json
$schema: lahella-schema.json
defaults: {}     # any structure; the place to define anchors. Never sent.
events: []       # the only part that is sent
```

- No other top-level fields are allowed.
- An event needs a `title` in at least one of `fi`, `en`, `sv`, a `pricing.type`, a schedule, and an address unless `location.type` is `online` or `phone`.
- Quote dates (`"2027-03-06"`), postal codes (`"00100"`) and times (`"18:00"`). Never write `null`; leave the field out.

## Fields the tool writes

| Field | Written by | Meaning |
|---|---|---|
| `_key` | `create`, `download` | Id of the activity on the server; links the event to it. |
| `_status` | `download` | `draft` or `published` at the time of the download. Goes stale. Never sent. |
| `image.id` | `create`, `push`, `download` | Server id of the uploaded picture. |
| `image.sha256` | `create`, `push` | Checksum of the local file that was uploaded as `image.id`. |

- Never make up values for these. To link an event to an activity that already exists, use `lahella push "Title" --id KEY`; type a `_key` by hand only when a message of the tool says so.
- Two events with the same `_key` stop every command that reads the file.
- An event without `_key` is local only: `push` and `pull` skip it, `create` makes it.

## A missing field is an edit

`push` sends the difference between the event and the server's copy. Leaving out a field that the server has:

- removes it: a language of a text, `summary`, `description`, `demographics`, `contacts`, registration details, `exclude`, `location.summary`;
- resets it to a default: `categories` (emptied), `accessibility`, `period`, `zoom`, `required_locales` (the languages that have a title);
- changes nothing: `image`, and `regions` (regions that matched the old city follow a changed `city`; others are kept; only an explicit list or `regions: []` changes them).

So edit a downloaded event by changing values, and remove a field only to remove the thing. Check the dry run: a removal shows as `- path: value`, or as a `~` change to an empty value.

Not differences, so leave them: the order of themes, formats, locales, age groups, gender, regions, accessibility and `exclude`; empty versus missing; a default that is written out. Places are matched by address and times, and contacts by type and value, so their order does not matter.

## Anchors and merges

- Merging (`<<: *name`) is not recursive: an event that sets `pricing: {type: free}` loses the whole merged `pricing`, `info` included. Give nested blocks (address, location, schedule) their own anchors.
- A field written in the event beats a merged one. A merge cannot remove a field, so keep optional fields out of anchors.
- `_key` is never taken through a merge, so `- <<: *other_event` is a new, uncreated event.
- A value under an anchor is shared: editing it changes every event that uses it.
- `create`, `push` and `pull` change the file in place and keep comments, field order, quoting, anchors and aliases.
- `download` writes new events with the anchors on mappings under `defaults:` where they fit. Anchored strings and lists are not reused, so a downloaded text is one string.

## Texts

- HTML: `summary`, `description`, `pricing.info`, `registration.info`, `location.summary`. Plain: `title`, contact `description`. Each of these is a mapping by language (`fi`, `en`, `sv`), never a bare string. `image.alt` is a plain string.
- Write HTML as the website's editor does: all text inside `<p>…</p>`; lists as `<ul><li><p>…</p></li></ul>` or `<ol>`; inline `<strong>`, `<em>`, `<u>`, `<a href="https://…">`. A text is sent exactly as written, so do not send untagged text. The editor's `dir="ltr"` and `rel="…"` attributes may be left out.
- What a reader sees counts as a difference: wording, letter case, link targets, emphasis, paragraph and list structure. Attributes other than `href`, and whitespace between blocks, do not.
- Limits, counted without markup: title 60, summary 150, description 2500, `pricing.info` 500 characters. Longer is a warning.
- `required_locales`: the website publishes only if title, summary and description exist in each listed language. Write it out. Omitted, it becomes every language that has a title, and `validate` then does not check completeness.
- An HTML text may be a list of parts, joined with nothing in between, so that events can share paragraphs through anchors. Make each part one or more whole blocks. How `pull` treats parts is in [sync.md](sync.md).

## Places

- One place: `location`, `schedule` and optional `registration` at the top of the event. Several places: `channels: [{location, schedule, registration}, …]`. Both forms in one event is an error.
- `location.type` defaults to `place`, which requires `address`. `online` and `phone` need none; give them `www` or `phone`.
- `address` needs `postal_code`, `city` and `state` (the region, e.g. `Uusimaa`). `country` defaults to `FI`.
- The pin on the map is `address.coordinates: [longitude, latitude]`, longitude first (Helsinki is about `[24.94, 60.17]`). With `street` they are required; without it, omitting them leaves the server's pin alone. Do not invent them. A changed address with unchanged coordinates keeps the old pin; `push` warns.
- `accessibility` defaults to `[ac_unknow]` (spelled so): accessibility not guaranteed.
- `regions` say where the activity is offered. Omitted, the tool sends `city/FI/CITY` for each address, so spell `city` as in `lahella options regions`; `validate` warns when the result is not a region that Lähellä.fi has. With `channels`, set `regions` at the top level of the event. `regions: []` is the whole country; write it for online activities, which have no city.
- `download` writes `regions` out; after that a changed `city` does not change them.

## Schedules

One of three forms. All times are Finnish time; omit `timezone`.

| Form | Needs | Notes |
|---|---|---|
| One-off | `date`, `start_time`, `end_time` | `end_date` only if it ends on a later day. |
| Weekly | `start_date`, `end_date`, `weekly` | Optional `period` (`P1W` default, up to `P4W`) and `exclude`. |
| Continuous | `start_date`, `end_date`, `period: P1D` | No times, `weekly` or `exclude`. For exhibitions and the like. |

- `end_date` is inclusive. `weekday` is 1 = Monday … 7 = Sunday. Several `weekly` entries are fine.
- `P2W`–`P4W` count calendar weeks from the week of `start_date`. A weekday that falls before `start_date` in that week is skipped, so the first session is a whole period later. To shift to the other week, move `start_date`.
- `exclude` cancels the sessions of single dates. A date without a session is a warning: a typo or the wrong weekday.
- `validate` prints the result, e.g. `Tue 18:00-19:30: 6 session(s), 2027-03-02 to 2027-05-25`.

The YAML cannot express a second schedule in one place, a session moved to another time, attachments, monthly repetition, or removing a picture. Such content stays on the server as it is, and `download` and `push` print a `Note:` about it. A weekly activity without an end date arrives with an incomplete `schedule`: `validate` reports an error for it, `push` still sends other edits and leaves that schedule alone, and changing it fails until the human has given it an end date on the website.

## Categories, audience, price

- `type` defaults to `hobby`. Theme and format codes must start with the type's letter: `h` hobby, `t` support, `v` voluntary.
- Give `categories`: they are how people find the activity. `themes` takes 1 or 2 codes, `formats` exactly 1.
- `categories.locales` is the language the activity is held in, and its codes differ from the text languages: Finnish is `fi-FI`, not `fi`.
- `demographics.age_groups` look like `ageGroup/range:18-29`. The website offers 0-1, 2-6, 7-12, 13-17, 18-29, 30-64 and 65-99; list several for a wider audience. `gender/gender` means any gender.
- `pricing.type` is `free` or `paid`. With `paid`, say how much in `pricing.info`.

## Registration, contacts, picture

- `registration.required` defaults to true if `url`, `email`, `phone` or `info` is given, otherwise false.
- With `channels`, a top-level `registration` applies to each place that has none of its own.
- Contacts are under `contacts.list`: `type` (`email`, `phone`, `www`), `value`, and an optional `description`.
- `image.path` is relative to the folder of the events file: JPEG, PNG or TIFF, at most 5 MB. The file is uploaded by `create` or `push` when `image.id` is missing or the file no longer matches `image.sha256`. To change the picture, replace the file and push. While `path` is in the YAML the file must exist.
- On `push`, an event without `image` leaves the picture and its alt text alone; an `image` without `alt` removes the alt text.

## Codes and validation

```bash
lahella options                         # all kinds, as "kind:" blocks of "code  label"
lahella options regions --search espoo  # one kind; text in the code or the Finnish label
```

The kinds are themes, formats, locales, accessibility, gender and regions. The same codes are in `lahella-schema.json`.

`lahella validate [SELECTOR] [--strict]` needs no login. It checks field names, codes, links, e-mail addresses, phone numbers, dates and the picture file, suggests corrections, and prints the sessions of each place. Errors stop `create`; `push` skips an event with errors, except those that the server's copy already has. Warnings do not block, but treat them as mistakes until shown otherwise: fix them or tell the human.

## Examples

All pass `lahella validate --strict`.

```yaml
defaults:
  address: &helsinki {city: Helsinki, state: Uusimaa}
  bring: &bring "<p>Ota mukaan juomapullo.</p>"

events:
  # weekly, with a street and a pin, every other week, one session cancelled, text in parts
  - title: {fi: Lukupiiri}
    required_locales: [fi]
    summary: {fi: "<p>Luemme ja keskustelemme.</p>"}
    description:
      fi: ["<p>Kokoonnumme joka toinen tiistai.</p>", *bring]
    categories: {themes: [ht_kulttuuri], formats: [hm_ryhmat], locales: [fi-FI]}
    pricing: {type: free}
    location:
      address:
        <<: *helsinki
        street: Mannerheimintie 1
        postal_code: "00100"
        coordinates: [24.9414, 60.1688]
    schedule:
      start_date: "2027-03-02"
      end_date: "2027-05-25"
      period: P2W
      exclude: ["2027-03-30"]
      weekly:
        - {weekday: 2, start_time: "18:00", end_time: "19:30"}

  # one-off, online, offered in the whole country
  - title: {fi: Etäluento}
    pricing: {type: free}
    regions: []
    location: {type: online, www: "https://example.com/live"}
    schedule: {date: "2027-04-07", start_time: "18:00", end_time: "19:00"}

  # two places; registration is shared, the second place opts out
  - title: {fi: Kevätjuhla}
    pricing: {type: free}
    regions: [city/FI/Helsinki, city/FI/Espoo]
    registration: {url: "https://example.com/ilmo"}
    channels:
      - location:
          address: {<<: *helsinki, postal_code: "00100"}
        schedule: {date: "2027-05-08", start_time: "14:00", end_time: "17:00"}
      - location:
          address: {postal_code: "02100", city: Espoo, state: Uusimaa}
        schedule: {date: "2027-05-09", start_time: "14:00", end_time: "17:00"}
        registration: {required: false}
```
