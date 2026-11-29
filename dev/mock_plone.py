"""A tiny mock of the Plone REST API, for developing/testing plone-fm.

Run with:  .venv/bin/python dev/mock_plone.py [port]

It faithfully mirrors the subset of plone.restapi that plone-fm uses:

- ``Accept: application/json`` is required for ``@users/me`` and ``@breadcrumbs``
  (without it they return 404, like the real API).
- ``GET /path`` returns the content's JSON representation; folderish items
  include their children in ``items``.
- ``POST /path`` creates content; ``PATCH /path`` uploads File/Image content
  as base64; downloads go through ``@@download`` / ``@@images`` URLs.

Basic auth: admin / secret.
"""

import base64
import json
import os
import re
import sys

from ombott import request, response, route, run

AUTH_USER = "admin"
AUTH_PASS = "secret"
VALID_TOKEN = "fake-jwt-token"

# TYPES: path -> "@type".  "" is the Plone site root.
# FILES: path -> bytes (File/Image content).  CONTENT_TYPES: path -> content-type.
# TITLES: path -> human title (so we can mirror Plone's id-vs-title split).
# LAYOUTS: path -> layout/view name (mirrors the "layout" content field).
TITLES = {}
LAYOUTS = {}

# Whether the mock reports collective.pdfjs as installed (so PDF uploads
# should get the "pdfjs_view" layout).
PDFJS_INSTALLED = True
TYPES = {
    "": "Plone Site",
    "docs": "Folder",
    "docs/sub": "Folder",
    "report.pdf": "File",
    "photo.png": "Image",
    "notes.txt": "File",
    "docs/guide.pdf": "File",
    "docs/sub/deep.pdf": "File",
    "docs/sub/data.csv": "File",
}
FILES = {
    "report.pdf": b"%PDF-1.4 this is a fake pdf for testing",
    "photo.png": b"\x89PNG\r\n\x1a\n fake image bytes",
    "notes.txt": b"hello notes",
    "docs/guide.pdf": b"the guide pdf",
    "docs/sub/deep.pdf": b"deeply nested pdf",
    "docs/sub/data.csv": b"a,b,c\n1,2,3\n",
}
CONTENT_TYPES = {
    "report.pdf": "application/pdf",
    "photo.png": "image/png",
    "notes.txt": "text/plain",
    "docs/guide.pdf": "application/pdf",
    "docs/sub/deep.pdf": "application/pdf",
    "docs/sub/data.csv": "text/csv",
}


def _base():
    p = request.urlparts
    return f"{p.scheme}://{p.netloc}"


def _title(path):
    if not path:
        return "Plone site"
    return path.rsplit("/", 1)[-1]


def _safe_id(name):
    """Mimic Plone's id derivation from a title."""
    name = re.sub(r"[^a-zA-Z0-9._-]+", "-", name or "")
    name = re.sub(r"-+", "-", name).strip(".-_").lower()
    return name or "item"


def _check_auth():
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        if header[7:] == VALID_TOKEN:
            return None
        response.status = 401
        return {"type": "Unauthorized", "message": "You are not authorized."}
    if header.startswith("Basic "):
        try:
            decoded = base64.b64decode(header[6:]).decode("utf-8")
        except Exception:
            response.status = 401
            return {"type": "Unauthorized", "message": "You are not authorized."}
        user, _, pw = decoded.partition(":")
        if user == AUTH_USER and pw == AUTH_PASS:
            return None
    response.status = 401
    return {"type": "Unauthorized", "message": "You are not authorized."}


def _wants_json():
    return "application/json" in (request.headers.get("Accept") or "")


def _not_found(message):
    response.status = 404
    return {"type": "NotFound", "message": message}


def _children(path):
    prefix = path + "/" if path else ""
    result = []
    for candidate in TYPES:
        if candidate == "" or candidate == path:
            continue
        if candidate.startswith(prefix):
            rest = candidate[len(prefix):]
            if "/" not in rest:
                result.append(candidate)
    return sorted(result)


def _content(path):
    if not _wants_json():
        response.headers["Content-Type"] = "text/html"
        return "<html><body>Plone site (HTML)</body></html>"
    if path not in TYPES:
        return _not_found(f"Resource not found: {_base()}/{path}")
    ptype = TYPES[path]
    url = f"{_base()}/{path}" if path else _base()
    data = {
        "@id": url,
        "@type": ptype,
        "id": _title(path),
        "title": TITLES.get(path, _title(path)),
        "is_folderish": ptype in ("Folder", "Plone Site"),
    }
    if path in LAYOUTS:
        data["layout"] = LAYOUTS[path]
    if ptype in ("Folder", "Plone Site"):
        children = _children(path)
        data["items"] = [
            {
                "@id": f"{_base()}/{c}",
                "@type": TYPES[c],
                "title": TITLES.get(c, _title(c)),
                "review_state": "private",
                "type_title": TYPES[c],
            }
            for c in children
        ]
        data["items_total"] = len(children)
    elif ptype == "File":
        data["file"] = {
            "content-type": CONTENT_TYPES.get(path, "application/octet-stream"),
            "download": f"{_base()}/{path}/@@download/file",
            "filename": _title(path),
            "size": len(FILES.get(path, b"")),
        }
    elif ptype == "Image":
        data["image"] = {
            "content-type": CONTENT_TYPES.get(path, "image/png"),
            "download": f"{_base()}/{path}/@@images/image.png",
            "filename": _title(path),
            "size": len(FILES.get(path, b"")),
        }
    return data


def _breadcrumbs(path):
    if not _wants_json():
        return _not_found("Resource not found: @breadcrumbs")
    items = [{"title": "Plone site", "url": _base()}]
    acc = ""
    for seg in [s for s in path.split("/") if s]:
        acc = f"{acc}/{seg}" if acc else seg
        items.append({"title": seg, "url": f"{_base()}/{acc}"})
    return {"@id": f"{_base()}/{path}/@breadcrumbs", "items": items}


def _download(path):
    data = FILES.get(path)
    if data is None:
        return _not_found(f"Resource not found: {path}")
    response.headers["Content-Type"] = CONTENT_TYPES.get(path, "application/octet-stream")
    response.headers["Content-Length"] = str(len(data))
    return data


def _create(path):
    body = request.json or {}
    ptype = body.get("@type")
    title = body.get("title") or body.get("id") or ""
    cid = body.get("id") or _safe_id(title)
    if not cid:
        response.status = 400
        return {"type": "BadRequest", "message": "Required id field is missing"}
    child = f"{path}/{cid}" if path else cid
    if title:
        TITLES[child] = title
    if body.get("layout"):
        LAYOUTS[child] = body["layout"]
    if ptype == "Folder":
        TYPES[child] = "Folder"
        response.status = 201
        return _content(child)
    if ptype in ("File", "Image"):
        TYPES[child] = ptype
        FILES[child] = b""
        CONTENT_TYPES[child] = "application/octet-stream"
        field = "image" if ptype == "Image" else "file"
        value = body.get(field)
        if isinstance(value, dict) and "data" in value:
            if value.get("encoding") == "base64":
                raw = base64.b64decode(value["data"])
            else:
                raw = value["data"].encode("utf-8")
            FILES[child] = raw
            CONTENT_TYPES[child] = value.get("content-type", "application/octet-stream")
        response.status = 201
        return _content(child)
    response.status = 400
    return {"type": "BadRequest", "message": f"Unsupported type: {ptype}"}


def _patch(path):
    body = request.json or {}
    for field in ("file", "image"):
        value = body.get(field)
        if isinstance(value, dict):
            data = value.get("data", "")
            encoding = value.get("encoding", "base64")
            if encoding == "base64":
                raw = base64.b64decode(data)
            else:
                raw = data.encode("utf-8") if isinstance(data, str) else data
            FILES[path] = raw
            CONTENT_TYPES[path] = value.get("content-type", "application/octet-stream")
            response.status = 204
            return ""
    response.status = 400
    return {"type": "BadRequest", "message": "No file/image data provided"}


def _login():
    if not _wants_json():
        return _not_found("Resource not found: @login")
    body = request.json or {}
    if body.get("login") == AUTH_USER and body.get("password") == AUTH_PASS:
        return {"token": VALID_TOKEN}
    response.status = 401
    return {"error": {"type": "Invalid credentials", "message": "Wrong login and/or password."}}


def _addons():
    if not _wants_json():
        return _not_found("Resource not found: @addons")
    items = []
    if PDFJS_INSTALLED:
        items.append(
            {
                "id": "collective.pdfjs",
                "is_installed": True,
                "title": "Pdf.js integration for Plone",
            }
        )
    return {"items": items}


def _dispatch(path):
    if path == "@login" and request.method == "POST":
        return _login()

    err = _check_auth()
    if err is not None:
        return err

    if path == "@users/me":
        if not _wants_json():
            return _not_found("Resource not found: @users/me")
        return {"@id": "@users/me", "id": AUTH_USER, "username": AUTH_USER}

    if path == "@addons":
        return _addons()

    if path == "@breadcrumbs":
        return _breadcrumbs("")
    if path.endswith("/@breadcrumbs"):
        return _breadcrumbs(path[: -len("/@breadcrumbs")])

    if "/@@download" in path:
        return _download(path.split("/@@download")[0])
    if "/@@images/" in path:
        return _download(path.split("/@@images/")[0])

    if request.method == "POST":
        return _create(path)
    if request.method == "PATCH":
        return _patch(path)

    return _content(path)


def _respond(result):
    if isinstance(result, (dict, list)):
        response.headers.setdefault("Content-Type", "application/json")
        return json.dumps(result)
    return result


@route("/", method=["GET", "POST", "PATCH"])
def root():
    return _respond(_dispatch(""))


@route("/<path:path>", method=["GET", "POST", "PATCH"])
def catch(path):
    return _respond(_dispatch(path))


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8081
    print(f"mock Plone running on http://127.0.0.1:{port}  (admin / secret)")
    run(host="127.0.0.1", port=port, quiet=True)
