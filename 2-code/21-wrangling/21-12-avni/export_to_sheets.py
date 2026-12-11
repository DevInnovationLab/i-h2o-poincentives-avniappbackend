#!/usr/bin/env python3
"""
export_to_sheets.py
-------------------
Push the review data to a new Google Sheet in a My Drive folder, from the
command line. The review app's "Export to Google Sheets" button does the same.

    <logs>/  submission / follow-up / approval logs (newest date)   \\
    <reviews>/review_status.csv                                      }-> one spreadsheet,
    <reviews>/image_labels.csv  (current label per photo)           /    one tab each

Signing in: the script prints a Google sign-in link and opens it in the
browser; after consent Google redirects to a one-shot server on 127.0.0.1 and
the export runs. The token is held in memory for this run only. Setup (the
OAuth client in .env) is in avni_pipeline/gdrive.py > SETUP.

USAGE
-----
    python3 Main.py sheets                                   # default folder
    python3 Main.py sheets --folder "My Drive/Study/Reviews"
    python3 Main.py sheets --logs 1-data/12-avni/121-clean/review_logs --reviews <dir>
    python3 Main.py sheets --dry-run                         # list what would go

Defaults: --logs is the local 1-data/12-avni/121-clean/review_logs; --reviews
is Box 123-reviews if Box Drive is mounted, else the local 123-reviews;
--folder is $GOOGLE_DRIVE_FOLDER, else "My Drive/POIncentives/Review exports".
"""

import argparse
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, os.pardir, "20-programs"))

from avni_pipeline import gdrive, sheet_export          # noqa: E402

REPO_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))
LOCAL = os.path.join(REPO_ROOT, "1-data", "12-avni")
BOX_ROOT = os.path.expanduser(
    os.environ.get("AVNI_BOX_ROOT", "~/Library/CloudStorage/Box-Box/12-avni"))


def parse_args(argv=None):
    box_reviews = os.path.join(BOX_ROOT, "123-reviews")
    p = argparse.ArgumentParser(
        description="Export review logs, the review sheet and image labels to Google Sheets.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--logs", default=os.path.join(LOCAL, "121-clean", "review_logs"),
                   help="folder written by Main.py logs")
    p.add_argument("--reviews", default=box_reviews if os.path.isdir(box_reviews)
                   else os.path.join(LOCAL, "123-reviews"),
                   help="folder with review_status.csv / image_labels.csv")
    p.add_argument("--folder", default=None,
                   help=f"My Drive folder path (default: $GOOGLE_DRIVE_FOLDER or "
                        f"{gdrive.DEFAULT_FOLDER!r})")
    p.add_argument("--title", default=None, help="spreadsheet name (default: timestamped)")
    p.add_argument("--dry-run", action="store_true", help="list the tables, do not export")
    p.add_argument("--no-browser", dest="browser", action="store_false",
                   help="print the sign-in link without opening it")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    tables, sources = sheet_export.collect_tables(args.logs, args.reviews)
    if not tables:
        sys.exit(f"Nothing to export: no review logs in {args.logs} and no review "
                 f"files in {args.reviews}.")
    print("Tables to export:")
    for (tab, columns, rows) in tables:
        print(f"  {len(rows):>5} rows  {tab}")
    for path in sources:
        print(f"    from {path}")
    if args.dry_run:
        return 0

    try:
        client_id, secret, default_folder = gdrive.require_config()
        folder = args.folder or default_folder
        title = args.title or ("POIncentives review export " + datetime.datetime.now(
            datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        token = gdrive.local_login(client_id, secret, open_browser=args.browser)
        result = gdrive.export_tables(token, folder, title, tables)
    except gdrive.GoogleError as err:
        sys.exit(f"ERROR: {err}")
    print(f"\nExported to {folder}:\n  {result['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
