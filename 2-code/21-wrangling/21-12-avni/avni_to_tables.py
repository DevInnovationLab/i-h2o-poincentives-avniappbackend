#!/usr/bin/env python3
"""
avni_to_tables.py
-----------------
Entry point for the pipeline: Avni API -> tidy CSV tables -> one self-contained
interactive HTML report.

    API  --pull.py-->  raw records  --transform.py-->  tables
                                                        |--> emit_csv.py  -> *.csv
                                                        `--> report.py    -> labelling-app-report.html

The tables and report land in --out, which defaults to 1-data/12-avni/123-clean;
photos (--fetch-media) go to --media, default the 120-raw/media next to --out
(avni_pipeline/layout.py).

Three input sources, same downstream code for all of them:

    api        live pull via avni_auth.AvniClient (needs AVNI_AUTH_TOKEN, or
               AVNI_USERNAME/AVNI_PASSWORD + boto3 for Cognito login)
    raw        replay a saved snapshot (default: the newest labelling-app-pull_*.json)
    csv        skip the data build entirely and just re-render the HTML report
               from an existing output directory

USAGE
-----
Run it from anywhere: --out defaults to the repo's 1-data/12-avni/123-clean and
is resolved from this file's location, not from the working directory.

    # live pull -> CSVs + report
    export AVNI_SERVER="https://app.avniproject.org"
    export AVNI_AUTH_TOKEN="<cognito id token>"        # or AVNI_USERNAME/AVNI_PASSWORD
    python3 2-code/21-wrangling/21-12-avni/avni_to_tables.py --subject-type Pump

    # every live pull is saved, approvals included, as
    # 120-raw/labelling-app-pull_<UTC>.json; rebuild from it without the API:
    python3 2-code/21-wrangling/21-12-avni/avni_to_tables.py --source raw

    # just rebuild the HTML from CSVs that already exist
    python3 2-code/21-wrangling/21-12-avni/avni_to_tables.py --source csv --input 1-data/12-avni/123-clean

    # any of the above, plus localise the field photos into 120-raw/media/
    python3 2-code/21-wrangling/21-12-avni/avni_to_tables.py --fetch-media

Every api or raw run also builds the review logs (submission / follow-up /
approval, the same as Main.py logs) from the pull's Avni approvals into
<out>/labelling-app-review_logs/, so Main.py box publishes them with the
tables. --no-logs skips that; --no-save-raw skips saving a live pull.

Options worth knowing: --include-planned (keep scheduled-only encounters in the
fact tables), --no-onehot (pipe-delimited multi-selects only), --big-table
(also write labelling-app-encounters_wide.csv), --tz (local timezone for calendar features),
--grace-days (on-time window), --chlorine-band LOW,HIGH (adds chlorine_in_target),
--state (keep only subjects in one state, e.g. Odisha -- works with any
--source, so `--source csv --state Odisha --out <elsewhere>` re-renders a
state-only cut of an existing clean dir without touching it),
--fetch-media (download the referenced photos and point the report at the local
copies -- the same work as fetch_media.py next to this file, run automatically
at the end).
"""

import argparse
import datetime
import os
import sys

# The importable code lives two directories over, in 2-code/20-programs/ --
# avni_auth.py and the avni_pipeline package. The CLIs under 21-wrangling/ are
# the only things that know that layout, so put it on the path here.
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, os.pardir, "20-programs"))

from avni_pipeline import emit_csv, layout, media, report, transform  # noqa: E402

# --out is anchored to the repo (layout.local_root()), never to the working
# directory, so a run from anywhere writes into the local mirror.
DEFAULT_OUT = layout.path(layout.local_root(), layout.CLEAN)

# --source raw with no --input replays the newest of our labelling-app-pull_<UTC>.json
# snapshots in the local 120-raw (never the R pipeline's avni_raw.json).
DEFAULT_RAW_DIR = layout.path(layout.local_root(), layout.RAW)


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Avni -> tidy CSV tables -> self-contained HTML report.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--source", choices=("api", "raw", "csv"), default="api",
                   help="where the data comes from")
    p.add_argument("--input", default=None,
                   help="raw JSON snapshot / existing CSV dir "
                        "(depends on --source)")
    p.add_argument("--out", default=DEFAULT_OUT,
                   help="output directory for the CSV tables")
    p.add_argument("--subject-type", default=None,
                   help="filter the pull to one subject type, e.g. Pump (api only)")
    p.add_argument("--state", default=None,
                   help="keep only subjects in this state, e.g. Odisha "
                        "(any source; applied after the tables are built)")
    p.add_argument("--since", default=None,
                   help="incremental cursor, e.g. 2026-01-01T00:00:00.000Z (api only)")
    p.add_argument("--save-raw", default=None,
                   help="where to save the raw API payloads, approvals included (api "
                        "only; default: labelling-app-pull_<UTC>.json in the 120-raw "
                        "next to --out)")
    p.add_argument("--no-save-raw", dest="keep_raw", action="store_false",
                   help="do not save the raw pull (api only)")
    p.add_argument("--no-logs", dest="want_logs", action="store_false",
                   help="skip the review logs built from the Avni approvals")
    p.add_argument("--tz", default="Asia/Kolkata",
                   help="local timezone for calendar/derived features")
    p.add_argument("--grace-days", type=float, default=0.0,
                   help="days after the Max scheduled date (visit-window end) that still count as on time")
    p.add_argument("--chlorine-band", default=None, metavar="LOW,HIGH",
                   help="add chlorine_in_target for this mg/L band, e.g. 0.2,2.0")
    p.add_argument("--include-planned", action="store_true",
                   help="keep scheduled-only encounters in the fact tables")
    p.add_argument("--no-onehot", dest="onehot", action="store_false",
                   help="skip multi-select indicator columns (keep the *_raw columns)")
    p.add_argument("--big-table", action="store_true",
                   help="also write labelling-app-encounters_wide.csv (one row per encounter, all concepts)")
    p.add_argument("--report", default=None,
                   help="HTML report path (default: <out>/labelling-app-report.html)")
    p.add_argument("--no-report", dest="want_report", action="store_false",
                   help="skip the HTML report")
    p.add_argument("--fetch-media", action="store_true",
                   help="download the field photos into --media and point the "
                        "report at them (same as running fetch_media.py after)")
    p.add_argument("--media-workers", type=int, default=media.DEFAULT_WORKERS,
                   help="parallel media downloads (--fetch-media only)")
    p.add_argument("--media", default=None,
                   help="folder for the downloaded files (--fetch-media only; "
                        "default: the 120-raw/media next to --out)")
    p.add_argument("--quiet", action="store_true", help="less chatter")
    return p.parse_args(argv)


def load_raw_dataset(args, log):
    """Return the raw dataset for the chosen source (or None for --source csv)."""
    if args.source == "raw":
        from avni_pipeline import pull
        path = args.input or layout.newest_pull(DEFAULT_RAW_DIR)
        if not path:
            sys.exit(f"ERROR: no labelling-app-pull_*.json in {DEFAULT_RAW_DIR}; pass --input.")
        log(f"Replaying raw snapshot {path}")
        return pull.load_raw(path)
    # ---- live API ----
    from avni_pipeline import pull                       # imports avni_auth (needs boto3
    from avni_auth import AvniError                      # only for the Cognito path)
    client = pull.make_client()
    log(f"Server {client.server} (api version {client.version})")
    try:
        raw = pull.pull_all(client, subject_type=args.subject_type,
                            since=args.since, progress=log)
    except AvniError as err:
        sys.exit(f"ERROR talking to Avni:\n{err}\n\n"
                 "See 4-documentation/40-data-sources/avni-api.md > Authentication: "
                 "a 500 is almost always the token (access-vs-id or wrong "
                 "environment); 401 means expired/missing.")
    if args.keep_raw:
        path = args.save_raw or default_raw_path(raw, args.out)
        if os.path.exists(path) and not args.save_raw:
            log(f"  ! {path} already exists; not overwriting it")
        else:
            pull.save_raw(raw, path)
            log(f"Wrote raw snapshot -> {path}")
    return raw


def default_raw_path(raw, out_dir):
    """``labelling-app-pull_<UTC>.json`` in the 120-raw next to ``out_dir``.

    Named by ``meta.pulled_at`` (when the data was read), so the snapshot, the
    tables' manifest and Main.py box all agree on which pull this is.
    """
    pulled = (raw.get("meta") or {}).get("pulled_at")
    try:
        when = datetime.datetime.fromisoformat(str(pulled).replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        when = datetime.datetime.now(datetime.timezone.utc)
    stamp = when.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return os.path.join(layout.raw_next_to(out_dir), layout.pull_file(stamp))


def review_logs_step(raw, out_dir, log):
    """Build the review logs from the pull's Avni approvals, into the tables folder.

    The same output as ``Main.py logs``, written to ``<out>/labelling-app-review_logs/``
    so that ``Main.py box`` publishes it with the tables. Never aborts the run:
    the tables are already on disk.
    """
    from avni_pipeline import review_logs
    if "approval_statuses" not in raw:
        log("  ! this snapshot has no Avni approvals; review logs not built")
        return
    error = (raw.get("meta") or {}).get("approvals_error")
    if error:
        log(f"  ! the approvals pull failed ({error}); review logs not built. "
            "The token needs the approve privilege.")
        return
    try:
        as_of, subs, follows, approvals, notes = review_logs.build_logs(
            out_dir, raw["approval_statuses"])
        paths = review_logs.write_logs(os.path.join(out_dir, layout.LOGS_DIR),
                                       as_of, subs, follows, approvals)
    except Exception as err:                   # noqa: BLE001 - tables are written
        log(f"  ! review logs not built ({type(err).__name__}: {err}); "
            "retry with: python3 Main.py logs")
        return
    log(f"\nReview logs from {len(raw['approval_statuses'])} Avni approval record(s):")
    for path, n in zip(paths, (len(subs), len(follows), len(approvals))):
        log(f"    {n:>6}  {path}")
    for note in notes:
        log(f"  ! {note}")


def fetch_media_step(args, out_dir, report_path, log):
    """Localise the photos the tables only reference. Returns an exit code.

    Deliberately the LAST thing a run does, and not part of the build: it reads
    the CSVs that emit_csv wrote (that is where the URLs are, whatever the
    source was) and edits the report file that report.py wrote. Both have to be
    on disk already.

    It also never aborts the run. A pull can take minutes and the id token
    expires in about an hour, so an auth failure at this point is routine --
    losing an hour of already-written tables to one would not be.
    """
    urls = media.collect_urls(out_dir)
    log(f"\nMedia: {len(urls)} photo(s) referenced by the tables")
    if not urls:
        return 0

    from avni_pipeline import pull                   # imports avni_auth
    from avni_auth import AvniError

    media_dir = (os.path.expanduser(args.media) if args.media
                 else layout.media_next_to(out_dir))
    try:
        client = pull.make_client()
        client.token()          # surface a bad/absent token once here, rather
                                # than as one failure per file below
        result = media.download_all(client, urls, media_dir,
                                    workers=args.media_workers, progress=log)
    except AvniError as err:
        log(f"  ! media fetch failed: {err}")
        log(f"  ! the tables and report in {out_dir}/ are written and intact "
            "(the report keeps its S3 links).")
        log(f"  ! retry the photos alone with: "
            f"python3 Main.py media --dir {out_dir} --media {media_dir}")
        return 1

    log(f"  {result.summary()}")
    log(f"  manifest -> {media.write_manifest(result, media_dir)}")
    replaced = media.rewrite_report(report_path, result.local_by_url, media_dir)
    if replaced:
        log(f"  rewrote {replaced} URL(s) in {report_path} "
            f"-> {media_dir}/")

    if result.failed:
        from collections import Counter
        log(f"  ! {len(result.failed)} of {len(urls)} photo(s) could not be fetched:")
        for reason, count in Counter(result.failed.values()).most_common():
            log(f"      {count:>4}  {reason}")
        if media.MISSING_FROM_BUCKET in result.failed.values():
            log("  ! 'missing from bucket' is a finding about the data, not a bug: "
                "the observation references a photo that is not in S3. "
                f"They are listed in {os.path.join(media_dir, media.MANIFEST_NAME)}.")
        return 1
    return 0


def main(argv=None):
    args = parse_args(argv)
    log = (lambda *_: None) if args.quiet else print

    band = None
    if args.chlorine_band:
        try:
            low, high = (float(x) for x in args.chlorine_band.split(","))
            band = (low, high)
        except ValueError:
            sys.exit("--chlorine-band expects LOW,HIGH, e.g. 0.2,2.0")

    # --source csv reads and re-renders in place; every other source writes to
    # --out. One variable, because the report and the media both have to land
    # next to the CSVs they describe.
    out_dir = (args.input or args.out) if args.source == "csv" else args.out

    if args.source == "csv":
        tables = emit_csv.read_tables(out_dir)
        if not tables.tables:
            sys.exit(f"ERROR: no CSV tables found in {out_dir}/")
        log(f"Read {len(tables.tables)} table(s) from {out_dir}/")
        if args.state:
            tables = transform.filter_by_state(tables, args.state)
            log(f"Filtered to state={args.state!r}: {len(tables['subjects'].rows)} subject(s)")
    else:
        raw = load_raw_dataset(args, log)
        tables = transform.build_tables(
            raw, tz=args.tz, include_planned=args.include_planned,
            onehot=args.onehot, grace_days=args.grace_days, chlorine_band=band)
        if args.state:
            tables = transform.filter_by_state(tables, args.state)
            log(f"Filtered to state={args.state!r}: {len(tables['subjects'].rows)} subject(s)")
        written = emit_csv.write_all(tables, out_dir, big_table=args.big_table)
        log(f"\nWrote {len(written)} file(s) to {out_dir}/")
        for name, count in tables.row_counts().items():
            if count or not name.endswith("_voided"):
                log(f"    {count:>6}  {name}")
        if args.want_logs:
            review_logs_step(raw, out_dir, log)

    report_path = args.report or os.path.join(out_dir, layout.REPORT)
    if args.want_report:
        report.write_report(tables, report_path)
        log(f"\nInteractive report -> {report_path}")

    warnings = (tables.quality or {}).get("warnings") or []
    for warning in warnings:
        log(f"  ! {warning}")

    # Last, and the only thing that can change the exit code: by now the CSVs
    # and the report are on disk no matter what happens next.
    if args.fetch_media:
        return fetch_media_step(args, out_dir, report_path, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
