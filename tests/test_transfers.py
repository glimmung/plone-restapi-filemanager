"""Tests for the folder-transfer walkers and helpers."""

import os

import pytest

from apps.plone_fm import transfers
from apps.plone_fm.plone_client import PloneClient


def test_safe_name():
    assert transfers._safe_name("report.pdf")
    assert transfers._safe_name("my file.pdf")
    assert not transfers._safe_name("..")
    assert not transfers._safe_name(".")
    assert not transfers._safe_name("")
    assert not transfers._safe_name("a/b")
    assert not transfers._safe_name("a\\b")


def test_join_plone_path():
    assert transfers._join_plone_path("", "x") == "x"
    assert transfers._join_plone_path("docs", "x") == "docs/x"


def test_download_folder_preserves_structure(mock_plone, tmp_path):
    client = PloneClient(mock_plone, "admin", "secret")
    job = transfers.start_download_folder(
        {"base_url": mock_plone, "username": "admin", "password": "secret"},
        "docs",
        str(tmp_path),
    )
    # Poll until the job finishes.
    for _ in range(100):
        snap = job.snapshot()
        if snap["state"] in ("done", "error"):
            break
        import time

        time.sleep(0.05)
    snap = job.snapshot()
    assert snap["state"] == "done", snap
    assert snap["errors"] == []

    produced = {os.path.relpath(p, tmp_path) for p in _walk_files(tmp_path)}
    assert "guide.pdf" in produced
    assert os.path.join("sub", "deep.pdf") in produced
    assert os.path.join("sub", "data.csv") in produced


def test_upload_folder_preserves_structure(mock_plone, tmp_path):
    (tmp_path / "top.txt").write_text("top", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "inner.txt").write_text("inner", encoding="utf-8")

    job = transfers.start_upload_folder(
        {"base_url": mock_plone, "username": "admin", "password": "secret"},
        str(tmp_path),
        "docs",
    )
    for _ in range(100):
        snap = job.snapshot()
        if snap["state"] in ("done", "error"):
            break
        import time

        time.sleep(0.05)
    snap = job.snapshot()
    assert snap["state"] == "done", snap

    client = PloneClient(mock_plone, "admin", "secret")
    assert client.download("docs/top.txt").content == b"top"
    assert client.download("docs/nested/inner.txt").content == b"inner"


def test_upload_folder_detects_image_type(mock_plone, tmp_path):
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
    (tmp_path / "report.pdf").write_bytes(b"%PDF fake pdf")

    job = transfers.start_upload_folder(
        {"base_url": mock_plone, "username": "admin", "password": "secret"},
        str(tmp_path),
        "docs",
    )
    for _ in range(100):
        snap = job.snapshot()
        if snap["state"] in ("done", "error"):
            break
        import time

        time.sleep(0.05)
    snap = job.snapshot()
    assert snap["state"] == "done", snap

    client = PloneClient(mock_plone, "admin", "secret")
    items = {item["id"]: item for item in client.contents("docs")}
    assert items["photo.jpg"]["type"] == "Image"
    assert items["report.pdf"]["type"] == "File"


def _walk_files(root):
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            yield os.path.join(dirpath, name)
