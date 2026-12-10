#!/usr/bin/env python3
"""
gdrive.py
---------
Export tables to a Google Sheet in the user's Google Drive. Standard library
only: OAuth, Drive and Sheets are plain HTTPS calls.

    sign in:  browser -> Google consent screen -> http://127.0.0.1:<port>/?code=...
              exchange the code for an access token (kept in memory only)
    export:   find or create the folder path in My Drive
              create one spreadsheet in it, one tab per table, values as text

Used by the review app ("Export to Google Sheets" button) and by
``Main.py sheets`` (21-wrangling/21-12-avni/export_to_sheets.py).

SETUP (once per project)
------------------------
In Google Cloud console: enable the Google Drive API and the Google Sheets
API, create an OAuth client of type **Desktop app**, and put its id and
secret in ``.env`` as GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET.
While the consent screen is in "Testing", add each person who will export as
a test user. (A desktop client's "secret" is not confidential by Google's own
design, but it still belongs in .env, not in the repository.)

SCOPE AND FOLDERS
-----------------
The only scope requested is ``drive.file``: the app can see and change only
the files and folders it created itself, nothing else in the user's Drive.
The consequence is that a folder path is resolved among folders *this app*
made: the first export creates ``My Drive/<path>``, later exports reuse it.
A folder with the same name made by hand is invisible to the app, which
creates its own next to it.

Each export is a new spreadsheet named with its timestamp, so the team's
notes in an earlier export are never overwritten.

Values are written with valueInputOption=RAW, so cells are stored exactly as
text: free-text answers that start with "=" stay text instead of becoming
formulas.
"""

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE = "https://www.googleapis.com/drive/v3"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER_MIME = "application/vnd.google-apps.folder"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"

DEFAULT_FOLDER = "My Drive/POIncentives/Review exports"


class GoogleError(Exception):
    pass


def config():
    """``(client_id, client_secret, default_folder)`` from the environment."""
    client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    folder = os.environ.get("GOOGLE_DRIVE_FOLDER", "").strip() or DEFAULT_FOLDER
    return client_id, secret, folder


def require_config():
    client_id, secret, folder = config()
    if not (client_id and secret):
        raise GoogleError(
            "Google export is not set up: put GOOGLE_OAUTH_CLIENT_ID and "
            "GOOGLE_OAUTH_CLIENT_SECRET (an OAuth client of type 'Desktop app') "
            "in .env. See 2-code/20-programs/avni_pipeline/gdrive.py > SETUP.")
    return client_id, secret, folder


# --------------------------------------------------------------------------- #
# OAuth (authorization code + PKCE, loopback redirect)
# --------------------------------------------------------------------------- #

def new_login(client_id, redirect_uri):
    """Start a sign-in: returns ``(url to open, state, code_verifier)``."""
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    query = urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": SCOPE, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "access_type": "online",
        "include_granted_scopes": "true", "prompt": "select_account",
    })
    return f"{AUTH_URL}?{query}", state, verifier


def exchange_code(client_id, secret, redirect_uri, code, verifier):
    """Trade the authorization code for an access token (string)."""
    data = urllib.parse.urlencode({
        "code": code, "client_id": client_id, "client_secret": secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
        "code_verifier": verifier,
    }).encode("ascii")
    reply = _http("POST", TOKEN_URL, data=data,
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    token = reply.get("access_token")
    if not token:
        raise GoogleError(f"Google returned no access token: {reply}")
    return token


def local_login(client_id, secret, open_browser=True, timeout=300):
    """Sign in from a command-line program: a one-shot loopback server.

    Prints the sign-in URL (and opens it), waits for Google to redirect back
    to http://127.0.0.1:<free port>/, and returns the access token.
    """
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if "code" not in query and "error" not in query:
                self.send_response(404)
                self.end_headers()
                return
            result.update({k: v[0] for k, v in query.items()})
            body = (b"<p>Signed in. You can close this tab and return to the terminal.</p>"
                    if "code" in query else b"<p>Sign-in was cancelled.</p>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    redirect_uri = f"http://127.0.0.1:{server.server_port}/"
    url, state, verifier = new_login(client_id, redirect_uri)
    print(f"Sign in to Google in your browser:\n  {url}")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    deadline = time.monotonic() + timeout
    try:
        # Other requests (a favicon fetch) can arrive before the redirect.
        while not result and time.monotonic() < deadline:
            server.timeout = max(deadline - time.monotonic(), 0.1)
            server.handle_request()
    finally:
        server.server_close()
    if "error" in result:
        raise GoogleError(f"Google sign-in failed: {result['error']}")
    if not result.get("code"):
        raise GoogleError("Timed out waiting for the Google sign-in.")
    if result.get("state") != state:
        raise GoogleError("Google sign-in state mismatch; try again.")
    return exchange_code(client_id, secret, redirect_uri, result["code"], verifier)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #

def _http(method, url, token=None, body=None, data=None, headers=None, params=None):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        hint = ""
        if e.code == 401:
            hint = " (the Google sign-in expired; sign in again)"
        elif e.code == 403:
            hint = (" (is the Drive / Sheets API enabled for this OAuth client, and "
                    "are you a test user on its consent screen?)")
        raise GoogleError(f"HTTP {e.code} from {url.split('?')[0]}{hint}: {detail}")
    except urllib.error.URLError as e:
        raise GoogleError(f"Network error reaching {url.split('?')[0]}: {e.reason}")
    return json.loads(raw.decode("utf-8")) if raw else {}


# --------------------------------------------------------------------------- #
# Drive folders
# --------------------------------------------------------------------------- #

def folder_parts(path):
    """``"My Drive/A/B"`` -> ``["A", "B"]``; a leading "My Drive" is optional."""
    parts = [p.strip() for p in (path or "").replace("\\", "/").split("/") if p.strip()]
    if parts and parts[0].lower() in ("my drive", "mydrive"):
        parts = parts[1:]
    return parts


def ensure_folder(token, path):
    """Folder id for ``path`` under My Drive, creating missing folders."""
    parent = "root"
    for name in folder_parts(path):
        escaped = name.replace("\\", "\\\\").replace("'", "\\'")
        found = _http("GET", f"{DRIVE}/files", token, params={
            "q": (f"name = '{escaped}' and mimeType = '{FOLDER_MIME}' and "
                  f"'{parent}' in parents and trashed = false"),
            "fields": "files(id,name)", "spaces": "drive", "pageSize": 10,
        }).get("files") or []
        if found:
            parent = found[0]["id"]
        else:
            parent = _http("POST", f"{DRIVE}/files", token, params={"fields": "id"},
                           body={"name": name, "mimeType": FOLDER_MIME,
                                 "parents": [parent]})["id"]
    return parent


# --------------------------------------------------------------------------- #
# Spreadsheet
# --------------------------------------------------------------------------- #

def _tab_title(name, used):
    clean = "".join(c for c in name if c not in "[]*?/\\:")[:90] or "Sheet"
    title, n = clean, 2
    while title.lower() in used:
        title, n = f"{clean} ({n})", n + 1
    used.add(title.lower())
    return title


def _cell(value):
    return "" if value is None else str(value)


def export_tables(token, folder_path, title, tables):
    """Create spreadsheet ``title`` in ``folder_path``, one tab per table.

    ``tables`` is a list of ``(tab name, columns, rows)``; rows are dicts keyed
    by the columns. Returns ``{"id", "url", "folder_id", "tabs"}``.
    """
    if not tables:
        raise GoogleError("nothing to export")
    folder_id = ensure_folder(token, folder_path)
    created = _http("POST", f"{DRIVE}/files", token,
                    params={"fields": "id,webViewLink"},
                    body={"name": title, "mimeType": SHEET_MIME, "parents": [folder_id]})
    sheet_id = created["id"]

    # A new spreadsheet has one default tab; add ours, then drop it.
    meta = _http("GET", f"{SHEETS}/{sheet_id}", token,
                 params={"fields": "sheets.properties.sheetId"})
    default_ids = [s["properties"]["sheetId"] for s in meta.get("sheets", [])]
    used, titles, requests = set(), [], []
    for name, columns, rows in tables:
        tab = _tab_title(name, used)
        titles.append(tab)
        requests.append({"addSheet": {"properties": {
            "title": tab,
            "gridProperties": {"frozenRowCount": 1,
                               "rowCount": max(len(rows) + 1, 2),
                               "columnCount": max(len(columns), 1)}}}})
    requests += [{"deleteSheet": {"sheetId": sid}} for sid in default_ids]
    _http("POST", f"{SHEETS}/{sheet_id}:batchUpdate", token, body={"requests": requests})

    data = []
    for tab, (name, columns, rows) in zip(titles, tables):
        values = [list(columns)] + [[_cell(r.get(c)) for c in columns] for r in rows]
        data.append({"range": f"'{tab}'!A1", "majorDimension": "ROWS", "values": values})
    _http("POST", f"{SHEETS}/{sheet_id}/values:batchUpdate", token,
          body={"valueInputOption": "RAW", "data": data})

    url = created.get("webViewLink") or f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"
    return {"id": sheet_id, "url": url, "folder_id": folder_id, "tabs": titles}
