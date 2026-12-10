#!/usr/bin/env python3
"""
Main.py
-------
The single entry point for the pipeline (the Python counterpart of `Main.R` in
the DIL R repos). It loads `.env`, puts the import root on `sys.path`, and
dispatches to one of the command-line programs.

    python3 Main.py tables [args]   ->  21-wrangling/21-12-avni/avni_to_tables.main(args)
    python3 Main.py media  [args]   ->  21-wrangling/21-12-avni/fetch_media.main(args)
    python3 Main.py box    [args]   ->  21-wrangling/21-12-avni/sync_box.main(args)
    python3 Main.py review [args]   ->  21-wrangling/21-12-avni/review_app.main(args)
    python3 Main.py logs   [args]   ->  21-wrangling/21-12-avni/export_review_logs.main(args)
    python3 Main.py sheets [args]   ->  21-wrangling/21-12-avni/export_to_sheets.main(args)

Everything after the sub-command is passed straight through, so the underlying
programs' own `--help` and options work unchanged:

    python3 Main.py tables --save-raw 1-data/12-avni/120-raw/labelling-app-pull_<UTC>.json
    python3 Main.py media  --dry-run
    python3 Main.py box    --dry-run
    python3 Main.py review --village "Village A" --village "Village B"

Where things live (Box `12-avni/` and its local mirror `1-data/12-avni/`; the
folder names are in 2-code/20-programs/avni_pipeline/layout.py):

    120-raw/labelling-app-pull_<UTC>.json   raw snapshots (tables --save-raw; box archives them)
    120-raw/media/            field photos (media, tables --fetch-media)
    120-raw/labelling-app-reviews/          review decisions, photo labels (review)
    123-clean/                tables, labelling-app-report.html, labelling-app-review_logs/ (tables, logs)

The defaults of every command follow that layout: the local mirror for
tables / media / logs / box, Box for review.

Dependencies: standard library only (boto3 optional, for Cognito login).
"""

import importlib
import os
import sys

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
PROGRAMS = os.path.join(REPO_ROOT, "2-code", "20-programs")
# Each data source gets its own subfolder under 21-wrangling/, numbered after
# its 1-data/ folder (21-12-avni <-> 1-data/12-avni). Avni is the only source
# today; add a line here for each new one.
WRANGLING = os.path.join(REPO_ROOT, "2-code", "21-wrangling", "21-12-avni")

# The import root (see AGENTS.md > The import contract). This is an entry
# script, so adding to sys.path here is allowed; doing it inside the package
# is not.
for _path in (WRANGLING, PROGRAMS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import envfile  # noqa: E402  (needs PROGRAMS on the path first)

COMMANDS = {
    "tables": ("avni_to_tables", "pull/transform -> CSV tables + HTML report"),
    "media": ("fetch_media", "download the field photos into 120-raw/media/"),
    "box": ("sync_box", "publish the local build (tables, photos, snapshot) to Box Drive"),
    "review": ("review_app", "local UI to approve/reject submissions, saved to CSV"),
    "logs": ("export_review_logs", "submission / follow-up / approval logs from Avni approvals"),
    "sheets": ("export_to_sheets", "push review logs, review sheet and image labels to Google Sheets"),
}


def usage(stream=sys.stdout):
    stream.write("usage: python3 Main.py {%s} [args...]\n\n"
                 % "|".join(COMMANDS))
    for name, (module, blurb) in COMMANDS.items():
        stream.write("  %-7s %s (%s.py)\n" % (name, blurb, module))
    stream.write("\nArguments after the sub-command are passed through "
                 "unchanged; try `python3 Main.py tables --help`.\n")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        usage(sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]
    if command in ("-h", "--help", "help"):
        usage()
        return 0
    if command not in COMMANDS:
        sys.stderr.write("Main.py: unknown command %r\n\n" % command)
        usage(sys.stderr)
        return 2
    envfile.load()
    return importlib.import_module(COMMANDS[command][0]).main(rest)


if __name__ == "__main__":
    sys.exit(main())
