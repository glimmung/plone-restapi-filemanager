"""
Application-level settings for plone-fm.

This is a single-user, local tool: it does not use a database, sessions, or
auth.  The only thing that touches disk is the "saved connections" list,
which stores Plone URIs and usernames (never passwords).
"""

import os

from py4web.core import required_folder

MODE = os.environ.get("PY4WEB_MODE", "default")

APP_FOLDER = os.path.dirname(__file__)
APP_NAME = os.path.split(APP_FOLDER)[-1]

STATIC_FOLDER = required_folder(APP_FOLDER, "static")
TEMPLATE_FOLDER = required_folder(APP_FOLDER, "templates")

# Where saved connections (URI + username only) are stored.
CONFIG_DIR = os.path.expanduser("~/.config/plone-fm")
CONFIG_FILE = os.path.join(CONFIG_DIR, "connections.json")

# By default we verify TLS certificates when talking to Plone.  Set
# PLONE_FM_INSECURE=1 to skip verification for self-signed/dev sites.
VERIFY_TLS = os.environ.get("PLONE_FM_INSECURE", "").lower() not in (
    "1",
    "true",
    "yes",
    "on",
)

# Default request timeout (seconds) for talking to Plone.
REQUEST_TIMEOUT = 120

LOGGERS = ["warning:stdout"]
