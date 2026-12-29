# Data dictionary — review tables

The review data around the submissions: the review logs downloaded from Avni's
approval workflow (`python3 Main.py logs`), and the photo labels written by
the review UI (`2-code/21-wrangling/21-12-avni/review_app.py`, run as
`python3 Main.py review`) into Box `12-avni/120-raw/labelling-app-reviews/`. Approving and
rejecting happen in the Avni app; the review UI only shows Avni's status.

They follow the [encoding contract](avni-tables.md#encoding-contract) of the
pipeline tables: ISO 8601 UTC datetimes with a trailing `Z`, India calendar
dates, empty cell for missing, `1` / `0` booleans, ids as strings.

---

## Cycles and review periods

Cycles follow **Avni's rolling schedule**: the next survey falls due 5 days
(`--cycle-days`) after the previous one was submitted, not on a fixed grid. All
dates are India calendar dates.

- **Cycles.** Cycle 1 is due on the pump's first survey due date
  (`pump_schedule.first_survey_due_date`). A cycle due on *D* accepts surveys up
  to *D* + 4. Its window opens with no lower bound for cycle 1 (an early first
  survey counts), the day after the previous cycle's submission date if that
  cycle was submitted, or on *D* itself if it was missed.
- **Which surveys belong to a cycle.** The earliest survey in the window fulfils
  the cycle on its date *S*. More surveys on the same date *S* are extra
  submissions in that cycle; a survey on a later date belongs to the next cycle
  and fills it early. Every completed survey lands in exactly one cycle.
- **Next due date.** *S* + 5 if the cycle was submitted (but never on or
  before *D*: a first survey 5 or more days early moves the next due date to
  *D* + 1 at the earliest); *D* + 5 if it was missed. A cycle whose window was still open on the pull date is in progress
  and is the pump's last. Cycles are listed while their due date is on or before
  the pull date, plus one more if a survey has already filled it early.
- **The cycle is the unit of review**: one row per pump per cycle in the
  submission log, however many surveys came in.
- **Timeliness**: `on_time` if the survey came in on or before the due date,
  `overdue` if after it (`days_late` = *S* − *D*), `missed` if nothing came in
  and the window closed before the pull date, `in_progress` if nothing has come
  in yet and the window was still open on the pull date.
- **Outside the cycles**: grievance and payment-issue forms on a pump.
- **Review periods.** Items are grouped into periods reviewed on the 13th and
  27th of each month (India time). A cycle belongs to the period its due date
  falls in, start inclusive: the period reviewed on the 13th covers due dates
  from the 27th of the previous month to the 12th; the one reviewed on the 27th
  covers the 13th to the 26th.
- **"Now" is the pull date** (`pump_schedule.as_of_date`), never the wall clock,
  so the same snapshot always gives the same cycles.

Items are keyed by `item_id`: `cycle:<subject_id>:<due date>` for a cycle, the
Avni `encounter_id` for an item outside the cycles. A re-pull in which a survey
was edited, back-dated or voided can move a cycle's due date, and with it its
`item_id`.

(The app used to record its own approve / reject decisions in
`review_log.csv` and `review_status.csv`. That was retired in favour of Avni's
approval workflow; old files are kept under `120-raw/labelling-app-reviews/archive/` (and Box `archive/123-reviews/`).)

---

## Review logs exported from Avni approvals

Reviewers approve and reject surveys in the Avni app. Every `Main.py tables`
run (api or raw) turns those decisions into the team's logs
(`avni_pipeline/review_logs.py`), and `Main.py box` publishes them with the
tables. `python3 Main.py logs [--village V ...]` rebuilds them alone from the
newest saved pull, without a token. Both read the clean tables plus the
`approval_statuses` list in the raw pull, and write
`123-clean/labelling-app-review_logs/<name>_<as-of YYYYMMDD>.csv`, which is derived data and
is rebuilt from Avni on each run. The files do not go in `120-raw/labelling-app-reviews/`.

| File | Grain | Notes |
|---|---|---|
| `submission_log_*.csv` | one row per pump per cycle | Same cycles as the review UI. The first 12 columns follow the team's "Submission Log" tab, minus `pump_ref`, which has no stable source. `review_status` is the current Avni status of the cycle's survey(s): `pending` / `approved` / `rejected`, blank if nothing was submitted, or `no_approval_record`. `review_date` is the India date of the decision. `reviewed_by` is the login that made it. |
| `followup_log_*.csv` | one row per issue | Columns follow the team's "Follow-up Log" tab. The issue types are: `No submission` (missed cycle, flagged the day after its window closed), `Incorrect submission` (survey currently Rejected), `Payment issue` / `Technical / login issue` / `Grievance` (forms submitted in Avni). The call columns are left blank and `Status` is `Open`. `issue_key` stays the same from one export to the next, so notes can be carried over. |
| `approval_log_*.csv` | one row per approval action | The full history, oldest first. `actioned_by` is the record's creator: the submitter for `pending`, the reviewer otherwise. |

## Image labels

Every photo in the review UI has a few label fields underneath it, chosen by
the form question the photo answers (`avni_pipeline/image_labels.py`,
`LABEL_CONFIG`):

| Photo question contains | Field | Values |
|---|---|---|
| (every photo) | `photo` | `clear`, `unclear`, `wrong_photo`, `reused` |
| "chlorine test" | `kit` | `aquasol` (Aquasol AE 409 colour strips), `chloroscope` (round wells), `other` |
| | `reading_ppm` | The shade printed on the kit picked. Aquasol: `0.05`, `0.1`, `0.2`, `0.4`, `0.7`, `1.0`, `2.0`, `3.0`, `4.0`, `5.0`. Chloroscope: `0.1`, `0.2`, `0.5`, `1.0`, `1.5`, `2.0`. Either kit: `below_scale`, `above_scale`, `off_colour`, `unreadable`. Offered only once `kit` is set; changing `kit` clears a reading the new kit cannot show. |
| "old chlorine tablets" | `pellets_visible` | `0`, `1-25`, `26-50`, `51-75`, `76-100` (percent of pellets visible) |
| | `shown_as` | `on_paper` (as the form asks), `in_cartridge`, `other` |
| "cartridge", "steps to add chlorine" | `tablet` | `visible_intact`, `visible_broken`, `none_visible`, `cant_tell` |
| | `view` | `from_above` (as asked), `other_angle` |
| "damaged or leaking" | `problem` | `leak`, `broken_part`, `rust`, `none_visible`, `cant_tell` |

The chlorine `reading_ppm` is the labeller's own reading of the photo, which
can be compared with the operator's self-reported reading in the same survey.

### `120-raw/labelling-app-reviews/image_labels.csv`

**Grain: one row per field set or cleared on a photo.** Append-only. The
current value of a field is its latest row; an empty `value` clears it.

| Column | Meaning |
|---|---|
| `event_id`, `recorded_at` | Unique id and UTC time of the change. |
| `media_file` | The photo, `<uuid>.<ext>`. Stable across pulls (it is the S3 key). |
| `field` | The field id (table above). |
| `value` | The option's value, or empty when the field is cleared. |
| `labelled_by` | Name typed in the page header. Not authenticated. |
| `question` | The form question the photo answers. |
| `encounter_id`, `subject_id`, `subject_name`, `village`, `completed_date`, `submitted_by` | The submission the photo came from, copied in at labelling time. |

### Current labels (download / export)

"Download labels CSV" in the app, and the `Image labels` tab of a Sheets
export, give **one row per labelled photo**: the context columns above, then
`labelled_by` / `labelled_at` of the photo's latest change, then one column per
field id. A field that does not apply to the photo is blank.

### Changing the fields

Put `label_options.json` in the reviews folder, in the shape of
`LABEL_CONFIG`: a `common` list of fields shown on every photo, and a
`by_question` list of `{"match": [...], "fields": [...]}`. Each field is
`{"id", "label", "options": [{"value", "label"}], "depends_on"?}`, and an
option of a dependent field may carry `"when": [values of the field it depends
on]`. Changing the fields never rewrites the log. A value that is no longer
offered is kept, and the page flags it.

## Google Sheets export

The review UI's "Export to Google Sheets" button and `python3 Main.py sheets`
both write one new spreadsheet per export, named with its UTC time, into a
folder in the signed-in person's My Drive. The default folder is
`My Drive/POIncentives/Review exports`. Change it with `GOOGLE_DRIVE_FOLDER`,
the field in the page header, or `--folder`. The spreadsheet has one tab per
table:

| Tab | Source |
|---|---|
| `Submission log <date>`, `Follow-up log <date>`, `Approval log <date>` | the newest set in `labelling-app-review_logs/` (`Main.py logs`) |
| `Image labels` | the current labels, one row per photo (see above) |

The export signs in through Google's consent screen in the browser and asks
only for the `drive.file` scope. That scope lets the app see the files and
folders it created, and nothing else in the person's Drive. The token is held
in memory and is never written to disk. Cells are written as plain text, so
answers that start with `=` don't become formulas. Setup (an OAuth client in
`.env`) is described in `avni_pipeline/gdrive.py`.

**The export copies real field data out of Box** into the signed-in person's
Google Drive, including village names, PO logins, free text and photo labels.
Export only to Drive folders the study is allowed to use, and share the
spreadsheet the way you would share the Box folder.
