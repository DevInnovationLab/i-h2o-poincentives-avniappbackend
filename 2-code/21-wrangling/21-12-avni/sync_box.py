#!/usr/bin/env python3
"""
sync_box.py
-----------
Publish the local build to Box Drive, so the team reads the tables, the report
and the photos from Box rather than from someone's laptop.

    1-data/12-avni/120-raw/labelling-app-pull_<UTC>.json
                                         ->  12-avni/120-raw/  (same name)
    1-data/12-avni/120-raw/media/*       ->  12-avni/120-raw/media/
    1-data/12-avni/123-clean/labelling-app-*  (tables, data_dictionary.csv,
          manifest.json, quality_report.md, report.html, voided/, review_logs/)
                                         ->  12-avni/123-clean/

Folder names come from avni_pipeline/layout.py.

SHARED FOLDERS
--------------
Box ``12-avni/`` is shared with a colleague's R pipeline, which keeps its own
files beside ours: ``120-raw/avni_raw.json``, ``122-tidy/``, ``124-constructed/``
and ``*.rds`` in ``123-clean/``. So this script

- never deletes anything on Box;
- publishes into ``123-clean/`` only names that start with ``labelling-app-``
  (``layout.PREFIX``) and are a kind of file this pipeline writes (``.csv``,
  ``.html``, ``.json``, ``.md``), and refuses outright to write
  ``avni_raw.json`` or any ``*.rds``;
- never copies a local ``archive/`` folder, and never writes outside
  ``120-raw/`` and ``123-clean/``;
- never creates the top-level folders: if ``120-raw/`` or ``123-clean/`` is
  missing it stops.

WHY THIS EXISTS (and why it is a separate script)
-------------------------------------------------
Box Drive is a synced folder, not an API, so publishing is a file copy. Keeping
that here instead of in ``avni_pipeline/`` keeps the package transport-agnostic:
the pipeline writes a local directory and does not know, or care, where it is
published afterwards.

The destinations follow deliberately different rules:

    120-raw         append-only. A pull can never be reproduced -- the API only
                    ever shows "now" -- so a snapshot is evidence and is never
                    overwritten. Names carry a UTC stamp so the history sorts
                    chronologically and two pulls can never collide silently.
    120-raw/media   add-only. A photo already on Box is left alone (it may have
                    been downloaded by the R pipeline, and photos never change),
                    and so is an existing _media_manifest.csv.
    123-clean       our files are overwritten every run. Everything we write
                    there is derived from a raw snapshot by code, so it is
                    reproducible; the manifest.json records which pull and
                    which options produced it.

Every copy is written to a ``.part`` name *inside the destination directory* and
then renamed into place: Box uploads whatever appears in the folder, and a
half-written labelling-app-report.html would be synced and shared as-is. Sizes are compared
afterwards because a network mount can accept a write and still fail to
persist it.

USAGE
-----
    # publish the local build: tables, report, new photos, and the snapshot
    # the tables were built from (found from labelling-app-manifest.json)
    python3 Main.py box

    # show the plan, touch nothing
    python3 Main.py box --dry-run

    # an explicit snapshot, or none
    python3 Main.py box --raw 1-data/12-avni/120-raw/labelling-app-pull_<UTC>.json
    python3 Main.py box --no-raw

    # somewhere else entirely (a test mount, a second Box account)
    python3 Main.py box --box-root /tmp/fakebox
    AVNI_BOX_ROOT=/tmp/fakebox python3 Main.py box

Options: --dir (tables; default the local 123-clean), --media (photos; default
the 120-raw/media next to --dir), --quiet.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, os.pardir, "20-programs"))

from avni_pipeline import layout                      # noqa: E402

RAW_STAMP_FMT = "%Y%m%dT%H%M%SZ"

# A snapshot that already carries a UTC stamp keeps its stamp: re-stamping it
# would invent a second identity for one pull. An older unprefixed
# labelling-app-pull_<UTC>.json gets the prefix on Box.
RAW_NAME_RE = re.compile(r"^(?:" + re.escape(layout.PREFIX) + r")?pull_(\d{8}T\d{6}Z)\.json$", re.I)

# --save-raw often leaves a snapshot inside the output directory. It belongs in
# 120-raw (via --raw), not in the folder that gets overwritten every run.
RAW_IN_OUT_RE = re.compile(r"^(_raw\.json|(?:" + re.escape(layout.PREFIX)
                           + r")?pull_\d{8}T\d{6}Z\.json)$", re.I)

# Half-written files from an interrupted copy/download, ours or the pipeline's.
SKIP_SUFFIXES = (".part",)

# The kinds of file this pipeline writes into 123-clean. Anything else in the
# local folder is not ours to publish.
CLEAN_SUFFIXES = (".csv", ".html", ".json", ".md")

# Local subfolders of the tables folder that are never published: an archive is
# local history, and media/ is where photos lived before they moved to 120-raw.
SKIP_DIRS = {"archive", "media"}


def is_foreign(name):
    """True for a file name the R pipeline owns; we must never write one."""
    return name in layout.FOREIGN_RAW or name.lower().endswith(".rds")


def parse_args(argv=None):
    local = layout.local_root()
    p = argparse.ArgumentParser(
        description="Copy the local build (tables, report, photos, raw snapshot) "
                    "to the Box Drive folders the team reads.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--dir", default=layout.path(local, layout.CLEAN),
                   help="local tables directory written by avni_to_tables.py")
    p.add_argument("--media", default=None,
                   help="local photos folder (default: the 120-raw/media next to --dir)")
    p.add_argument("--raw", default=None,
                   help="raw JSON snapshot to archive (default: the "
                        "labelling-app-pull_<UTC>.json next to --dir that matches "
                        "labelling-app-manifest.json, if there is one)")
    p.add_argument("--no-raw", action="store_true", help="do not archive a snapshot")
    p.add_argument("--box-root", default=None,
                   help=f"Box 12-avni folder (default: $AVNI_BOX_ROOT, else "
                        f"{layout.DEFAULT_BOX_ROOT})")
    p.add_argument("--dry-run", action="store_true",
                   help="print the planned copies and exit without writing")
    p.add_argument("--quiet", action="store_true", help="less chatter")
    return p.parse_args(argv)


# --------------------------------------------------------------------------- #
# Naming
# --------------------------------------------------------------------------- #

def _utc_stamp(when):
    return when.astimezone(datetime.timezone.utc).strftime(RAW_STAMP_FMT)


def raw_dest_name(raw_path, warn=None):
    """The ``labelling-app-pull_<UTC>.json`` name this snapshot is archived under.

    Preference order: a name that is already stamped, then ``meta.pulled_at``
    from inside the file, then the file's mtime. pulled_at is preferred over
    mtime because it is when the DATA was read; the file can be copied, moved or
    re-saved long afterwards, and the history is indexed by the pull.

    The mtime fallback is silent for a snapshot that simply has no ``meta``, but
    a file that could not be READ or PARSED is reported through ``warn``: it is
    very likely truncated or corrupt, and filing it into an append-only archive
    under a name derived from when it happened to be touched would bury that.
    """
    base = os.path.basename(raw_path)
    stamped = RAW_NAME_RE.match(base)
    if stamped:
        return layout.pull_file(stamped.group(1).upper())

    stamp = ""
    try:
        with open(raw_path, encoding="utf-8") as fh:
            pulled = ((json.load(fh) or {}).get("meta") or {}).get("pulled_at")
        if pulled:
            # fromisoformat only learned "Z" in 3.11; normalise it by hand.
            when = datetime.datetime.fromisoformat(
                str(pulled).strip().replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=datetime.timezone.utc)
            stamp = _utc_stamp(when)
    except Exception as err:                   # noqa: BLE001 - never block a publish
        if warn:
            warn(f"  ! {base}: could not read meta.pulled_at "
                 f"({type(err).__name__}: {str(err)[:80]}) -- naming the archive "
                 "from the file's mtime instead. Check the snapshot is complete.")
        stamp = ""
    if not stamp:
        stamp = _utc_stamp(datetime.datetime.fromtimestamp(
            os.path.getmtime(raw_path), datetime.timezone.utc))
    return layout.pull_file(stamp)


def human(nbytes):
    if nbytes >= 1e6:
        return f"{nbytes / 1e6:.1f} MB"
    return f"{nbytes / 1e3:.1f} KB"


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #

def _visible(name):
    return not name.startswith(".") and not name.endswith(SKIP_SUFFIXES)


def plan_clean(src_dir, dest_dir, dest_label=layout.CLEAN):
    """``(jobs, notes, refused)`` for the tables folder.

    ``jobs`` are ``(src, dest, rel, group)``. Every file of a kind this pipeline
    writes is published, rather than a hardcoded list: the set of tables
    changes as forms change, and a table that exists locally but silently
    never reaches Box is the worst failure mode here. Only ``labelling-app-*``
    names are ours; our subfolders (``labelling-app-voided/``,
    ``labelling-app-review_logs/``) go too, with everything inside them.
    """
    jobs, notes, refused = [], [], []
    sidecar = os.path.basename(os.path.normpath(src_dir)) + ".md"
    for name in sorted(os.listdir(src_dir)):
        path = os.path.join(src_dir, name)
        if not _visible(name):
            continue
        if os.path.isfile(path):
            if RAW_IN_OUT_RE.match(name):
                notes.append(f"{name} skipped (raw snapshot: publish it with --raw)")
            elif name == sidecar:
                continue                           # repo documentation, not data
            elif is_foreign(name):
                refused.append((name, "a file name the R pipeline owns -- not publishing it"))
            elif not name.startswith(layout.PREFIX):
                notes.append(f"{name} skipped (not {layout.PREFIX}*: not ours)")
            elif name.lower().endswith(CLEAN_SUFFIXES):
                rel = f"{dest_label}/{name}"
                jobs.append((path, os.path.join(dest_dir, name), rel, rel))
            else:
                notes.append(f"{name} skipped (not a kind of file this pipeline writes)")
        elif os.path.isdir(path):
            if name in SKIP_DIRS:
                notes.append(f"{name}{os.sep} skipped (never published from the tables folder)")
                continue
            if not name.startswith(layout.PREFIX):
                notes.append(f"{name}{os.sep} skipped (not {layout.PREFIX}*: not ours)")
                continue
            group = f"{dest_label}/{name}{os.sep}"
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if _visible(d) and d not in SKIP_DIRS)
                for fname in sorted(files):
                    if not _visible(fname) or is_foreign(fname) \
                            or not fname.lower().endswith(CLEAN_SUFFIXES):
                        continue
                    full = os.path.join(root, fname)
                    rel = os.path.relpath(full, src_dir)
                    jobs.append((full, os.path.join(dest_dir, rel),
                                 f"{dest_label}/{rel}", group))
    return jobs, notes, refused


def plan_media(src_dir, dest_dir, dest_label=layout.MEDIA):
    """``(jobs, kept)`` for the photos: add-only, existing files are left alone."""
    jobs, kept = [], 0
    if not src_dir or not os.path.isdir(src_dir):
        return jobs, kept
    group = dest_label + os.sep
    for name in sorted(os.listdir(src_dir)):
        path = os.path.join(src_dir, name)
        if not _visible(name) or not os.path.isfile(path) or is_foreign(name):
            continue
        dest = os.path.join(dest_dir, name)
        if os.path.exists(dest):
            kept += 1
            continue
        jobs.append((path, dest, f"{dest_label}/{name}", group))
    return jobs, kept


def manifest_snapshot(src_dir, raw_dir):
    """The local ``labelling-app-pull_<UTC>.json`` the tables were built from."""
    try:
        with open(os.path.join(src_dir, layout.MANIFEST), encoding="utf-8") as fh:
            pulled = ((json.load(fh) or {}).get("source") or {}).get("pulled_at")
        when = datetime.datetime.fromisoformat(str(pulled).strip().replace("Z", "+00:00"))
    except Exception:                          # noqa: BLE001 - just no default
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    path = os.path.join(raw_dir, layout.pull_file(_utc_stamp(when)))
    return path if os.path.isfile(path) else None


# --------------------------------------------------------------------------- #
# Copying
# --------------------------------------------------------------------------- #

def copy_one(src, dest):
    """Copy via a sibling ``.part`` file, then rename. Returns ``(bytes, error)``."""
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = dest + ".part"
    try:
        shutil.copyfile(src, tmp)
        try:
            shutil.copystat(src, tmp)          # keep mtimes; best effort on a mount
        except OSError:
            pass
        os.replace(tmp, dest)                  # same dir -> same filesystem
    except OSError as err:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return 0, f"{type(err).__name__}: {err}"

    written, expected = os.path.getsize(dest), os.path.getsize(src)
    if written != expected:
        return written, f"size mismatch: {written} B on Box vs {expected} B local"
    return written, ""


def run_jobs(jobs, log, dry_run):
    """Execute (or narrate) the copies. Returns ``(nfiles, nbytes, failures)``.

    Files are grouped for the console by their top-level component, so a media
    folder of a few hundred photos is one line rather than a few hundred.
    """
    groups, failures = {}, []
    for src, dest, rel, group in jobs:
        entry = groups.setdefault(group, [0, 0])
        if dry_run:
            entry[0] += 1
            entry[1] += os.path.getsize(src)
            continue
        nbytes, err = copy_one(src, dest)
        if err:
            failures.append((rel, err))
            log(f"  ! {rel}: {err}")
            continue
        entry[0] += 1
        entry[1] += nbytes

    total_files = total_bytes = 0
    for key, (count, nbytes) in groups.items():
        if not count:                          # every file in this group failed
            continue
        label = f"{key}  ({count} file{'s' * (count != 1)})" \
            if key.endswith(os.sep) else key
        log(f"  {'~' if dry_run else '+'} {label:<44}{human(nbytes):>10}")
        total_files += count
        total_bytes += nbytes
    return total_files, total_bytes, failures


def main(argv=None):
    args = parse_args(argv)
    log = (lambda *_: None) if args.quiet else print

    src_dir = os.path.abspath(os.path.expanduser(args.dir))
    if not os.path.isdir(src_dir):
        sys.exit(f"ERROR: not a directory: {src_dir}")
    src_media = (os.path.abspath(os.path.expanduser(args.media)) if args.media
                 else layout.media_next_to(src_dir))

    box_root = (os.path.abspath(os.path.expanduser(args.box_root)) if args.box_root
                else layout.box_root())
    raw_dir = layout.path(box_root, layout.RAW)
    clean_dir = layout.path(box_root, layout.CLEAN)
    media_dir = layout.path(box_root, layout.MEDIA)

    # Never create the top-level folders: a missing one means the wrong root or
    # an unsynced Box, and inventing it would fork the shared layout.
    missing = [d for d in (box_root, raw_dir, clean_dir) if not os.path.isdir(d)]
    if missing:
        sys.exit("ERROR: Box folder(s) not found:\n"
                 + "".join(f"    {d}\n" for d in missing)
                 + "\nCheck Box Drive is running and this folder is synced "
                   "locally (an unsynced folder simply does not exist on disk).\n"
                   "Use --box-root, or set AVNI_BOX_ROOT, to publish elsewhere.")

    if not os.path.exists(os.path.join(src_dir, layout.MANIFEST)):
        log(f"  ! no {layout.MANIFEST} in {src_dir} -- is this a pipeline output "
            "directory? Publishing it anyway.")

    log(f"Publishing {src_dir} -> {box_root}" + ("   (DRY RUN)" if args.dry_run else ""))

    failures, kept = [], 0
    raw_jobs = []
    raw_path = None
    if args.raw and not args.no_raw:
        raw_path = os.path.abspath(os.path.expanduser(args.raw))
        if not os.path.isfile(raw_path):
            sys.exit(f"ERROR: raw snapshot not found: {raw_path}")
    elif not args.no_raw:
        raw_path = manifest_snapshot(src_dir, layout.raw_next_to(src_dir))
        if not raw_path:
            log(f"  ! no local {layout.PULL_STEM}<UTC>.json matches {layout.MANIFEST}; no snapshot "
                "archived (pass --raw to choose one)")
    if raw_path:
        if not raw_path.lower().endswith(".json"):
            # Cheap guard: everything we put in 120-raw is a pull snapshot,
            # so a mistyped --raw would otherwise be filed as a snapshot forever.
            sys.exit(f"ERROR: --raw expects a JSON snapshot, got {raw_path}")
        name = raw_dest_name(raw_path, warn=log)
        dest = os.path.join(raw_dir, name)
        rel = f"{layout.RAW}/{name}"
        if is_foreign(name):
            failures.append((rel, "a file name the R pipeline owns -- not overwriting it"))
            log(f"  ! {rel}: {failures[-1][1]}")
        elif not os.path.exists(dest):
            raw_jobs.append((raw_path, dest, rel, rel))
        elif os.path.getsize(dest) == os.path.getsize(raw_path):
            kept += 1
            log(f"  = {rel}  already archived, left untouched")
        else:
            # Same stamp, different bytes: two different pulls claiming one slot.
            # Overwriting would destroy history, so refuse and let a human look.
            failures.append((rel, "a DIFFERENT file is already archived under "
                                  "this name -- refusing to overwrite history"))
            log(f"  ! {rel}: {failures[-1][1]}")

    clean_jobs, notes, refused = plan_clean(src_dir, clean_dir)
    for note in notes:
        log(f"  = {note}")
    for name, err in refused:
        failures.append((f"{layout.CLEAN}/{name}", err))
        log(f"  ! {layout.CLEAN}/{name}: {err}")
    if not clean_jobs:
        log(f"  ! nothing to publish from {src_dir}")

    media_jobs, media_kept = plan_media(src_media, media_dir)
    if media_kept:
        log(f"  = {layout.MEDIA}/  {media_kept} file(s) already on Box, left untouched")
    kept += media_kept
    if not os.path.isdir(src_media):
        log(f"  = no local photos folder {src_media}; no photos published")

    files, nbytes, errs = run_jobs(raw_jobs + clean_jobs + media_jobs, log, args.dry_run)
    failures.extend(errs)

    verb = "Would copy" if args.dry_run else "Copied"
    log(f"\n{verb} {files} file(s), {human(nbytes)}"
        + (f", {kept} already present" if kept else "")
        + (f", {len(failures)} FAILED" if failures else ""))
    if failures:
        # Always on stderr, even under --quiet: a scheduled publish that fails
        # silently is worse than a noisy one.
        print(f"\n  ! {len(failures)} file(s) did not reach Box:", file=sys.stderr)
        for name, err in failures:
            print(f"      {name}: {err}", file=sys.stderr)
        return 1
    if not args.dry_run:
        log(f"  tables -> {clean_dir}")
        log(f"  photos -> {media_dir}")
        if raw_jobs or kept:
            log(f"  raw    -> {raw_dir}")
        log("\nBox syncs in the background: check the Box Drive menu bar icon "
            "shows 'Up to date' before sharing the folder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
