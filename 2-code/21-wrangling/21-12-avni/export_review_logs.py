#!/usr/bin/env python3
"""
export_review_logs.py
---------------------
Export the team's review logs from what reviewers did in the Avni app: a
submission log (one row per pump per cycle, with the Avni approval status), a
follow-up log (missed cycles, rejected surveys, grievance and payment-issue
forms) and the full approval history. See avni_pipeline/review_logs.py.

``Main.py tables`` already builds these logs on every run; this rebuilds them
alone, e.g. for some villages only. Needs a clean-tables directory and a raw
snapshot pulled with approvals (every live ``Main.py tables`` run saves one).
It reads only local files and never talks to Avni or Box.

USAGE
-----
    # 1. pull (tables, logs, and the raw snapshot with approvals), into the local mirror
    python3 Main.py tables

    # 2. export the logs (defaults: local 123-clean/, newest labelling-app-pull_*.json in the
    #    120-raw/ next to it -- never the R pipeline's avni_raw.json)
    python3 Main.py logs
    python3 Main.py logs --village "Village A" --village "Village B"

Writes ``<dir>/labelling-app-review_logs/{submission,followup,approval}_log_<as-of>.csv``
(``123-clean/labelling-app-review_logs/``) unless ``--out`` says otherwise.
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, os.pardir, "20-programs"))

from avni_pipeline import layout, pull, review_logs  # noqa: E402

DEFAULT_DIR = layout.path(layout.local_root(), layout.CLEAN)


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Export submission / follow-up / approval logs from Avni approvals.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--dir", default=DEFAULT_DIR, help="clean tables directory")
    p.add_argument("--raw", default=None,
                   help="raw snapshot with approval_statuses "
                        "(default: newest labelling-app-pull_*.json in the 120-raw next to --dir)")
    p.add_argument("--village", action="append", default=None,
                   help="keep only pumps in this village (repeatable; default: all pumps)")
    p.add_argument("--out", default=None, help="output directory (default: <dir>/labelling-app-review_logs)")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    raw_dir = layout.raw_next_to(args.dir)
    raw_path = args.raw or layout.newest_pull(raw_dir)
    if not raw_path:
        sys.exit(f"No labelling-app-pull_*.json found in {raw_dir}; pass --raw.")
    raw = pull.load_raw(raw_path)
    if "approval_statuses" not in raw:
        sys.exit(f"{raw_path} predates approval pulls (no approval_statuses). "
                 "Pull again with: python3 Main.py tables")
    if (raw.get("meta") or {}).get("approvals_error"):
        sys.exit(f"{raw_path}: the approvals pull failed "
                 f"({raw['meta']['approvals_error']}); the token needs the approve privilege.")

    as_of, subs, follows, approvals, notes = review_logs.build_logs(
        args.dir, raw["approval_statuses"], villages=args.village)
    # Guard against pairing tables and a snapshot from different pulls.
    pulled = (raw.get("meta") or {}).get("pulled_at", "")
    if pulled and review_logs._ist_date(pulled) != as_of:
        print(f"! warning: {raw_path} was pulled {pulled}, but the tables in {args.dir} "
              f"are as of {as_of}. Rebuild the tables from this snapshot "
              f"(Main.py tables --source raw --input {raw_path}).")

    out = args.out or os.path.join(args.dir, layout.LOGS_DIR)
    paths = review_logs.write_logs(out, as_of, subs, follows, approvals)
    print(f"Approvals from {raw_path}; tables as of {as_of}")
    for path, n in zip(paths, (len(subs), len(follows), len(approvals))):
        print(f"  {n:>4} rows -> {path}")
    for note in notes:
        print(f"  ! {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
