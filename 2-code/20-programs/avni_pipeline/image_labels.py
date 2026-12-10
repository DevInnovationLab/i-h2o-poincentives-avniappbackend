#!/usr/bin/env python3
"""
image_labels.py
---------------
Labels that people give to individual field photos in the review app.

    review UI, a few label fields per photo
        |
        |  LabelStore.record()
        v
    120-raw/labelling-app-reviews/image_labels.csv     append-only, one row per field set or cleared

A photo is identified by its media file name (``<uuid>.jpg``), which comes from
its S3 key and so is stable across pulls. Each row also carries the
encounter, pump and photo question it was seen with, so the log can be read
without joining back to the tables.

LABEL FIELDS DEPEND ON THE PHOTO
--------------------------------
What a photo can be labelled with depends on the form question it answers,
because each question asks for a different picture:

    question contains            fields
    ---------------------------  ---------------------------------------------
    (every photo)                photo        clear / blurry / wrong / reused
    "chlorine test"              kit          Aquasol AE 409 / Chloroscope
                                 reading_ppm  the shades printed on that kit
    "old chlorine tablets"       pellets_visible  0%, 1-25%, ... 76-100%
                                 shown_as     on paper (as asked) / in cartridge
    "cartridge",                 tablet       visible intact / cracked / none
    "steps to add chlorine"      view         from above (as asked) / other
    "damaged or leaking"         problem      leak / broken part / rust / none

The two chlorine test kits in use print different scales, so ``reading_ppm``
offers only the shades of the kit picked: Aquasol AE 409 strips read 0.05,
0.1, 0.2, 0.4, 0.7, 1.0, 2.0, 3.0, 4.0, 5.0 ppm; Chloroscope wells read 0.1,
0.2, 0.5, 1.0, 1.5, 2.0 ppm. An option with ``when`` is offered only while the
field named by ``depends_on`` has one of those values; changing the kit clears
a reading that the new kit cannot show.

The current value of a field is its latest row; clearing a field appends a row
with an empty value.

CHANGING THE FIELDS
-------------------
LABEL_CONFIG below is the default. To change it without touching code, put
``label_options.json`` next to the log, in the same shape::

    {
      "common": [ {field}, ... ],                 shown for every photo
      "by_question": [
        {"match": ["chlorine test"], "fields": [ {field}, ... ]},
        ...
      ]
    }

    field = {"id": "kit", "label": "Test kit",
             "options": [{"value": "aquasol", "label": "Aquasol AE 409"}, ...],
             "depends_on": "kit"}            optional; options then carry
                                             "when": ["aquasol", ...]

A ``match`` string matches any question that contains it (case-insensitive);
the first matching entry wins. Values are what the log stores; labels are what
people see. Changing the fields never rewrites the log: a value that is no
longer offered is kept and shown as such.
"""

import csv
import json
import os
import threading
import uuid

from .review import ReviewError, _read_csv, utc_now

LABEL_LOG_NAME = "image_labels.csv"
OPTIONS_NAME = "label_options.json"

LABEL_COLUMNS = ["event_id", "recorded_at", "media_file", "field", "value", "labelled_by",
                 "question", "encounter_id", "subject_id", "subject_name", "village",
                 "completed_date", "submitted_by"]

# Context columns of the current-labels table; one column per field id follows.
CONTEXT_COLUMNS = ["media_file", "question", "encounter_id", "subject_id", "subject_name",
                   "village", "completed_date", "submitted_by", "labelled_by", "labelled_at"]


def _opts(*pairs, when=None):
    return [{"value": v, "label": l, **({"when": when} if when else {})} for v, l in pairs]


AQUASOL, CHLOROSCOPE = "aquasol", "chloroscope"
_BOTH = [AQUASOL, CHLOROSCOPE, "other"]

TABLET_FIELDS = [
    {"id": "tablet", "label": "Tablet in the cartridge", "options": _opts(
        ("visible_intact", "Tablet visible, intact"),
        ("visible_broken", "Tablet visible, cracked or broken"),
        ("none_visible", "No tablet visible (empty)"),
        ("cant_tell", "Can't tell"))},
    {"id": "view", "label": "Angle", "options": _opts(
        ("from_above", "From above, as asked"),
        ("other_angle", "Not from above"))},
]

LABEL_CONFIG = {
    "common": [
        {"id": "photo", "label": "Photo", "options": _opts(
            ("clear", "Clear, shows what was asked"),
            ("unclear", "Blurry, dark or too far away"),
            ("wrong_photo", "Wrong photo (not what was asked)"),
            ("reused", "Reused from an earlier submission"))},
    ],
    "by_question": [
        {"match": ["chlorine test"], "fields": [
            {"id": "kit", "label": "Test kit", "options": _opts(
                (AQUASOL, "Aquasol AE 409 (colour strips)"),
                (CHLOROSCOPE, "Chloroscope (round wells)"),
                ("other", "Other / can't tell"))},
            {"id": "reading_ppm", "label": "Reading (ppm)", "depends_on": "kit", "options":
                _opts(("below_scale", "No colour (below the lowest shade)"), when=_BOTH)
                + _opts(("0.05", "0.05"), when=[AQUASOL])
                + _opts(("0.1", "0.1"), ("0.2", "0.2"), when=[AQUASOL, CHLOROSCOPE])
                + _opts(("0.4", "0.4"), when=[AQUASOL])
                + _opts(("0.5", "0.5"), when=[CHLOROSCOPE])
                + _opts(("0.7", "0.7"), when=[AQUASOL])
                + _opts(("1.0", "1.0"), when=[AQUASOL, CHLOROSCOPE])
                + _opts(("1.5", "1.5"), when=[CHLOROSCOPE])
                + _opts(("2.0", "2.0"), when=[AQUASOL, CHLOROSCOPE])
                + _opts(("3.0", "3.0"), ("4.0", "4.0"), ("5.0", "5.0"), when=[AQUASOL])
                + _opts(("above_scale", "Darker than the highest shade"),
                        ("off_colour", "Colour not on the scale"),
                        ("unreadable", "Can't read"), when=_BOTH)},
        ]},
        {"match": ["old chlorine tablets"], "fields": [
            {"id": "pellets_visible", "label": "Pellets visible", "options": _opts(
                ("0", "0% (none)"), ("1-25", "1-25%"), ("26-50", "26-50%"),
                ("51-75", "51-75%"), ("76-100", "76-100%"))},
            {"id": "shown_as", "label": "Shown as", "options": _opts(
                ("on_paper", "Tablets on paper, as asked"),
                ("in_cartridge", "Still in the cartridge"),
                ("other", "Other"))},
        ]},
        {"match": ["cartridge", "steps to add chlorine"], "fields": TABLET_FIELDS},
        {"match": ["damaged or leaking"], "fields": [
            {"id": "problem", "label": "Main problem visible", "options": _opts(
                ("leak", "Leak or water escaping"),
                ("broken_part", "Cracked or broken part"),
                ("rust", "Rust or corrosion"),
                ("none_visible", "No damage visible"),
                ("cant_tell", "Can't tell"))},
        ]},
    ],
}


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


def _validate(config, where):
    def fields_ok(fields):
        ids = [f.get("id") for f in fields if isinstance(f, dict)]
        if len(ids) != len(fields) or not all(ids) or len(set(ids)) != len(ids):
            raise ReviewError(f"{where}: every field needs a unique 'id'")
        for f in fields:
            opts = f.get("options")
            if not opts or not all(isinstance(o, dict) and o.get("value") for o in opts):
                raise ReviewError(f"{where}: field {f['id']!r} needs options with a 'value'")
            if f.get("depends_on") and f["depends_on"] not in ids:
                raise ReviewError(f"{where}: field {f['id']!r} depends on unknown "
                                  f"field {f['depends_on']!r}")
    for entry in config.get("by_question", []):
        if not entry.get("match"):
            raise ReviewError(f"{where}: every by_question entry needs 'match'")
        fields_ok(config.get("common", []) + entry.get("fields", []))
    fields_ok(config.get("common", []))
    return config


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

    # ---- fields ------------------------------------------------------------
    def config(self):
        """The label configuration: label_options.json if present, else LABEL_CONFIG."""
        if not os.path.exists(self.options_path):
            return LABEL_CONFIG
        with open(self.options_path, encoding="utf-8") as fh:
            try:
                loaded = json.load(fh)
            except ValueError as err:
                raise ReviewError(f"{self.options_path} is not valid JSON: {err}")
        return _validate({"common": loaded.get("common") or [],
                          "by_question": loaded.get("by_question") or []},
                         self.options_path)

    @staticmethod
    def fields_for(question, config):
        """The fields offered for a photo answering ``question``, common ones first."""
        q = (question or "").lower()
        for entry in config["by_question"]:
            if any(m.lower() in q for m in entry["match"]):
                return config["common"] + entry["fields"]
        return config["common"]

    @staticmethod
    def offered(field, values):
        """Options of ``field`` offered given the photo's current ``values``."""
        dep = field.get("depends_on")
        if not dep:
            return field["options"]
        chosen = values.get(dep)
        return [o for o in field["options"] if not o.get("when") or chosen in o["when"]] \
            if chosen else []

    # ---- log ---------------------------------------------------------------
    def current(self):
        """``{media file: {field: {value, labelled_by, recorded_at}}}``; cleared fields left out."""
        latest = {}
        for ev in _read_csv(self.log_path):
            latest.setdefault(ev["media_file"], {})[ev["field"]] = ev
        out = {}
        for name, fields in latest.items():
            kept = {f: {"value": ev["value"], "labelled_by": ev["labelled_by"],
                        "recorded_at": ev["recorded_at"]}
                    for f, ev in fields.items() if ev["value"]}
            if kept:
                out[name] = kept
        return out

    def record(self, media_file, field_id, value, labelled_by, model):
        """Set (or, with an empty value, clear) one field of one photo.

        Returns the photo's fields after the change. A changed value that
        another field depends on clears that field if its value is no longer
        offered (a Chloroscope reading of 1.5 when the kit becomes Aquasol).
        """
        value = (value or "").strip()
        labelled_by = (labelled_by or "").strip()
        if not labelled_by:
            raise ReviewError("enter your name before labelling")
        context = photo_index(model).get(media_file)
        if context is None:
            raise ReviewError(f"no photo {media_file!r} in the current data")
        fields = self.fields_for(context["question"], self.config())
        field = next((f for f in fields if f["id"] == field_id), None)
        if field is None:
            raise ReviewError(f"field {field_id!r} is not offered for this photo "
                              f"(fields: {[f['id'] for f in fields]})")

        with self._lock:
            values = {f: v["value"] for f, v in self.current().get(media_file, {}).items()}
            if value:
                allowed = {o["value"] for o in self.offered(field, values)}
                if value not in allowed:
                    raise ReviewError(f"{field['label']}: {value!r} is not offered here "
                                      f"(choose from {sorted(allowed) or 'nothing yet'}"
                                      + (f"; set {field['depends_on']!r} first)"
                                         if field.get("depends_on") and not allowed else ")"))
            changes = [(field_id, value)]
            values[field_id] = value
            for other in fields:
                if other.get("depends_on") == field_id and values.get(other["id"]):
                    if values[other["id"]] not in {o["value"] for o in self.offered(other, values)}:
                        changes.append((other["id"], ""))
            stamp = utc_now()
            rows = [{"event_id": uuid.uuid4().hex, "recorded_at": stamp, "media_file": media_file,
                     "field": f, "value": v, "labelled_by": labelled_by, **context}
                    for f, v in changes]
            os.makedirs(self.review_dir, exist_ok=True)
            new_file = not os.path.exists(self.log_path) or os.path.getsize(self.log_path) == 0
            with open(self.log_path, "a", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=LABEL_COLUMNS, lineterminator="\n")
                if new_file:
                    writer.writeheader()
                writer.writerows(rows)
                fh.flush()
                os.fsync(fh.fileno())
        return self.current().get(media_file, {})

    def current_table(self):
        """``(columns, rows)``: one row per labelled photo, one column per field id.

        Context comes from the log, so photos no longer in the data are kept.
        ``labelled_by`` / ``labelled_at`` are those of the photo's latest change.
        """
        config = self.config()
        field_ids = [f["id"] for f in config["common"]]
        for entry in config["by_question"]:
            field_ids += [f["id"] for f in entry["fields"] if f["id"] not in field_ids]
        context = {}
        for ev in _read_csv(self.log_path):
            context[ev["media_file"]] = ev
        current = self.current()
        rows = []
        for name, fields in current.items():
            last = max(fields.values(), key=lambda v: v["recorded_at"])
            for fid in fields:
                if fid not in field_ids:
                    field_ids.append(fid)        # a field no longer configured
            rows.append({**{k: context[name].get(k, "") for k in CONTEXT_COLUMNS},
                         "labelled_by": last["labelled_by"], "labelled_at": last["recorded_at"],
                         **{fid: v["value"] for fid, v in fields.items()}})
        rows.sort(key=lambda r: r["labelled_at"])
        return CONTEXT_COLUMNS + field_ids, rows
