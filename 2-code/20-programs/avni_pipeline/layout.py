#!/usr/bin/env python3
"""
layout.py
---------
The one place that knows how the ``12-avni`` data folder is laid out, on Box and
in the local mirror (``1-data/12-avni/``). Everything else asks this module for
a path instead of spelling out a folder name.

    12-avni/
      120-raw/                 raw API snapshots, append-only
        labelling-app-pull_<UTC>.json   ours: one per pull
        avni_raw.json            NOT ours: the R pipeline's merged pull
        media/                   field photos, <uuid>.jpg + _media_manifest.csv
                                 (shared with the R pipeline; names unchanged)
        labelling-app-reviews/   photo labels from the review app (human input)
      122-tidy/                NOT ours: the R pipeline's .rds
      123-clean/               ours, all named labelling-app-*: the CSV tables,
                               report.html, manifest.json, quality_report.md,
                               data_dictionary.csv, voided/, review_logs/ --
                               beside the R pipeline's *_clean.rds, NOT ours
      124-constructed/         NOT ours: the R pipeline's .rds
      archive/                 retired folders; left alone

Every file or folder this code creates directly in a shared folder starts with
``PREFIX`` (``labelling-app-``), so anyone looking at Box can tell ours from the
R pipeline's at a glance, and sync_box.py publishes nothing else. Files inside
our own prefixed folders keep plain names. Table *ids* (``subjects``,
``encounters`` ...) are unchanged; only their file names carry the prefix, via
``table_file()``. The photos keep their ``<uuid>.jpg`` names (the R pipeline
uses them too).

A colleague's R pipeline shares this folder. Anything marked NOT ours above is
read by nobody here and must never be written, overwritten or deleted by this
code: sync_box.py publishes only files this pipeline produced, and nothing here
picks up ``avni_raw.json`` as a snapshot unless it is passed explicitly.

The media sit in ``120-raw/`` rather than next to the tables because they are
downloaded once and never regenerated (Avni purges photos from S3), and the
R pipeline uses the same folder. ``labelling-app-report.html`` in ``123-clean/`` links to them
through ``../120-raw/media/``, which works on Box and in the local mirror alike
because both have the same shape.

USAGE
-----
    from avni_pipeline import layout

    layout.box_root()                         # $AVNI_BOX_ROOT or the Box Drive mount
    layout.local_root()                       # <repo>/1-data/12-avni
    layout.path(layout.box_root(), layout.CLEAN)
    layout.media_next_to(clean_dir)           # <clean_dir>/../120-raw/media
    layout.newest_pull(raw_dir)               # newest labelling-app-pull_*.json
    layout.table_file("encounters")           # labelling-app-encounters.csv
"""

import glob
import os

# Subfolders of the 12-avni root, as posix-style relative paths.
RAW = "120-raw"
CLEAN = "123-clean"
MEDIA = RAW + "/media"

# Everything we create directly in a shared folder carries this prefix.
PREFIX = "labelling-app-"

REVIEWS_DIR = PREFIX + "reviews"
LOGS_DIR = PREFIX + "review_logs"
VOIDED_DIR = PREFIX + "voided"
REVIEWS = RAW + "/" + REVIEWS_DIR
LOGS = CLEAN + "/" + LOGS_DIR

# Our files in 123-clean, besides the tables (see table_file()).
REPORT = PREFIX + "report.html"
MANIFEST = PREFIX + "manifest.json"
QUALITY_REPORT = PREFIX + "quality_report.md"
DICTIONARY = PREFIX + "data_dictionary.csv"

# Produced by the R pipeline, not by this code. Documented, never written.
TIDY = "122-tidy"
CONSTRUCTED = "124-constructed"
FOREIGN_RAW = ("avni_raw.json",)

PULL_STEM = PREFIX + "pull_"
PULL_GLOB = PULL_STEM + "*.json"

DEFAULT_BOX_ROOT = "~/Library/CloudStorage/Box-Box/12-avni"

# avni_pipeline/ -> 20-programs/ -> 2-code/ -> repo root
REPO_ROOT = os.path.abspath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir))


def table_file(name):
    """The file name of table ``name``: ``labelling-app-<name>.csv``."""
    return PREFIX + name + ".csv"


def pull_file(stamp):
    """The file name of a snapshot pulled at UTC ``stamp`` (YYYYMMDDTHHMMSSZ)."""
    return PULL_STEM + stamp + ".json"


def box_root():
    """The Box ``12-avni`` folder: ``$AVNI_BOX_ROOT``, else the Box Drive mount.

    Read at call time, so a ``.env`` loaded after import still counts.
    """
    return os.path.abspath(os.path.expanduser(
        os.environ.get("AVNI_BOX_ROOT") or DEFAULT_BOX_ROOT))


def local_root():
    """The local mirror, ``<repo>/1-data/12-avni``."""
    return os.path.join(REPO_ROOT, "1-data", "12-avni")


def path(root, sub):
    """``root`` joined with one of the subfolder constants above."""
    return os.path.join(root, *sub.split("/"))


def media_next_to(clean_dir):
    """The media folder that belongs with a tables folder laid out as above.

    ``<clean_dir>/../120-raw/media``: true of Box and of the local mirror.
    """
    return path(os.path.dirname(os.path.abspath(clean_dir)), MEDIA)


def raw_next_to(clean_dir):
    """The ``120-raw`` folder that belongs with a tables folder."""
    return path(os.path.dirname(os.path.abspath(clean_dir)), RAW)


def newest_pull(raw_dir):
    """The newest ``labelling-app-pull_<UTC>.json`` directly in ``raw_dir``, or None.

    Only our stamped snapshots: never ``avni_raw.json`` (the R pipeline's file)
    and never anything under ``archive/``. The stamp sorts chronologically.
    """
    pulls = sorted(glob.glob(os.path.join(raw_dir, PULL_GLOB)))
    return pulls[-1] if pulls else None
