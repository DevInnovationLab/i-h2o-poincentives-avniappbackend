#!/usr/bin/env python3
"""
sheet_export.py
---------------
What goes into a Google Sheets export: the review data on disk, gathered into
``(tab name, columns, rows)`` tables for ``gdrive.export_tables``.

    <logs_dir>/submission_log_<date>.csv   \\
    <logs_dir>/followup_log_<date>.csv      }  the newest date only (Main.py logs)
    <logs_dir>/approval_log_<date>.csv     /
    <review_dir>/review_status.csv            the review app's sheet
    <review_dir>/image_labels.csv             -> current label per photo

Each source is optional; whatever exists is exported. Nothing here talks to
Google.
"""

import csv
import glob
import os
import re

from . import image_labels, review

LOG_KINDS = (("submission_log", "Submission log"),
             ("followup_log", "Follow-up log"),
             ("approval_log", "Approval log"))


def _read(path):
    # utf-8-sig: the review logs are written with a BOM for Excel
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def newest_log_date(logs_dir):
    dates = set()
    for path in glob.glob(os.path.join(logs_dir, "*_log_*.csv")):
        m = re.search(r"_log_(\d{8})\.csv$", path)
        if m:
            dates.add(m.group(1))
    return max(dates) if dates else None


def collect_tables(logs_dir=None, review_dir=None):
    """Return ``(tables, sources)``: the tables to export and the files read."""
    tables, sources = [], []
    if logs_dir and os.path.isdir(logs_dir):
        stamp = newest_log_date(logs_dir)
        for kind, tab in LOG_KINDS if stamp else ():
            path = os.path.join(logs_dir, f"{kind}_{stamp}.csv")
            if os.path.exists(path):
                columns, rows = _read(path)
                tables.append((f"{tab} {stamp[:4]}-{stamp[4:6]}-{stamp[6:]}", columns, rows))
                sources.append(path)
    if review_dir and os.path.isdir(review_dir):
        status = os.path.join(review_dir, review.STATUS_NAME)
        if os.path.exists(status):
            columns, rows = _read(status)
            tables.append(("Review status (app)", columns, rows))
            sources.append(status)
        store = image_labels.LabelStore(review_dir)
        if os.path.exists(store.log_path):
            tables.append(("Image labels", image_labels.CURRENT_COLUMNS, store.current_rows()))
            sources.append(store.log_path)
    return tables, sources
