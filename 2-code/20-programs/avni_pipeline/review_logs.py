#!/usr/bin/env python3
"""
review_logs.py
--------------
The review logs the team keeps by hand, rebuilt from Avni: who submitted what,
what the reviewers decided in the Avni app, and what needs following up.

    120-raw/labelling-app-pull_<UTC>.json   approval_statuses[]  (Avni's approval workflow)
    123-clean/                pump_schedule, encounters, observations_long
        |
        |  build_logs()
        v
    <out>/submission_log_<as-of>.csv   one row per pump per 5-day cycle
    <out>/followup_log_<as-of>.csv     one row per issue to follow up
    <out>/approval_log_<as-of>.csv     one row per approval action in Avni

WHERE THE DECISIONS COME FROM
-----------------------------
Reviewers approve or reject submissions in the Avni app. Avni stores each
action as an approval-status record on the form (``Entity ID`` = encounter id):
a Pending record when the form is submitted, created by the submitter's login,
then an Approved or Rejected record created by the reviewer's login. Records
are never rewritten, so the list is the full history. A form's *current*
status is its latest record by ``Status date time``.

THE SUBMISSION LOG
------------------
One row per pump per cycle, with the cycles of ``review.rolling_cycles`` (the
same rules as the review app; see review.py). Columns follow the team's
"Submission Log" tab. ``review_status`` is the current Avni status of the
survey(s) that filled the cycle (``pending`` / ``approved`` / ``rejected``,
several joined with "; " if they disagree), blank when nothing was submitted,
and ``no_approval_record`` if a survey has no approval record at all.

THE FOLLOW-UP LOG
-----------------
One row per issue, in the columns of the team's "Follow-up Log" tab, with the
Avni-derived columns filled in and the call columns left for the team. Issues:

    No submission            a cycle that was missed (window closed, no survey)
    Incorrect submission     a survey whose current status in Avni is Rejected
    Payment issue            a "Raise payment Issue" form, or a grievance
                             naming a payment problem
    Technical / login issue  a grievance saying the survey would not open
    Grievance                any other grievance form

``issue_key`` is stable across exports (``missed:<subject>:<due date>``,
``rejected:<encounter>``, ``form:<encounter>``), so notes the team keeps
against an issue can be carried from one export to the next.

Standard library only.
"""

import csv
import datetime
import json
import os

from . import layout, review
from .concepts import GRIEVANCE, PAYMENT
from .concepts import PAYMENT_ISSUE as PAYMENT_ISSUE_TABLE

IST = review.IST
ONE_DAY = datetime.timedelta(days=1)

SUBMISSION_COLUMNS = [
    "subject_id", "subject_name", "village", "cycle_number", "due_date",
    "window_end", "submission_status", "submitted_dates", "submitted_by",
    "review_status", "review_date", "reviewed_by",
    # beyond the team's tab
    "review_comment", "n_submissions", "encounter_ids", "review_period",
]

FOLLOWUP_COLUMNS = [
    "Follow-up ID", "PO / Village", "Date flagged", "Issue type", "Issue detail",
    "Call date", "Call outcome", "What the PO reported ", "Action taken",
    "Resolution path", "Date closed", "Status",
    # beyond the team's tab
    "issue_key", "subject_id", "subject_name", "encounter_id", "submitted_by",
]

APPROVAL_COLUMNS = [
    "status_at", "status_date", "approval_status", "comment", "actioned_by",
    "entity_type", "encounter_id", "encounter_type", "subject_id",
    "subject_name", "village", "completed_date", "submitted_by",
    "cycle_number", "cycle_due_date", "approval_form",
]

NO_SUBMISSION = "No submission"
INCORRECT = "Incorrect submission"
TECHNICAL = "Technical / login issue"
PAYMENT_ISSUE = "Payment issue"
GRIEVANCE_ISSUE = "Grievance"


# --------------------------------------------------------------------------- #
# Approval records
# --------------------------------------------------------------------------- #

def _ist_date(stamp):
    if not stamp:
        return ""
    when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return when.astimezone(IST).date().isoformat()


def _order(rec):
    return (rec.get("Status date time") or "",
            (rec.get("audit") or {}).get("Last modified at") or "")


def latest_by_entity(approvals):
    """``{encounter id: its latest approval record}``."""
    latest = {}
    for rec in sorted(approvals, key=_order):
        latest[rec.get("Entity ID")] = rec
    return latest


def _status(rec):
    return (rec.get("Approval status") or "").strip().lower() if rec else ""


def _actor(rec):
    return (rec.get("audit") or {}).get("Created by") or ""


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def _form_answers(clean_dir, encounters):
    """``{encounter id: "question: answer; ..."}`` from labelling-app-observations_long.csv.

    An answer that is another form's id (the payment-issue form asks which
    survey it is about) is shown as that form and its date instead.
    """
    out = {}
    for obs in review._read_csv(os.path.join(clean_dir, layout.table_file("observations_long"))):
        if obs.get("media_url"):
            continue
        value = obs.get("value_text") or obs.get("value_num") or obs.get("value_date")
        if value in encounters:
            ref = encounters[value]
            form = ref.get("encounter_type") or "form"
            if ref.get("completed_date"):
                value = f"{form} of {ref['completed_date']}"
            else:
                state = "cancelled" if ref.get("status") == "cancelled" else "not submitted"
                value = f"{form} due {ref.get('scheduled_date') or '?'} ({state})"
        if value:
            out.setdefault(obs["encounter_id"], []).append(f"{obs['concept_name']}: {value}")
    return {k: "; ".join(v) for k, v in out.items()}


def _grievance_issue(grievance_row):
    """Issue type for a grievance form, from the fact_grievance flags."""
    flags = grievance_row or {}
    if flags.get("sgrv_incorrect_payment") == "1" or flags.get("sgrv_uploaded_no_payment") == "1":
        return PAYMENT_ISSUE
    if flags.get("grv_cannot_open_survey") == "1":
        return TECHNICAL
    return GRIEVANCE_ISSUE


def build_logs(clean_dir, approvals, villages=None):
    """Return ``(as_of_date, submission_rows, followup_rows, approval_rows, notes)``.

    ``villages``, if given, keeps only pumps in those villages (case-insensitive),
    in all three logs.
    """
    data = review.build_review(clean_dir)
    if villages:
        wanted = {v.strip().lower() for v in villages}
        data["items"] = [i for i in data["items"] if (i["village"] or "").lower() in wanted]
        data["unscheduled_pumps"] = [p for p in data["unscheduled_pumps"]
                                     if (p["village"] or "").lower() in wanted]
        unknown = wanted - {v.lower() for v in data["villages"]}
    as_of = data["as_of_date"]
    latest = latest_by_entity(approvals)
    encounters = {e["encounter_id"]: e for e in
                  review._read_csv(os.path.join(clean_dir, layout.table_file("encounters")))}
    pumps = {p["subject_id"]: p for p in
             review._read_csv(os.path.join(clean_dir, layout.table_file("pump_schedule")))}
    grievances = {g["encounter_id"]: g for g in
                  review._read_csv(os.path.join(clean_dir, layout.table_file("fact_grievance")))}
    answers = _form_answers(clean_dir, encounters)
    notes = []
    if villages and unknown:
        notes.append(f"no pump in village(s): {', '.join(sorted(unknown))}")

    submissions, followups, cycle_of = [], [], {}
    for item in data["items"]:
        subs = item["submissions"]
        if item["kind"] == review.CYCLE_ITEM:
            records = [latest.get(s["encounter_id"]) for s in subs]
            statuses = [_status(r) or "no_approval_record" for r in records]
            decided = [r for r in records if r and _status(r) not in ("", "pending")]
            for s in subs:
                cycle_of[s["encounter_id"]] = (item["cycle_number"], item["cycle_due_date"])
            submissions.append({
                "subject_id": item["subject_id"],
                "subject_name": item["subject_name"],
                "village": item["village"],
                "cycle_number": item["cycle_number"],
                "due_date": item["cycle_due_date"],
                "window_end": item["cycle_end_date"],
                "submission_status": item["timeliness"],
                "submitted_dates": "; ".join(review._unique(s["completed_date"] for s in subs)),
                "submitted_by": "; ".join(review._unique(s["submitted_by"] for s in subs)),
                "review_status": "; ".join(review._unique(statuses)),
                "review_date": "; ".join(review._unique(
                    _ist_date(r.get("Status date time")) for r in decided)),
                "reviewed_by": "; ".join(review._unique(_actor(r) for r in decided)),
                "review_comment": "; ".join(review._unique(
                    r.get("Approval status comment") or "" for r in decided)),
                "n_submissions": len(subs),
                "encounter_ids": "; ".join(s["encounter_id"] for s in subs),
                "review_period": item["review_period"],
            })
            if item["timeliness"] == review.MISSED:
                end = datetime.date.fromisoformat(item["cycle_end_date"])
                followups.append(_followup(
                    item, (end + ONE_DAY).isoformat(), NO_SUBMISSION,
                    f"No survey for cycle {item['cycle_number']} "
                    f"(due {item['cycle_due_date']}, window closed {item['cycle_end_date']})",
                    f"missed:{item['subject_id']}:{item['cycle_due_date']}"))
            for s, rec in zip(subs, records):
                if _status(rec) == "rejected":
                    comment = rec.get("Approval status comment") or "no reason given"
                    followups.append(_followup(
                        item, _ist_date(rec.get("Status date time")), INCORRECT,
                        f"Survey of {s['completed_date']} (cycle {item['cycle_number']}) "
                        f"rejected in Avni by {_actor(rec)}: {comment}",
                        f"rejected:{s['encounter_id']}", s))
        else:
            s = subs[0]
            enc = encounters.get(s["encounter_id"], {})
            if s["fact_table"] == PAYMENT:
                continue                      # a rate-chart change, not an issue
            if s["fact_table"] == GRIEVANCE:
                kind = _grievance_issue(grievances.get(s["encounter_id"]))
            elif (s["fact_table"] == PAYMENT_ISSUE_TABLE
                  or "payment" in (enc.get("encounter_type") or "").lower()):
                kind = PAYMENT_ISSUE
            else:
                kind = GRIEVANCE_ISSUE
            detail = f"{enc.get('encounter_type') or 'Form'} submitted in Avni"
            if answers.get(s["encounter_id"]):
                detail += f" -- {answers[s['encounter_id']]}"
            followups.append(_followup(item, s["completed_date"], kind, detail,
                                       f"form:{s['encounter_id']}", s))

    if data["unscheduled_pumps"]:
        notes.append(f"{len(data['unscheduled_pumps'])} pump(s) have no first survey due "
                     "date yet, so they have no cycles in the submission log.")

    followups.sort(key=lambda r: (r["Date flagged"], r["PO / Village"], r["issue_key"]))
    for n, row in enumerate(followups, 1):
        row["Follow-up ID"] = n

    approval_rows = []
    for rec in sorted(approvals, key=_order):
        eid = rec.get("Entity ID") or ""
        enc = encounters.get(eid, {})
        pump = pumps.get(enc.get("subject_id"), {})
        if villages and (pump.get("village") or "").lower() not in wanted:
            continue
        cycle_number, cycle_due = cycle_of.get(eid, ("", ""))
        obs = rec.get("observations")
        approval_rows.append({
            "status_at": rec.get("Status date time") or "",
            "status_date": _ist_date(rec.get("Status date time")),
            "approval_status": _status(rec),
            "comment": rec.get("Approval status comment") or "",
            "actioned_by": _actor(rec),
            "entity_type": rec.get("Entity type") or "",
            "encounter_id": eid,
            "encounter_type": enc.get("encounter_type", ""),
            "subject_id": enc.get("subject_id", ""),
            "subject_name": enc.get("subject_name", ""),
            "village": pump.get("village", ""),
            "completed_date": enc.get("completed_date", ""),
            "submitted_by": enc.get("submitted_by", ""),
            "cycle_number": cycle_number,
            "cycle_due_date": cycle_due,
            "approval_form": json.dumps(obs, ensure_ascii=False, sort_keys=True) if obs else "",
        })
    unmatched = sum(1 for r in approval_rows if not r["encounter_type"])
    if unmatched:
        notes.append(f"{unmatched} approval record(s) point at a form not in labelling-app-encounters.csv "
                     "(voided, or not a general encounter); kept in the approval log.")
    return as_of, submissions, followups, approval_rows, notes


def _followup(item, flagged, kind, detail, key, submission=None):
    submission = submission or {}
    return {
        "Follow-up ID": "", "PO / Village": item["village"] or item["subject_name"],
        "Date flagged": flagged, "Issue type": kind, "Issue detail": detail,
        "Call date": "", "Call outcome": "", "What the PO reported ": "",
        "Action taken": "", "Resolution path": "", "Date closed": "", "Status": "Open",
        "issue_key": key, "subject_id": item["subject_id"],
        "subject_name": item["subject_name"],
        "encounter_id": submission.get("encounter_id", ""),
        "submitted_by": submission.get("submitted_by", ""),
    }


# --------------------------------------------------------------------------- #
# Write
# --------------------------------------------------------------------------- #

def _write(path, columns, rows):
    # utf-8-sig so Excel opens non-ASCII free text correctly
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_logs(out_dir, as_of, submissions, followups, approval_rows):
    """Write the three logs, named by the pull date. Returns the paths."""
    os.makedirs(out_dir, exist_ok=True)
    stamp = as_of.replace("-", "")
    return [
        _write(os.path.join(out_dir, f"submission_log_{stamp}.csv"),
               SUBMISSION_COLUMNS, submissions),
        _write(os.path.join(out_dir, f"followup_log_{stamp}.csv"),
               FOLLOWUP_COLUMNS, followups),
        _write(os.path.join(out_dir, f"approval_log_{stamp}.csv"),
               APPROVAL_COLUMNS, approval_rows),
    ]
