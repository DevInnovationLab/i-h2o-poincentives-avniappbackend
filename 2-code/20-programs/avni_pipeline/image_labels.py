#!/usr/bin/env python3
"""
image_labels.py
---------------
Labels that reviewers give to individual field photos in the review app.

    review UI, one radio-button group per photo
        |
        |  LabelStore.record()
        v
    120-raw/labelling-app-reviews/image_labels.csv     append-only, one row per labelling event

A photo is identified by its media file name (``<uuid>.jpg``), which comes from
its S3 key and so is stable across pulls. Each row also carries the
encounter, pump and photo question it was seen with, so the log can be
read without joining back to the tables. The current label of a photo is the
latest row for it; choosing "clear label" appends a row with an empty label.

LABEL OPTIONS
-------------
DEFAULT_OPTIONS applies to every photo. To change it without touching code,
put ``label_options.json`` next to the log::

    {
      "default": [{"value": "ok", "label": "Clear, shows what was asked"}, ...],
      "by_question": {
        "cartridge": [{"value": "tablets_visible", "label": "Tablets visible"}, ...]
      }
    }

A ``by_question`` key matches any photo question that contains it
(case-insensitive); the first match wins, otherwise ``default`` applies.
Values are what the log stores; labels are what the reviewer sees. Changing
the options never rewrites the log: a photo labelled with a value that is no
longer offered keeps it, and the page shows it as such.
"""

import csv
import json
import os
import threading
import uuid

from .review import ReviewError, _read_csv, utc_now

LABEL_LOG_NAME = "image_labels.csv"
OPTIONS_NAME = "label_options.json"

LABEL_COLUMNS = ["event_id", "recorded_at", "media_file", "label", "note", "reviewer",
                 "question", "encounter_id", "subject_id", "subject_name", "village",
                 "completed_date", "submitted_by"]

# The current-labels table (one row per labelled photo) used by exports.
CURRENT_COLUMNS = ["media_file", "label", "label_text", "note", "reviewer", "labelled_at",
                   "question", "encounter_id", "subject_id", "subject_name", "village",
                   "completed_date", "submitted_by"]

DEFAULT_OPTIONS = [
    {"value": "ok", "label": "Clear, shows what was asked"},
    {"value": "unclear", "label": "Blurry, dark or cropped"},
    {"value": "wrong_photo", "label": "Wrong photo (not what was asked)"},
    {"value": "reused", "label": "Reused from an earlier submission"},
    {"value": "issue", "label": "Shows a problem to follow up"},
]


def photo_index(model):
    """``{media file: context}`` for every photo in the review model."""
    index = {}
    for item in model["items"]:
        for sub in item["submissions"]:
            for answer in sub["answers"]:
                for name in answer["photos"]:
                    index.setdefault(name, {
                        "question": answer["question"],
                        "encounter_id": sub["encounter_id"],
                        "subject_id": item["subject_id"],
                        "subject_name": item["subject_name"],
                        "village": item["village"],
                        "completed_date": sub["completed_date"],
                        "submitted_by": sub["submitted_by"],
                    })
    return index


class LabelStore(object):
    """``image_labels.csv`` (and optional ``label_options.json``) in ``review_dir``."""

    def __init__(self, review_dir):
        self.review_dir = review_dir
        self.log_path = os.path.join(review_dir, LABEL_LOG_NAME)
        self.options_path = os.path.join(review_dir, OPTIONS_NAME)
        self._lock = threading.Lock()
        if os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8", newline="") as fh:
                header = next(csv.reader(fh), None)
            if header and header != LABEL_COLUMNS:
                raise ReviewError(f"{self.log_path} has unexpected columns {header}; "
                                  f"expected {LABEL_COLUMNS}. Refusing to append to it.")

    # ---- options -----------------------------------------------------------
    def options(self):
        """``{"default": [...], "by_question": {...}}``, validated."""
        config = {"default": DEFAULT_OPTIONS, "by_question": {}}
        if os.path.exists(self.options_path):
            with open(self.options_path, encoding="utf-8") as fh:
                try:
                    loaded = json.load(fh)
                except ValueError as err:
                    raise ReviewError(f"{self.options_path} is not valid JSON: {err}")
            config["default"] = loaded.get("default") or DEFAULT_OPTIONS
            config["by_question"] = loaded.get("by_question") or {}
        for opts in [config["default"], *config["by_question"].values()]:
            if not all(isinstance(o, dict) and o.get("value") for o in opts):
                raise ReviewError(f"{self.options_path}: every option needs a 'value'")
        return config

    def options_for(self, question, config=None):
        config = config or self.options()
        q = (question or "").lower()
        for key, opts in config["by_question"].items():
            if key.lower() in q:
                return opts
        return config["default"]

    # ---- log ---------------------------------------------------------------
    def current(self):
        """``{media file: latest event}``; photos whose label was cleared are left out."""
        latest = {}
        for ev in _read_csv(self.log_path):
            latest[ev["media_file"]] = ev
        return {name: ev for name, ev in latest.items() if ev["label"]}

    def record(self, media_file, label, note, reviewer, model):
        """Append one labelling event. ``label`` empty clears the photo's label."""
        label = (label or "").strip()
        note = (note or "").strip()
        reviewer = (reviewer or "").strip()
        if not reviewer:
            raise ReviewError("enter your name as reviewer before labelling")
        context = photo_index(model).get(media_file)
        if context is None:
            raise ReviewError(f"no photo {media_file!r} in the current data")
        allowed = {o["value"] for o in self.options_for(context["question"])}
        if label and label not in allowed:
            raise ReviewError(f"label {label!r} is not offered for this photo "
                              f"(choose from {sorted(allowed)})")
        row = {"event_id": uuid.uuid4().hex, "recorded_at": utc_now(),
               "media_file": media_file, "label": label, "note": note,
               "reviewer": reviewer, **context}
        with self._lock:
            os.makedirs(self.review_dir, exist_ok=True)
            new_file = not os.path.exists(self.log_path) or os.path.getsize(self.log_path) == 0
            with open(self.log_path, "a", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=LABEL_COLUMNS, lineterminator="\n")
                if new_file:
                    writer.writeheader()
                writer.writerow(row)
                fh.flush()
                os.fsync(fh.fileno())
        return row if label else None

    def current_rows(self):
        """The current-labels table (CURRENT_COLUMNS), oldest label first."""
        config = self.options()
        rows = []
        for name, ev in sorted(self.current().items(), key=lambda kv: kv[1]["recorded_at"]):
            text = {o["value"]: o.get("label", o["value"])
                    for o in self.options_for(ev["question"], config)}
            rows.append({**{k: ev.get(k, "") for k in CURRENT_COLUMNS},
                         "label_text": text.get(ev["label"], ev["label"]),
                         "labelled_at": ev["recorded_at"]})
        return rows
