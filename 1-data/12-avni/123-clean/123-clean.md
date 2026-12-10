# 123-clean

The derived outputs: tidy CSV tables, their documentation, the HTML report and
the review logs. **Rewritten on every run.** The field photos the report shows
are not here; they are in `120-raw/media/` (see `120-raw/120-raw.md`).

On Box this folder is shared: a colleague's R pipeline writes its own
`*_clean.rds` files beside our CSVs. Those are not ours; this repo never reads,
writes or deletes them, and our CSV names do not collide with them.

Everything here is produced from a snapshot in `120-raw/` by code, so it is
reproducible and disposable. The `labelling-app-manifest.json` written alongside the tables
records which pull and which options produced this particular build. Nothing
here is ever hand-edited: if a value is wrong, the fix is in the code.

## Table inventory

Grains only — this file documents shape, never values. Column-level
documentation lives in `4-documentation/41-data-dictionaries/`.

| File | Grain |
|---|---|
| `labelling-app-subjects.csv` | one row per pump |
| `labelling-app-encounters.csv` | one row per encounter |
| `labelling-app-fact_self_report_survey.csv` | one row per self-report survey encounter |
| `labelling-app-fact_grievance.csv` | one row per grievance encounter |
| `labelling-app-fact_payment_rate.csv` | one row per payment rate encounter |
| `labelling-app-fact_payment_issue.csv` | one row per "Raise payment Issue" encounter |
| `labelling-app-observations_long.csv` | one row per (encounter, concept) — the tidy EAV backbone |
| `labelling-app-operators.csv` | one row per submitting user, derived from encounter audit fields |
| `labelling-app-report.html` | the interactive report; photo links point at `../120-raw/media/<file>` |
| `labelling-app-review_logs/` | `submission_log_<date>.csv` (one row per pump cycle), `followup_log_<date>.csv` (one row per issue), `approval_log_<date>.csv` (one row per Avni approval action); written by `Main.py logs`, not by the table build |

`labelling-app-encounters_wide.csv` is written only when the pipeline is run with
`--big-table`: one row per encounter with every fact table joined on. It is a
convenience denormalisation, never a source of truth.

The `fact_*` tables are the form-specific facts, one per study form, keyed back
to `labelling-app-encounters.csv`. `labelling-app-observations_long.csv` is the same information in atomic
form and is the fallback when a concept has no column of its own.

Voided records are written to a `labelling-app-voided/` subdirectory rather than dropped, so
"it disappeared" is always answerable.

## Encoding rules

The same rules apply to every table, and they are recorded in
`labelling-app-manifest.json` so a reader never has to guess:

- **Booleans** are `1` / `0`, never `TRUE`/`FALSE`, never `yes`/`no`.
- **Missing** is an empty cell. Not `NA`, not `NULL`, not `-99`, not `0`.
- **Datetimes** are ISO 8601 in **UTC**, with the `Z` suffix. Dates are plain
  ISO 8601.
- **Multi-valued answers** are pipe-joined in a single cell (`a|b|c`).
- **Ids are always strings**, never numbers. They are UUIDs; anything that
  reads them as numeric will corrupt them.

## The HTML report is a data file

`labelling-app-report.html` is **not** a summary or a rendered artifact. It embeds the entire
dataset as inline JSON so that the viewer works offline — real village names,
operator usernames, free-text grievances, photo references. It is data with a
user interface attached.

Treat it exactly as you would treat the CSVs: never commit it, never attach it
to an issue, never share the file outside the project's Box folder. `*.html` is
denied globally in `.gitignore` for this reason alone. See
`AGENTS.md > Data privacy`.

## Box path

```
<AVNI_BOX_ROOT>/123-clean/
```

`Main.py box` publishes this directory there, overwriting the previous build of
our files. That is safe precisely because it is reproducible — unlike
`120-raw/`, which is append-only. It publishes only the kinds of file this
pipeline writes (`.csv`, `.html`, `.json`, `.md`), never this sidecar, never a
local `archive/`, never deletes, and refuses any `*.rds`.

`archive/` here holds older local builds, set aside by hand. It is never
published.
