# Lähellä.fi API notes

For contributors who change how lahella-cli talks to Lähellä.fi. The API has no published documentation: this was worked out from the website's own requests and can change without notice. Sections 1-5 describe what the code relies on, with the file to read; the one part there that is only an observation says so. Section 6 lists what was observed on the live site earlier and is not confirmed by the code. If this file and the code disagree, the code and its tests are right; correct this file.

Contents:
1. Requests the code makes
2. The activity object
3. Schedules (`channels[].events[]`)
4. Codes
5. Rich text
6. Observed earlier, not re-verified

## 1. Requests the code makes

Base URL `https://hallinta.lahella.fi`, authenticated by the login cookies. Every request carries `User-Agent: lahella-cli/<version> (+repository URL)` and `Origin: <base>` (`auth_helper.py`, `get_authenticated_session`).

| Request | Purpose | Code |
|---|---|---|
| `GET /v1/activities` with `groups[0]=<group>`, `links[groups]=true`, `total=true`, `limit`, `skip`, `text=` | List the group's activities. Answer: `{"items": [...], "hasMore": bool}`; pages of 100 until `hasMore` is false. | `download_activities.py`, `fetch_activities`, `fetch_all_activities` |
| `GET /v1/activities` with `limit=1` | Try out the session; 401 means the access token has expired. | `auth_helper.py` |
| `GET /v1/activities/<key>` with `links[files]=true` | One activity. | `download_activities.py`, `fetch_activity_by_id` |
| `POST /v1/activities` (JSON) | Create; the answer is the new activity with its `_key`. | `create_course.py` |
| `PUT /v1/activities/<key>` (JSON) | Replace the whole activity. There is no conditional update and no partial one. | `create_course.py`, `push.py` |
| `DELETE /v1/activities/<key>` | Delete. | `delete.py` |
| `POST /v1/files` with `group=<group>`, `cacheControl=public, max-age=3600, s-maxage=3600`; multipart field `file` | Upload a picture; the answer's `_key` is the file id for `traits.photo`. | `create_course.py` |
| `POST /api/v1/auth/token`, JSON `{"grant_type": "refresh_token"}`, `Referer: <base>/login` | New access token from the refresh-token cookie; success is HTTP 200 with `{"status": "Success"}` and new cookies. | `auth_helper.py`, `try_refresh_token` |
| `GET https://www.lahella.fi/v1/integration/metadata` (public, no login) | The lists of codes: `{"options": {"hobbyTheme": [{"value", "label"}], ..., "city": [{"country", "state", "city", "label"}]}}`. | `options.py` |

- A request can fail with HTTP 200: the body is then `{"kind": "Status", "status": "Failure" or "Timeout", "message": ...}`. `create_course.py` (`checked`) and `download_activities.py` (`_json_object`) look for it.
- Login is the website's form at `/login` (`input[name=username]`, `input[name=password]`, `button[type=submit]`), filled in by a headless Chromium. The session is the cookies whose names contain `AUTH_TOKEN`, `REFRESH_TOKEN` or `EXP_` (`login.py`).
- Pages for humans: an activity is edited and published at `/activities?_key=<key>`; the group id is found at `/en-GB/groups` (`cli.py`).

## 2. The activity object

Abridged; `tests/conftest.py` (`activity`, `channel`, `weekly_event`) builds a complete one. Texts exist per language `fi`, `en`, `sv`.

```jsonc
{
  "_key": "...", "_id": "...", "_rev": "...",  // these and "links" are removed before a PUT, as the website's form does
  "group": "<group id>",
  "status": "draft",                    // or "published"; new activities are drafts
  "approvedAt": 1700000000000, "approvedBy": "...",  // unpublishing sends status "draft" and null for these two
  "lockedAt": 1700000000000, "lockedBy": "...",      // the website's form marks the activity as in use
  "traits": {
    "type": "hobby",                    // hobby | support | voluntary
    "requiredLocales": ["fi", "en"],
    "translations": {
      "fi": {"name": "...", "summary": "<p>...</p>", "description": "<p>...</p>", "pricing": "..."}
    },
    "theme": ["ht_urheilu"], "format": ["hm_harrastukset"], "locale": ["fi-FI"],
    "demographic": ["ageGroup/range:18-29", "gender/gender"],
    "region": ["city/FI/Helsinki"],     // an empty list means the whole country
    "pricing": ["free"],                // free | paid
    "photo": "<file id>", "photoAlt": "...",
    "contacts": [
      {"id": "<uuid>", "type": "email", "value": "...", "translations": {"fi": {"description": "..."}}}
    ],
    "channels": [{                      // one per place; several places = several channels
      "id": "<uuid>",
      "type": ["place"],
      "accessibility": ["ac_unknow"],
      "map": {"center": {"type": "Point", "coordinates": [24.94, 60.17]}, "zoom": 16},  // longitude first
      "www": "...", "phone": "...",
      "translations": {
        "fi": {
          "address": {"street": "...", "postalCode": "...", "city": "...", "state": "...", "country": "FI"},
          "summary": "...", "registration": "..."
        }
      },
      "registrationRequired": true, "registrationUrl": "...", "registrationEmail": "...", "registrationPhone": "...",
      "events": []                      // section 3
    }]
  }
}
```

- The mapping between these paths and the YAML is the `FieldSpec` tables and `SpecialCases` in `field_mapping.py`, used in both directions.
- The street is stored only under `fi`; the other languages have the rest of the address (`build_channel_structure`).
- Contact types are `email`, `phone`, `www`. The YAML accepts the place types `place`, `online`, `phone`, `www`, `email` (`schema.json`, `channelType`).
- `lockedAt` is set when somebody opens the activity in the website's form, which saves by itself. The tool treats an activity as open for 10 minutes after that (`push.py`, `LOCK_MS`), and compares `_rev` to notice an edit made in the meantime (`check_unchanged`).
- `channels[].externalPlaceIds` names the Google place of the address; push drops it when the address changes (`update_payload.py`, `_drop_stale_place_ids`).
- The server maintains `_id`, `_key`, `_rev`, `links`, `files`, `tags`, `user`, `created`, `createdBy`, `updated`, `updatedBy`, `lockedAt`, `lockedBy`; they are ignored when a result is checked (`update_payload.py`, `_SERVER_MANAGED`).
- Fields that have been seen in the API but that the YAML does not represent (attachments, visibility, keywords, a second schedule in one place, sessions at exceptional times, and more) are listed in `_HIDDEN` in `update_payload.py`, and those the YAML represents in `_SHOWN`. A field in neither list is reported to the user as unknown, so a new field goes into one of them.
- Text lengths that the website's form allows, counted without markup: title 60, summary 150, description 2500, pricing text 500 (`validate.py`, `MAX_LENGTHS`).

## 3. Schedules (`channels[].events[]`)

Times are milliseconds since the epoch. A date is midnight in Europe/Helsinki whatever the computer's time zone (`field_mapping.py`, `HELSINKI_TZ`), and `timeZone` is always `"Europe/Helsinki"`. The YAML shows the first event of a channel; further ones are kept as they are.

| `type` | Meaning | Fields | YAML |
|---|---|---|---|
| `"1"` | One-off event | `start`, `end` (date and time), `recurrence: {}` | `date`, `start_time`, `end_time`, optional `end_date` |
| `"3"` | Continuous period ("ajanjakso") | `start`, `end`, `recurrence: {"period": "P1D"}` | `start_date`, `end_date`, `period: P1D` |
| `"4"` | Weekly | `start` (date), `recurrence: {"period", "gap", "end", "exclude", "daySpecificTimes"}` | `start_date`, `end_date`, `weekly`, optional `period`, `exclude` |

- `daySpecificTimes`: `[{"weekday": 2, "startTime": "18:00", "endTime": "19:30"}]`, weekday 1 = Monday to 7 = Sunday.
- `exclude`: cancelled sessions as timestamps of their dates.
- Every second week is stored as `period: "P1W"` with `gap: "P1W"`, every third week with `gap: "P2W"`, up to every fourth. The YAML says `P2W`, `P3W`, `P4W` (`recurrence_to_period`, `period_to_recurrence`).
- For a continuous period the website shows only the dates; the stored times are those of the click that added the period. The tool sends the end as 23:59 of the last day (`build_event`).
- A weekly event with no times or no end date is shown by the server as an open-ended recurrence at meaningless times, so `build_event` refuses to make one.
- `recurrence.weekdays` is an older, redundant way to give the weekdays. `recurrence.replacedExcludeDates` and `recurrence.includedDates` hold sessions moved to an exceptional time. The YAML shows none of these, nor `recurrence.count`.
- A schedule that the YAML cannot express in full (for example weekly without times or an end date) stays on the server as it is when other fields are pushed, and an attempt to change it is refused: it can only be edited on the website (`update_payload.py`, `_refuse_unsupported_schedules`, `hidden_content`).

## 4. Codes

The classifications belong to Lähellä.fi, whose terms require permission for reusing them, so the package does not ship the lists and this file does not repeat them; the tests make do with a handful of codes (`tests/conftest.py`, `METADATA`). `options.py` fetches the lists with the metadata request of section 1, keeps a copy for a week in the user's application folder, falls back to an older copy without a connection, and reports additions and removals. `lahella options [kind] [--search TEXT]` prints them; `lahella schema` writes a schema with them. `src/lahella_cli/schema.json` knows only the form of each code:

| Field | Form | Note |
|---|---|---|
| `traits.theme` | `ht_...`, `tt_...`, `vt_...` | first letter by activity type: hobby, support (tuki), voluntary |
| `traits.format` | `hm_...`, `tm_...`, `vm_...` | the same |
| `traits.locale` | `fi-FI`, `sv`, `en`, ... | not uniform: some have a country, some do not |
| `channels[].accessibility` | `ac_...` | the default `ac_unknow` is the website's own spelling |
| `traits.demographic` | `ageGroup/range:18-29`, `gender/<code>` | the website offers the ranges 0-1, 2-6, 7-12, 13-17, 18-29, 30-64, 65-99 |
| `traits.region` | `city/FI/<city>`, `state/FI/<state>`, `country/FI` | from the metadata's `country`, `state` and `city` lists |

## 5. Rich text

`summary`, `description`, the pricing and registration texts and the place's summary are HTML.

What the code relies on (`field_mapping.py`, `html_tokens` and `html_texts_equal`; `activity_diff.py`, `without_direction`):

- Two texts are the same if a reader would see no difference. Ignored: all attributes except `href` and `src` (so `dir`, `class`, `style`, `rel`), `<span>` and `<font>`, whitespace between blocks, how entities are written, `<b>` against `<strong>` and `<i>` against `<em>`. A text without any tag counts as one paragraph.
- Wording, letter case, link targets, emphasis and paragraph structure do count.
- The website's editor adds `dir="ltr"` to elements. The tool does not need it: `lahella init` writes plain `<p>...</p>`, and pull removes `dir="ltr"` from what it writes to the file.
- The schema asks for text in `<p>`, or in `<ul>`/`<ol>` with `<li>`, and names `<strong>`, `<em>`, `<u>` and `<a href>` as supported.

What the website's editor (Remirror) was seen to produce:

```html
<p dir="ltr">Text with <strong>bold</strong>, <em>italic</em>, <u>underline</u>, <strong><em>both</em></strong></p>
<p></p>
<p dir="ltr"><a href="https://example.com" rel="noopener noreferrer nofollow">link text</a></p>
<ul dir="ltr">
  <li><p dir="ltr">Item</p>
    <ol dir="ltr">
      <li><p dir="ltr">Nested numbered item</p></li>
    </ol>
  </li>
</ul>
```

## 6. Observed earlier, not re-verified

The project's owner noted these while exploring the live site. The code neither confirms nor contradicts them, unless a line says otherwise. Check against the live service, with the owner's permission, before relying on any of them.

- Geocoding. Observed: with `address.street` set, the server geocodes the address and overrides the coordinates that are sent; with `street` null it accepts them, and the user can drag the marker in the website's form. Example seen with `street: null`: `"map": {"center": {"type": "Point", "coordinates": [24.883818436489722, 60.174580516437466]}, "zoom": 13}` with `"address": {"street": null, "postalCode": "00180", "city": "Helsinki"}`. The code today works the other way round: a street requires `coordinates` (`validate.py`, `_check_address`), changed coordinates are shown and sent also when there is a street, and a changed address without new coordinates only gets a warning (`update_payload.py`, `_settle_map_pins`; `tests/test_workflow.py`, `test_moving_the_pin_is_shown_and_sent`). If the server still overrides coordinates, the check after sending would report it as a value that the server did not keep.
- Event type `"2"`: "recurring on specific weekdays". The code handles `"1"`, `"3"` and `"4"`.
- `recurrence.period` values `P2W` (every second week) and `P1M` (monthly) stored as such. The code writes `P1W` with a `gap`, and the YAML schema has no `P1M`.
- A place type `hybrid`, and the region values `national`, `regional` and `local`. The YAML schema accepts neither.
- Requests that the code does not make: `GET /v1/files/<id>` (file information); `GET /v1/public/configs/options`, `/labels`, `/address` and `/guides` (public: allowed values, labels of the form, address settings, help texts); `GET /v1/maps/place/autocomplete` (`text`, `lang`, `country`) and `GET /v1/maps/geocode` (`placeId`, `lang`).
- Links written by the editor always carry `rel="noopener noreferrer nofollow"`, and list items always contain a `<p>`.
