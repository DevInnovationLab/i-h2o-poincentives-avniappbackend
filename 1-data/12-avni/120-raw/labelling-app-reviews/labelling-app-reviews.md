# reviews

Photo labels, written by the review UI (`python3 Main.py review`). **The one
folder under `12-avni/` that holds human input rather than derived data.**

It sits inside `120-raw/` because, like the snapshots and the photos, it is
evidence that cannot be regenerated, and because the Box layout adds no new
top-level folders. (It used to be the top-level `123-reviews/`; Box keeps that
under `archive/123-reviews/`.)

Approving and rejecting submissions is done in the Avni app, not here;
`Main.py logs` downloads those decisions into `123-clean/labelling-app-review_logs/`.

The pipeline never writes here, and `123-clean/` is never used for this,
because `123-clean/` is overwritten on every run. Labels are keyed on the
photo's media file name, which comes from its S3 key and is stable across
pulls.

## Files

| File | Grain | Rule |
|---|---|---|
| `image_labels.csv` | one row per label field set or cleared on a photo | **Append-only.** The system of record. The current value of a field is its latest row; an empty value clears it. |
| `label_options.json` | the label fields offered per photo question | **Optional, hand-written.** Without it the app uses the built-in fields. See `avni_pipeline/image_labels.py`. |
| `archive/review_log.csv` etc. | | Decisions from the retired in-app review. Kept, no longer written. |

Column-level documentation lives in
`4-documentation/41-data-dictionaries/review-tables.md`.

## Editing by hand

Do not edit `image_labels.csv` in a spreadsheet and save it back: Excel and
Sheets reformat timestamps and ids. To change a label, change it in the UI.
For analysis, use "Download labels CSV" in the app (one row per photo).

## Box path

```
<AVNI_BOX_ROOT>/120-raw/labelling-app-reviews/
```

**Box is where this folder lives.** The UI writes straight to
`<AVNI_BOX_ROOT>/120-raw/labelling-app-reviews/` by default (creating it on the first label),
whichever tables it is reading, and refuses to start if Box Drive is not
mounted. The local `1-data/12-avni/120-raw/labelling-app-reviews/` is normally empty. `Main.py box` does not publish this folder; it does not need to.

Box Drive syncs files, it does not merge them. If two people label at the
same moment from different machines, Box keeps one `image_labels.csv` and
saves the other as a conflict copy. Label one village per person, or take
turns, and check for conflict copies in this folder if a label seems lost.

## Privacy

These files carry village names, pump labels and operator usernames. Like
everything under `1-data/`, they are gitignored and must never be committed.
