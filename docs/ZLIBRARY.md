# Z-Library MCP in Quire

Quire's only book-search adapter uses the published npm **zlibrary-mcp 1.4.0**, pinned in
`quire/integrations/zlibrary/package.json` and its lockfile. It starts a local stdio MCP server,
initializes the protocol, and checks `tools/list` before calling `search_books`.
GitHub's 2.0 documentation uses `search`; that is a different interface, not an alias.
An unexpected package version or missing tool produces a setup message instead of guessing.

## Setup

Press *Get this book* on a book in *Discover*. The first time, Quire installs its search program by itself, with the progress at the bottom right.
Then add your Z-Library login, and the search for a copy carries on. If the setup stops, *Try again* carries on where it was.

The same setup can be run by hand from the Quire folder, which shows everything it does:

```powershell
python -m quire.setup_search
```

On a Mac that is `python3 -m quire.setup_search`. If a Mac without Python offers to install the *command line developer tools*, press
*Get this book* instead: that uses Quire's own Python.

### What it does

It needs Node.js 22 or newer and uv 0.6 or newer. If the computer doesn't have them, it fetches them from nodejs.org and uv's page on
GitHub into `.quire/tools` in your user folder. `quire/programs.txt` pins their versions, addresses and SHA-256 sums, and a file with
another sum is thrown away. Then it runs these pinned steps, and ends by starting the MCP
server and asking for its list of tools, which needs no login. Run it again whenever you like: a finished setup is left alone, and one
that was interrupted carries on. The rest of what it installs stays under `node_modules`; nothing is installed for the whole computer. If
there is no Python from 3.10 to 3.13, uv downloads one.

```powershell
cd quire/integrations/zlibrary
npm ci --ignore-scripts
cd node_modules/zlibrary-mcp
uv sync --frozen --no-dev --no-install-package zlibrary --python ">=3.10,<3.14"
$env:NLTK_DATA = Join-Path (Get-Location) '.nltk_data'
.\.venv\Scripts\python.exe -m nltk.downloader -d $env:NLTK_DATA punkt punkt_tab
```

The upstream bridge imports its vendored `zlibrary/src` directly; excluding that package's
editable install avoids an unnecessary setuptools build on Windows. Its dependencies still
come from the upstream lockfile. The bridge imports document-processing modules even for
search, so its NLTK data must also be installed.

On a Mac the Python is `.venv/bin/python`. The packages for scanned PDFs (`ocrmypdf`, `opencv-python-headless`, `pikepdf`,
`img2pdf`, `pi-heif`, `cryptography`) are left out there: Quire never uses them, and Intel and older Macs have no ready-made
builds of some of them.

An app opened from Finder doesn't see programs the way Terminal does, so `quire/tools.py` also looks where Homebrew, nodejs.org, uv
and the usual Node version managers put them.

## One session for several searches

`quire/integrations/zlibrary/session.py` signs in once with the same installed package and stays open for 30 minutes, so the next search doesn't have
to start and sign in again. Quire tries it first and falls back to the MCP server for each request when it can't be used. It ends with Quire, and
when the login changes.

## Source configuration

Add this entry to the JSON list named by `QUIRE_CUSTOM_SOURCES_FILE`:

```json
{
  "type": "zlibrary_mcp",
  "name": "Z-Library",
  "source": "zlibrary",
  "env": {
    "ZLIBRARY_EMAIL": "${ZLIB_EMAIL}",
    "ZLIBRARY_PASSWORD": "${ZLIB_PASSWORD}"
  }
}
```

Quire comes with this entry in `quire_sources.json`. A login typed into Quire comes first: its email is in `.quire/zlibrary.json` in
your user folder and its password in Windows Credential Manager or the Mac's Keychain. Otherwise place the values in the environment
or the `.env` beside that JSON file: copy `.env.example` to `.env` and fill it in. Git ignores only `.env`, so keep logins out of the JSON file. Credentials are passed
in the child environment, not command-line arguments. Upstream error bodies and stderr are not
displayed because they can contain credentials. Restart Quire after changing its sources file.
Do not map an old website's URL to `ZLIBRARY_EAPI_DOMAIN` automatically: by default Quire
tries the addresses in `session.py` (`ADDRESSES`), the usual one first and then the others all at once. An explicit host override is supported in `env`.

Only Z-Library is loaded. Entries for other sources, old saved catalogues and
`QUIRE_CATALOGUES` are ignored. There is no catalogue picker or catalogue-add/remove API.
The default configuration path is `quire_sources.json` in the app folder; without that file,
Quire uses environment credentials or the app's `.env` (including legacy ZLIB_EMAIL/PASSWORD).
Malformed configuration produces a search message without preventing the app from opening.

Results carry the upstream `rating` as a number from zero to five, or `null` if missing,
non-numeric, non-finite or out of range. The UI displays fractional stars with a numeric score
and an accessible label. It does not invent a rating or overwrite personal library ratings.

Downloads call `download_book_to_file` with the complete private search record and
`process_for_rag: false`. Quire accepts only the file returned inside that request's temporary
download folder, checks its size, and passes it through the existing library import validation.

## Error diagnosis

- HTML where JSON is expected indicates the wrong endpoint, a sign-in page, or a browser check.
- HTTP 429 means requests are being rate limited. It does not establish a daily download quota.
- HTTP 503 means temporary service unavailability. Quire honors `Retry-After` for both statuses.
- MCP tool errors, malformed responses, and missing setup are reported per catalogue.

In the local investigation, `z-lib.sk` returned a DiamWall HTML page with HTTP 307 for
`/eapi/info/domains` and `/s/...`. The old source used HTML search and JSON extraction during
sign-in. This explains why treating that host as a stable API is unreliable; it is not proof of
an exhausted quota. After setup, the 1.4.0 MCP handshake and live book search succeeded. Its
`get_download_limits` returned `daily_limit: "unknown"` and `daily_remaining: "unknown"`.
No numeric quota was verified, so Quire does not claim one is exhausted.

## Verification

```powershell
python -m pytest tests/test_sources.py tests/test_zlibrary.py tests/test_setup_search.py -q
node --test tests/test_zlibrary_protocol.mjs tests/test_search_rating.mjs
```

`tests/test_search_for_real.py` runs only with `QUIRE_REAL_SETUP=1`. It does the real setup, then a search and a download through
the real MCP server from a stand-in website on the same computer. `.github/workflows/mac-search.yml` runs it on Macs with an Apple
and an Intel processor.

Tests cover Z-Library-only configuration, removal of catalogue mutation routes, ratings, version/tool mismatch,
MCP text and structured responses, hidden download handles, safe download paths, and distinct
HTML, browser-check, rate-limit and service-unavailable errors. The Python suite uses local
HTTP fixtures and mocked MCP calls; live search is a separate smoke check, not a test dependency.
