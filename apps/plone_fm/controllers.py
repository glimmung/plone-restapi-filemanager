"""
HTTP routes for plone-fm.

The app has no database, sessions or user authentication: it is a single-user
local tool.  The browser talks to these endpoints; the server talks to Plone
over its REST API (Basic auth) and to the local filesystem for folder
transfers.
"""

from urllib.parse import quote, unquote_plus

from py4web import HTTP, action, request, response

from .common import (
    delete_saved_connection,
    load_saved_connections,
    logger,
    save_connection,
    store,
)
from .plone_client import PloneClient, PloneError
from .transfers import (
    get_job,
    start_download_folder,
    start_upload_folder,
)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def _fail(status, message):
    raise HTTP(status, {"error": message}, headers={"Content-Type": "application/json"})


def _client():
    """Return a PloneClient for the active connection, or 401."""
    conn = store.get()
    if not conn:
        _fail(401, "Not connected to a Plone site. Please connect first.")
    return PloneClient(**conn)


def _path_arg():
    return (request.query.get("path") or "").strip()


def _content_disposition(filename):
    try:
        ascii_name = filename.encode("ascii").decode("ascii").replace('"', "")
        return f'attachment; filename="{ascii_name}"'
    except UnicodeEncodeError:
        return f"attachment; filename*=UTF-8''{quote(filename)}"


# ----------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------

@action("index")
@action.uses("index.html")
def index():
    return dict()


# ----------------------------------------------------------------------
# Connection management
# ----------------------------------------------------------------------

@action("api/status")
def api_status():
    conn = store.get()
    if not conn:
        return {"connected": False}
    return {
        "connected": True,
        "uri": conn["base_url"],
        "username": conn["username"],
    }


@action("api/connect", method=["POST"])
def api_connect():
    data = request.json or {}
    uri = (data.get("uri") or "").strip()
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not uri:
        _fail(400, "Plone site URL is required.")
    if not username:
        _fail(400, "Username is required.")
    if not password:
        _fail(400, "Password is required.")

    # Prefer JWT token auth (via @login); fall back to Basic auth if @login
    # is not available.  @login also validates the credentials.
    token = None
    try:
        token = PloneClient.login(uri, username, password)
    except PloneError as err:
        logger.warning("login failed for %s: %s (status=%s)", uri, err.message, err.status)
        status = 400 if err.status in (400, 401, 404) else 502
        _fail(status, err.message)

    if token is None:
        # No @login endpoint -> verify the site over Basic auth.
        client = PloneClient(uri, username, password)
        try:
            client.site_reachable()
        except PloneError as err:
            logger.warning("connect failed for %s: %s (status=%s)", uri, err.message, err.status)
            status = 400 if err.status in (400, 404) else 502
            _fail(status, err.message)

    store.set(uri, username, password, token=token)

    saved_name = None
    if data.get("save"):
        saved_name = (data.get("name") or "").strip() or uri
        save_connection(saved_name, uri, username)

    return {
        "ok": True,
        "uri": uri,
        "username": username,
        "saved_name": saved_name,
    }


@action("api/disconnect", method=["POST"])
def api_disconnect():
    store.clear()
    return {"ok": True}


@action("api/saved-connections")
def api_saved_connections():
    return {"connections": load_saved_connections()}


@action("api/saved-connections/<name>", method=["DELETE"])
def api_delete_saved_connection(name):
    delete_saved_connection(name)
    return {"ok": True}


# ----------------------------------------------------------------------
# Browsing
# ----------------------------------------------------------------------

@action("api/contents")
def api_contents():
    client = _client()
    path = _path_arg()
    try:
        items = client.contents(path)
        breadcrumbs = client.breadcrumbs(path)
    except PloneError as err:
        logger.warning("contents failed for %s: %s (status=%s)", path, err.message, err.status)
        _fail(400 if err.status in (400, 404) else 502, err.message)
    return {
        "path": path,
        "breadcrumbs": breadcrumbs,
        "items": items,
    }


# ----------------------------------------------------------------------
# Direct transfers (single file / multi-file in one folder)
# ----------------------------------------------------------------------

@action("api/download")
def api_download():
    client = _client()
    path = _path_arg()
    if not path:
        _fail(400, "A file path is required.")
    filename = path.rstrip("/").split("/")[-1]
    try:
        resp = client.download(path)
    except PloneError as err:
        _fail(400 if err.status in (400, 404) else 502, err.message)

    response.headers["Content-Type"] = (
        resp.headers.get("Content-Type") or "application/octet-stream"
    )
    response.headers["Content-Disposition"] = _content_disposition(filename)
    content_length = resp.headers.get("Content-Length")
    if content_length:
        response.headers["Content-Length"] = content_length

    def stream():
        try:
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    yield chunk
        finally:
            resp.close()

    return stream()


@action("api/upload", method=["POST"])
def api_upload():
    client = _client()
    target = (request.forms.get("path") or "").strip()

    uploads = []
    for key in request.files:
        value = request.files[key]
        if isinstance(value, list):
            uploads.extend(value)
        else:
            uploads.append(value)

    if not uploads:
        _fail(400, "No files were received.")

    results = []
    for upload in uploads:
        raw = upload.raw_filename or "unnamed"
        # Browsers may URL-encode the filename (spaces become "+"), so decode it.
        filename = unquote_plus(raw).replace("\\", "/").split("/")[-1]
        content_type = upload.content_type
        if hasattr(content_type, "value"):
            content_type = content_type.value or ""
        else:
            content_type = str(content_type or "")
        try:
            created = client.upload(target, filename, upload.file, content_type=content_type)
            results.append(
                {
                    "filename": filename,
                    "ok": True,
                    "path": created.get("@id", ""),
                }
            )
        except PloneError as err:
            results.append({"filename": filename, "ok": False, "error": err.message})

    return {"results": results}


@action("api/create-folder", method=["POST"])
def api_create_folder():
    client = _client()
    data = request.json or {}
    path = (data.get("path") or "").strip()
    name = (data.get("name") or "").strip()
    if not name:
        _fail(400, "A folder name is required.")
    try:
        created = client.create_folder(path, name)
    except PloneError as err:
        logger.warning("create folder failed for %s: %s", path, err.message)
        _fail(400 if err.status in (400, 404) else 502, err.message)
    return {"ok": True, "path": created.get("@id", ""), "name": name}


# ----------------------------------------------------------------------
# Folder transfers (local filesystem, structure preserved)
# ----------------------------------------------------------------------

@action("api/download-folder", method=["POST"])
def api_download_folder():
    conn = store.get()
    if not conn:
        _fail(401, "Not connected to a Plone site. Please connect first.")
    data = request.json or {}
    path = (data.get("path") or "").strip()
    destination = (data.get("destination") or "").strip()
    if not destination:
        _fail(400, "A destination directory is required.")
    job = start_download_folder(conn, path, destination)
    return {"job_id": job.id}


@action("api/upload-folder", method=["POST"])
def api_upload_folder():
    conn = store.get()
    if not conn:
        _fail(401, "Not connected to a Plone site. Please connect first.")
    data = request.json or {}
    path = (data.get("path") or "").strip()
    source = (data.get("source") or "").strip()
    if not source:
        _fail(400, "A source directory is required.")
    job = start_upload_folder(conn, source, path)
    return {"job_id": job.id}


@action("api/jobs/<job_id>")
def api_job(job_id):
    job = get_job(job_id)
    if not job:
        _fail(404, "Unknown job.")
    return job.snapshot()


# ----------------------------------------------------------------------
# Local directory picker
# ----------------------------------------------------------------------

@action("api/local-home")
def api_local_home():
    import os

    home = os.path.expanduser("~")
    return {"home": home, "separator": os.sep}


@action("api/local-dirs")
def api_local_dirs():
    import os

    path = _path_arg()
    if not path:
        path = os.path.expanduser("~")
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        _fail(404, f"Not a directory: {path}")
    try:
        entries = sorted(os.listdir(path))
    except OSError as err:
        _fail(400, f"Cannot read directory: {err}")
    dirs = []
    parent = os.path.dirname(path) if path and path != os.path.sep else None
    for entry in entries:
        full = os.path.join(path, entry)
        if os.path.isdir(full) and not entry.startswith("."):
            dirs.append({"name": entry, "path": full})
    return {"path": path, "parent": parent, "dirs": dirs}
