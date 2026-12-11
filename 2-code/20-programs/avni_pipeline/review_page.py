#!/usr/bin/env python3
"""
review_page.py
--------------
The single HTML page served by 21-wrangling/21-12-avni/review_app.py. Like report.py it is
dependency-free -- no CDN, no build step -- but unlike report.py it embeds no
data: the page fetches everything from the local server at load time, so the
template itself is safe to keep in the repository.

The page talks to these endpoints:

    GET  /api/state      review periods, items (one per pump cycle, plus other
                         forms), Avni approval status per form, photo labels
                         and the label fields per photo question
    POST /api/label      {media_file, field, value, labelled_by}; an empty value
                         clears the field
    POST /api/google-export  {folder}; returns {url} or {login_url} to sign in
    GET  /export/image_labels.csv  current labels, one row per photo
    GET  /media/<file>   a localised field photo

Nothing here approves or rejects: that happens in the Avni app, and the page
only shows Avni's status.
"""

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Submissions and photo labels</title>
<style>
:root {
  --bg: #f6f7f9; --panel: #ffffff; --text: #1d2330; --muted: #5d6677;
  --line: #dde1e8; --accent: #2f5fd0; --chip: #eef1f6;
  --ok: #1d7a46; --ok-bg: #e3f4ea; --bad: #b3261e; --bad-bg: #fbe7e5;
  --pend: #7a5b00; --pend-bg: #fdf3d6; --warn: #9a5b00; --late: #a24a00; --late-bg: #fdeadb;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12151b; --panel: #1b1f27; --text: #e6e9ef; --muted: #9aa3b2;
    --line: #2e3440; --accent: #7aa2ff; --chip: #262c37;
    --ok: #6fd39a; --ok-bg: #173325; --bad: #ff8a80; --bad-bg: #3a1c1a;
    --pend: #f2cf66; --pend-bg: #352c12; --warn: #f2b45c; --late: #ffb27a; --late-bg: #3a2616;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
header { background: var(--panel); border-bottom: 1px solid var(--line);
  padding: 14px 20px; display: flex; flex-wrap: wrap; gap: 12px 24px; align-items: center; }
header h1 { font-size: 17px; margin: 0; }
header .meta { color: var(--muted); font-size: 12px; }
header .spacer { flex: 1; }
label.reviewer { display: flex; gap: 6px; align-items: center; font-size: 13px; }
input, textarea, button, select { font: inherit; color: inherit; }
input[type=text], textarea, select { background: var(--bg); border: 1px solid var(--line);
  border-radius: 6px; padding: 6px 8px; }
a { color: var(--accent); }
main { max-width: 1100px; margin: 0 auto; padding: 16px 20px 60px; }
.toolbar { display: flex; flex-wrap: wrap; gap: 10px 18px; align-items: center; margin-bottom: 12px; }
.toolbar .label { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .04em;
  min-width: 70px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { border: 1px solid var(--line); background: var(--chip); border-radius: 999px;
  padding: 3px 10px; cursor: pointer; font-size: 13px; }
.chip[aria-pressed=true] { background: var(--accent); border-color: var(--accent); color: #fff; }
.chip .n { opacity: .7; margin-left: 4px; }
details.more { font-size: 13px; }
details.more summary { cursor: pointer; color: var(--accent); }
details.more .chips { margin-top: 8px; }
h2.village { font-size: 16px; margin: 26px 0 4px; }
h3.pump { font-size: 14px; margin: 16px 0 8px; display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: baseline; }
h3.pump small { color: var(--muted); font-weight: normal; font-size: 12px; }
h4.other { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; margin: 12px 0 6px; }
.empty { background: var(--panel); border: 1px dashed var(--line); border-radius: 8px;
  padding: 12px 16px; color: var(--muted); }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px;
  margin-bottom: 10px; overflow: hidden; }
.card.approved { border-left: 4px solid var(--ok); }
.card.rejected { border-left: 4px solid var(--bad); }
.card.pending { border-left: 4px solid var(--pend); }
.card-head { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; padding: 10px 16px; }
.card-body { border-top: 1px solid var(--line); }
.card-head .title { font-weight: 600; }
.card-head .sub { color: var(--muted); font-size: 13px; }
.badge { border-radius: 4px; padding: 1px 8px; font-size: 12px; font-weight: 600; text-transform: capitalize; }
.badge.approved, .badge.on_time { color: var(--ok); background: var(--ok-bg); }
.badge.rejected, .badge.missed { color: var(--bad); background: var(--bad-bg); }
.badge.pending { color: var(--pend); background: var(--pend-bg); }
.badge.overdue { color: var(--late); background: var(--late-bg); }
.badge.in_progress, .badge.form, .badge.no_record, .badge.no_survey { color: var(--muted); background: var(--chip); }
.badge.warn { color: var(--warn); background: var(--pend-bg); text-transform: none; font-weight: normal; }
.answers { padding: 12px 16px; }
.answers table { border-collapse: collapse; width: 100%; }
.answers td { vertical-align: top; padding: 5px 0; border-bottom: 1px solid var(--line); }
.answers tr:last-child td { border-bottom: 0; }
.answers td.q { color: var(--muted); width: 32%; padding-right: 14px; font-size: 13px; }
.answers p { margin: 0; }
.photos { display: flex; flex-wrap: wrap; gap: 10px; }
.photo { width: 230px; border: 1px solid var(--line); border-radius: 8px; padding: 6px;
  background: var(--bg); }
.photo img { width: 100%; height: 200px; object-fit: cover; border-radius: 6px;
  background: var(--chip); display: block; }
.photo.done { border-color: var(--ok); }
.photo fieldset { border: 0; margin: 6px 0 0; padding: 0; font-size: 12px; }
.photo legend { font-weight: 600; font-size: 12px; padding: 0; display: flex; gap: 6px; width: 100%; }
.photo legend button.link { margin-left: auto; font-weight: normal; }
.photo fieldset label { display: flex; gap: 4px; align-items: flex-start; padding: 1px 0; cursor: pointer; }
.photo fieldset input { margin: 2px 0 0; }
.photo select { width: 100%; padding: 3px 4px; font-size: 12px; }
.photo .hint { color: var(--muted); font-style: italic; }
.photo .who { color: var(--muted); font-size: 11px; margin-top: 6px; }
.photo .stale { color: var(--warn); font-size: 11px; }
.photo .lerr { color: var(--bad); font-size: 11px; }
button.link { border: 0; background: none; color: var(--accent); padding: 0 2px;
  text-decoration: underline; cursor: pointer; font-size: 11px; }
.avni { font-size: 12px; color: var(--muted); }
.avni .comment { font-style: italic; }
.export { display: flex; gap: 6px; align-items: center; font-size: 13px; }
.export input { width: 230px; }
.export button { border: 1px solid var(--accent); background: var(--accent); color: #fff;
  border-radius: 6px; padding: 5px 10px; cursor: pointer; }
.export button:disabled { opacity: .5; cursor: default; }
.export-msg { font-size: 12px; color: var(--muted); }
.missing { color: var(--muted); font-size: 12px; font-style: italic; }
.paid { font-size: 13px; }
.subhead { font-size: 13px; color: var(--muted); margin: 4px 0 6px; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; }
.subhead + table { margin-bottom: 14px; }
footer { color: var(--muted); font-size: 12px; margin-top: 28px; }
.notice { color: var(--warn); background: var(--pend-bg); border-radius: 6px; padding: 6px 10px;
  font-size: 13px; margin-bottom: 12px; }
.notice:empty { display: none; }
code { font-size: 12px; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
</style>
</head>
<body>
<header>
  <div>
    <h1>Submissions and photo labels</h1>
    <div class="meta" id="meta">Loading…</div>
  </div>
  <div class="spacer"></div>
  <label class="reviewer">Your name <input type="text" id="reviewer" placeholder="needed to label" size="16"></label>
  <a href="/export/image_labels.csv" download>Download labels CSV</a>
  <div class="export" id="export">
    <input type="text" id="gfolder" title="Folder in your Google Drive" placeholder="My Drive/…">
    <button id="gexport">Export to Google Sheets</button>
    <span class="export-msg" id="gmsg"></span>
  </div>
</header>
<main>
  <div class="notice" id="notice"></div>
  <div class="toolbar">
    <span class="label">Period</span>
    <select id="period"></select>
  </div>
  <div class="toolbar">
    <span class="label">Villages</span>
    <div class="chips" id="selected-villages"></div>
    <details class="more"><summary>add village</summary><div class="chips" id="other-villages"></div></details>
  </div>
  <div class="toolbar">
    <span class="label">Timing</span>
    <div class="chips" id="timing-filter"></div>
  </div>
  <div class="toolbar">
    <span class="label">Avni</span>
    <div class="chips" id="status-filter"></div>
  </div>
  <div class="toolbar">
    <span class="label">Photos</span>
    <div class="chips" id="photo-filter"></div>
  </div>
  <div id="list"></div>
  <footer id="footer"></footer>
</main>
<script>
"use strict";
const TZ = "Asia/Kolkata";
const TIMING = {on_time: "On time", overdue: "Overdue", missed: "Missed", in_progress: "In progress"};
const AVNI = {pending: "Pending", approved: "Approved", rejected: "Rejected",
              no_record: "No approval record", no_survey: "No survey"};
const RADIO_MAX = 5;          // more options than this become a drop-down
let STATE = null;
let period = null;
let selected = [];
let statusFilter = "all";
let timingFilter = "all";
let photoFilter = "all";

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = iso => iso ? new Date(iso).toLocaleString("en-IN",
  {timeZone: TZ, dateStyle: "medium", timeStyle: "short"}) + " IST" : "";
// Dates are India calendar dates already; format without shifting them.
const day = d => d ? new Date(d + "T00:00:00Z").toLocaleDateString("en-IN",
  {timeZone: "UTC", day: "numeric", month: "short", year: "numeric"}) : "";
const dayShort = d => d ? new Date(d + "T00:00:00Z").toLocaleDateString("en-IN",
  {timeZone: "UTC", day: "numeric", month: "short"}) : "";
const isCycle = it => it.kind === "cycle";

function store(key, value) {
  try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); }
  catch (e) { return null; }
}

function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.has("v")) selected = p.getAll("v");
  if (p.has("period")) period = p.get("period");
  if (p.has("status")) statusFilter = p.get("status");
  if (p.has("timing")) timingFilter = p.get("timing");
  if (p.has("photos")) photoFilter = p.get("photos");
}
function writeHash() {
  const p = new URLSearchParams();
  p.set("period", period);
  selected.forEach(v => p.append("v", v));
  if (statusFilter !== "all") p.set("status", statusFilter);
  if (timingFilter !== "all") p.set("timing", timingFilter);
  if (photoFilter !== "all") p.set("photos", photoFilter);
  history.replaceState(null, "", "#" + p.toString());
}

async function load() {
  const r = await fetch("/api/state");
  STATE = await r.json();
  if (!r.ok) { document.getElementById("meta").textContent = STATE.error || r.statusText; return; }
  selected = STATE.default_villages.slice();
  period = STATE.default_period;
  readHash();
  if (!STATE.periods.some(p => p.review_date === period)) period = STATE.default_period;
  const m = STATE.meta;
  document.getElementById("meta").innerHTML =
    `Data pulled ${esc(fmt(m.pulled_at))} · rolling ${STATE.cycle_days}-day cycles, as scheduled in Avni · ` +
    `labels <code>${esc(m.labels_path)}</code>`;
  document.getElementById("notice").textContent = m.approvals_note || "";
  document.getElementById("footer").innerHTML =
    `Approving and rejecting happen in the Avni app; the status shown here is Avni's, from ` +
    `<code>${esc(m.raw_path || "no raw pull")}</code>. Run <code>python3 Main.py logs</code> to download ` +
    `the review logs. The first cycle is due on the pump's first survey due date; each later ` +
    `cycle is due ${STATE.cycle_days} days after the previous cycle's survey came in, or ${STATE.cycle_days} days ` +
    `after the previous due date if that cycle was missed. A cycle is on time if its survey came in on or before ` +
    `the due date, overdue if up to ${STATE.cycle_days - 1} days later, missed if nothing came in by then, and in ` +
    `progress if that window was still open on the pull date (${esc(day(STATE.as_of_date))}). ` +
    `Every label change is appended to <code>${esc(m.labels_path)}</code>.`;
  const sel = document.getElementById("period");
  sel.innerHTML = STATE.periods.map(p => `<option value="${esc(p.review_date)}">` +
    `Review ${esc(day(p.review_date))} — cycles due ${esc(dayShort(p.start))} to ${esc(dayShort(p.end))}` +
    `${p.complete ? "" : " (not yet due)"}</option>`).join("");
  sel.value = period;
  sel.onchange = () => { period = sel.value; writeHash(); render(); };
  const g = STATE.google, gf = document.getElementById("gfolder");
  gf.value = store("review.gfolder") || g.folder;
  document.getElementById("gexport").onclick = exportToGoogle;
  if (!g.configured) {
    document.getElementById("gexport").disabled = true;
    document.getElementById("gmsg").textContent = "Google export not set up (see .env.example)";
  }
  render();
}

// ---- Avni status ---------------------------------------------------------
function avniOf(sub) { return STATE.approvals[sub.encounter_id] || null; }
function avniKey(it) {
  if (!it.submissions.length) return "no_survey";
  const st = it.submissions.map(s => (avniOf(s) || {}).status || "no_record");
  for (const k of ["rejected", "pending", "no_record"]) if (st.includes(k)) return k;
  return "approved";
}
function avniHtml(sub) {
  const a = avniOf(sub);
  if (!a) return `<span class="avni">Avni: <span class="badge no_record">no approval record</span></span>`;
  const by = a.status !== "pending" && a.by ? ` by ${esc(a.by)}, ${esc(fmt(a.at))}` : "";
  return `<span class="avni">Avni: <span class="badge ${esc(a.status)}">${esc(a.status)}</span>${by}` +
    `${a.comment ? ` <span class="comment">“${esc(a.comment)}”</span>` : ""}</span>`;
}

// ---- photo labels --------------------------------------------------------
function fieldsFor(question) {
  const cfg = STATE.label_config, q = (question || "").toLowerCase();
  for (const e of cfg.by_question)
    if (e.match.some(m => q.includes(m.toLowerCase()))) return cfg.common.concat(e.fields);
  return cfg.common;
}
function valuesOf(file) {
  const out = {};
  for (const [f, v] of Object.entries(STATE.labels[file] || {})) out[f] = v.value;
  return out;
}
function offered(field, values) {
  if (!field.depends_on) return field.options;
  const chosen = values[field.depends_on];
  return chosen ? field.options.filter(o => !o.when || o.when.includes(chosen)) : [];
}
function photoDone(file, question) {
  const values = valuesOf(file);
  return fieldsFor(question).every(f => values[f.id] || !offered(f, values).length);
}
function itemPhotos(it) {
  const out = [];
  it.submissions.forEach(s => s.answers.forEach(a => a.photos.forEach(f => out.push([f, a.question]))));
  return out;
}
function photoKey(it) {
  const ph = itemPhotos(it);
  if (!ph.length) return "none";
  return ph.every(([f, q]) => photoDone(f, q)) ? "done" : "todo";
}

function fieldHtml(file, field, values, fields) {
  const opts = offered(field, values), cur = values[field.id] || "";
  const name = `lbl-${file}-${field.id}`;
  const clear = cur ? ` <button class="link" data-clear="${esc(field.id)}">clear</button>` : "";
  let body;
  if (!opts.length) {
    const dep = fields.find(f => f.id === field.depends_on);
    body = `<div class="hint">Pick ${esc(dep ? dep.label.toLowerCase() : field.depends_on)} first</div>`;
  } else if (opts.length <= RADIO_MAX) {
    body = opts.map(o => `<label><input type="radio" name="${esc(name)}" data-field="${esc(field.id)}" ` +
      `value="${esc(o.value)}"${cur === o.value ? " checked" : ""}> <span>${esc(o.label || o.value)}</span></label>`).join("");
  } else {
    body = `<select data-field="${esc(field.id)}"><option value="">—</option>` + opts.map(o =>
      `<option value="${esc(o.value)}"${cur === o.value ? " selected" : ""}>${esc(o.label || o.value)}</option>`).join("") +
      `</select>`;
  }
  const stale = cur && !opts.some(o => o.value === cur)
    ? `<div class="stale">Labelled “${esc(cur)}”, no longer an option</div>` : "";
  return `<fieldset><legend>${esc(field.label)}${clear}</legend>${body}${stale}</fieldset>`;
}

function photoHtml(file, question) {
  const values = valuesOf(file), cur = STATE.labels[file] || {};
  const fields = fieldsFor(question);
  const last = Object.values(cur).sort((a, b) => a.recorded_at < b.recorded_at ? 1 : -1)[0];
  const who = last ? `<div class="who">Last labelled by ${esc(last.labelled_by)}, ${esc(fmt(last.recorded_at))}</div>` : "";
  return `<div class="photo${photoDone(file, question) ? " done" : ""}" data-file="${esc(file)}">` +
    `<a href="/media/${encodeURIComponent(file)}" target="_blank" rel="noopener" title="Open full size">` +
    `<img loading="lazy" src="/media/${encodeURIComponent(file)}" alt=""></a>` +
    fields.map(f => fieldHtml(file, f, values, fields)).join("") + `${who}<div class="lerr"></div></div>`;
}

async function label(file, field, value) {
  const labelled_by = document.getElementById("reviewer").value.trim();
  const showErr = msg => {
    const box = document.querySelector(`.photo[data-file="${CSS.escape(file)}"] .lerr`);
    if (box) box.textContent = msg;
  };
  if (!labelled_by) { render(); showErr("Enter your name (top right) first."); return; }
  try {
    const r = await fetch("/api/label", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({media_file: file, field, value, labelled_by})});
    const body = await r.json();
    if (!r.ok) throw new Error(body.error || r.statusText);
    if (Object.keys(body.fields).length) STATE.labels[file] = body.fields; else delete STATE.labels[file];
    render();
  } catch (e) {
    render();
    showErr("Not saved: " + e.message);
  }
}

async function exportToGoogle() {
  const btn = document.getElementById("gexport"), msg = document.getElementById("gmsg");
  const folder = document.getElementById("gfolder").value.trim();
  store("review.gfolder", folder);
  btn.disabled = true; msg.textContent = "Exporting…";
  try {
    const r = await fetch("/api/google-export", {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({folder})});
    const body = await r.json();
    if (!r.ok) throw new Error(body.error || r.statusText);
    if (body.login_url) { location.href = body.login_url; return; }   // sign in, then Google returns here
    msg.innerHTML = `Exported: <a href="${esc(body.url)}" target="_blank" rel="noopener">open sheet</a>`;
  } catch (e) {
    msg.textContent = "Export failed: " + e.message;
  }
  btn.disabled = false;
}

// ---- list ----------------------------------------------------------------
function renderChips(id, keys, current, labels, counts, onPick) {
  document.getElementById(id).innerHTML = keys.map(k =>
    `<button class="chip" data-k="${esc(k)}" aria-pressed="${current === k}">${esc(labels[k] || k)}` +
    `<span class="n">${counts[k] || 0}</span></button>`).join("");
  document.querySelectorAll(`#${id} button.chip`).forEach(b => b.onclick = () => onPick(b.dataset.k));
}

function renderVillages(inPeriod) {
  const counts = {};
  inPeriod.forEach(it => counts[it.village] = (counts[it.village] || 0) + 1);
  const chip = v => `<button class="chip" data-v="${esc(v)}" aria-pressed="${selected.includes(v)}">` +
    `${esc(v)}<span class="n">${counts[v] || 0}</span></button>`;
  document.getElementById("selected-villages").innerHTML =
    selected.length ? selected.map(chip).join("") : `<span class="missing">none selected</span>`;
  document.getElementById("other-villages").innerHTML =
    STATE.villages.filter(v => !selected.includes(v)).map(chip).join("");
  document.querySelectorAll("button.chip[data-v]").forEach(b => b.onclick = () => {
    const v = b.dataset.v;
    selected = selected.includes(v) ? selected.filter(x => x !== v) : selected.concat([v]);
    writeHash(); render();
  });
}

function answersHtml(sub) {
  if (!sub.answers.length) return `<p class="missing">No answers recorded.</p>`;
  return "<table>" + sub.answers.map(a => {
    let val = a.values.map(esc).join(", ");
    if (a.photos.length) val += `<div class="photos">` +
      a.photos.map(f => photoHtml(f, a.question)).join("") + `</div>`;
    if (a.photos_missing) val += `<div class="missing">${a.photos_missing} photo(s) not available ` +
      `(not downloaded, or missing from the bucket)</div>`;
    return `<tr><td class="q">${esc(a.question)}</td><td>${val}</td></tr>`;
  }).join("") + "</table>";
}

function timingBadge(it) {
  if (it.kind === "other_form") return `<span class="badge form">${esc(it.submissions[0].encounter_type)}</span>`;
  let label = TIMING[it.timeliness];
  if (it.timeliness === "overdue") label += ` · ${it.days_late} day${it.days_late == 1 ? "" : "s"} late`;
  return `<span class="badge ${esc(it.timeliness)}">${esc(label)}</span>`;
}

function cardHtml(it) {
  const st = avniKey(it);
  const subs = it.submissions;
  const cycle = isCycle(it) ? `<span class="title">Cycle ${it.cycle_number}</span>` +
    `<span class="sub">due ${esc(day(it.cycle_due_date))} · next ${esc(day(it.next_due_date))}</span>` : "";
  const head = `<div class="card-head">
      ${cycle}${timingBadge(it)}
      ${isCycle(it) ? `<span class="sub">${subs.length} submission${subs.length == 1 ? "" : "s"}</span>` : ""}
      ${subs.length ? `<span class="badge ${st}">Avni: ${esc(AVNI[st].toLowerCase())}</span>` : ""}
    </div>`;
  let body;
  if (subs.length) {
    body = subs.map(s => `<div class="subhead"><span>Submitted ${esc(fmt(s.completed_at))} by <b>${esc(s.submitted_by)}</b>` +
      ` · <code>${esc(s.encounter_id)}</code></span>${avniHtml(s)}</div>${answersHtml(s)}`).join("");
  } else if (it.timeliness === "in_progress") {
    body = `<p>No survey yet. The cycle runs to ${esc(day(it.cycle_end_date))}.</p>`;
  } else {
    body = `<p>No survey came in for this cycle by ${esc(day(it.cycle_end_date))}.</p>`;
  }
  return `<article class="card ${st}" data-id="${esc(it.item_id)}">${head}
    <div class="card-body"><div class="answers">${body}</div></div></article>`;
}

function pumpSummary(items) {
  const c = {};
  items.filter(isCycle).forEach(i => c[i.timeliness] = (c[i.timeliness] || 0) + 1);
  return Object.keys(TIMING).filter(k => c[k]).map(k => `${c[k]} ${TIMING[k].toLowerCase()}`).join(" · ");
}

function render() {
  const inPeriod = STATE.items.filter(it => it.review_period === period);
  renderVillages(inPeriod);
  const scoped = inPeriod.filter(it => selected.includes(it.village));

  const tCounts = {all: scoped.length};
  scoped.forEach(it => { const k = isCycle(it) ? it.timeliness : "other"; tCounts[k] = (tCounts[k] || 0) + 1; });
  renderChips("timing-filter", ["all", "on_time", "overdue", "missed", "in_progress", "other"], timingFilter,
    {all: "All", other: "Other forms", ...TIMING}, tCounts, k => { timingFilter = k; writeHash(); render(); });
  const timed = scoped.filter(it => timingFilter === "all" ||
    (timingFilter === "other" ? !isCycle(it) : it.timeliness === timingFilter));

  const sCounts = {all: timed.length};
  timed.forEach(it => sCounts[avniKey(it)] = (sCounts[avniKey(it)] || 0) + 1);
  renderChips("status-filter", ["all", "pending", "approved", "rejected", "no_record", "no_survey"], statusFilter,
    {all: "All", ...AVNI}, sCounts, k => { statusFilter = k; writeHash(); render(); });
  const byStatus = timed.filter(it => statusFilter === "all" || avniKey(it) === statusFilter);

  const pCounts = {all: byStatus.length};
  byStatus.forEach(it => pCounts[photoKey(it)] = (pCounts[photoKey(it)] || 0) + 1);
  renderChips("photo-filter", ["all", "todo", "done", "none"], photoFilter,
    {all: "All", todo: "Need labels", done: "All labelled", none: "No photos"}, pCounts,
    k => { photoFilter = k; writeHash(); render(); });
  const shown = byStatus.filter(it => photoFilter === "all" || photoKey(it) === photoFilter);

  const html = selected.map(v => {
    const head = `<h2 class="village">${esc(v)}</h2>`;
    const unscheduled = STATE.unscheduled_pumps.filter(p => p.village === v)
      .map(p => `<div class="empty">${esc(p.subject_name || "(unnamed)")}: no survey schedule in Avni, so no cycles.</div>`).join("");
    const vItems = shown.filter(it => it.village === v);
    if (!vItems.length) {
      const why = inPeriod.some(it => it.village === v) ? "Nothing matches the filters." : "No cycles or submissions in this period.";
      return head + unscheduled + `<div class="empty">${why}</div>`;
    }
    const pumps = [...new Set(vItems.map(it => it.subject_id))];
    return head + unscheduled + pumps.map(pid => {
      const pItems = vItems.filter(it => it.subject_id === pid);
      const all = inPeriod.filter(it => it.subject_id === pid);
      const others = pItems.filter(it => !isCycle(it));
      return `<h3 class="pump">${esc(pItems[0].subject_name || "(unnamed pump)")}<small>${esc(pumpSummary(all))}</small></h3>` +
        pItems.filter(isCycle).map(cardHtml).join("") +
        (others.length ? `<h4 class="other">Other forms</h4>` + others.map(cardHtml).join("") : "");
    }).join("");
  }).join("");
  document.getElementById("list").innerHTML = html || `<div class="empty">Pick a village above.</div>`;
  const fileOf = el => el.closest(".photo").dataset.file;
  document.querySelectorAll(".photo input[type=radio], .photo select").forEach(i => i.onchange = () =>
    label(fileOf(i), i.dataset.field, i.value));
  document.querySelectorAll(".photo button[data-clear]").forEach(b => b.onclick = () =>
    label(fileOf(b), b.dataset.clear, ""));
}

const rev = document.getElementById("reviewer");
rev.value = store("review.reviewer") || "";
rev.addEventListener("change", () => store("review.reviewer", rev.value.trim()));
load().then(() => { if (!rev.value && STATE) rev.value = STATE.default_reviewer || ""; });
</script>
</body>
</html>
"""
