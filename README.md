# i-h2o POIncentives — Avni app backend

The data backend for the **i-h2o POIncentives** study. It pulls pump-operator
records out of the [Avni](https://avniproject.org) field-data-collection
platform, transforms them into tidy, analysis-ready CSV tables, renders a
self-contained interactive HTML report, downloads the field photos, and
publishes the result to Box.

Everything here is code and documentation. **No study data lives in this
repository** — see [Where the data lives](#where-the-data-lives).

## Repository map

```
Main.py                  entry point: wraps the scripts in 2-code/
1-data/12-avni/          local landing area for a pull (git-ignored, empty here)
2-code/20-programs/      avni_auth.py (the API client) + avni_pipeline/ (the library)
2-code/21-wrangling/     21-12-avni/: avni_to_tables.py, fetch_media.py, sync_box.py, review_app.py,
                         export_review_logs.py, export_to_sheets.py
3-output/31-notebooks/   analysis notebooks
4-documentation/         data-source reference, data dictionaries, design docs
```

## Quick start

```bash
# 1. credentials: copy .env.example to .env and fill it in, or export directly
export AVNI_SERVER="https://app.avniproject.org"
export AVNI_AUTH_TOKEN="<cognito id token>"

# 2. pull -> CSV tables, HTML report and the review logs (from the Avni
#    approvals) in 1-data/12-avni/123-clean/; the raw pull, approvals
#    included, is kept as 1-data/12-avni/120-raw/labelling-app-pull_<UTC>.json
python3 Main.py tables --subject-type Pump

# 3. download the field photos into 1-data/12-avni/120-raw/media/ and repoint
#    the report at them
python3 Main.py media

# 4. publish to Box: tables, report, review logs, the raw pull and new photos
#    (always --dry-run first)
python3 Main.py box --dry-run
python3 Main.py box
```

## Reviewing submissions and labelling photos

Approving and rejecting happen **in the Avni app**. Every `Main.py tables` run
pulls those decisions and turns them into the team's submission, follow-up and
approval logs in `123-clean/labelling-app-review_logs/`, which `Main.py box`
publishes with the tables. To rebuild the logs alone from the newest saved pull
(no token needed), or for some villages only:

```bash
python3 Main.py logs [--village "Village A"]     # -> 123-clean/labelling-app-review_logs/
```

To look through submissions and label their field photos:

```bash
python3 Main.py review --village "Village A" --village "Village B"
```

Opens a local page (127.0.0.1 only) for one review period at a time (periods
end on the 13th and 27th of each month, India time). Each pump follows Avni's
rolling 5-day schedule; every cycle shows its survey (on time or overdue) or a
missed slot, with Avni's approval status read-only. Each photo gets label
fields that fit what it shows: the test kit and its ppm reading for a chlorine
test, the share of pellets visible for the old tablets, and so on. Labels are
appended to `12-avni/120-raw/labelling-app-reviews/image_labels.csv` on Box; the photos are
served from `12-avni/120-raw/media/` and the tables read from `12-avni/123-clean/`. "Download labels
CSV" gives one row per photo. See
[`review-tables.md`](4-documentation/41-data-dictionaries/review-tables.md).

The pipeline is plain Python 3 (standard library only) except for **boto3**,
which is needed only for programmatic Cognito login:

```bash
pip install boto3
```

`avni_to_tables.py` takes three sources: `api` (live pull, needs credentials),
`raw` (replay a saved `labelling-app-pull_<UTC>.json` snapshot) and `csv` (re-render the report from
tables already on disk). Only `api` needs credentials, so most reruns do not.

**If you get an HTTP 500 from the API, it is almost certainly the token, not your
request** — Avni wants the Cognito *id* token, not the access token. That, and
the rest of the auth flow, is in the
[Avni API reference](4-documentation/40-data-sources/avni-api.md).

## Where the data lives

In **Box**, not here. Access requires membership of the study's Box folder —
ask the study lead.

| Box folder | What is in it | Rule |
|---|---|---|
| `12-avni/120-raw/` | Raw API snapshots, `labelling-app-pull_<UTC>.json` | **Append-only.** A pull can never be reproduced, so a snapshot is evidence and is never overwritten. |
| `12-avni/120-raw/media/` | The field photos, `<uuid>.jpg`, and `_media_manifest.csv` | **Add-only.** Shared with the R pipeline; a photo already there is never replaced or deleted. |
| `12-avni/120-raw/labelling-app-reviews/` | `image_labels.csv`, optional `label_options.json` | **Append-only log.** Photo labels from the review UI; human input, never regenerated. |
| `12-avni/123-clean/` | The CSV tables, `labelling-app-data_dictionary.csv`, `labelling-app-manifest.json`, `labelling-app-quality_report.md`, `labelling-app-report.html`, `labelling-app-voided/`, `labelling-app-review_logs/` | **Overwritten every run.** Everything we write in it is derived from a snapshot by code. |
| `12-avni/archive/` | Retired folders (the old `121-clean/`, `122-fixtures/`, `123-reviews/`) | Left alone. |

**A colleague's R pipeline shares this folder.** `120-raw/avni_raw.json`,
`122-tidy/`, `124-constructed/` and the `*.rds` files in `123-clean/` are its
outputs, not this repository's: nothing here reads them, and `Main.py box`
never writes, overwrites or deletes them. Our snapshots are always
`labelling-app-pull_<UTC>.json`; `avni_raw.json` is never picked up as one unless passed
explicitly with `--raw`.

### Publishing when several people push to Box

- **Every pull is a full snapshot.** By default a pull asks Avni for everything
  modified since 1900, so the latest pull is a complete copy of Avni as it is
  now. Nothing is merged with earlier pulls.
- **Publishing replaces files by name and never deletes.** Tables, the report
  and the manifest in `123-clean/` are replaced, and new photos are added to
  `120-raw/media/` (existing ones are left alone). Only the kinds of file this
  pipeline writes are published (`.csv`, `.html`, `.json`, `.md`); `*.rds` and
  `avni_raw.json` are refused outright, and a local `archive/` is never
  copied. Files the pipeline did not write (or no longer writes) stay on Box
  untouched, possibly out of date.
- **The newest pull should win.** Before publishing, check that your build is
  newer than what is on Box: compare `generated_at` and the pull name in
  `123-clean/labelling-app-manifest.json`. Publishing an older local build replaces newer
  tables.
- **Never publish a `--since` pull.** It holds only the records changed since
  that date, so its tables are partial and would replace complete ones.
- **One publisher at a time.** Box keeps whichever copy of each file arrives
  last, so two people publishing at once can leave `123-clean/` with files from
  two different runs.
- **Clean tables mirror Avni as it is now.** Anything deleted or purged in Avni
  disappears from `123-clean/` at the next publish. Voided records are still
  sent by the API, and they go to `labelling-app-voided/`. The only lasting record of
  anything removed is the raw history in `120-raw/`, and photos already in
  `120-raw/media/`, which are never deleted. Before publishing after a suspected purge,
  compare the record ids in the new pull against the previous one in
  `120-raw/`.

`1-data/12-avni/` mirrors that layout locally and is git-ignored. Nothing under
it, and no `.env`, should ever be committed: the tables carry operator usernames
and pump locations, and the field photos are study data.

The folder names live in one place, `2-code/20-programs/avni_pipeline/layout.py`
(`AVNI_BOX_ROOT` sets the Box root). `Main.py box` (`sync_box.py`) publishes
the local mirror to Box: tables to `123-clean/`, the snapshot the tables were
built from to `120-raw/`, new photos to `120-raw/media/`. `labelling-app-report.html` links
to its photos as `../120-raw/media/<file>`, which works on Box and locally
alike.

## Documentation

| Document | What it covers |
|---|---|
| [`4-documentation/40-data-sources/avni-api.md`](4-documentation/40-data-sources/avni-api.md) | **Start here.** The Avni API: access, the Cognito auth flow and the 500 trap, environment variables, the data model and join keys, every endpoint, pagination, the entity field reference, media handling, debugging history and gotchas. |
| [`4-documentation/41-data-dictionaries/avni-tables.md`](4-documentation/41-data-dictionaries/avni-tables.md) | The eight output tables: grain, columns, dtypes, and the encoding contract. |
| [`4-documentation/41-data-dictionaries/review-tables.md`](4-documentation/41-data-dictionaries/review-tables.md) | The Avni review logs and the photo-label CSV. |
| [`4-documentation/42-design/pipeline-build-spec.md`](4-documentation/42-design/pipeline-build-spec.md) | The original build spec. **Historical** — parts of it were never built. |
| [`AGENTS.md`](AGENTS.md) | Conventions for coding agents working in this repo. |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | How to set up, run and contribute. |

The authoritative, run-specific data dictionary is `labelling-app-data_dictionary.csv` in Box
`12-avni/123-clean/`; it holds example values from live rows, which is why it is
not published here.

## Conventions

This repo follows the DIL folder convention: numbered top-level folders
(`1-data`, `2-code`, `3-output`, `4-documentation`) with numbered subfolders, so
a path tells you what a file is for. Raw inputs are never edited in place;
everything downstream is regenerated from them by code.

## Contact

Maintained by the [Development Innovation Lab](https://bfi.uchicago.edu/land/development-innovation-lab/).
Data access, Avni accounts and Box membership are handled by the study team, not
through this repository.
