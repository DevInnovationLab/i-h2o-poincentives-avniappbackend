#!/usr/bin/env python3
"""
review.py
---------
The submission model behind the review app and the Avni review logs: which
5-day cycle each pump survey fills, and which review period it falls in.

    123-clean/labelling-app-pump_schedule.csv  labelling-app-encounters.csv  labelling-app-observations_long.csv
    120-raw/media/                (photos; see layout.py)
        |
        |  build_review()               rolling cycles per pump, review periods
        v
    review app (21-wrangling/21-12-avni/review_app.py)     browse submissions, label photos
    review logs (avni_pipeline/review_logs.py)  Avni approvals per cycle

Approving and rejecting happen in the Avni app, not here; ``Main.py logs``
downloads those decisions. This module records nothing.

THE REVIEW MODEL
----------------
Cycles follow Avni's rolling schedule: the next survey is due CYCLE_DAYS after
the previous one was submitted, not on a fixed grid. Per pump, on India
calendar dates:

- Cycle 1 is due on the pump's first survey due date (the
  ``first_survey_due_date`` column of labelling-app-pump_schedule.csv).
- A cycle due on D accepts surveys up to ``D + CYCLE_DAYS - 1``. Its window
  opens with no lower bound for cycle 1 (an early first survey counts), the day
  after the previous cycle's submission date if that cycle was submitted, or
  on D itself if it was missed.
- The earliest survey in the window fulfils the cycle on its date S. Further
  surveys on the same date S are extra submissions in that cycle; a survey on
  a later date belongs to the next cycle (and fills it early).
- The next cycle is due ``S + CYCLE_DAYS`` if this one was submitted (but
  never on or before D, which only a first survey CYCLE_DAYS or more days
  early could cause), and ``D + CYCLE_DAYS`` if it was missed. A cycle still open on the pull date is
  in progress and is the pump's last.

Cycles are generated while their due date is on or before the pull date, plus
one more if a survey has already filled it early. **The cycle is the unit of
review**: one row per pump per cycle in the review logs, however many surveys
came in. Its timeliness:

    on_time      submitted on or before the due date
    overdue      submitted after the due date (days_late = S - D)
    missed       no survey, and the window closed before the pull date
    in_progress  no survey yet, and the window was still open on the pull date

Other forms on a pump (grievance, payment issue) sit outside the cycles; they
are items of their own.

Items are grouped into review periods that end on the REVIEW_DAYS of each
month, India time. A cycle belongs to the period its due date falls in, start
inclusive: the period reviewed on the 13th covers due dates from the 27th of the
previous month to the 12th; the one reviewed on the 27th covers the 13th to the
26th. Items with no cycle are placed by their submission date.

"Now" is always the pull date (``as_of_date`` in labelling-app-pump_schedule.csv), never the
wall clock, so the same snapshot always gives the same cycles.

ITEM IDS
--------
Items are keyed by ``item_id``: ``cycle:<subject_id>:<due date>`` for a cycle
and the Avni ``encounter_id`` for an other-form item. Because due dates follow
the submission history, a re-pull in which a survey was edited, back-dated or
voided can move a cycle's due date, and with it the cycle's item_id.

USAGE
-----
    from avni_pipeline import review

    model = review.build_review("1-data/12-avni/123-clean")   # media: ../120-raw/media
    for item in model["items"]:
        ...
"""

import csv
import datetime
import os

from . import layout, media
from .concepts import SURVEY

CYCLE_DAYS = 5
REVIEW_DAYS = (13, 27)            # review dates, days of the month (India time)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

# item kinds
CYCLE_ITEM, OTHER_ITEM = "cycle", "other_form"
# timeliness labels
ON_TIME, OVERDUE, MISSED, IN_PROGRESS = "on_time", "overdue", "missed", "in_progress"

ONE_DAY = datetime.timedelta(days=1)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _date(text):
    return datetime.date.fromisoformat(text) if text else None


# --------------------------------------------------------------------------- #
# Review periods
# --------------------------------------------------------------------------- #

def review_period(day):
    """``(review_date, first_day, last_day)`` of the period ``day`` falls in.

    Start inclusive: a period runs from one review date up to the day before
    the next, and is reviewed on that next date.
    """
    first, second = REVIEW_DAYS
    if day.day < first:
        review = day.replace(day=first)
    elif day.day < second:
        review = day.replace(day=second)
    else:
        nxt = (day.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        review = nxt.replace(day=first)
    if review.day == second:
        start = review.replace(day=first)
    else:
        prev = review.replace(day=1) - ONE_DAY
        start = prev.replace(day=second)
    return review, start, review - ONE_DAY


# --------------------------------------------------------------------------- #
# Submissions
# --------------------------------------------------------------------------- #

def present_media(media_dir):
    """File names of the photos actually on disk in ``media_dir``.

    Checks the folder, not ``_media_manifest.csv``. sync_box.py copies into Box
    without deleting, so Box's media/ keeps every photo any earlier build
    downloaded -- including ones since purged from S3, which the latest
    manifest records as failed.
    """
    if not media_dir or not os.path.isdir(media_dir):
        return set()
    return {name for name in os.listdir(media_dir)
            if not name.startswith(("_", ".")) and not name.endswith(".part")
            and os.path.splitext(name)[1].lower() in media.MEDIA_EXT}


def load_submissions(clean_dir, media_dir=None):
    """Every completed encounter in ``clean_dir``, oldest first, with its answers.

    Each submission is a plain dict of the encounter's identifying columns and
    ``answers``: one entry per question in form order, multi-selects joined,
    photo answers resolved to local media file names (``photos``) where the
    file is in ``media_dir`` and counted as missing (``photos_missing``) where
    not. ``media_dir`` defaults to ``layout.media_next_to(clean_dir)``.
    """
    on_disk = present_media(media_dir or layout.media_next_to(clean_dir))
    answers = {}
    for obs in _read_csv(os.path.join(clean_dir, layout.table_file("observations_long"))):
        by_concept = answers.setdefault(obs["encounter_id"], {})
        entry = by_concept.setdefault(obs["concept_name"], {
            "question": obs["concept_name"], "values": [], "photos": [],
            "photos_missing": 0})
        url = obs.get("media_url") or ""
        if url:
            if media.local_name(url) in on_disk:
                entry["photos"].append(media.local_name(url))
            else:
                entry["photos_missing"] += 1
        else:
            entry["values"].append(obs.get("value_text") or "")

    submissions = []
    for enc in _read_csv(os.path.join(clean_dir, layout.table_file("encounters"))):
        if enc.get("status") != "completed" or enc.get("voided") == "1":
            continue
        submissions.append({
            **{k: enc.get(k, "") for k in (
                "encounter_id", "subject_id", "subject_type", "encounter_type",
                "form_version", "fact_table", "submitted_by", "completed_at",
                "completed_date", "last_modified_at")},
            "answers": list(answers.get(enc["encounter_id"], {}).values()),
        })
    submissions.sort(key=lambda s: s["completed_at"])
    return submissions


# --------------------------------------------------------------------------- #
# Cycles and items
# --------------------------------------------------------------------------- #

PUMP_FIELDS = ("subject_id", "subject_name", "village", "gram_panchayat", "district", "state")


def _item(kind, item_id, pump, place_on, submissions, **fields):
    review, start, end = review_period(place_on)
    item = {k: pump.get(k, "") for k in PUMP_FIELDS}
    item.update(item_id=item_id, kind=kind, review_period=review.isoformat(),
                period_start=start.isoformat(), period_end=end.isoformat(),
                cycle_number="", cycle_due_date="", cycle_end_date="",
                next_due_date="", timeliness="", days_late="",
                submissions=submissions)
    item.update(fields)
    return item


def rolling_cycles(start, surveys, as_of, cycle_days=CYCLE_DAYS):
    """The rolling cycles of one pump, oldest first, as plain dicts.

    ``start`` is the first due date, ``surveys`` the pump's completed surveys
    (any order) and ``as_of`` the pull date. Every survey lands in exactly one
    cycle. See the module docstring for the rules.
    """
    step = datetime.timedelta(days=cycle_days)
    surveys = sorted(surveys, key=lambda s: (s["completed_date"], s["completed_at"]))
    cycles, i, n, due = [], 0, len(surveys), start
    # Each window opens where the previous one stopped taking surveys, so the
    # next unassigned survey is always on or after the current window start.
    # Keep going past the pull date only while a survey has already filled the
    # next cycle early.
    while due <= as_of or i < n:
        last = due + step - ONE_DAY
        if i < n and _date(surveys[i]["completed_date"]) <= last:
            done = _date(surveys[i]["completed_date"])
            j = i
            while j < n and _date(surveys[j]["completed_date"]) == done:
                j += 1
            in_cycle, i = surveys[i:j], j
            late = max((done - due).days, 0)
            timeliness = ON_TIME if late == 0 else OVERDUE
            # A first survey CYCLE_DAYS or more days early would put the next
            # due date on or before this one (and reuse its item_id): due
            # dates must strictly increase.
            nxt = max(done + step, due + ONE_DAY)
        else:
            in_cycle, late = [], ""
            timeliness = MISSED if last < as_of else IN_PROGRESS
            nxt = due + step
        cycles.append({"cycle_number": len(cycles) + 1, "cycle_due_date": due,
                       "cycle_end_date": last, "next_due_date": nxt,
                       "timeliness": timeliness, "days_late": late,
                       "submissions": in_cycle})
        if timeliness == IN_PROGRESS:
            break
        due = nxt
    return cycles


def build_review(clean_dir, cycle_days=CYCLE_DAYS, media_dir=None):
    """Everything the UI shows: pumps, review periods and review items.

    Photos are looked up in ``media_dir`` (default
    ``layout.media_next_to(clean_dir)``, i.e. ``../120-raw/media``).

    Needs ``labelling-app-pump_schedule.csv`` (written by the pipeline since the pump
    schedule table was added); raises ``ReviewError`` without it.
    """
    pumps = _read_csv(os.path.join(clean_dir, layout.table_file("pump_schedule")))
    if not pumps:
        raise ReviewError(
            f"no labelling-app-pump_schedule.csv in {clean_dir}: rebuild the tables with the "
            "current pipeline (python3 Main.py tables) and publish them.")
    as_of = _date(pumps[0]["as_of_date"])
    if as_of is None:
        raise ReviewError("labelling-app-pump_schedule.csv has no as_of_date (the pull time is unknown)")

    by_subject = {}
    for sub in load_submissions(clean_dir, media_dir):
        by_subject.setdefault(sub["subject_id"], []).append(sub)

    items, unscheduled = [], []
    for pump in pumps:
        subs = by_subject.get(pump["subject_id"], [])
        surveys = [s for s in subs if s["fact_table"] == SURVEY]
        for s in subs:
            if s["fact_table"] != SURVEY:
                items.append(_item(OTHER_ITEM, s["encounter_id"], pump,
                                   _date(s["completed_date"]), [s]))

        start = _date(pump["first_survey_due_date"])
        if start is None:
            unscheduled.append({k: pump.get(k, "") for k in PUMP_FIELDS})
            continue
        for c in rolling_cycles(start, surveys, as_of, cycle_days):
            due = c["cycle_due_date"]
            items.append(_item(
                CYCLE_ITEM, f"cycle:{pump['subject_id']}:{due.isoformat()}", pump, due,
                c["submissions"], cycle_number=c["cycle_number"],
                cycle_due_date=due.isoformat(),
                cycle_end_date=c["cycle_end_date"].isoformat(),
                next_due_date=c["next_due_date"].isoformat(),
                timeliness=c["timeliness"], days_late=c["days_late"]))

    def sort_key(i):
        first = (i["submissions"] or [{}])[0]
        return (i["review_period"], i["village"], i["subject_name"], i["subject_id"],
                i["cycle_due_date"] or first.get("completed_date", ""),
                first.get("completed_at", ""))
    items.sort(key=sort_key)

    periods = {}
    for it in items:
        periods.setdefault(it["review_period"], (it["period_start"], it["period_end"]))
    current, cur_start, cur_end = review_period(as_of)
    periods.setdefault(current.isoformat(), (cur_start.isoformat(), cur_end.isoformat()))
    period_list = [{"review_date": r, "start": s, "end": e, "complete": r <= as_of.isoformat()}
                   for r, (s, e) in sorted(periods.items(), reverse=True)]
    complete = [p["review_date"] for p in period_list if p["complete"]]

    return {
        "as_of_date": as_of.isoformat(),
        "cycle_days": cycle_days,
        "review_days": list(REVIEW_DAYS),
        "periods": period_list,
        "default_period": complete[0] if complete else period_list[-1]["review_date"],
        "villages": sorted({p["village"] for p in pumps if p["village"]}),
        "unscheduled_pumps": unscheduled,
        "items": items,
    }


class ReviewError(ValueError):
    """Bad input to the review app (unknown photo, label or field)."""


def _unique(values):
    seen = []
    for v in values:
        if v and v not in seen:
            seen.append(v)
    return seen
