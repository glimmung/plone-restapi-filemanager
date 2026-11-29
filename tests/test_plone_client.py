"""Tests for the Plone REST client and its helpers."""

import pytest

from apps.plone_fm.plone_client import PloneClient, PloneError


def test_url_root():
    client = PloneClient("http://example.com/Plone", "u", "p")
    assert client._url("") == "http://example.com/Plone"
    assert client._url("/") == "http://example.com/Plone"


def test_url_encodes_each_segment():
    client = PloneClient("http://example.com/Plone/", "u", "p")
    assert client._url("docs") == "http://example.com/Plone/docs"
    assert client._url("docs/my file.pdf") == "http://example.com/Plone/docs/my%20file.pdf"
    assert client._url("a/b/c") == "http://example.com/Plone/a/b/c"


def test_relative_path():
    base = "http://example.com/Plone"
    assert PloneClient.relative_path(base, "http://example.com/Plone") == ""
    assert PloneClient.relative_path(base, "http://example.com/Plone/docs") == "docs"
    assert (
        PloneClient.relative_path(base, "http://example.com/Plone/docs/a%20b.pdf")
        == "docs/a b.pdf"
    )


def test_connection_and_contents(mock_plone):
    client = PloneClient(mock_plone, "admin", "secret")
    assert client.site_reachable()

    items = client.contents("")
    ids = {item["id"] for item in items}
    assert "docs" in ids
    assert "report.pdf" in ids

    nested = client.contents("docs/sub")
    assert {item["id"] for item in nested} == {"deep.pdf", "data.csv"}


def test_jwt_login(mock_plone):
    token = PloneClient.login(mock_plone, "admin", "secret")
    assert token == "fake-jwt-token"

    client = PloneClient(mock_plone, "admin", "secret", token=token)
    assert client.site_reachable()
    assert client.contents("")


def test_jwt_login_bad_credentials(mock_plone):
    with pytest.raises(PloneError) as exc:
        PloneClient.login(mock_plone, "admin", "wrong")
    assert exc.value.status == 401


def test_bad_credentials(mock_plone):
    client = PloneClient(mock_plone, "admin", "wrong")
    with pytest.raises(PloneError) as exc:
        client.site_reachable()
    assert exc.value.status == 401


def test_download(mock_plone):
    client = PloneClient(mock_plone, "admin", "secret")
    resp = client.download("docs/sub/deep.pdf")
    assert resp.content == b"deeply nested pdf"


def test_breadcrumbs(mock_plone):
    client = PloneClient(mock_plone, "admin", "secret")
    crumbs = client.breadcrumbs("docs/sub")
    assert [c["path"] for c in crumbs] == ["", "docs", "docs/sub"]
    assert crumbs[-1]["title"] == "sub"


def test_upload_and_create_folder(mock_plone):
    client = PloneClient(mock_plone, "admin", "secret")
    created = client.create_folder("docs", "New Sub")
    # Plone derives a web-safe id from the title.
    folder_path = PloneClient.relative_path(mock_plone, created["@id"])
    assert folder_path == "docs/new-sub"

    client.upload(folder_path, "hello.txt", __import__("io").BytesIO(b"hi there"))
    resp = client.download(f"{folder_path}/hello.txt")
    assert resp.content == b"hi there"


def test_upload_derives_id_from_title(mock_plone):
    client = PloneClient(mock_plone, "admin", "secret")
    created = client.upload("docs", "Bagley & Lavack Oph Diseases Rabbits 1995.pdf",
                            __import__("io").BytesIO(b"pdf"), content_type="application/pdf")
    path = PloneClient.relative_path(mock_plone, created["@id"])
    assert path == "docs/bagley-lavack-oph-diseases-rabbits-1995.pdf"
    assert client.download(path).content == b"pdf"


def test_pdf_gets_pdfjs_layout(mock_plone):
    client = PloneClient(mock_plone, "admin", "secret")

    created = client.upload("docs", "report.pdf",
                            __import__("io").BytesIO(b"pdf"), content_type="application/pdf")
    assert created.get("layout") == "pdfjs_view"

    # A non-PDF file must not get the pdfjs layout.
    created = client.upload("docs", "notes.txt",
                            __import__("io").BytesIO(b"text"), content_type="text/plain")
    assert created.get("layout") != "pdfjs_view"
