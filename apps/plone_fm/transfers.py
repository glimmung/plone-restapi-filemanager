"""
Folder (recursive) transfers and the background job registry.

Folder transfers preserve structure by walking a tree and moving files one
at a time:

- download-folder: walk a Plone folder and write every File/Image into a local
  directory, recreating the folder hierarchy.
- upload-folder: walk a local directory and push every file into a Plone
  folder, creating intermediate Folder objects as needed.

Long-running transfers run in a background thread and report progress through
a small in-memory job registry that the frontend polls.
"""

import mimetypes
import os
import threading
import uuid

from .plone_client import PloneClient, PloneError

_JOBS = {}
_JOBS_LOCK = threading.Lock()


class Job:
    def __init__(self, kind):
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.state = "running"  # running | done | error
        self.total = None       # int or None (unknown)
        self.done = 0
        self.current = ""
        self.errors = []
        self.message = ""
        self._lock = threading.Lock()

    def update(self, **fields):
        with self._lock:
            for key, value in fields.items():
                setattr(self, key, value)

    def add_error(self, message):
        with self._lock:
            # Keep a bounded history of errors.
            if len(self.errors) < 100:
                self.errors.append(message)

    def snapshot(self):
        with self._lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "state": self.state,
                "total": self.total,
                "done": self.done,
                "current": self.current,
                "errors": list(self.errors),
                "message": self.message,
            }


def _register(job):
    with _JOBS_LOCK:
        _JOBS[job.id] = job
    return job


def get_job(job_id):
    with _JOBS_LOCK:
        return _JOBS.get(job_id)


def _run(kind, fn):
    """Run ``fn(job)`` in a background thread, finalising job state."""
    job = _register(Job(kind))

    def target():
        try:
            fn(job)
        except Exception as err:  # noqa: BLE001 - report any failure to the UI
            job.update(state="error", message=str(err))
            job.add_error(str(err))
        else:
            if job.snapshot()["state"] == "running":
                job.update(state="done")

    threading.Thread(target=target, daemon=True).start()
    return job


def start_download_folder(conn, plone_path, destination):
    """Download the contents of ``plone_path`` into local ``destination``."""
    client = PloneClient(**conn)

    def fn(job):
        if not os.path.isdir(destination):
            os.makedirs(destination, exist_ok=True)
        _download_tree(client, plone_path, destination, job)

    return _run("download_folder", fn)


def start_upload_folder(conn, source, plone_path):
    """Upload the contents of local ``source`` into Plone ``plone_path``."""
    client = PloneClient(**conn)

    def fn(job):
        total = 0
        for _root, _dirs, files in os.walk(source):
            total += len([f for f in files if not _is_hidden(f)])
        job.update(total=total)
        _upload_tree(client, source, plone_path, job)

    return _run("upload_folder", fn)


# ----------------------------------------------------------------------
# Recursive walkers
# ----------------------------------------------------------------------

def _is_hidden(name):
    return name.startswith(".")


def _safe_name(name):
    """Reject ids that would escape the tree (path separators / parent refs)."""
    if name in ("", ".", ".."):
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    return True


def _join_plone_path(parent, name):
    return f"{parent}/{name}" if parent else name


def _download_tree(client, plone_path, local_dir, job):
    """Iteratively walk a Plone folder and write files into ``local_dir``."""
    os.makedirs(local_dir, exist_ok=True)
    stack = [(plone_path, local_dir)]
    while stack:
        current_path, current_local = stack.pop()
        job.update(current=current_path)
        try:
            items = client.contents(current_path)
        except PloneError as err:
            job.add_error(f"{current_path or '/'}: {err.message}")
            continue
        for item in items:
            item_id = item.get("id") or ""
            is_folderish = bool(item.get("is_folderish"))
            if not _safe_name(item_id):
                job.add_error(f"{current_path or '/'}: skipping unsafe id {item_id!r}")
                continue
            child_path = _join_plone_path(current_path, item_id)
            child_local = os.path.join(current_local, item_id)
            if is_folderish:
                os.makedirs(child_local, exist_ok=True)
                stack.append((child_path, child_local))
            elif item.get("downloadable"):
                try:
                    client.download_to_file(child_path, child_local)
                except PloneError as err:
                    job.add_error(f"{child_path}: {err.message}")
                else:
                    job.update(done=job.snapshot()["done"] + 1)
            # other content types (Document, Link, ...) are skipped for now


def _upload_tree(client, local_dir, plone_path, job):
    """Walk a local directory and push files into Plone, creating folders."""
    for root, dirs, files in os.walk(local_dir):
        dirs.sort()
        files.sort()
        rel = os.path.relpath(root, local_dir)
        rel_path = "" if rel == "." else rel.replace(os.sep, "/")

        # Determine the actual Plone folder for this directory (Plone derives
        # web-safe ids from the folder names, so it may differ from the local
        # path).
        if rel_path:
            target = _resolve_folder(client, plone_path, rel_path, job)
            if target is None:
                dirs[:] = []
                continue
        else:
            target = plone_path

        for name in files:
            if _is_hidden(name):
                continue
            if not _safe_name(name):
                job.add_error(f"{os.path.join(rel, name)}: unsafe filename")
                continue
            job.update(current=_join_plone_path(target, name))
            local_file = os.path.join(root, name)
            content_type = mimetypes.guess_type(name)[0]
            try:
                with open(local_file, "rb") as stream:
                    client.upload(target, name, stream, content_type=content_type)
            except PloneError as err:
                job.add_error(f"{_join_plone_path(target, name)}: {err.message}")
            except OSError as err:
                job.add_error(f"{local_file}: {err}")
            else:
                job.update(done=job.snapshot()["done"] + 1)


def _resolve_folder(client, plone_path, rel_path, job):
    """Ensure the Plone folder at ``plone_path/rel_path`` exists.

    Walks each path segment, reusing an existing folder (matched by id or
    title) or creating a new one.  Returns the actual Plone path (which may
    differ from ``rel_path`` because Plone derives web-safe ids), or None on
    failure.
    """
    current = plone_path
    for segment in [s for s in rel_path.split("/") if s]:
        try:
            children = client.contents(current)
        except PloneError as err:
            job.add_error(f"{current or '/'}: {err.message}")
            return None

        match = None
        for item in children:
            if item.get("is_folderish") and (
                item.get("id") == segment or item.get("title") == segment
            ):
                match = item
                break

        if match is not None:
            current = match["path"]
            continue

        try:
            created = client.create_folder(current, segment)
        except PloneError as err:
            job.add_error(f"{_join_plone_path(current, segment)}: {err.message}")
            return None
        current = PloneClient.relative_path(client.base_url, created.get("@id", ""))
        if not current:
            job.add_error(f"Could not determine the created path for folder {segment}")
            return None
    return current
