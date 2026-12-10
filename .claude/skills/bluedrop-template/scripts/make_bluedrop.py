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

Which villages: the BlueDrop village list, ``bluedrop_villages.txt`` in the
reviews folder (``120-raw/labelling-app-reviews/``): on Box if Box Drive is
mounted, else in the local mirror. One village per line, in sheet order. It is
data (real village names) and so lives with the data, never in this repo.

    --list                 print the list, and the villages in the data that are
                           not on it, then stop (nothing is built)
    --add "A, B"           add villages (comma-separated; repeatable)
    --add-file PATH        add villages from a file (one per line and/or
                           comma-separated; # comments ignored; repeatable)
    --remove "A, B"        drop villages from the list

Names are matched to the villages in the pump schedule, ignoring case, and
saved in the data's spelling. A name that matches no village is refused, with
the closest matches suggested, unless ``--allow-unknown``. If the list does not
exist yet it is seeded from column B of ``--template``
(``handoffs/BueDrop template.xlsx``). ``--village`` (repeatable) and
``--all-villages`` override the list for one run without changing it.

A second sheet, "Valid cycles", lists every cycle that was paid, so the totals
can be checked.

The output holds real village names: it is data. It must stay out of git
(``*.xlsx`` is gitignored) and out of chats, issues and PRs.

Standard library only.
"""

import argparse
import csv
import datetime
import difflib
import glob
import os
import re
import sys
import zipfile
from xml.sax.saxutils import escape

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *[os.pardir] * 4))
# An entry script, so it may put the import root on sys.path (AGENTS.md).
sys.path.insert(0, os.path.join(REPO_ROOT, "2-code", "20-programs"))
import envfile                                   # noqa: E402
from avni_pipeline import layout                 # noqa: E402

envfile.load()                                   # AVNI_BOX_ROOT, if set in .env
CLEAN = layout.path(layout.local_root(), layout.CLEAN)
PREFIX = layout.PREFIX
LOGS_DIR = layout.LOGS_DIR
VILLAGE_LIST = "bluedrop_villages.txt"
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


def village_list_path():
    """Where the village list lives: Box if mounted, else the local mirror.

    An existing file wins (Box first); with none, the new file goes to Box when
    its reviews folder exists, otherwise to the local mirror.
    """
    box = layout.path(layout.box_root(), layout.REVIEWS)
    local = layout.path(layout.local_root(), layout.REVIEWS)
    for folder in (box, local):
        if os.path.isfile(os.path.join(folder, VILLAGE_LIST)):
            return os.path.join(folder, VILLAGE_LIST)
    return os.path.join(box if os.path.isdir(box) else local, VILLAGE_LIST)


def split_names(text):
    """Names from comma- and/or newline-separated text; ``#`` starts a comment."""
    names = []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        names += [n.strip() for n in line.split(",") if n.strip()]
    return names


def read_village_list(path):
    with open(path, encoding="utf-8-sig") as fh:
        return split_names(fh.read())


def write_village_list(path, villages):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# BlueDrop villages, one per line, in the order of the sheet.\n"
                 "# Real village names: data, never commit. Edit with make_bluedrop.py --add / --remove.\n")
        fh.writelines(v + "\n" for v in villages)
    os.replace(tmp, path)


def resolve(names, known, allow_unknown):
    """Map names to the data's spelling. Exits on unknown names unless allowed."""
    by_lower = {k.lower(): k for k in known}
    out, bad = [], []
    for name in names:
        hit = by_lower.get(name.lower())
        if hit:
            out.append(hit)
        elif allow_unknown:
            out.append(name)
        else:
            close = difflib.get_close_matches(name, known, n=3, cutoff=0.6)
            bad.append(f"  {name!r}" + (f" -- did you mean {', '.join(map(repr, close))}?" if close else ""))
    if bad:
        sys.exit("Not a village in the pump schedule (nothing was changed):\n" + "\n".join(bad) +
                 "\nFix the spelling, or pass --allow-unknown to add it anyway.")
    return out


def seed_spelling(names, known):
    """Template names in Avni's spelling where the match is unambiguous.

    Exact (ignoring case) first; otherwise a single close match (similarity
    >= 0.85, with the runner-up well below) is taken as a spelling variant.
    Returns ``(names, [(template name, Avni name), ...])``.
    """
    by_lower = {k.lower(): k for k in known}
    out, mapped = [], []
    for name in names:
        if name.lower() in by_lower:
            out.append(by_lower[name.lower()])
            continue
        scored = sorted(((difflib.SequenceMatcher(None, name.lower(), k.lower()).ratio(), k)
                         for k in known), reverse=True)
        if scored and scored[0][0] >= 0.85 and (len(scored) < 2 or scored[1][0] < 0.7):
            out.append(scored[0][1])
            mapped.append((name, scored[0][1]))
        else:
            out.append(name)
    return out, mapped


def unescape(text):
    return (text.replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&"))


def rate_lookup(clean_dir, flat_rate):
    """``rate(state, date) -> int`` from labelling-app-fact_payment_rate.csv (or a flat rate)."""
    if flat_rate is not None:
        return lambda state, day: flat_rate
    path = os.path.join(clean_dir, layout.table_file("fact_payment_rate"))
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
    p.add_argument("--template", default=DEFAULT_TEMPLATE, help="team template that seeds the village list the first time")
    p.add_argument("--list", action="store_true", help="show the village list and the villages not on it, then stop")
    p.add_argument("--add", action="append", default=[], help='villages to add to the list, comma-separated (repeatable)')
    p.add_argument("--add-file", action="append", default=[], help="file of villages to add (lines and/or commas)")
    p.add_argument("--remove", action="append", default=[], help="villages to remove from the list, comma-separated")
    p.add_argument("--allow-unknown", action="store_true", help="accept names not in the pump schedule")
    p.add_argument("--village", action="append", default=None, help="this run only: village to include (repeatable)")
    p.add_argument("--all-villages", action="store_true", help="this run only: every village in the log")
    p.add_argument("--rate", type=int, default=None, help="flat INR per valid cycle (default: the fact_payment_rate table)")
    p.add_argument("--out", default=None, help="output .xlsx (default: handoffs/BlueDrop template_<as-of>.xlsx)")
    args = p.parse_args(argv)

    schedule = read_csv(os.path.join(args.dir, layout.table_file("pump_schedule")))
    states = {r["subject_id"]: r.get("state", "") for r in schedule}
    known = sorted({r["village"] for r in schedule if r.get("village")})

    # ---- the saved village list: seed, add, remove -------------------------- #
    list_path = village_list_path()
    if os.path.isfile(list_path):
        saved = read_village_list(list_path)
    elif os.path.exists(args.template):
        saved, mapped = seed_spelling(template_villages(args.template), known)
        write_village_list(list_path, saved)
        print(f"Seeded the village list from {os.path.basename(args.template)} ({len(saved)} villages)")
        for old, new in mapped:
            print(f"  spelling: template {old!r} -> Avni {new!r}  (check this)")
    else:
        saved = []
    adding = [n for a in args.add for n in split_names(a)]
    for f in args.add_file:
        with open(f, encoding="utf-8-sig") as fh:
            adding += split_names(fh.read())
    removing = {n.lower() for r in args.remove for n in split_names(r)}
    if adding or removing:
        current = {v.lower() for v in saved}
        new = [v for v in resolve(adding, known, args.allow_unknown) if v.lower() not in current]
        new = list(dict.fromkeys(new))
        gone = [v for v in saved if v.lower() in removing]
        saved = [v for v in saved if v.lower() not in removing] + new
        write_village_list(list_path, saved)
        print(f"Village list   : +{len(new)} added, -{len(gone)} removed, {len(saved)} now")
        if removing - {v.lower() for v in gone}:
            print(f"! {len(removing - {v.lower() for v in gone})} name(s) to remove were not on the list")
    if args.list:
        on = {v.lower() for v in saved}
        print(f"Village list ({len(saved)}) at {list_path}:")
        for n, v in enumerate(saved, 1):
            print(f"  {n:>2}. {v}" + ("" if v in known else "   (not in the pump schedule)"))
        rest = [k for k in known if k.lower() not in on]
        print(f"Villages in the data not on the list ({len(rest)}):")
        for v in rest:
            print(f"      {v}")
        return 0

    log_path = args.log or newest_submission_log(args.dir)
    as_of = re.search(r"(\d{8})", os.path.basename(log_path))
    as_of = as_of.group(1) if as_of else datetime.date.today().strftime("%Y%m%d")

    if args.village:
        villages, source = resolve(args.village, known, args.allow_unknown), "--village (this run only)"
    elif args.all_villages:
        villages, source = None, "all villages in the log (this run only)"
    elif saved:
        villages, source = saved, os.path.relpath(list_path, REPO_ROOT) if list_path.startswith(REPO_ROOT) else list_path
    else:
        sys.exit(f"No village list at {list_path} and no template to seed it from. "
                 "Add villages with --add / --add-file, or use --village / --all-villages.")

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
        print(f"! {len(missing)} village(s) on the list have no cycles in this log; their rows are blank.")
    print(f"Wrote          : {os.path.relpath(out, REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
