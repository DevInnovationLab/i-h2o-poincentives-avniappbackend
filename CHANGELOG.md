# Changelog

What changed in this pipeline, newest first, and what anyone downstream of it
(the R pipeline, the review team, the BlueDrop sheet) has to do about it.

Add an entry in the same commit as the change. Never put data in here: no village
names, logins, free text or tokens (see `AGENTS.md > Data privacy`).

---

## 2026-12-28: `Main.py tables` keeps the pull and builds the review logs

- A live `Main.py tables` run now always saves its raw pull, Avni approvals
  included, as `120-raw/labelling-app-pull_<UTC>.json` next to `--out`. It never
  overwrites an existing file. `--save-raw PATH` still picks another path, and
  `--no-save-raw` turns saving off.
- Every `tables` run (api or raw) also builds the review logs from the pull's
  approvals into `123-clean/labelling-app-review_logs/`, the same output as
  `Main.py logs`. `--no-logs` skips this step. If it fails, it warns without
  stopping the run.
- So `tables` → `box` now publishes the approvals (the pull and the logs) with
  the tables. `Main.py logs` remains for rebuilding the logs alone, without a
  token.

---

## 2026-12-08: new Box layout, `labelling-app-` prefix, photo labels

Branch `add-review-app-and-pump-schedule`.

### Box layout (breaking: paths)

The Box `12-avni/` folder was reorganised and is now shared with a colleague's R
pipeline. This repo follows the new layout:

| Before | Now |
|---|---|
| `121-clean/` (tables, report, photos) | `123-clean/` (tables, report, review logs), beside the R pipeline's `*.rds` |
| `121-clean/media/` | `120-raw/media/` (shared, add-only) |
| `123-reviews/` | `120-raw/labelling-app-reviews/` (photo labels) |
| `122-fixtures/` | `archive/122-fixtures/` |

- All folder names now live in `2-code/20-programs/avni_pipeline/layout.py`.
- The R pipeline's files are `120-raw/avni_raw.json`, `122-tidy/`,
  `124-constructed/` and `123-clean/*.rds`. This repo never reads, writes or
  deletes them. `Main.py box` refuses to write `*.rds` or `avni_raw.json` and
  never deletes anything on Box.
- `Main.py box` no longer needs `--dir`. `--raw-subdir` and `--clean-subdir`
  are gone. `Main.py tables` / `Main.py media`: `--media-subdir` is now
  `--media`.

### `labelling-app-` prefix (breaking: file names)

Every file and folder this repo writes directly into a shared Box folder now
starts with `labelling-app-`, so ours can be told from the R pipeline's at a
glance:

| Before | Now |
|---|---|
| `120-raw/pull_<UTC>.json` | `120-raw/labelling-app-pull_<UTC>.json` |
| `123-clean/<table>.csv` (e.g. `encounters.csv`) | `123-clean/labelling-app-<table>.csv` |
| `123-clean/report.html` | `123-clean/labelling-app-report.html` |
| `123-clean/_manifest.json` | `123-clean/labelling-app-manifest.json` |
| `123-clean/_quality_report.md` | `123-clean/labelling-app-quality_report.md` |
| `123-clean/data_dictionary.csv` | `123-clean/labelling-app-data_dictionary.csv` |
| `123-clean/_voided/` | `123-clean/labelling-app-voided/` (files inside prefixed too) |
| `123-clean/review_logs/` | `123-clean/labelling-app-review_logs/` (files inside unchanged) |
| `120-raw/reviews/` | `120-raw/labelling-app-reviews/` (files inside unchanged) |

- Unchanged: the photos (`120-raw/media/<uuid>.jpg`) and
  `120-raw/media/_media_manifest.csv`, which the R pipeline shares.
- Table *ids* (`emit_csv.ANALYSIS_TABLES`, the `table` column of the data
  dictionary) are unchanged; only file names carry the prefix, via
  `layout.table_file()`.
- `Main.py box` publishes into `123-clean/` only names that start with the
  prefix. An unprefixed `pull_<UTC>.json` passed with `--raw` is archived on
  Box under the prefixed name.
- **To migrate a local mirror:** rename `120-raw/pull_*.json` to
  `labelling-app-pull_*.json`, rename `120-raw/reviews/` to
  `120-raw/labelling-app-reviews/`, then run `Main.py tables --source raw`,
  `Main.py media` and `Main.py logs`. The old unprefixed outputs in
  `123-clean/` can be deleted.

### Review app: labelling only

- **Removed:** approving / rejecting submissions in the app (`/api/review`,
  `review_log.csv`, `review_status.csv`). Reviewers approve and reject in Avni.
  The app shows Avni's status read-only, and `Main.py logs` downloads the
  decisions. Old files are kept under the reviews folder's `archive/`.
- **Photo labels depend on the photo.** The fields shown under each photo
  follow the form question it answers (`image_labels.LABEL_CONFIG`). Every
  photo gets a `photo` check. Chlorine-test photos get the kit and the ppm shade
  printed on that kit. Old-tablet photos get the percent of pellets visible.
  Cartridge, add-chlorine and damage photos have their own fields. Values are
  listed in `4-documentation/41-data-dictionaries/review-tables.md`.
- The label log, `labelling-app-reviews/image_labels.csv`, is append-only, one
  row per field set or cleared. "Download labels CSV" and the Sheets export give
  one row per photo, one column per field.
- New filters: Avni status and photo labelling progress.

### BlueDrop sheet

- The villages on the sheet come from a shared list,
  `120-raw/labelling-app-reviews/bluedrop_villages.txt` (on Box when mounted).
  It is data, never in the repo. The first run seeds it from the team
  template. `make_bluedrop.py --list / --add / --add-file / --remove` manage it.
  Names are matched to Avni's spelling, and unknown names are refused unless
  `--allow-unknown` is given.

### Tables

- Rewording of the self-report survey form handled: 13 newly seen questions
  mapped, so the pull builds with no unmapped-concept warnings.
- New table `fact_payment_issue` (payment-issue forms). New survey columns:
  `can_refill_today`, `no_refill_reasons_raw`, `can_run_pump_today`,
  `old_tablets_photo_url`, `nrr_old_tablets_not_dissolved`. `operators` gained
  `n_payment_issues`.
- The manifest records `source.as_of_at` / `as_of_source` (falls back to
  `last_merged_at` for merged pulls). A pull with no `approval_statuses` now
  gives a note instead of an error.

### Data notes (for the field team, not code)

- The reworded "Number of tablets added" question is 1 on every answer so far,
  against about 10 for the old wording. The two are merged into one column.
  Worth checking they count the same thing.
- The form version does not tell the two survey layouts apart.
