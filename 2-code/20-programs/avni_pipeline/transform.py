#!/usr/bin/env python3
"""
transform.py
------------
Raw Avni records (from pull.py: a live pull or a replayed snapshot) -> the tidy,
regression-ready table set: dimensions, per-type fact tables, the long
observation backbone, a complete data dictionary and a data-quality summary.

Design rules baked in here:
  * Voided records are tombstones -- excluded from the analysis tables but kept
    in ``*_voided`` tables with a ``voided`` column, so nothing vanishes.
  * Planned (scheduled-but-not-done) encounters stay in the encounters spine and
    are excluded from the fact tables unless ``include_planned=True``.
  * Nothing is silently dropped: an unmapped concept still lands in
    observations_long (with an empty ``concept_column``) and is counted in QC.
  * Values stay TYPED here (float/int/bool/date/datetime/list/str/None);
    emit_csv.py owns the encoding rules (booleans as 0/1, empty cell = NA, ...).
  * Column order is declared, not derived, so re-runs are byte-stable.

USAGE
-----
    from avni_pipeline import transform

    tables = transform.build_tables(raw, tz="Asia/Kolkata")
    tables["fact_self_report_survey"].rows
    tables.quality["unmapped_concepts"]
"""

import datetime
import statistics

from . import concepts

SURVEY = concepts.SURVEY
GRIEVANCE = concepts.GRIEVANCE
PAYMENT = concepts.PAYMENT
PAYMENT_ISSUE = concepts.PAYMENT_ISSUE

CHLORINE_PLAUSIBLE_MAX = 5.0      # mg/L; outside [0, 5] is a data-entry flag, not a filter
RUNTIME_PLAUSIBLE_MAX = 20.0      # hours/day


# --------------------------------------------------------------------------- #
# Containers
# --------------------------------------------------------------------------- #

class Table:
    """One output table: a declared column order plus a list of row dicts."""

    def __init__(self, name, columns, rows=None, grain=""):
        self.name = name
        self.columns = list(columns)
        self.rows = list(rows or [])
        self.grain = grain

    def __len__(self):
        return len(self.rows)

    def add(self, row):
        self.rows.append(row)

    def column_values(self, column):
        return [r.get(column) for r in self.rows]

    def __repr__(self):
        return f"<Table {self.name} {len(self.rows)}x{len(self.columns)}>"


class TableSet:
    """Every table of one run, plus the data dictionary, manifest meta and QC."""

    def __init__(self, meta=None):
        self.tables = {}
        self.dictionary = []          # rows: table, column, dtype, unit, source_concept, ...
        self.meta = dict(meta or {})
        self.quality = {}

    def __getitem__(self, name):
        return self.tables[name]

    def __contains__(self, name):
        return name in self.tables

    def add(self, table, dictionary_specs=None):
        self.tables[table.name] = table
        for spec in (dictionary_specs or []):
            entry = dict(spec)
            entry["table"] = table.name
            entry["example"] = _example_value(table, entry["column"])
            self.dictionary.append(entry)
        return table

    def names(self):
        return list(self.tables)

    def row_counts(self):
        return {name: len(t.rows) for name, t in self.tables.items()}


def C(column, dtype, unit="", source_concept="", description=""):
    """One data-dictionary entry (also the declaration of a column's order)."""
    return {"column": column, "dtype": dtype, "unit": unit,
            "source_concept": source_concept, "description": description}


def cols(specs):
    return [s["column"] for s in specs]


def _example_value(table, column):
    for row in table.rows:
        v = row.get(column)
        if v not in (None, "", [], {}):
            return _short(v)
    return ""


def _short(value, limit=48):
    if isinstance(value, list):
        value = "|".join(str(v) for v in value)
    text = str(value)
    return text if len(text) <= limit else text[:limit - 1] + "…"


# --------------------------------------------------------------------------- #
# Time helpers
# --------------------------------------------------------------------------- #

def resolve_tz(name):
    """Return (tzinfo, warning). Falls back to a fixed offset if tzdata is absent."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name), ""
    except Exception as err:                                   # pragma: no cover
        if name in ("Asia/Kolkata", "Asia/Calcutta"):
            tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "IST")
            return tz, f"zoneinfo unavailable ({err}); used fixed +05:30 for {name}"
        return datetime.timezone.utc, f"zoneinfo unavailable ({err}); used UTC for {name}"


def _days_between(later, earlier):
    if not later or not earlier:
        return None
    days = round((later - earlier).total_seconds() / 86400.0, 3)
    return 0.0 if days == 0 else days      # avoid a '-0' cell in the CSV


# --------------------------------------------------------------------------- #
# Column declarations (these ARE the data dictionary)
# --------------------------------------------------------------------------- #

SUBJECT_COLUMNS = [
    C("subject_id", "string(uuid)", "", "Subject.ID", "Primary key of the subject (pump)."),
    C("subject_external_id", "string", "", "Subject.External ID", "Client-side id, often blank."),
    C("subject_name", "string", "", "observations.First name", "Pump label as registered."),
    C("subject_type", "factor", "", "Subject.Subject type", "Pump / PaymentRateChart."),
    C("village", "factor", "", "location.Village", "Address level 1."),
    C("gram_panchayat", "factor", "", "location.Gram Panchayat", "Address level 2."),
    C("block", "factor", "", "location.Block", "Address level 3."),
    C("district", "factor", "", "location.District", "Address level 4."),
    C("state", "factor", "", "location.State", "Address level 5."),
    C("address_raw", "string", "", "location{}", "Full hierarchy, pipe-joined (keeps non-standard levels)."),
    C("registration_date", "date", "local", "Subject.Registration date",
      "Local calendar date the pump was registered (see manifest.timezone)."),
    C("subj_created_at", "datetime", "UTC", "audit.Created at", "Subject creation timestamp."),
    C("subj_last_modified_at", "datetime", "UTC", "audit.Last modified at", "Subject last-modified timestamp."),
    C("subj_created_by", "factor", "", "audit.Created by", "User who registered the pump."),
    C("n_encounters", "int", "count", "derived", "Encounters attributed to this subject (all statuses)."),
    C("n_completed", "int", "count", "derived", "Completed encounters for this subject."),
    C("first_completed_at", "datetime", "UTC", "derived", "Earliest completed encounter."),
    C("last_completed_at", "datetime", "UTC", "derived", "Latest completed encounter."),
    C("distinct_operators", "int", "count", "derived",
      "Distinct submitted_by users (audit.Last modified by) on this subject's encounters."),
    C("voided", "bool01", "", "Subject.Voided", "1 = tombstone; voided subjects are in subjects_voided."),
]

ENCOUNTER_COLUMNS = [
    C("encounter_id", "string(uuid)", "", "Encounter.ID", "Primary key of the encounter."),
    C("subject_id", "string(uuid)", "", "derived (client-side join)", "FK to subjects.subject_id."),
    C("subject_name", "string", "", "derived", "Denormalised pump label."),
    C("subject_type", "factor", "", "Subject.Subject type", "Pump / PaymentRateChart."),
    C("encounter_type", "factor", "", "Encounter.Encounter type", "Form name, e.g. Self-report Survey."),
    C("encounter_category", "factor", "", "derived", "general | program."),
    C("form_version", "factor", "", "derived", "v1 / v2 for the two survey forms; blank otherwise."),
    C("fact_table", "factor", "", "derived", "Which fact table this encounter feeds (blank = unmapped type)."),
    C("status", "factor", "", "derived", "completed | planned | cancelled."),
    C("scheduled_date", "date", "local", "Encounter.Earliest scheduled date",
      "Local calendar date the visit window opens (Avni sends local midnight as UTC)."),
    C("max_scheduled_date", "date", "local", "Encounter.Max scheduled date",
      "Local calendar date the visit becomes overdue (end of the visit window)."),
    C("completed_at", "datetime", "UTC", "Encounter.Encounter date time", "Submission timestamp."),
    C("completed_date", "date", "local", "derived", "Local calendar date of completed_at (see manifest.timezone)."),
    C("completed_year", "int", "local", "derived", "Local year of completion."),
    C("completed_month", "int", "local", "derived", "Local month 1-12."),
    C("completed_iso_week", "int", "local", "derived", "Local ISO week 1-53."),
    C("completed_day_of_week", "int", "local", "derived", "Local ISO weekday, 1=Mon .. 7=Sun."),
    C("completed_hour", "int", "local", "derived", "Local hour of day 0-23."),
    C("cancelled_at", "datetime", "UTC", "Encounter.Cancel date time", "Cancellation timestamp."),
    C("submission_lag_days", "float", "days", "derived",
      "completed_at - Earliest scheduled date timestamp; negative = early."),
    C("is_on_time", "bool01", "", "derived",
      "1 if completed_at <= Max scheduled date timestamp + grace days "
      "(Earliest scheduled date when Max is missing)."),
    C("submitted_by", "factor", "", "first approval record's Created by, else audit.Last modified by, else audit.Created by",
      "User who submitted this encounter."),
    C("created_by", "factor", "", "audit.Created by",
      "User who created the record; for a scheduled visit this is whoever submitted the "
      "previous visit or registered the pump, not the submitter."),
    C("last_modified_by", "factor", "", "audit.Last modified by", "User who last edited."),
    C("created_at", "datetime", "UTC", "audit.Created at", "Record creation timestamp."),
    C("last_modified_at", "datetime", "UTC", "audit.Last modified at", "Record last-modified timestamp."),
    C("program", "factor", "", "ProgramEncounter.Program", "Program name; blank for general encounters."),
    C("enrolment_id", "string(uuid)", "", "ProgramEncounter.Enrolment ID", "FK to the enrolment; blank for general."),
    C("n_observations", "int", "count", "derived", "Number of answered concepts on this encounter."),
    C("attribution", "factor", "", "derived", "How the subject link was made (subject-id | subject-doc-fallback | ...)."),
    C("voided", "bool01", "", "Encounter.Voided", "1 = tombstone; voided rows are in encounters_voided."),
]

FACT_KEY_COLUMNS = [
    C("encounter_id", "string(uuid)", "", "Encounter.ID", "PK; FK to encounters.encounter_id."),
    C("subject_id", "string(uuid)", "", "derived (client-side join)", "FK to subjects.subject_id."),
    C("subject_name", "string", "", "derived", "Denormalised pump label."),
    C("village", "factor", "", "location.Village", "Denormalised for grouping."),
    C("district", "factor", "", "location.District", "Denormalised for grouping."),
    C("state", "factor", "", "location.State", "Denormalised for grouping."),
    C("submitted_by", "factor", "", "first approval record's Created by, else audit.Last modified by, else audit.Created by",
      "Operator username who submitted."),
    C("completed_at", "datetime", "UTC", "Encounter.Encounter date time", "Submission timestamp."),
    C("completed_date", "date", "local", "derived", "Local calendar date of submission."),
]

SURVEY_COLUMNS = FACT_KEY_COLUMNS + [
    C("form_version", "factor", "", "derived", "v1 = Self-report Survey, v2 = Self-report survey (v2)."),
    C("chlorine_residual_mg_l", "float", "mg/L", "What is the chlorine reading?",
      "Free chlorine residual from the colour strip."),
    C("tablets_refilled_count", "int", "tablets",
      "How many tablets are you adding? / Number of tablets added "
      "(also How many tablets did you refill? / Number of tablets refilled)",
      "Tablets added; the v1 and v2 wordings coalesced."),
    C("tablets_refilled_source", "factor", "", "derived", "Which wording supplied the value: v1 | v2 | both."),
    C("can_refill_today", "bool01", "",
      "Will you be able to fill the chlorine device with new chlorine tablets today?",
      "Yes/No refill gate (newer form layout); empty where not asked."),
    C("no_refill_reasons_raw", "string", "", "Reasons for not refilling chlorine tablet",
      "Selected reasons for not refilling, pipe-joined (one-hot nrr_* columns follow at the end)."),
    C("ilc_damaged_parts_count", "int", "parts", "How many parts of the ILC device are damaged or leaking?",
      "Damaged/leaking parts on the in-line chlorinator."),
    C("device_has_damage", "bool01", "",
      "Are any parts of the ILC device damaged or leaking? (also: Are there any parts of the "
      "chlorine device which are damaged or leaking?)",
      "Yes/No damage gate; empty where the form asks the parts count instead (use ilc_any_damage)."),
    C("ilc_any_damage", "bool01", "", "derived", "1 if ilc_damaged_parts_count > 0 or device_has_damage is true."),
    C("can_run_pump_today", "bool01", "", "Will you be able to run the pump today?",
      "Yes/No pump gate (newer form layout); empty where not asked."),
    C("pump_on_time_local", "time", "HH:MM local", "This week, what time did you normally turn on the water pump?",
      "Typical pump start time (operator-reported local clock)."),
    C("pump_on_minutes", "int", "minutes", "derived", "pump_on_time_local as minutes since local midnight."),
    C("pump_off_time_local", "time", "HH:MM local", "This week, what time did you normally turn off the water pump?",
      "Typical pump stop time."),
    C("pump_off_minutes", "int", "minutes", "derived", "pump_off_time_local as minutes since local midnight."),
    C("pump_runtime_hours", "float", "hours", "derived", "off - on, wrapping past midnight (+24h if negative)."),
    C("last_cartridge_refill_at", "datetime", "UTC", "When did you last refill the cartridge? (...)",
      "Operator-entered last cartridge refill."),
    C("days_since_last_refill", "float", "days", "derived", "completed_at - last_cartridge_refill_at."),
    C("cartridge_photo_url", "string(url)", "URL",
      "Please follow these steps: 1. Take out the cartridge ... (also: Please open the lid ... cartridge ...)",
      "Private S3 URL; needs auth to open (see README media notes)."),
    C("old_tablets_photo_url", "string(url)", "URL",
      "Please follow these steps: 1. Open the device 2. Remove the old chlorine tablets ...",
      "Photo of the old tablets on paper (older form layout). Private S3 URL."),
    C("water_sample_photo_url", "string(url)", "URL",
      "Chlorine Test Instructions (also: Please upload a picture of the water sample ...)",
      "Chlorine-test photo. Private S3 URL."),
    C("new_tablets_photo_url", "string(url)", "URL",
      "Steps to add chlorine tablets (also: Please refill new tablets in the cartridge ...)",
      "Photo of the newly added tablets; asked only when tablets were added. Private S3 URL."),
    C("damaged_part_photo_urls", "string(url list)", "URL(s)", "Please upload a picture of the damaged or leaking device part",
      "Pipe-joined private S3 URLs."),
    C("damaged_part_photo_count", "int", "count", "derived", "Number of damaged-part photos uploaded."),
    C("scheduled_date", "date", "local", "Encounter.Earliest scheduled date",
      "Local calendar date the visit window opens."),
    C("max_scheduled_date", "date", "local", "Encounter.Max scheduled date",
      "Local calendar date the visit becomes overdue."),
    C("submission_lag_days", "float", "days", "derived",
      "completed_at - Earliest scheduled date timestamp; negative = early."),
    C("is_on_time", "bool01", "", "derived",
      "1 if completed_at <= Max scheduled date timestamp + grace days (Earliest if Max missing)."),
    C("pump_submission_seq", "int", "count", "derived", "1-based survey sequence within this pump."),
    C("pump_prior_submissions", "int", "count", "derived", "Surveys this pump had before this one."),
    C("pump_days_since_prev_submission", "float", "days", "derived", "Gap to this pump's previous survey."),
    C("operator_submission_seq", "int", "count", "derived", "1-based survey sequence for this operator."),
    C("operator_days_since_prev_submission", "float", "days", "derived", "Gap to this operator's previous survey."),
    C("chlorine_out_of_range_flag", "bool01", "", "derived", "1 if chlorine outside [0, 5] mg/L (kept, not dropped)."),
    C("pump_runtime_implausible_flag", "bool01", "", "derived", "1 if runtime <= 0 or > 20 h."),
    C("refill_in_future_flag", "bool01", "", "derived", "1 if the reported refill is after the submission time."),
]

GRIEVANCE_BASE_COLUMNS = FACT_KEY_COLUMNS + [
    C("grievance_kind", "factor", "", "Kind of Grievance", "General | Survey related."),
    C("grievance_target_encounter_id", "string(uuid)", "", "Select the survey for which this grievance is raised",
      "FK to the survey encounter the grievance is about."),
    C("grievance_target_found", "bool01", "", "derived", "1 if the target encounter exists in this export."),
    C("grievance_other_text", "string", "", "Other greiveance", "Free text (source concept carries the typo)."),
    C("general_grievance_raw", "string", "", "General Grievance", "Selected answers, pipe-joined."),
    C("survey_grievance_raw", "string", "", "Survey Grievance", "Selected answers, pipe-joined."),
    C("n_grievance_reasons", "int", "count", "derived", "Total selected answers across both multi-selects."),
]

PAYMENT_COLUMNS = FACT_KEY_COLUMNS + [
    C("rate_odisha_inr", "float", "INR", "Odisha Rate", "Per-survey payment rate for Odisha."),
    C("rate_andhra_pradesh_inr", "float", "INR", "Andhra Pradesh Rate", "Per-survey payment rate for Andhra Pradesh."),
    C("rate_effective_date", "date", "local", "Effective Date", "Local calendar date the rate takes effect."),
]

PAYMENT_ISSUE_COLUMNS = FACT_KEY_COLUMNS + [
    C("payment_issue", "factor", "", "What payment issue are you facing?",
      "The payment problem the operator reports (the form's coded answer, verbatim)."),
    C("grievance_target_encounter_id", "string(uuid)", "",
      "Select the survey for which this grievance is raised",
      "FK to the survey encounter the issue is about (same concept and column as fact_grievance)."),
    C("grievance_target_found", "bool01", "", "derived", "1 if the target encounter exists in this export."),
    C("payment_issue_details", "string", "", "Please provide additional details", "Free text."),
    C("payment_issue_photo_urls", "string(url list)", "URL(s)", "Photos supporting your issue",
      "Pipe-joined private S3 URLs."),
    C("payment_issue_photo_count", "int", "count", "derived", "Number of supporting photos uploaded."),
]

LONG_COLUMNS = [
    C("subject_id", "string(uuid)", "", "derived", "FK to subjects.subject_id."),
    C("encounter_id", "string(uuid)", "", "Encounter.ID", "FK to encounters.encounter_id."),
    C("encounter_type", "factor", "", "Encounter.Encounter type", "Form name."),
    C("concept_name", "string", "", "observations key", "The Avni concept (question) name, verbatim."),
    C("concept_column", "string", "", "concepts.py", "Mapped analysis column; empty = unmapped concept."),
    C("value_text", "string", "", "observations value", "Value as text (one row per selected answer)."),
    C("value_num", "float", "", "derived", "Numeric parse of value_text when it is a number."),
    C("value_date", "datetime", "UTC", "derived", "Datetime parse of value_text when it is a date/time."),
    C("is_list", "bool01", "", "derived", "1 if the source value was a multi-select list."),
    C("list_index", "int", "", "derived", "0-based position within the multi-select; empty for scalars."),
    C("media_url", "string(url)", "URL", "derived", "Set when the value is a media URL (private S3)."),
    C("submitted_by", "factor", "", "first approval record's Created by, else audit.Last modified by, else audit.Created by",
      "Operator username who submitted."),
    C("completed_at", "datetime", "UTC", "Encounter.Encounter date time", "Submission timestamp."),
]

OPERATOR_COLUMNS = [
    C("operator", "string", "", "encounters.submitted_by", "Avni username (PK)."),
    C("n_submissions", "int", "count", "derived", "Completed encounters submitted."),
    C("n_surveys", "int", "count", "derived", "Self-report surveys submitted."),
    C("n_grievances", "int", "count", "derived", "Grievance forms submitted."),
    C("n_payment_rates", "int", "count", "derived", "Payment-rate forms submitted."),
    C("n_payment_issues", "int", "count", "derived", "Raise-payment-issue forms submitted."),
    C("n_other", "int", "count", "derived", "Submissions of unmapped encounter types."),
    C("distinct_subjects", "int", "count", "derived", "Distinct pumps this operator submitted for."),
    C("first_submission_at", "datetime", "UTC", "derived", "Earliest submission."),
    C("last_submission_at", "datetime", "UTC", "derived", "Latest submission."),
    C("active_days", "int", "days", "derived", "Distinct local dates with a submission."),
    C("span_days", "float", "days", "derived", "last - first submission."),
    C("mean_gap_days", "float", "days", "derived", "Mean gap between consecutive submissions."),
    C("gap_cv", "float", "ratio", "derived", "Coefficient of variation of gaps = consistency score (lower = steadier)."),
    C("on_time_rate", "float", "ratio", "derived",
      "Share of scheduled submissions made on time (see encounters.is_on_time)."),
]

PUMP_SCHEDULE_COLUMNS = [
    C("subject_id", "string(uuid)", "", "Subject.ID", "PK; FK to subjects.subject_id (Pump subjects only)."),
    C("subject_name", "string", "", "derived", "Denormalised pump label."),
    C("village", "factor", "", "location.Village", "Denormalised for grouping."),
    C("gram_panchayat", "factor", "", "location.Gram Panchayat", "Denormalised for grouping."),
    C("block", "factor", "", "location.Block", "Denormalised for grouping."),
    C("district", "factor", "", "location.District", "Denormalised for grouping."),
    C("state", "factor", "", "location.State", "Denormalised for grouping."),
    C("registration_date", "date", "local", "Subject.Registration date",
      "Local calendar date the pump was registered."),
    C("as_of_at", "datetime", "UTC", "meta.pulled_at (fallback meta.last_merged_at)",
      "Reference moment for every status column: when the snapshot was pulled, or last merged "
      "for a merged raw file (not the build time). Which one: manifest source.as_of_source."),
    C("as_of_date", "date", "local", "derived", "Local calendar date of as_of_at."),
    C("n_surveys_scheduled", "int", "count", "derived",
      "Survey encounters on this pump, any status (each one is a scheduled visit)."),
    C("n_surveys_completed", "int", "count", "derived", "Survey encounters with status completed."),
    C("n_surveys_cancelled", "int", "count", "derived", "Survey encounters with status cancelled."),
    C("n_open_planned", "int", "count", "derived",
      "Survey encounters with status planned (not yet submitted, not cancelled). Normally 1."),
    C("multiple_open_planned", "bool01", "", "derived",
      "1 if n_open_planned > 1 (unexpected; next_due_* then describes the latest one)."),
    C("n_surveys_missed", "int", "count", "derived",
      "Planned surveys already overdue as of as_of_date (same rule as next_due_status = overdue)."),
    C("n_on_time", "int", "count", "derived", "Completed surveys with is_on_time = 1."),
    C("on_time_rate", "float", "ratio", "derived",
      "n_on_time / completed surveys with a known is_on_time; empty if none."),
    C("first_survey_due_date", "date", "local", "derived",
      "Earliest scheduled_date across this pump's surveys (any status)."),
    C("first_completed_at", "datetime", "UTC", "derived", "Earliest survey completed_at."),
    C("first_completed_date", "date", "local", "derived", "Local calendar date of first_completed_at."),
    C("last_completed_at", "datetime", "UTC", "derived", "Latest survey completed_at."),
    C("last_completed_date", "date", "local", "derived", "Local calendar date of last_completed_at."),
    C("last_submitted_by", "factor", "", "derived", "submitted_by of the latest completed survey."),
    C("days_since_last_completed", "float", "days", "derived",
      "as_of_at - last_completed_at; empty if the pump never submitted."),
    C("next_due_encounter_id", "string(uuid)", "", "derived",
      "FK to encounters.encounter_id: the open planned survey with the latest scheduled_date."),
    C("next_due_date", "date", "local", "Encounter.Earliest scheduled date",
      "scheduled_date of the next-due survey (visit window opens)."),
    C("next_due_window_end_date", "date", "local", "Encounter.Max scheduled date",
      "max_scheduled_date of the next-due survey (scheduled_date if Max is missing): "
      "the local day the visit becomes overdue."),
    C("next_due_status", "factor", "", "derived",
      "upcoming (as_of_date < next_due_date) | due (inside the window) | "
      "overdue (as_of_date >= next_due_window_end_date + grace days) | none (no open planned survey)."),
    C("days_overdue", "int", "days", "derived",
      "as_of_date - next_due_window_end_date when next_due_status = overdue; else empty."),
]


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def build_tables(raw, tz="Asia/Kolkata", include_planned=False, onehot=True,
                 grace_days=0, chlorine_band=None):
    """Turn a raw dataset into the full TableSet.

    ``tz`` drives every local calendar field; ``include_planned`` keeps
    scheduled-only encounters in the fact tables; ``onehot`` toggles multi-select
    indicator columns; ``grace_days`` widens the on-time window; ``chlorine_band``
    is an optional ``(low, high)`` that adds ``chlorine_in_target``.
    """
    tzinfo, tz_warning = resolve_tz(tz)
    ts = TableSet(meta=dict(raw.get("meta") or {}))
    ts.meta["timezone"] = tz
    ts.meta["include_planned"] = bool(include_planned)
    ts.meta["onehot_multiselect"] = bool(onehot)
    ts.meta["on_time_grace_days"] = grace_days
    ts.meta["chlorine_band"] = list(chlorine_band) if chlorine_band else None

    qc = {"attribution": dict(raw.get("attribution") or {}),
          "unmapped_concepts": {}, "unmapped_multiselect_answers": {},
          "unmapped_encounter_types": {}, "voided_unmapped_encounter_types": {},
          "warnings": [], "notes": []}
    if tz_warning:
        qc["warnings"].append(tz_warning)

    # Reference moment for pump_schedule: a snapshot from pull.py carries
    # pulled_at; a merged raw file (several pulls folded together) carries
    # last_merged_at instead, the moment its newest pull was merged in.
    as_of, as_of_source = _as_of(ts.meta)
    ts.meta["as_of_at"] = as_of
    ts.meta["as_of_source"] = as_of_source
    if as_of_source == "last_merged_at":
        qc["notes"].append(
            "meta.pulled_at absent (a merged raw file): pump_schedule is evaluated as of "
            "meta.last_merged_at.")
    if "approval_statuses" not in raw:
        qc["notes"].append(
            "No approval_statuses in the raw file (it predates approval pulls, or is a "
            "merged file): submitted_by falls back to audit Last modified by, which names "
            "the reviewer on forms already approved or rejected in Avni.")
    elif ts.meta.get("approvals_error"):
        qc["warnings"].append(
            "Approval statuses failed to pull (meta.approvals_error): submitted_by falls back "
            "to audit Last modified by for forms without an approval record.")

    all_encounters = list(raw.get("encounters") or []) + list(raw.get("program_encounters") or [])

    # ---- subjects ---------------------------------------------------------
    subject_rows, subject_by_id = _build_subjects(raw.get("subjects") or [], tzinfo)

    # ---- encounters spine -------------------------------------------------
    submitters = _approval_submitters(raw.get("approval_statuses") or [])
    enc_rows = _build_encounters(all_encounters, subject_by_id, tzinfo, grace_days, qc,
                                 submitters)

    live_enc = [r for r in enc_rows if not r["voided"]]
    voided_enc = [r for r in enc_rows if r["voided"]]
    enc_by_id = {r["encounter_id"]: r for r in live_enc}

    # per-subject rollups now that encounters are known
    _rollup_subjects(subject_rows, live_enc)
    live_subjects = [r for r in subject_rows if not r["voided"]]
    voided_subjects = [r for r in subject_rows if r["voided"]]

    ts.add(Table("subjects", cols(SUBJECT_COLUMNS), live_subjects,
                 grain="1 row per subject (pump)"), SUBJECT_COLUMNS)
    ts.add(Table("encounters", cols(ENCOUNTER_COLUMNS), live_enc,
                 grain="1 row per encounter (all types)"), ENCOUNTER_COLUMNS)

    # ---- observations_long (the tidy backbone) ----------------------------
    long_rows = _build_long(all_encounters, enc_by_id, qc)
    ts.add(Table("observations_long", cols(LONG_COLUMNS), long_rows,
                 grain="1 row per (encounter, concept, selected answer)"), LONG_COLUMNS)

    # ---- facts ------------------------------------------------------------
    obs_by_encounter = {e.get("ID"): (e.get("observations") or {}) for e in all_encounters}
    fact_source = [r for r in live_enc
                   if include_planned or r["status"] == "completed"]
    qc["planned_or_cancelled_excluded_from_facts"] = (
        0 if include_planned else sum(1 for r in live_enc if r["status"] != "completed"))

    survey_specs, survey_rows = _build_survey_fact(
        fact_source, obs_by_encounter, subject_by_id, chlorine_band, qc, tzinfo, onehot)
    ts.add(Table(SURVEY, cols(survey_specs), survey_rows,
                 grain="1 row per self-report survey"), survey_specs)

    survey_ids = {r["encounter_id"] for r in survey_rows}
    grievance_specs, grievance_rows = _build_grievance_fact(
        fact_source, obs_by_encounter, subject_by_id, survey_ids, onehot, qc, tzinfo)
    ts.add(Table(GRIEVANCE, cols(grievance_specs), grievance_rows,
                 grain="1 row per grievance form"), grievance_specs)

    payment_rows = _build_payment_fact(fact_source, obs_by_encounter, subject_by_id, tzinfo)
    ts.add(Table(PAYMENT, cols(PAYMENT_COLUMNS), payment_rows,
                 grain="1 row per payment-rate change"), PAYMENT_COLUMNS)

    issue_rows = _build_payment_issue_fact(fact_source, obs_by_encounter, subject_by_id,
                                           survey_ids, tzinfo)
    ts.add(Table(PAYMENT_ISSUE, cols(PAYMENT_ISSUE_COLUMNS), issue_rows,
                 grain="1 row per raised payment issue"), PAYMENT_ISSUE_COLUMNS)

    # ---- operators --------------------------------------------------------
    operator_rows = _build_operators(live_enc, tzinfo)
    ts.add(Table("operators", cols(OPERATOR_COLUMNS), operator_rows,
                 grain="1 row per submitting user"), OPERATOR_COLUMNS)

    # ---- pump schedule (built from ALL live survey encounters, planned too) --
    schedule_rows = _build_pump_schedule(live_subjects, live_enc, as_of,
                                         tzinfo, grace_days, qc)
    ts.add(Table("pump_schedule", cols(PUMP_SCHEDULE_COLUMNS), schedule_rows,
                 grain="1 row per pump (survey schedule status as of the pull)"),
           PUMP_SCHEDULE_COLUMNS)

    # ---- tombstones -------------------------------------------------------
    ts.add(Table("subjects_voided", cols(SUBJECT_COLUMNS), voided_subjects,
                 grain="voided subjects (audit trail)"))
    ts.add(Table("encounters_voided", cols(ENCOUNTER_COLUMNS), voided_enc,
                 grain="voided encounters (audit trail)"))

    ts.quality = _quality(ts, qc, raw)
    return ts


def filter_by_state(ts, state):
    """Return a new TableSet holding only subjects (and their encounters/facts)
    whose denormalised ``state`` column matches, case-insensitively.

    Operates on an already-built TableSet, so it works regardless of source
    (api/raw/csv). ``operators`` is pre-aggregated per submitter across every
    subject, so it can't be filtered by column -- it's recomputed from the
    filtered encounters instead.
    """
    target = (state or "").strip().lower()

    def is_target_state(row):
        return (row.get("state") or "").strip().lower() == target

    subjects = ts.tables.get("subjects")
    keep_ids = {r["subject_id"] for r in subjects.rows if is_target_state(r)} if subjects else set()

    new_ts = TableSet(meta=dict(ts.meta))
    new_ts.meta["state_filter"] = state
    new_ts.quality = ts.quality

    for name, table in ts.tables.items():
        if name in ("subjects", "subjects_voided"):
            rows = [r for r in table.rows if is_target_state(r)]
        elif "subject_id" in table.columns:
            rows = [r for r in table.rows if r.get("subject_id") in keep_ids]
        else:
            rows = list(table.rows)
        new_ts.tables[name] = Table(name, table.columns, rows, grain=table.grain)

    tzinfo, _ = resolve_tz(ts.meta.get("timezone") or "Asia/Kolkata")
    operators_table = ts.tables.get("operators")
    if operators_table is not None:
        operator_rows = _build_operators(new_ts.tables["encounters"].rows, tzinfo)
        new_ts.tables["operators"] = Table(
            "operators", operators_table.columns, operator_rows, grain=operators_table.grain)

    return new_ts


# --------------------------------------------------------------------------- #
# Subjects
# --------------------------------------------------------------------------- #

def _subject_name(subject):
    obs = subject.get("observations") or {}
    person = " ".join(str(x) for x in (obs.get("First name"), obs.get("Last name")) if x)
    return (subject.get("Name") or obs.get("Name") or person.strip()
            or subject.get("_tree_name") or subject.get("ID") or "(unnamed)")


def _address(location):
    """(levels dict, raw string). Drops '* External ID' keys and empty levels."""
    levels, parts = {}, []
    location = location or {}
    for label, column in concepts.ADDRESS_LEVELS:
        value = location.get(label)
        levels[column] = value if value not in ("", None, "None") else None
    for key, value in location.items():
        if key.endswith("External ID") or value in ("", None, "None"):
            continue
        parts.append(f"{key}={value}")
    return levels, "|".join(parts)


def _build_subjects(subjects, tzinfo):
    rows, by_id = [], {}
    for s in subjects:
        audit = s.get("audit") or {}
        levels, address_raw = _address(s.get("location"))
        row = {
            "subject_id": s.get("ID"),
            "subject_external_id": s.get("External ID") or None,
            "subject_name": _subject_name(s),
            "subject_type": s.get("Subject type"),
            "address_raw": address_raw,
            "registration_date": concepts.parse_date(s.get("Registration date"), tzinfo),
            "subj_created_at": concepts.parse_datetime(audit.get("Created at")),
            "subj_last_modified_at": concepts.parse_datetime(audit.get("Last modified at")),
            "subj_created_by": audit.get("Created by") or None,
            "n_encounters": 0, "n_completed": 0,
            "first_completed_at": None, "last_completed_at": None,
            "distinct_operators": 0,
            "voided": bool(s.get("Voided")),
        }
        row.update(levels)
        rows.append(row)
        by_id[row["subject_id"]] = row
    rows.sort(key=lambda r: (str(r["subject_type"] or ""), str(r["subject_name"] or "")))
    return rows, by_id


def _rollup_subjects(subject_rows, enc_rows):
    by_subject = {}
    for e in enc_rows:
        by_subject.setdefault(e["subject_id"], []).append(e)
    for row in subject_rows:
        mine = by_subject.get(row["subject_id"], [])
        done = [e for e in mine if e["status"] == "completed" and e["completed_at"]]
        row["n_encounters"] = len(mine)
        row["n_completed"] = len(done)
        stamps = sorted(e["completed_at"] for e in done)
        row["first_completed_at"] = stamps[0] if stamps else None
        row["last_completed_at"] = stamps[-1] if stamps else None
        row["distinct_operators"] = len({e["submitted_by"] for e in mine if e["submitted_by"]})


# --------------------------------------------------------------------------- #
# Encounters
# --------------------------------------------------------------------------- #

def _cancel_value(encounter):
    """Avni spells the field "Cancel date time"; accept the old misspelling too."""
    return encounter.get("Cancel date time") or encounter.get("Cancel datetime")


def _approval_submitters(approvals):
    """``{encounter id: login}`` from each encounter's earliest approval record.

    A form under Avni's approval workflow gets a Pending approval record the
    moment it is submitted, created by the submitting login. That record is
    never rewritten, so it names the submitter even after review.
    """
    first = {}
    for rec in approvals:
        entity = rec.get("Entity ID")
        who = (rec.get("audit") or {}).get("Created by")
        when = rec.get("Status date time") or ""
        if entity and who and (entity not in first or when < first[entity][0]):
            first[entity] = (when, who)
    return {entity: who for entity, (when, who) in first.items()}


def _submitter(audit, from_approval=None):
    """Who filled this encounter in.

    Avni creates the *next* scheduled encounter at the moment the previous one is
    submitted (and the first one when the pump is registered), so "Created by"
    names whoever did that, not whoever filled this form. Submitting the visit
    is an edit of that record, so "Last modified by" is the submitter -- until
    a reviewer approves or rejects it in the Avni app, which is also an edit and
    overwrites "Last modified by" with the reviewer. So the creator of the
    encounter's first approval record wins when there is one (see
    ``_approval_submitters``); "Last modified by", then "Created by", are the
    fallbacks for forms outside the approval workflow and for snapshots pulled
    before approvals were.
    """
    return (from_approval or audit.get("Last modified by")
            or audit.get("Created by") or None)


def _status(encounter):
    if _cancel_value(encounter):
        return "cancelled"
    if encounter.get("Encounter date time"):
        return "completed"
    return "planned"


def _build_encounters(encounters, subject_by_id, tzinfo, grace_days, qc, submitters=None):
    submitters = submitters or {}
    rows = []
    for e in encounters:
        etype = e.get("Encounter type")
        fact_table, form_version = concepts.encounter_target(etype)
        if fact_table is None:
            # A voided encounter never reaches a fact table whatever its type, so
            # an unmapped type seen only on tombstones (e.g. a test form voided in
            # Admin) is recorded, not warned about.
            key = ("voided_unmapped_encounter_types" if e.get("Voided")
                   else "unmapped_encounter_types")
            qc[key][str(etype)] = qc[key].get(str(etype), 0) + 1

        subject_id = e.get("_subject_id") or e.get("Subject ID")
        subject = subject_by_id.get(subject_id, {})
        audit = e.get("audit") or {}
        completed = concepts.parse_datetime(e.get("Encounter date time"))
        scheduled = concepts.parse_datetime(e.get("Earliest scheduled date"))
        max_scheduled = concepts.parse_datetime(e.get("Max scheduled date"))
        local = completed.astimezone(tzinfo) if completed else None
        lag = _days_between(completed, scheduled)
        # On time = submitted before the visit goes overdue (Avni's max-scheduled
        # moment) plus the grace window; the earliest date stands in if max is absent.
        deadline = max_scheduled or scheduled
        on_time = (None if (completed is None or deadline is None)
                   else completed <= deadline + datetime.timedelta(days=grace_days))
        rows.append({
            "encounter_id": e.get("ID"),
            "subject_id": subject_id,
            "subject_name": subject.get("subject_name"),
            "subject_type": subject.get("subject_type") or e.get("Subject type"),
            "encounter_type": etype,
            "encounter_category": e.get("_category") or ("program" if e.get("Enrolment ID") else "general"),
            "form_version": form_version,
            "fact_table": fact_table or "",
            "status": _status(e),
            "scheduled_date": concepts.parse_date(scheduled, tzinfo),
            "max_scheduled_date": concepts.parse_date(max_scheduled, tzinfo),
            "completed_at": completed,
            "completed_date": local.date() if local else None,
            "completed_year": local.year if local else None,
            "completed_month": local.month if local else None,
            "completed_iso_week": local.isocalendar()[1] if local else None,
            "completed_day_of_week": local.isoweekday() if local else None,
            "completed_hour": local.hour if local else None,
            "cancelled_at": concepts.parse_datetime(_cancel_value(e)),
            "submission_lag_days": lag,
            "is_on_time": on_time,
            "submitted_by": _submitter(audit, submitters.get(e.get("ID"))),
            "created_by": audit.get("Created by") or None,
            "last_modified_by": audit.get("Last modified by") or None,
            "created_at": concepts.parse_datetime(audit.get("Created at")),
            "last_modified_at": concepts.parse_datetime(audit.get("Last modified at")),
            "program": e.get("Program") or None,
            "enrolment_id": e.get("Enrolment ID") or e.get("_enrolment_id") or None,
            "n_observations": len(e.get("observations") or {}),
            "attribution": e.get("_attribution") or "",
            "voided": bool(e.get("Voided")),
        })
    rows.sort(key=lambda r: (str(r["subject_name"] or ""),
                             r["completed_at"].isoformat() if r["completed_at"] else "",
                             str(r["encounter_id"])))
    return rows


# --------------------------------------------------------------------------- #
# observations_long
# --------------------------------------------------------------------------- #

def _build_long(encounters, enc_by_id, qc):
    rows = []
    for e in encounters:
        spine = enc_by_id.get(e.get("ID"))
        if spine is None:          # voided encounter, or one we could not attribute
            continue
        for concept_name, value in (e.get("observations") or {}).items():
            spec = concepts.concept_spec(concept_name)
            if spec is None:
                qc["unmapped_concepts"][concept_name] = \
                    qc["unmapped_concepts"].get(concept_name, 0) + 1
            info = concepts.classify_value(value)
            items = info["items"] if info["is_list"] else [value]
            for idx, item in enumerate(items):
                text = concepts.stringify(item)
                rows.append({
                    "subject_id": spine["subject_id"],
                    "encounter_id": spine["encounter_id"],
                    "encounter_type": spine["encounter_type"],
                    "concept_name": concept_name,
                    "concept_column": spec.column if spec else "",
                    "value_text": text,
                    "value_num": concepts.parse_number(item),
                    "value_date": (concepts.parse_datetime(text)
                                   if concepts.DATE_RE.match(text) or concepts.DATETIME_RE.match(text)
                                   else None),
                    "is_list": info["is_list"],
                    "list_index": idx if info["is_list"] else None,
                    "media_url": text if concepts.is_media_url(text) else None,
                    "submitted_by": spine["submitted_by"],
                    "completed_at": spine["completed_at"],
                })
    rows.sort(key=lambda r: (str(r["encounter_id"]), r["concept_name"],
                             r["list_index"] if r["list_index"] is not None else -1))
    return rows


# --------------------------------------------------------------------------- #
# Facts
# --------------------------------------------------------------------------- #

def _fact_keys(enc_row, subject_row=None):
    return {
        "encounter_id": enc_row["encounter_id"],
        "subject_id": enc_row["subject_id"],
        "subject_name": enc_row["subject_name"],
        "village": (subject_row or {}).get("village"),
        "district": (subject_row or {}).get("district"),
        "state": (subject_row or {}).get("state"),
        "submitted_by": enc_row["submitted_by"],
        "completed_at": enc_row["completed_at"],
        "completed_date": enc_row["completed_date"],
    }


def _build_survey_fact(enc_rows, obs_by_encounter, subject_by_id, chlorine_band, qc, tzinfo,
                       onehot=True):
    specs = list(SURVEY_COLUMNS)
    if chlorine_band:
        specs = specs + [C("chlorine_in_target", "bool01", "",
                           "derived", f"1 if chlorine within [{chlorine_band[0]}, "
                                      f"{chlorine_band[1]}] mg/L (configured band).")]
    indicator_specs = _curated_indicator_specs(SURVEY) if onehot else []
    rows, extra_columns = [], {}
    for enc in enc_rows:
        if enc["fact_table"] != SURVEY:
            continue
        obs = obs_by_encounter.get(enc["encounter_id"]) or {}
        row = {c["column"]: None for c in specs}
        row.update(_fact_keys(enc, subject_by_id.get(enc["subject_id"])))
        row["form_version"] = enc["form_version"]
        row["scheduled_date"] = enc["scheduled_date"]
        row["max_scheduled_date"] = enc["max_scheduled_date"]
        row["submission_lag_days"] = enc["submission_lag_days"]
        row["is_on_time"] = enc["is_on_time"]

        v1_tablets = v2_tablets = None
        for concept_name, value in obs.items():
            spec = concepts.concept_spec(concept_name)
            if spec is None or not spec.feeds(SURVEY):
                continue
            typed = concepts.coerce(spec, value, tzinfo)
            if spec.dtype == "coded_multi":
                _apply_multiselect(row, concept_name, spec, typed or [], onehot, qc,
                                   extra_columns)
                continue
            if spec.column == "tablets_refilled_count":
                if spec.coalesce_source == "v2":
                    v2_tablets = typed
                else:
                    v1_tablets = typed
                continue
            row[spec.column] = typed

        if v1_tablets is not None or v2_tablets is not None:
            row["tablets_refilled_count"] = v2_tablets if v2_tablets is not None else v1_tablets
            row["tablets_refilled_source"] = ("both" if (v1_tablets is not None and v2_tablets is not None)
                                              else ("v2" if v2_tablets is not None else "v1"))
            if (v1_tablets is not None and v2_tablets is not None
                    and v1_tablets != v2_tablets):
                qc.setdefault("tablet_field_conflicts", []).append(enc["encounter_id"])

        photos = row.get("damaged_part_photo_urls") or []
        photos = [p for p in photos if p]
        row["damaged_part_photo_urls"] = photos
        row["damaged_part_photo_count"] = len(photos)

        row["pump_on_minutes"] = concepts.parse_time_minutes(row.get("pump_on_time_local"))
        row["pump_off_minutes"] = concepts.parse_time_minutes(row.get("pump_off_time_local"))
        if row["pump_on_minutes"] is not None and row["pump_off_minutes"] is not None:
            delta = row["pump_off_minutes"] - row["pump_on_minutes"]
            if delta < 0:
                delta += 24 * 60                       # pump ran past midnight
            row["pump_runtime_hours"] = round(delta / 60.0, 3)

        damaged = row.get("ilc_damaged_parts_count")
        row["ilc_any_damage"] = (True if (damaged or 0) > 0
                                 else (row.get("device_has_damage")
                                       if row.get("device_has_damage") is not None else False))
        row["days_since_last_refill"] = _days_between(row["completed_at"],
                                                      row.get("last_cartridge_refill_at"))

        chlorine = row.get("chlorine_residual_mg_l")
        row["chlorine_out_of_range_flag"] = (
            None if chlorine is None else (chlorine < 0 or chlorine > CHLORINE_PLAUSIBLE_MAX))
        if chlorine_band:
            row["chlorine_in_target"] = (
                None if chlorine is None
                else (chlorine_band[0] <= chlorine <= chlorine_band[1]))
        runtime = row.get("pump_runtime_hours")
        row["pump_runtime_implausible_flag"] = (
            None if runtime is None else (runtime <= 0 or runtime > RUNTIME_PLAUSIBLE_MAX))
        refill = row.get("last_cartridge_refill_at")
        row["refill_in_future_flag"] = (
            None if (refill is None or row["completed_at"] is None)
            else refill > row["completed_at"])
        rows.append(row)

    # Indicators are empty (not 0) where the multi-select was not asked: the
    # reasons question only follows a "No" to can_refill_today.
    indicator_specs = _finish_indicators(rows, indicator_specs, extra_columns,
                                         unasked_is_empty=True)
    specs = specs + indicator_specs

    rows.sort(key=lambda r: (r["completed_at"] or datetime.datetime.min.replace(
        tzinfo=datetime.timezone.utc), str(r["encounter_id"])))
    _add_cadence(rows, "subject_id", "pump_submission_seq",
                 "pump_days_since_prev_submission", "pump_prior_submissions")
    _add_cadence(rows, "submitted_by", "operator_submission_seq",
                 "operator_days_since_prev_submission")
    return specs, rows


def _add_cadence(rows, group_key, seq_col, gap_col, prior_col=None):
    """Sequence + gap-to-previous within a group, over rows already time-sorted."""
    seen = {}
    for row in rows:
        key = row.get(group_key)
        if key is None:
            continue
        prev = seen.get(key)
        seq = (prev[0] if prev else 0) + 1
        row[seq_col] = seq
        if prior_col:
            row[prior_col] = seq - 1
        if prev and prev[1] and row["completed_at"]:
            row[gap_col] = _days_between(row["completed_at"], prev[1])
        seen[key] = (seq, row["completed_at"])


def _build_grievance_fact(enc_rows, obs_by_encounter, subject_by_id, survey_ids, onehot, qc,
                          tzinfo):
    # Stable schema: every curated indicator column exists whether or not it was
    # selected in this export; uncurated answers append (sorted) and are flagged.
    indicator_specs = _curated_indicator_specs(GRIEVANCE) if onehot else []

    rows, extra_columns = [], {}
    for enc in enc_rows:
        if enc["fact_table"] != GRIEVANCE:
            continue
        obs = obs_by_encounter.get(enc["encounter_id"]) or {}
        row = {c["column"]: None for c in GRIEVANCE_BASE_COLUMNS}
        row.update(_fact_keys(enc, subject_by_id.get(enc["subject_id"])))
        for spec in indicator_specs:
            row[spec["column"]] = False
        n_reasons = 0
        for concept_name, value in obs.items():
            spec = concepts.concept_spec(concept_name)
            if spec is None or not spec.feeds(GRIEVANCE):
                continue
            typed = concepts.coerce(spec, value, tzinfo)
            if spec.dtype == "coded_multi":
                answers = typed or []
                n_reasons += len(answers)
                _apply_multiselect(row, concept_name, spec, answers, onehot, qc, extra_columns)
            else:
                row[spec.column] = typed
        row["n_grievance_reasons"] = n_reasons
        target = row.get("grievance_target_encounter_id")
        row["grievance_target_found"] = (None if not target else target in survey_ids)
        rows.append(row)

    indicator_specs = _finish_indicators(rows, indicator_specs, extra_columns)

    rows.sort(key=lambda r: (r["completed_at"] or datetime.datetime.min.replace(
        tzinfo=datetime.timezone.utc), str(r["encounter_id"])))
    return GRIEVANCE_BASE_COLUMNS + indicator_specs, rows


def _curated_indicator_specs(table):
    """Dictionary entries for the curated one-hot columns of ``table``'s multi-selects."""
    specs = []
    for concept_name, mapping in concepts.INDICATOR_NAMES.items():
        spec = concepts.concept_spec(concept_name)
        if spec is None or not spec.feeds(table):
            continue
        for answer, column in mapping.items():
            specs.append(C(column, "bool01", "", f"{concept_name} = {answer}",
                           f"1 if '{answer}' was selected."))
    return specs


def _apply_multiselect(row, concept_name, spec, answers, onehot, qc, extra_columns):
    """Write ``<column>_raw`` and set the selected one-hot columns on ``row``.

    An answer outside the curated map still gets a column (recorded in
    ``extra_columns`` so the caller can declare it) and is reported in QC.
    """
    row[f"{spec.column}_raw"] = "|".join(answers)
    for answer in answers:
        column, curated = concepts.indicator_column(concept_name, answer)
        if not curated:
            seen = qc["unmapped_multiselect_answers"].setdefault(concept_name, [])
            if answer not in seen:
                seen.append(answer)
        if onehot:
            extra_columns.setdefault(column, (concept_name, answer))
            row[column] = True


def _finish_indicators(rows, indicator_specs, extra_columns, unasked_is_empty=False):
    """Declare late-discovered indicator columns and backfill every row.

    An unselected answer is 0. With ``unasked_is_empty`` it is 0 only where the
    multi-select was answered (``<column>_raw`` set) and empty where it was not
    asked, per the encoding contract.
    """
    declared = {s["column"] for s in indicator_specs}
    for column in sorted(c for c in extra_columns if c not in declared):
        concept_name, answer = extra_columns[column]
        indicator_specs.append(C(column, "bool01", "", f"{concept_name} = {answer}",
                                 f"1 if '{answer}' was selected (answer not in the curated map)."))
    raw_column = {}
    for spec in indicator_specs:
        concept_name = spec["source_concept"].split(" = ", 1)[0]
        concept = concepts.concept_spec(concept_name)
        raw_column[spec["column"]] = f"{concept.column}_raw" if concept else None
    for row in rows:
        for spec in indicator_specs:
            column = spec["column"]
            if row.get(column) is True:
                continue
            asked = row.get(raw_column[column]) is not None
            row[column] = False if (asked or not unasked_is_empty) else None
    return indicator_specs


def _build_payment_issue_fact(enc_rows, obs_by_encounter, subject_by_id, survey_ids, tzinfo):
    rows = []
    for enc in enc_rows:
        if enc["fact_table"] != PAYMENT_ISSUE:
            continue
        obs = obs_by_encounter.get(enc["encounter_id"]) or {}
        row = {c["column"]: None for c in PAYMENT_ISSUE_COLUMNS}
        row.update(_fact_keys(enc, subject_by_id.get(enc["subject_id"])))
        for concept_name, value in obs.items():
            spec = concepts.concept_spec(concept_name)
            if spec is not None and spec.feeds(PAYMENT_ISSUE):
                row[spec.column] = concepts.coerce(spec, value, tzinfo)
        photos = [p for p in (row.get("payment_issue_photo_urls") or []) if p]
        row["payment_issue_photo_urls"] = photos
        row["payment_issue_photo_count"] = len(photos)
        target = row.get("grievance_target_encounter_id")
        row["grievance_target_found"] = (None if not target else target in survey_ids)
        rows.append(row)
    rows.sort(key=lambda r: (r["completed_at"] or datetime.datetime.min.replace(
        tzinfo=datetime.timezone.utc), str(r["encounter_id"])))
    return rows


def _build_payment_fact(enc_rows, obs_by_encounter, subject_by_id, tzinfo):
    rows = []
    for enc in enc_rows:
        if enc["fact_table"] != PAYMENT:
            continue
        obs = obs_by_encounter.get(enc["encounter_id"]) or {}
        row = {c["column"]: None for c in PAYMENT_COLUMNS}
        row.update(_fact_keys(enc, subject_by_id.get(enc["subject_id"])))
        for concept_name, value in obs.items():
            spec = concepts.concept_spec(concept_name)
            if spec is not None and spec.feeds(PAYMENT):
                row[spec.column] = concepts.coerce(spec, value, tzinfo)
        rows.append(row)
    rows.sort(key=lambda r: (r["completed_at"] or datetime.datetime.min.replace(
        tzinfo=datetime.timezone.utc), str(r["encounter_id"])))
    return rows


# --------------------------------------------------------------------------- #
# Operators
# --------------------------------------------------------------------------- #

def _build_operators(enc_rows, tzinfo):
    by_operator = {}
    for e in enc_rows:
        if not e["submitted_by"] or e["status"] != "completed":
            continue
        by_operator.setdefault(e["submitted_by"], []).append(e)

    rows = []
    for operator, mine in by_operator.items():
        stamps = sorted(e["completed_at"] for e in mine if e["completed_at"])
        gaps = [_days_between(b, a) for a, b in zip(stamps, stamps[1:])]
        gaps = [g for g in gaps if g is not None]
        mean_gap = round(statistics.fmean(gaps), 3) if gaps else None
        gap_cv = (round(statistics.stdev(gaps) / mean_gap, 3)
                  if len(gaps) > 1 and mean_gap else None)
        scheduled = [e for e in mine if e["is_on_time"] is not None]
        rows.append({
            "operator": operator,
            "n_submissions": len(mine),
            "n_surveys": sum(1 for e in mine if e["fact_table"] == SURVEY),
            "n_grievances": sum(1 for e in mine if e["fact_table"] == GRIEVANCE),
            "n_payment_rates": sum(1 for e in mine if e["fact_table"] == PAYMENT),
            "n_payment_issues": sum(1 for e in mine if e["fact_table"] == PAYMENT_ISSUE),
            "n_other": sum(1 for e in mine if not e["fact_table"]),
            "distinct_subjects": len({e["subject_id"] for e in mine if e["subject_id"]}),
            "first_submission_at": stamps[0] if stamps else None,
            "last_submission_at": stamps[-1] if stamps else None,
            "active_days": len({e["completed_date"] for e in mine if e["completed_date"]}),
            "span_days": _days_between(stamps[-1], stamps[0]) if len(stamps) > 1 else 0.0,
            "mean_gap_days": mean_gap,
            "gap_cv": gap_cv,
            "on_time_rate": (round(sum(1 for e in scheduled if e["is_on_time"]) / len(scheduled), 3)
                             if scheduled else None),
        })
    rows.sort(key=lambda r: (-r["n_submissions"], r["operator"]))
    return rows


# --------------------------------------------------------------------------- #
# Pump schedule
# --------------------------------------------------------------------------- #

def _window_end(enc):
    """Local day the visit becomes overdue: Max scheduled date, else Earliest.

    Same fallback as ``is_on_time``. Avni's dates are local midnight, so the Max
    scheduled moment is the start of this day: a submission on it is late.
    """
    return enc["max_scheduled_date"] or enc["scheduled_date"]


def _next_due_status(as_of_date, due_date, window_end, grace_days):
    if as_of_date is None or (due_date is None and window_end is None):
        return None
    overdue_from = (window_end + datetime.timedelta(days=grace_days)) if window_end else None
    if overdue_from is not None and as_of_date >= overdue_from:
        return "overdue"
    if due_date is not None and as_of_date < due_date:
        return "upcoming"
    return "due"


def _as_of(meta):
    """``(timestamp text, meta key)`` of the reference moment, else ``(None, "")``."""
    for key in ("pulled_at", "last_merged_at"):
        if concepts.parse_datetime(meta.get(key)) is not None:
            return meta[key], key
    return None, ""


def _build_pump_schedule(subject_rows, enc_rows, as_of, tzinfo, grace_days, qc):
    """One row per live Pump: survey counts, timeliness, and the open next visit.

    Built from every live survey encounter regardless of ``include_planned``
    (that flag only filters the fact tables). Status columns are evaluated at the
    snapshot's pull time (see ``_as_of``), not the wall clock, so a rebuild is
    reproducible.
    """
    as_of_at = concepts.parse_datetime(as_of)
    as_of_date = as_of_at.astimezone(tzinfo).date() if as_of_at else None
    if as_of_at is None:
        qc["warnings"].append(
            "meta.pulled_at and meta.last_merged_at missing or unparseable: "
            "pump_schedule status columns are empty.")

    pumps = {r["subject_id"]: r for r in subject_rows if r["subject_type"] == "Pump"}
    by_pump, stray = {}, 0
    for e in enc_rows:
        if e["fact_table"] != SURVEY:
            continue
        if e["subject_id"] in pumps:
            by_pump.setdefault(e["subject_id"], []).append(e)
        else:
            stray += 1

    def local_date(dt):
        return dt.astimezone(tzinfo).date() if dt else None

    rows, multi_open = [], 0
    for sid, pump in pumps.items():
        mine = by_pump.get(sid, [])
        done = sorted((e for e in mine if e["status"] == "completed" and e["completed_at"]),
                      key=lambda e: (e["completed_at"], str(e["encounter_id"])))
        cancelled = [e for e in mine if e["status"] == "cancelled"]
        planned = [e for e in mine if e["status"] == "planned"]
        timed = [e for e in done if e["is_on_time"] is not None]
        n_on_time = sum(1 for e in timed if e["is_on_time"])

        def is_overdue(e):
            return _next_due_status(as_of_date, e["scheduled_date"], _window_end(e),
                                    grace_days) == "overdue"

        nxt = max(planned, default=None,
                  key=lambda e: (e["scheduled_date"] or datetime.date.min,
                                 _window_end(e) or datetime.date.min,
                                 str(e["encounter_id"])))
        if len(planned) > 1:
            multi_open += 1
        due_date = nxt["scheduled_date"] if nxt else None
        window_end = _window_end(nxt) if nxt else None
        status = (_next_due_status(as_of_date, due_date, window_end, grace_days)
                  if nxt else "none")
        scheduled_dates = [e["scheduled_date"] for e in mine if e["scheduled_date"]]
        first, last = (done[0], done[-1]) if done else (None, None)

        rows.append({
            "subject_id": sid,
            "subject_name": pump["subject_name"],
            "village": pump.get("village"),
            "gram_panchayat": pump.get("gram_panchayat"),
            "block": pump.get("block"),
            "district": pump.get("district"),
            "state": pump.get("state"),
            "registration_date": pump.get("registration_date"),
            "as_of_at": as_of_at,
            "as_of_date": as_of_date,
            "n_surveys_scheduled": len(mine),
            "n_surveys_completed": len(done),
            "n_surveys_cancelled": len(cancelled),
            "n_open_planned": len(planned),
            "multiple_open_planned": len(planned) > 1,
            "n_surveys_missed": (sum(1 for e in planned if is_overdue(e))
                                 if as_of_date else None),
            "n_on_time": n_on_time,
            "on_time_rate": round(n_on_time / len(timed), 3) if timed else None,
            "first_survey_due_date": min(scheduled_dates) if scheduled_dates else None,
            "first_completed_at": first["completed_at"] if first else None,
            "first_completed_date": local_date(first["completed_at"]) if first else None,
            "last_completed_at": last["completed_at"] if last else None,
            "last_completed_date": local_date(last["completed_at"]) if last else None,
            "last_submitted_by": last["submitted_by"] if last else None,
            "days_since_last_completed": (_days_between(as_of_at, last["completed_at"])
                                          if last else None),
            "next_due_encounter_id": nxt["encounter_id"] if nxt else None,
            "next_due_date": due_date,
            "next_due_window_end_date": window_end,
            "next_due_status": status,
            "days_overdue": ((as_of_date - window_end).days
                             if status == "overdue" else None),
        })

    qc["pump_schedule"] = {
        "pumps": len(rows),
        "pumps_with_multiple_open_planned": multi_open,
        "survey_encounters_not_on_a_live_pump": stray,
        "by_next_due_status": _counter(r["next_due_status"] for r in rows),
    }
    if multi_open:
        qc["warnings"].append(
            f"{multi_open} pump(s) have more than one open planned survey "
            "(pump_schedule.multiple_open_planned = 1).")
    rows.sort(key=lambda r: tuple(str(r[k] or "") for k in
                                  ("state", "district", "village", "subject_name", "subject_id")))
    return rows


# --------------------------------------------------------------------------- #
# Quality
# --------------------------------------------------------------------------- #

def _quality(ts, qc, raw):
    encounters = ts["encounters"].rows
    surveys = ts[SURVEY].rows
    grievances = ts[GRIEVANCE].rows

    seen, duplicates = set(), []
    for e in encounters:
        if e["encounter_id"] in seen:
            duplicates.append(e["encounter_id"])
        seen.add(e["encounter_id"])

    operators = sorted({e["submitted_by"] for e in encounters if e["submitted_by"]})
    same_day = {}
    for s in surveys:
        key = (s["subject_id"], s["completed_date"])
        same_day[key] = same_day.get(key, 0) + 1

    def flagged(column):
        return sum(1 for s in surveys if s.get(column) is True)

    quality = dict(qc)
    quality.update({
        "row_counts": ts.row_counts(),
        "duplicate_encounter_ids": duplicates,
        "encounters_without_subject": sum(1 for e in encounters if not e["subject_id"]),
        "encounters_by_status": _counter(e["status"] for e in encounters),
        "encounters_by_type": _counter(e["encounter_type"] for e in encounters),
        "distinct_operators": len(operators),
        "operators": operators,
        "orphan_grievance_targets": sum(1 for g in grievances
                                        if g["grievance_target_encounter_id"]
                                        and not g["grievance_target_found"]),
        "orphan_payment_issue_targets": sum(1 for g in ts[PAYMENT_ISSUE].rows
                                            if g["grievance_target_encounter_id"]
                                            and not g["grievance_target_found"]),
        "grievances_without_target": sum(1 for g in grievances
                                         if not g["grievance_target_encounter_id"]),
        "same_pump_same_day_surveys": sum(n - 1 for n in same_day.values() if n > 1),
        "surveys_missing_chlorine": sum(1 for s in surveys
                                        if s["chlorine_residual_mg_l"] is None),
        "flags": {
            "chlorine_out_of_range": flagged("chlorine_out_of_range_flag"),
            "pump_runtime_implausible": flagged("pump_runtime_implausible_flag"),
            "refill_in_future": flagged("refill_in_future_flag"),
            "negative_days_since_refill": sum(
                1 for s in surveys if (s["days_since_last_refill"] or 0) < 0),
        },
        "voided": {"subjects": len(ts["subjects_voided"].rows),
                   "encounters": len(ts["encounters_voided"].rows)},
    })
    if len(operators) <= 1:
        quality["warnings"].append(
            "Only one distinct submitting user: operators appear to share a login, "
            "which blocks the per-operator incentive analysis.")
    if quality["unmapped_concepts"]:
        quality["warnings"].append(
            f"{len(quality['unmapped_concepts'])} concept(s) have no column mapping "
            "(kept in observations_long; add them to concepts.py).")
    if quality["unmapped_encounter_types"]:
        quality["warnings"].append(
            f"{len(quality['unmapped_encounter_types'])} encounter type(s) feed no fact "
            "table (they are still in labelling-app-encounters.csv).")
    return quality


def _counter(values):
    out = {}
    for v in values:
        key = "" if v is None else str(v)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))
