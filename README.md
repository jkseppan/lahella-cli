[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.14+](https://img.shields.io/badge/python-3.14+-blue.svg)](https://www.python.org/downloads/)
[![Vibe-coded](https://img.shields.io/badge/Vibe-coded-c15f3c?logo=Claude&labelColor=f4f3ee)](https://x.com/i/trending/2006300642797625572)

# lahella-cli: Lähellä.fi Activity Automation

Automate creating and updating activity listings on [Lähellä.fi](https://lahella.fi)
using YAML configuration files.

## What is Lähellä.fi?

Finnish authorities, in their great but subinfinite wisdom,
created the [*Palvelutietovaranto (PTV)*](https://kehittajille.suomi.fi/services/servicecatalogue),
a glorious incarnation of the Semantic Web for Finnish services.
State and council services have to be listed in it by law, but it is also open to
private entities such as sports associations and hobby clubs.
The upside of listing your services there is that it will show up in all sorts of official searches.
For example, I volunteer with a [tai chi association](https://taichichuan.fi)
and have found that it is great for developing my sense of balance, 
and perhaps one day somewhere a healthcare worker is looking for a recommendation
for exercises for a patient who has balance problems, and being legible in PTV
would help us get found at that moment.

Look, it's more European than Google!
Also, at Google's rate of enshittification even PTV may overtake
it in usefulness before the heat death of the universe.

In any case, implementing PTV is an [exercise in bureaucracy](https://kehittajille.suomi.fi/services/servicecatalogue/api-and-architecture-reform)
so spectacularly byzantine that it has to be
[seen](https://kehittajille.suomi.fi/palvelut/palvelutietovaranto/mika-on-palvelutietovaranto/palvelutietovarannon-koulutukset/koulutusten-materiaalit-ja-tallenteet) to be
[believed](https://kehittajille.suomi.fi/services/servicecatalogue/organising-work/duties-of-the-fsc-main-user).
Thus [Lähellä.fi](https://www.lahella.fi/en-GB/frequently-asked-questions-for-ngos): a way for the small-time sports and hobby clubs to list their services.
Lähellä.fi synchronises with PTV automatically and reduces the complexity to perhaps one tenth.

Alas, even one deci-PTV of complexity is still way too clunky for us mere mortals.
We have several [tai chi classes and exercise groups](https://www.lahella.fi/en-GB/organisation/7103010551),
and keeping the listings up to date is a chore that you have to do through a next.js interface that is...
let's say "not bad for a government project".
Thus this automation tool.

## Who is this for?

You need to have a [lähellä.fi account](https://www.lahella.fi/forms/create-group) and some computing experience.
I mean, you have to be able to deal with YAML files and appreciate why it's better to suffer YAML than to suffer clicky-clicky web forms.

It's probably worthwhile if you want to maintain at least five different activity entries
(anything less and you're complicating your life for very little gains).
What you get:

- **Batch Management** - Create or update all activities at once instead of filling forms one-by-one
- **Version Control** - Track your activity listings in Git, see what changed over time, and collaborate with teammates
- **Automation** - Eliminate repetitive clicking through the web interface
- **Consistency** - Define templates for common patterns (locations, schedules, pricing) and reuse them across activities

## Caveats

This is version 0.1, mainly vibe-coded, it worked for me once!
Please take backups of your lähellä.fi data before using this alpha software.

## Installation

1. **Install uv** - I mean, everyone has done this in 2025, but see instructions at <https://docs.astral.sh/uv/getting-started/installation/>

2. **Clone or download this repository:**
   ```bash
   git clone https://github.com/jkseppan/lahella-cli.git
   cd lahella-cli
   ```

3. **Install dependencies:**
   ```bash
   uv sync
   uv run playwright install chromium
   ```

   (There is a `lahella-cli` package on PyPI as well, but it can lag behind
   this repository.)

Everything is a subcommand of `lahella`. Run `uv run lahella --help` to see them
all, or `uv run lahella <command> --help` for a specific one.

## The `lahella` command

| Command | What it does |
|---------|--------------|
| `lahella init` | Scaffold `auth.yaml` and a starter `events.yaml` in the current directory |
| `lahella login` | Log in via a headless browser and save auth cookies to `auth.yaml` |
| `lahella auth` | Test authentication and refresh tokens if they expired |
| `lahella list` | List the activities currently on the server |
| `lahella download` | Download activities as YAML (default) or JSON |
| `lahella validate` | Check local events for mistakes and show when they take place; no network calls |
| `lahella create` | Create one activity from a local event |
| `lahella sync` | Diff local events against the server, and optionally push changes |

Most commands take a **selector** to pick a local event: an exact `_key`, a
1-based index, an exact title (in any language, case-insensitive), or a
substring of a title. So `lahella create 1`, `lahella sync boxing`, and
`lahella create abc123` all work.

**Finding your group ID:** log in to
[hallinta.lahella.fi](https://hallinta.lahella.fi) and go to
<https://hallinta.lahella.fi/en-GB/groups>.

`lahella login` uses automated browser login (via Playwright) to obtain
authentication tokens. If that fails (because of a CAPTCHA or something) you can
paste the auth cookies into `auth.yaml` by hand from a browser. `auth.yaml` is
readable only by you, and `init` adds it to `.gitignore`: do not commit it.

## Typical workflows

### 1. Starting fresh (nothing on lahella.fi yet)

```bash
uv run lahella init      # prompts for email + group ID, writes auth.yaml + events.yaml
uv run lahella login     # (password prompted if you left it blank in init)
# ...edit events.yaml, uncomment and fill in the example event...
uv run lahella validate             # find mistakes, see the resulting dates
uv run lahella create 1 --dry-run   # inspect the payload, no network calls
uv run lahella create 1             # actually create it
```

`create` writes the server-assigned `_key` back into `events.yaml` (preserving
your comments and anchors), so later `sync`/`download` runs know which server
activity each local event maps to. An event that has a `_key` cannot be created
again, so if you copy an event to make a similar one, delete the `_key` of the copy.

New activities are drafts. Look them over on the website, in particular the map
pin, and publish them there; the tool never changes the publication status.

### 2. You already have listings and don't want to clobber them

```bash
uv run lahella login
uv run lahella download -o events.yaml   # refuses to overwrite unless you pass --force
uv run lahella sync                       # should report "no changes"
```

`download` writes to stdout by default so you can pipe it; with `-o FILE` it
refuses to overwrite an existing file unless you add `--force`.

### 3. Coming back later (someone may have edited things on the website)

```bash
uv run lahella sync        # shows any drift between local and server
```

If the **remote** is the source of truth, pull a fresh copy and reconcile:

```bash
uv run lahella download -o fresh.yaml
# ...compare fresh.yaml with events.yaml, copy over what you want...
mv fresh.yaml events.yaml
```

Read the diff before applying: a difference may well be an edit that somebody
made on the website, and applying would undo it. Also close the activity on the
website first. An open form saves by itself and can overwrite what you pushed.

If your **local** file is the source of truth, push it up:

```bash
uv run lahella sync --apply   # pushes LOCAL → server, confirming each change
```

`sync` sends the activity as the server has it, with only your edits applied, so
anything the YAML does not cover is left alone. Afterwards it fetches the
activity again to check that the server kept everything. If `download` or `sync`
says that the server sent fields it does not know, Lähellä.fi has probably
changed its data model; `scripts/update-schema.py` shows changes in the
available categories and other options.

### 4. Cancel a single session

Add the date to the schedule's `exclude` list, then push just that event:

```yaml
schedule:
  # ...
  exclude: ['2026-02-17']   # no session on this date
```

```bash
uv run lahella sync boxing --apply
```

### 5. A new activity that runs on alternate weeks

Add a new event with `schedule.period: P2W`, then create it:

```yaml
schedule:
  start_date: '2026-01-14'
  end_date: '2026-05-24'
  period: P2W               # every other week
  weekly:
    - weekday: 3
      start_time: "18:00"
      end_time: "19:30"
```

```bash
uv run lahella create "Alternate Week Class"
```

### 6. Bulk edits with an LLM

```bash
uv run lahella download -o events.yaml
# ...hand events.yaml to an LLM and let it edit descriptions, categories, etc...
uv run lahella sync          # eyeball the colored, word-level diff
uv run lahella sync --apply  # push everything you approved
```

`sync` colorizes its diff when writing to a terminal (and honors `NO_COLOR`).
Exit codes make it script-friendly: `0` = no differences (or everything
applied), `1` = differences found but not applied, `2` = errors.

**A note on the YAML format:**
- Text fields like `summary` and `description` use HTML with `<p dir="ltr">`
  for paragraphs (lest you forget which way Finnish, Swedish and English are
  written). Perhaps write a fairly complete text in the web interface first,
  then edit the downloaded YAML later.
- `weekday` uses numbers: 1=Monday, 7=Sunday.
- Dates are in `YYYY-MM-DD` format.

### Set up YAML anchors and aliases

The point of this whole exercise is to reduce duplicated effort,
and the reason to tolerate YAML is to be able to use its features.
To wit, anchors and aliases:

```yaml
defaults:  # define data here for use in multiple places
  location: &common_location
    type: place
    accessibility: [ac_unknow]
  address: &helsinki
    city: Helsinki
    state: Uusimaa
    country: FI

events:  # the API calls will be made based on this part
  - title:
      fi: Morning Class
    location:
      <<: *common_location  # add or override the rest of the attributes below:
      address:
        <<: *helsinki
        street: Street A 1
        postal_code: "00100"
    # ... rest of activity ...

  - title:
      fi: Evening Class
    location:
      <<: *common_location
      address:
        <<: *helsinki
        street: Street B 2
        postal_code: "00200"
    # ... rest of activity ...
```

The `<<: *common_location` syntax includes all fields from the template, and you only need to override what's different. Merging is not recursive: `address`
above replaces a whole `address`, which is why it has an anchor of its own.
A `_key` is never inherited this way.

Unless you **really** love YAML, just use an LLM to find the shared similarities and
generate anchors in the `defaults` section.

Now we should remember that the YAML is all generated client-side,
so downloading a fresh copy of `events.yaml`
will cheerfully overwrite all your neat anchor-based deduplication.
The solution is to not overwrite it but write a separate file
and let `download` reference the original for its templates.
(`lahella download` automatically looks for `events.yaml`, but you can point it
elsewhere with `--templates something_else.yaml`.)
It should detect when to use the `<<: *` operator.

## Authentication Management

### Token Refresh

The tool automatically refreshes authentication tokens when they expire. If you see "Unauthorized" errors:

```bash
uv run lahella auth
```

This attempts to refresh your tokens. If refresh fails, run `uv run lahella login` again to re-authenticate.


## Configuration Reference

This is all reverse-engineered from the API (because who provides documentation?), so caveat emptor and bring your own debugger.

### Activity Fields

| Field | Required | Description |
|-------|----------|-------------|
| `title` | Yes | Activity name (multilingual: `{fi: "...", sv: "...", en: "..."}`) |
| `summary` | Yes | Brief description in HTML format |
| `description` | Yes | Detailed description in HTML format |
| `type` | Yes | Activity type: `hobby`, `support`, or `voluntary` |
| `required_locales` | Yes | Languages provided (e.g., `[fi, sv, en]`) |
| `categories` | Yes | Themes, formats, and locales (see below) |
| `demographics` | No | Target age groups and gender |
| `pricing` | Yes | `type`: `free` or `paid`, optional `info` text |
| `location` | Yes | Where the activity happens |
| `schedule` | Yes | When the activity happens |
| `registration` | No | How to register |
| `contacts` | No | Contact information |
| `image` | No | `path` to a JPEG, PNG or TIFF file (relative to the events file) and `alt` text. The tool adds `id` and `sha256`, and uploads the picture again when the file changes. |
| `channels` | No | Several places, see below; replaces `location` and `schedule` |
| `regions` | No | Where the activity is offered; defaults to the city of the address |
| `_key`, `_status` | | Written by the tool. `_status` is informational and never sent. |

The [schema](src/lahella_cli/schema.json) has the complete list. `lahella init` and
`lahella download` refer to it, so many editors offer completion.

### Valid Category Values

**Types**:

- `hobby` - Hobbies & leisure
- `support` - Support & assistance
- `voluntary` - Voluntary work


**Themes** (for hobby type):
- `ht_digi_teknologia` - Tech & gaming
- `ht_hyvinvointi` - Wellness & lifestyle
- `ht_kansainvalisyys` - International activities
- `ht_kulttuuri` - Culture & arts
- `ht_kadentaidot` - Crafts & handicrafts
- `ht_luonto` - Nature & animals
- `ht_maanpuolustus` - National defense
- `ht_pelastustoiminta` - Fire & rescue services
- `ht_urheilu` - Sports & exercise
- `ht_uskonnot` - Religion & spirituality
- `ht_vaikuttaminen` - Advocacy, democracy & human rights

**Formats** (for hobby type):
- `hm_esitykset` - Performances & shows
- `hm_harrastukset` - Hobbies & activities
- `hm_kohtaamispaikka` - Meeting places & community spaces
- `hm_kylatoiminta` - Village & neighborhood activities
- `hm_leirit` - Camps, trips & excursions
- `hm_nayttelyt` - Exhibitions
- `hm_oleskelu` - Recreation & leisure
- `hm_oppaat` - Guides & publications
- `hm_ryhmat` - Groups & clubs
- `hm_tilaisuudet` - Events & lectures

**Demographics:**
- Age groups: `ageGroup/range:18-29`, `ageGroup/range:30-64`, etc.
  - To specify "appropriate for everyone" I think you have to do 18-29, 30-64, 65-99 separately
    (because apparently "all ages" wasn't an option in the grand PTV design)
- Gender: `gender/gender` (any), `gender/male`, `gender/female`

**Languages:**
- `fi-FI` - Finnish
- `sv` - Swedish
- `en` - English
- `ar` - Arabic
- `ku` - Kurdish
- `so-SO` - Somali
- `uk-UA` - Ukrainian
- `ru-RU` - Russian
- `et-EE` - Estonian
- `fisl` - Finnish Sign Language

**Accessibility:**
- `ac_unknow` - Organiser does not guarantee accessibility
- `ac_wheelchair` - Wheelchair accessible
- `ac_rollator` - Rollator accessible
- `ac_inductionloop` - Induction loop available
- `ac_itoilet` - Accessible toilet available
- `ac_parking` - Parking available

**Channel type:**
- `place` - Physical location
- `online` - Online
- `phone` - By phone
- `www`, `email`

**Geography:**
Format: `city/COUNTRY/City`, `state/COUNTRY/State` where COUNTRY is FI
- `city/FI/Helsinki`
- `city/FI/Espoo`
- `state/FI/Uusimaa`
- `state/FI/Etelä-Savo`
- etc


### Schedule Format

**One-off event** ("tapahtuma" in the web interface):

```yaml
schedule:
  date: '2026-08-12'
  start_time: "17:30"
  end_time: "20:30"
  timezone: Europe/Helsinki
```

**Weekly recurring** ("säännöllinen toiminta"; needs `end_date` and at least
one `weekly` entry — an open-ended recurrence renders brokenly on the site,
so the tool refuses to build one):
```yaml
schedule:
  start_date: '2026-01-13'
  end_date: '2026-05-22'
  timezone: Europe/Helsinki
  period: P1W                 # optional; see below
  exclude: ['2026-02-17']     # optional; see below
  weekly:
    - weekday: 2      # Tuesday
      start_time: "18:00"
      end_time: "19:30"
    - weekday: 5      # Friday
      start_time: "18:00"
      end_time: "19:30"
```

Weekday numbers are 1-based where 1 is Monday. Dates are `YYYY-MM-DD`.

| Field | Default | Description |
|-------|---------|-------------|
| `period` | `P1W` | Recurrence interval as an ISO-8601 duration. `P1W` = every week, `P2W` = every other week, and so on. |
| `exclude` | (none) | A list of `YYYY-MM-DD` dates to drop from the recurrence — e.g. cancel a single session without touching the rest of the run. |

For example, to run a class on alternate weeks and skip one session in
February (`lahella validate` warns if there is no session to skip):

```yaml
schedule:
  start_date: '2026-01-13'
  end_date: '2026-05-24'
  period: P2W                 # every other week, starting from 13 January
  exclude: ['2026-02-24']     # ...but not this date
  weekly:
    - weekday: 2
      start_time: "18:00"
      end_time: "19:30"
```

Alternate weeks are counted in calendar weeks from the week of `start_date`, so
start with a week that has a session.

**Several places:** list them under `channels`, each with its own `location`,
`schedule` and, if needed, `registration`:

```yaml
channels:
  - location:
      type: place
      address: {street: Street A 1, postal_code: "00100", city: Helsinki, state: Uusimaa}
    schedule:
      start_date: '2026-01-13'
      end_date: '2026-05-22'
      weekly:
        - {weekday: 2, start_time: "18:00", end_time: "19:30"}
    registration:
      url: https://example.com/tuesdays
  - location:
      type: place
      address: {street: Street B 2, postal_code: "00200", city: Helsinki, state: Uusimaa}
    schedule:
      start_date: '2026-01-13'
      end_date: '2026-05-22'
      weekly:
        - {weekday: 5, start_time: "17:00", end_time: "18:30"}
```

The recurrence syntax is a bit confusing; when in doubt, create the activity on
the server first and then copy the working configuration into your YAML.

## Acknowledgments

Claude Code wrote most of the code.
Not without quite a bit of prompting and false starts, mind you.
