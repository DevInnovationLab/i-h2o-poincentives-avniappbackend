#!/usr/bin/env python3
"""
make_bluedrop.py
----------------
Build the BlueDrop payment sheet from the newest review-log export.

    123-clean/labelling-app-review_logs/submission_log_<as-of>.csv  (Main.py logs)
    123-clean/labelling-app-pump_schedule.csv          (state of each pump)
    123-clean/labelling-app-fact_payment_rate.csv      (INR per survey, by state)
        |
        v
    handoffs/BlueDrop template_<as-of>.xlsx

Layout (matches the team's template): one row per village ("S. No",
"Village"), one column per review period (headed by its review date, the 13th
or 27th), and in each cell the amount owed for that village's *valid* cycles in
that period. Blank means nothing is owed.

A cycle is VALID when its current Avni approval status is exactly "approved"
(``review_status`` in the submission log). Pending, rejected, missed and
in-progress cycles are not paid and are counted in the summary instead.

Amount per valid cycle = the rate for the pump's state in force on the
submission date (the newest ``fact_payment_rate`` row whose
``rate_effective_date`` is on or before it). ``--rate`` overrides that with a
flat amount.

Which villages: by default the villages listed in column B of the existing
template (``handoffs/BueDrop template.xlsx``), in that order. ``--village``
(repeatable) picks them explicitly; ``--all-villages`` takes every village in
the log.

A second sheet, "Valid cycles", lists every cycle that was paid, so the totals
can be checked.

The output holds real village names: it is data. It must stay out of git
(``*.xlsx`` is gitignored) and out of chats, issues and PRs.

Standard library only.
"""

import argparse
import csv
import datetime
import glob
import os
import re
import sys
import zipfile
from xml.sax.saxutils import escape

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *[os.pardir] * 4))
CLEAN = os.path.join(REPO_ROOT, "1-data", "12-avni", "123-clean")
# Our files in the shared 123-clean carry this prefix (avni_pipeline/layout.py PREFIX).
PREFIX = "labelling-app-"
LOGS_DIR = PREFIX + "review_logs"
HANDOFFS = os.path.join(REPO_ROOT, "handoffs")
DEFAULT_TEMPLATE = os.path.join(HANDOFFS, "BueDrop template.xlsx")

STATE_RATE_COLUMN = {
    "odisha": "rate_odisha_inr",
    "andhra pradesh": "rate_andhra_pradesh_inr",
}

EXCEL_EPOCH = datetime.date(1899, 12, 30)


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #

def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def newest_submission_log(clean_dir):
    logs = sorted(glob.glob(os.path.join(clean_dir, LOGS_DIR, "submission_log_*.csv")))
    if not logs:
        sys.exit(f"No submission_log_*.csv in {clean_dir}/{LOGS_DIR}. Run: python3 Main.py logs")
    return logs[-1]


def template_villages(path):
    """Village names from column B (rows 2..) of the team's template, in order."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            xml = z.read("xl/sharedStrings.xml").decode("utf-8")
            for si in re.findall(r"<si>(.*?)</si>", xml, re.S):
                shared.append("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    villages = []
    for ref, attrs, body in re.findall(r'<c r="B(\d+)"([^>]*?)(?:/>|>(.*?)</c>)', sheet, re.S):
        if int(ref) < 2 or not body:
            continue
        if 't="s"' in attrs:
            value = shared[int(re.search(r"<v>(.*?)</v>", body).group(1))]
        else:
            m = re.search(r"<t[^>]*>(.*?)</t>", body) or re.search(r"<v>(.*?)</v>", body)
            value = m.group(1) if m else ""
        value = unescape(value).strip()
        if value:
            villages.append(value)
    return villages


def unescape(text):
    return (text.replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&"))


def rate_lookup(clean_dir, flat_rate):
    """``rate(state, date) -> int`` from labelling-app-fact_payment_rate.csv (or a flat rate)."""
    if flat_rate is not None:
        return lambda state, day: flat_rate
    path = os.path.join(clean_dir, PREFIX + "fact_payment_rate.csv")
    rows = read_csv(path) if os.path.exists(path) else []
    rows = sorted((r for r in rows if r.get("rate_effective_date")),
                  key=lambda r: r["rate_effective_date"])
    if not rows:
        sys.exit(f"No payment rates in {path}; pass --rate <INR per valid cycle>.")

    def rate(state, day):
        column = STATE_RATE_COLUMN.get((state or "").strip().lower())
        if not column:
            raise SystemExit(f"No rate column for state {state!r}; pass --rate.")
        in_force = [r for r in rows if r["rate_effective_date"] <= day and r.get(column)]
        if not in_force:                      # survey predates the first rate chart
            in_force = [r for r in rows if r.get(column)][:1]
        if not in_force:
            raise SystemExit(f"No {column} value in {path}; pass --rate.")
        return int(float(in_force[-1][column]))
    return rate


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #

def build(log_rows, states, rate, villages):
    """Return ``(periods, villages, amounts, paid_rows, summary)``.

    ``amounts[(village, period)]`` is the INR owed. ``villages`` None = all.
    """
    if villages is not None:
        wanted = {v.lower(): v for v in villages}
        log_rows = [r for r in log_rows if (r["village"] or "").lower() in wanted]
    else:
        wanted = None
    periods = sorted({r["review_period"] for r in log_rows if r["review_period"]})
    amounts, paid, summary = {}, [], {}
    for r in log_rows:
        status = (r.get("review_status") or "").strip()
        key = status or r.get("submission_status") or "unknown"
        summary[key] = summary.get(key, 0) + 1
        if status != "approved":
            continue
        day = (r["submitted_dates"] or r["due_date"]).split(";")[0].strip()
        state = states.get(r["subject_id"], "")
        inr = rate(state, day)
        village = wanted[r["village"].lower()] if wanted else r["village"]
        amounts[(village, r["review_period"])] = amounts.get((village, r["review_period"]), 0) + inr
        paid.append({**r, "state": state, "amount_inr": inr})
    if wanted is not None:
        order = list(villages)
        missing = [v for v in order if v.lower() not in {(r["village"] or "").lower() for r in log_rows}]
    else:
        order = sorted({r["village"] for r in log_rows})
        missing = []
    return periods, order, amounts, paid, summary, missing


# --------------------------------------------------------------------------- #
# Write a minimal .xlsx (styles follow the team's template)
# --------------------------------------------------------------------------- #

STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="dd\\-mmm\\-yyyy"/></numFmts>
<fonts count="3">
<font><sz val="11"/><color rgb="FF000000"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><color rgb="FF000000"/><name val="Calibri"/></font>
</fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E5F"/><bgColor rgb="FF1F4E5F"/></patternFill></fill></fills>
<borders count="2"><border/><border><left style="thin"><color rgb="FFBFBFBF"/></left><right style="thin"><color rgb="FFBFBFBF"/></right><top style="thin"><color rgb="FFBFBFBF"/></top><bottom style="thin"><color rgb="FFBFBFBF"/></bottom></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="7">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" wrapText="1"/></xf>
<xf numFmtId="164" fontId="1" fillId="2" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="top"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="right"/></xf>
<xf numFmtId="0" fontId="2" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right"/></xf>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""

S_HEAD, S_HEAD_DATE, S_SNO, S_TEXT, S_NUM, S_TOTAL = 1, 2, 3, 4, 5, 6


def col(n):
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def cell(ref, value, style):
    if value is None or value == "":
        return f'<c r="{ref}" s="{style}"/>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'


def sheet_xml(rows, widths):
    cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
                   for i, w in enumerate(widths, 1))
    body = []
    for r, row in enumerate(rows, 1):
        cells = "".join(cell(f"{col(c)}{r}", v, s) for c, (v, s) in enumerate(row, 1))
        body.append(f'<row r="{r}">{cells}</row>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
            'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            f'<cols>{cols}</cols><sheetData>{"".join(body)}</sheetData></worksheet>')


def write_xlsx(path, sheets):
    """``sheets`` = [(name, rows, widths)], rows = [[(value, style), ...], ...]."""
    ct = ['<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    wb_sheets, wb_rels = [], []
    for i, (name, _, _) in enumerate(sheets, 1):
        ct.append(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        wb_sheets.append(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>')
        wb_rels.append(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>')
    n = len(sheets) + 1
    wb_rels.append(f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", head +
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>' + "".join(ct) + '</Types>')
        z.writestr("_rels/.rels", head +
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml", head +
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   f'<sheets>{"".join(wb_sheets)}</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", head +
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(wb_rels) + '</Relationships>')
        z.writestr("xl/styles.xml", STYLES)
        for i, (_, rows, widths) in enumerate(sheets, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml(rows, widths))


def excel_date(iso):
    return (datetime.date.fromisoformat(iso) - EXCEL_EPOCH).days


def payment_sheet(periods, villages, amounts):
    rows = [[("S. No", S_HEAD), ("Village", S_HEAD)] + [(excel_date(p), S_HEAD_DATE) for p in periods]]
    for n, village in enumerate(villages, 1):
        rows.append([(n, S_SNO), (village, S_TEXT)] +
                    [(amounts.get((village, p)) or "", S_NUM) for p in periods])
    rows.append([("", S_SNO), ("Total", S_TEXT)] +
                [(sum(amounts.get((v, p), 0) for v in villages) or "", S_TOTAL) for p in periods])
    return rows, [6, 22] + [14] * len(periods)


DETAIL = [("review_period", "Review period"), ("village", "Village"), ("subject_name", "Pump"),
          ("state", "State"), ("cycle_number", "Cycle"), ("due_date", "Due date"),
          ("submitted_dates", "Submitted"), ("submitted_by", "Submitted by"),
          ("review_date", "Approved on"), ("reviewed_by", "Approved by"), ("amount_inr", "Amount (INR)")]


def detail_sheet(paid):
    rows = [[(label, S_HEAD) for _, label in DETAIL]]
    for r in sorted(paid, key=lambda r: (r["review_period"], r["village"], r["subject_name"], int(r["cycle_number"] or 0))):
        rows.append([(r[k], S_NUM if k == "amount_inr" else S_TEXT) for k, _ in DETAIL])
    return rows, [14, 20, 22, 16, 8, 12, 14, 22, 12, 22, 12]


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main(argv=None):
    p = argparse.ArgumentParser(description="Build the BlueDrop payment sheet from the newest submission log.")
    p.add_argument("--dir", default=CLEAN, help="clean tables directory (with labelling-app-review_logs/)")
    p.add_argument("--log", default=None, help="submission log CSV (default: newest in <dir>/labelling-app-review_logs)")
    p.add_argument("--template", default=DEFAULT_TEMPLATE, help="team template to take the village list from")
    p.add_argument("--village", action="append", default=None, help="village to include (repeatable)")
    p.add_argument("--all-villages", action="store_true", help="every village in the log")
    p.add_argument("--rate", type=int, default=None, help="flat INR per valid cycle (default: labelling-app-fact_payment_rate.csv)")
    p.add_argument("--out", default=None, help="output .xlsx (default: handoffs/BlueDrop template_<as-of>.xlsx)")
    args = p.parse_args(argv)

    log_path = args.log or newest_submission_log(args.dir)
    as_of = re.search(r"(\d{8})", os.path.basename(log_path))
    as_of = as_of.group(1) if as_of else datetime.date.today().strftime("%Y%m%d")

    if args.village:
        villages, source = args.village, "--village"
    elif args.all_villages:
        villages, source = None, "all villages in the log"
    elif os.path.exists(args.template):
        villages, source = template_villages(args.template), os.path.basename(args.template)
        if not villages:
            sys.exit(f"No villages found in column B of {args.template}; use --village or --all-villages.")
    else:
        sys.exit(f"Template {args.template} not found; use --template, --village or --all-villages.")

    states = {r["subject_id"]: r.get("state", "") for r in read_csv(os.path.join(args.dir, PREFIX + "pump_schedule.csv"))}
    periods, order, amounts, paid, summary, missing = build(
        read_csv(log_path), states, rate_lookup(args.dir, args.rate), villages)

    out = args.out or os.path.join(HANDOFFS, f"BlueDrop template_{as_of}.xlsx")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    write_xlsx(out, [("Sheet1", *payment_sheet(periods, order, amounts)),
                     ("Valid cycles", *detail_sheet(paid))])

    print(f"Submission log : {os.path.relpath(log_path, REPO_ROOT)}")
    print(f"Villages from  : {source} ({len(order)})")
    print(f"Review periods : {', '.join(periods) or 'none'}")
    print("Cycles by status: " + ", ".join(f"{k} {v}" for k, v in sorted(summary.items())))
    print(f"Valid (paid)   : {len(paid)} cycles, INR {sum(r['amount_inr'] for r in paid)}")
    if missing:
        print(f"! {len(missing)} village(s) from the template have no cycles in this log; their rows are blank.")
    print(f"Wrote          : {os.path.relpath(out, REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
