# plone-fm

A local web app that acts as a file browser for a remote [Plone](https://plone.org)
site, built on [py4web](https://py4web.com) and Plone's REST API.

It replaces the WebDAV workflow for getting files into and out of a Plone 6
site: browse the site's content tree, download and upload individual files or
selections, and move whole folders back and forth — preserving the folder
structure — without any zip/archive involved.

## Features

- **Login screen** asking for the Plone site URL, username and password. The tool
  authenticates via Plone's JWT `@login` endpoint (with Basic auth as an automatic
  fallback for sites that don't expose it).
- **Save connections** (optional) — stores only the URL and username, never the
  password. Saved connections just pre-fill the login form.
- **Browse** folders and files with breadcrumbs and a multi-select file list.
- **Download** a single file, or a selection of files in one folder (each saves
  directly through the browser).
- **Upload** one or many files into the current folder (drag-and-drop works via
  the file picker).
- **Create folders** — make a new empty folder in the current folder.
- **Folder transfers** — download a folder's full tree into a local directory,
  or upload a local directory into a Plone folder, recreating the hierarchy and
  creating intermediate folders as needed.
- **PDF viewing** — when the `collective.pdfjs` add-on is installed, uploaded
  PDFs are automatically set to open with its `pdfjs_view`.

## How folder transfers work

The py4web server runs on your own machine, so it has direct access to your
local filesystem. Folder operations therefore never touch the browser's
download mechanism:

- **Download folder**: you pick a local destination directory; the server walks
  the Plone folder and writes every file into that directory, recreating the
  tree.
- **Upload folder**: you pick a local source directory; the server walks it and
  pushes each file into the chosen Plone folder, creating `Folder` objects as
  needed.

## Requirements

- Python 3.11+ (developed against 3.13)
- A Plone site with `plone.restapi` enabled (standard in Plone 6)

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Running

```bash
./run.sh
```

Then open <http://127.0.0.1:8000/> in your browser.

`run.sh` passes `--root_app plone_fm` so the app is served at `/`, and disables
the py4web dashboard. Extra `py4web run` arguments are forwarded, e.g.:

```bash
./run.sh --host 127.0.0.1 --port 9000
```

### Connecting to a self-signed / development Plone site

If your Plone site uses a self-signed TLS certificate, skip verification:

```bash
PLONE_FM_INSECURE=1 ./run.sh
```

## Usage

1. Enter your **Plone site URL** (the full site path, e.g.
   `https://example.com/Plone`), your username and password, and click
   **Connect**. Optionally tick *Save this connection*.
2. Click a folder to navigate into it; use the breadcrumbs to go back up.
3. To download: tick one or more files and click **Download selected**, or
   click **Download this folder…** to pull the whole tree into a local
   directory.
4. To upload: click **Upload files…** and choose files, or **Upload folder…**
   and choose a local directory.

A **Transfers** panel at the bottom shows progress and any per-file errors.

## Security notes

- The server binds to `127.0.0.1` only — do not expose it beyond localhost.
- The Plone password is held in memory only for the lifetime of the server
  process; it is never written to disk.
- Saved connections store only the URL and username, in
  `~/.config/plone-fm/connections.json` with `0600` permissions.

## Scope

The current release handles `File` and `Image` content (any downloadable
binary). Other content types such as Pages (which are not raw downloads) are
out of scope for now, but the transfer layer is structured so they can be added
later (e.g. exporting a Page to HTML/Markdown).

## Development

A mock Plone REST API is included for development and testing:

```bash
.venv/bin/python dev/mock_plone.py 8081
```

Run the test suite:

```bash
.venv/bin/python -m pytest tests/
```

## Project layout

```
apps/plone_fm/
├── __init__.py          # app entry point
├── settings.py          # app settings
├── common.py            # active connection + saved-connections store
├── plone_client.py      # Plone REST API client (requests)
├── transfers.py         # folder download/upload walkers + job registry
├── controllers.py       # HTTP routes (@action)
├── templates/index.html # SPA shell
└── static/
    ├── css/app.css
    └── js/app.js
dev/mock_plone.py        # mock Plone REST API for development
tests/                   # pytest suite
```

## License

MIT — see [LICENSE](LICENSE).
