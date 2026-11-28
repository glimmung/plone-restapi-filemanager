"""Pytest configuration for plone-fm.

Makes the ``apps/plone_fm`` package importable and provides a mock Plone
server fixture for integration tests.
"""

import os
import socket
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import apps  # noqa: E402  (makes apps.plone_fm importable)


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def mock_plone():
    """Launch the mock Plone server on a free port; yields its base URL."""
    port = _free_port()
    script = os.path.join(ROOT, "dev", "mock_plone.py")
    proc = subprocess.Popen(
        [sys.executable, script, str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    else:
        proc.terminate()
        raise RuntimeError("mock Plone did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=5)
