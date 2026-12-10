# 1-data

A local mirror of the project's Box data folder. **Nothing in here is data this
repository owns** — Box is the system of record, this is a working copy.

```
12-avni/
  120-raw/          append-only raw API snapshots  (labelling-app-pull_<UTC>.json)
    media/          field photos (add-only)
    labelling-app-reviews/  review decisions and photo labels (append-only log)
  122-tidy/         not ours: a colleague's R pipeline (sidecar only here)
  123-clean/        derived tables, report, labelling-app-review_logs/ (rewritten each run)
  124-constructed/  not ours: a colleague's R pipeline (sidecar only here)
  archive/          retired folders, mirrored from Box; left alone
```

The folder names are code constants in
`2-code/20-programs/avni_pipeline/layout.py`; Box `12-avni/` has the same shape.

## What belongs here

Only what the pipeline reads and writes: raw snapshots in `120-raw/`, photos in
`120-raw/media/`, review decisions and photo labels in `120-raw/labelling-app-reviews/`, and derived outputs in
`123-clean/`. Each folder carries a sidecar `.md` describing what lives in it.

## What must never go here

- Anything that is not Avni pump data. Other sources get their own numbered
  folder, mirroring Box.
- Anything hand-edited. Everything we write in `123-clean/` is machine-written
  and will be overwritten on the next run; edit the code, not the output. The
  one folder of human input, `120-raw/labelling-app-reviews/`, is written by the review UI,
  never by hand.
- Files of the colleague's R pipeline (`avni_raw.json`, `*.rds`). They live on
  Box; this repository neither reads nor writes them.

## What must never leave here

**Everything in this folder is gitignored except directories, these `.md`
sidecars and `.gitkeep` markers.** The repository is public and the data is
not: real village names, operator usernames, free-text grievances and field
photographs. If you catch yourself typing `git add -f` under `1-data/`, stop
and read `AGENTS.md > Data privacy`.
