---
name: bluedrop-template
description: Pull the latest data from Avni (asking the user for an Avni id token), export the latest review logs (submission / follow-up / approval), and generate the BlueDrop payment Excel in handoffs/ from the valid (Avni-approved) cycles in the submission log. Use when the user asks for the latest review logs, the BlueDrop template/sheet, or the BlueDrop payment Excel.
---

# BlueDrop template from the latest review logs

Three steps: pull from Avni with a token the user gives you, export the review
logs, then build `handoffs/BlueDrop template_<as-of>.xlsx`. Run everything from
the repo root. Read `AGENTS.md` (Data privacy) first if you haven't this session.

## 1. Ask for the Avni token

Ask the user to paste their **Cognito id token** for Avni. Don't use the access
token: it gets a confusing HTTP 500. If `.env` already has a working
`AVNI_AUTH_TOKEN` or username/password, offer to use that instead and skip
straight to the pull.

Token rules (AGENTS.md, Data privacy #4):
- Pass it only as an environment variable on the one command that needs it
  (`AVNI_AUTH_TOKEN='…' python3 Main.py tables …`). A shell variable takes
  precedence over `.env`.
- Never write it to a file: not `.env`, not a settings file, not a memory, not a
  script. Never echo it back or repeat it in your reply.

Check that it is an unexpired JWT before pulling. This prints only the expiry:

```bash
AVNI_AUTH_TOKEN='<token>' python3 -c "
import os,sys,time; sys.path.insert(0,'2-code/20-programs')
from avni_auth import decode_jwt_claims
c=decode_jwt_claims(os.environ['AVNI_AUTH_TOKEN']) or {}
e=c.get('exp'); print('not a JWT' if not c else ('expired' if e and e<time.time() else f'ok, expires in {int((e-time.time())/60)} min' if e else 'ok, no exp'))"
```

If it says expired or not a JWT, ask for a fresh token.

## 2. Pull from Avni and export the review logs

```bash
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
AVNI_AUTH_TOKEN='<token>' python3 Main.py tables \
    --out 1-data/12-avni/123-clean/ \
    --save-raw 1-data/12-avni/120-raw/labelling-app-pull_${STAMP}.json
python3 Main.py logs
```

- `tables` rewrites `123-clean/` and saves the raw snapshot with approvals.
  `logs` needs no token. It reads the newest `120-raw/labelling-app-pull_*.json` and writes
  `123-clean/labelling-app-review_logs/{submission,followup,approval}_log_<as-of>.csv`.
- If `logs` reports `approvals_error`, the token's user lacks the approve
  privilege. Tell the user; don't retry with a different account on your own.
- A 401 means the token expired or is malformed. A 500 usually means it is the
  wrong kind of token (access instead of id) or was minted for another
  environment. Ask for a new one.

## 3. Build the BlueDrop Excel

```bash
python3 .claude/skills/bluedrop-template/scripts/make_bluedrop.py
```

It writes `handoffs/BlueDrop template_<as-of>.xlsx`. It never overwrites the
team's template, `handoffs/BueDrop template.xlsx`.

How the sheet is built (details are in the script's docstring):
- **Rows:** one per village. By default the villages and their order come from
  column B of `handoffs/BueDrop template.xlsx`. Override with
  `--village "…"` (repeatable) or `--all-villages`. The template holds real
  village names, so it is gitignored and lives only on the machines of people
  who have it. If it is missing, the script stops and says so: ask the user for
  the template file, or which villages to include.
- **Columns:** one per review period, headed by its review date (the 13th or
  27th, from `review_period` in the submission log). A Total row closes the sheet.
- **Valid submission:** a cycle whose `review_status` is exactly `approved` in
  Avni. Pending, rejected, missed and in-progress cycles are not paid.
- **Amount:** INR per valid cycle, using the rate for the pump's state in force on
  the submission date, from `labelling-app-fact_payment_rate.csv` (Andhra Pradesh and Odisha
  each have their own rate). `--rate N` forces a flat amount.
- **"Valid cycles" sheet:** lists every paid cycle so the totals can be checked.

## 4. Report back

Tell the user:
- the as-of date and the three log files written
- the script's summary: the number of cycles in each status, the number of valid
  cycles, and the INR total
- any warning, such as template villages that have no cycles in the log, or
  tables and snapshot that are out of sync
- the path of the Excel file

Don't paste village names, operator logins or cell contents into the chat
unless the user asks. The Excel and the logs are data: never commit them, and
never attach them anywhere. `*.xlsx` and `*.csv` are gitignored, so leave it
that way.
