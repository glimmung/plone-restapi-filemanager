"""
Shared state for plone-fm: the active Plone connection (in memory only)
and the saved-connections list (URI + username only, persisted to disk).
"""

import json
import os
import threading

from py4web.server_adapters.logging_utils import make_logger

from . import settings

logger = make_logger("py4web:" + settings.APP_NAME, settings.LOGGERS)


class ConnectionStore:
    """Holds the single active Plone connection.

    The password lives only in memory for the lifetime of the server process;
    it is never written to disk.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._conn = None  # dict(base_url, username, password, verify)

    def set(self, base_url, username, password, verify=None, token=None):
        with self._lock:
            self._conn = {
                "base_url": base_url,
                "username": username,
                "password": password,
                "verify": settings.VERIFY_TLS if verify is None else verify,
                "token": token,
            }

    def clear(self):
        with self._lock:
            self._conn = None

    def get(self):
        """Return a copy of the active connection, or None."""
        with self._lock:
            return dict(self._conn) if self._conn else None


store = ConnectionStore()


def _atomic_write_json(path, data):
    """Write JSON to path atomically with user-only permissions (0600)."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def load_saved_connections():
    """Return the list of saved connections: [{name, uri, username}]."""
    path = settings.CONFIG_FILE
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        if isinstance(data, list):
            return [c for c in data if isinstance(c, dict)]
    except (OSError, ValueError):
        logger.warning("could not read saved connections from %s", path)
    return []


def save_connection(name, uri, username):
    """Add or update a saved connection. Password is never persisted."""
    connections = [c for c in load_saved_connections() if c.get("name") != name]
    connections.append({"name": name, "uri": uri, "username": username})
    try:
        _atomic_write_json(settings.CONFIG_FILE, connections)
    except OSError:
        logger.warning("could not save connections to %s", settings.CONFIG_FILE)


def delete_saved_connection(name):
    """Remove a saved connection by name."""
    connections = [c for c in load_saved_connections() if c.get("name") != name]
    try:
        _atomic_write_json(settings.CONFIG_FILE, connections)
    except OSError:
        logger.warning("could not save connections to %s", settings.CONFIG_FILE)
