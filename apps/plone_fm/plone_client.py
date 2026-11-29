"""
A minimal Plone REST API client built on ``requests``.

Covers exactly the operations plone-fm needs: connection check, folder
listing, breadcrumbs, file download and upload, and folder creation.

Endpoints follow plone.restapi (Plone 6):
- list a folder:        GET  /folder            (JSON, with ``items``)
- breadcrumbs:          GET  /folder/@breadcrumbs
- connection check:     POST /@login            (JWT token; Basic auth fallback)
- create content:       POST /folder            ({"@type": ...})
- upload file content:  POST /folder with the file data inline
                        ({"file": {"data": base64, ...}})
- download file:        use the ``file.download`` / ``image.download`` URL
                        from the item's JSON representation
"""

import base64
from urllib.parse import quote, unquote, urlparse

import requests

from . import settings

DOWNLOADABLE_TYPES = ("File", "Image")
FOLDERISH_TYPES = ("Folder", "Plone Site", "Large Plone Folder")

PDFJS_ADDON = "collective.pdfjs"
PDFJS_LAYOUT = "pdfjs_view"

# Cache of "is collective.pdfjs installed?" per site URL.  This is a
# single-user local tool, so a process-wide cache is fine.
_pdfjs_cache = {}


class PloneError(Exception):
    """An error talking to the Plone site, carrying an optional HTTP status."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.message = message
        self.status = status


class PloneClient:
    def __init__(self, base_url, username, password, verify=None, timeout=None, token=None):
        # base_url is the URL of the Plone site root, e.g. https://example.com/Plone1
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.auth = (username, password)
        self.token = token
        self.verify = settings.VERIFY_TLS if verify is None else verify
        self.timeout = timeout or settings.REQUEST_TIMEOUT

    # ------------------------------------------------------------------
    # URL helpers
    # ------------------------------------------------------------------
    def _url(self, path):
        """Build the URL for a content path relative to the site root.

        ``path`` uses "/" separators and holds *unencoded* ids, e.g. "docs/report.pdf".
        Each segment is percent-encoded independently.
        """
        if not path or path == "/":
            return self.base_url
        encoded = "/".join(
            quote(segment, safe="") for segment in path.strip("/").split("/")
        )
        return f"{self.base_url}/{encoded}"

    @staticmethod
    def relative_path(base_url, url):
        """Extract the unencoded path of ``url`` relative to ``base_url``."""
        base_path = urlparse(base_url).path.rstrip("/")
        url_path = urlparse(url).path.rstrip("/")
        if url_path == base_path:
            return ""
        if base_path and url_path.startswith(base_path + "/"):
            rel = url_path[len(base_path) + 1 :]
        else:
            rel = url_path.lstrip("/")
        return unquote(rel)

    # ------------------------------------------------------------------
    # Low-level request wrapper
    # ------------------------------------------------------------------
    def _request(self, method, url, accept="application/json", **kwargs):
        kwargs.setdefault("timeout", self.timeout)
        headers = kwargs.pop("headers", {})
        if self.token:
            headers.setdefault("Authorization", f"Bearer {self.token}")
        if accept is not None:
            headers.setdefault("Accept", accept)
        auth = None if self.token else self.auth
        try:
            return requests.request(
                method, url, auth=auth, verify=self.verify, headers=headers, **kwargs
            )
        except requests.exceptions.SSLError as err:
            raise PloneError(f"TLS certificate error: {err}") from err
        except requests.exceptions.ConnectionError as err:
            raise PloneError(f"Could not connect to {url}: {err}") from err
        except requests.exceptions.Timeout as err:
            raise PloneError(f"Request timed out: {err}") from err
        except requests.exceptions.RequestException as err:
            raise PloneError(str(err)) from err

    @staticmethod
    def login(base_url, username, password, verify=None, timeout=None):
        """Obtain a JWT token via ``POST /@login``.

        Returns the token on success, or ``None`` if the site does not expose
        ``@login`` (in which case the caller should fall back to Basic auth).
        Raises :class:`PloneError` on invalid credentials or other errors.
        """
        verify = settings.VERIFY_TLS if verify is None else verify
        timeout = timeout or settings.REQUEST_TIMEOUT
        url = f"{base_url.rstrip('/')}/@login"
        try:
            resp = requests.post(
                url,
                json={"login": username, "password": password},
                headers={"Accept": "application/json"},
                verify=verify,
                timeout=timeout,
            )
        except requests.exceptions.SSLError as err:
            raise PloneError(f"TLS certificate error: {err}") from err
        except requests.exceptions.ConnectionError as err:
            raise PloneError(f"Could not connect to {url}: {err}") from err
        except requests.exceptions.Timeout as err:
            raise PloneError(f"Request timed out: {err}") from err
        except requests.exceptions.RequestException as err:
            raise PloneError(str(err)) from err

        if resp.status_code == 200:
            return resp.json().get("token")
        if resp.status_code == 401:
            raise PloneError("Authentication failed (invalid username or password).", 401)
        if resp.status_code == 404:
            return None
        raise PloneError(f"Login failed (HTTP {resp.status_code})", resp.status_code)

    def _raise_http(self, resp):
        status = resp.status_code
        detail = ""
        try:
            data = resp.json()
            if isinstance(data, dict):
                detail = data.get("message") or data.get("error") or ""
            if not detail and isinstance(data, str):
                detail = data
        except ValueError:
            pass
        if not detail:
            snippet = resp.text[:300]
            detail = snippet if snippet else f"HTTP {status}"
        raise PloneError(detail, status)

    # ------------------------------------------------------------------
    # Plone operations
    # ------------------------------------------------------------------
    def site_reachable(self):
        """Verify the site responds with JSON (i.e. plone.restapi is active).

        Used as the Basic-auth fallback connection check; JWT connections are
        verified by the ``login()`` call itself.  Raises :class:`PloneError`
        when the site is unreachable or does not speak the REST API.
        """
        resp = self._request("GET", self.base_url)
        if resp.status_code == 404:
            raise PloneError(
                "Not found. Is this the URL of the Plone site (e.g. https://host/Plone)?",
                404,
            )
        if resp.status_code >= 400:
            self._raise_http(resp)
        try:
            resp.json()
        except ValueError as err:
            raise PloneError(
                "The URL did not return a Plone REST API JSON response. "
                "Is the plone.restapi add-on installed?",
                404,
            ) from err
        return True

    def has_pdfjs(self):
        """Return True if the collective.pdfjs add-on is installed and enabled."""
        cached = _pdfjs_cache.get(self.base_url)
        if cached is not None:
            return cached
        result = self._check_pdfjs()
        _pdfjs_cache[self.base_url] = result
        return result

    def _check_pdfjs(self):
        resp = self._request("GET", f"{self.base_url}/@addons")
        if resp.status_code >= 400:
            self._raise_http(resp)
        data = resp.json()
        for addon in data.get("items", []):
            if addon.get("id") == PDFJS_ADDON and addon.get("is_installed"):
                return True
        return False

    def _normalize_item(self, item):
        """Turn a plone.restapi summary item into plone-fm's item dict."""
        item_type = item.get("@type")
        path = self.relative_path(self.base_url, item.get("@id") or "")
        item_id = path.rsplit("/", 1)[-1] if path else ""
        return {
            "id": item_id,
            "path": path,
            "title": item.get("title") or item_id,
            "type": item_type,
            "is_folderish": item_type in FOLDERISH_TYPES,
            "downloadable": item_type in DOWNLOADABLE_TYPES,
        }

    def contents(self, path):
        """List the direct children of a folder, paging through the results."""
        items = []
        b_start = 0
        b_size = 100
        while True:
            resp = self._request(
                "GET", self._url(path), params={"b_start": b_start, "b_size": b_size}
            )
            if resp.status_code >= 400:
                self._raise_http(resp)
            data = resp.json()
            batch = data.get("items", [])
            items.extend(self._normalize_item(item) for item in batch)
            items_total = data.get("items_total", b_start + len(batch))
            b_start += len(batch)
            if b_start >= items_total or not batch:
                break
        return items

    def breadcrumbs(self, path):
        """Return [{title, path}] from the site root down to ``path``."""
        resp = self._request("GET", f"{self._url(path)}/@breadcrumbs")
        if resp.status_code >= 400:
            self._raise_http(resp)
        crumbs = []
        for item in resp.json().get("items", []):
            url = item.get("url") or item.get("@id") or ""
            crumbs.append(
                {
                    "title": item.get("title") or "",
                    "path": self.relative_path(self.base_url, url),
                }
            )
        return crumbs

    def _download_url(self, path):
        """Return the URL that serves the raw bytes of the File/Image at ``path``."""
        resp = self._request("GET", self._url(path))
        if resp.status_code >= 400:
            self._raise_http(resp)
        data = resp.json()
        for field in ("file", "image"):
            value = data.get(field)
            if isinstance(value, dict) and value.get("download"):
                return value["download"]
        # Fallback: the classic download view (works for File content).
        return f"{self._url(path)}/@@download"

    def download(self, path):
        """Stream the raw file at ``path``. Returns an open requests.Response."""
        url = self._download_url(path)
        resp = self._request("GET", url, accept=None, stream=True)
        if resp.status_code >= 400:
            try:
                body = resp.text
            finally:
                resp.close()
            self._raise_http(resp)
        return resp

    def download_to_file(self, path, destination):
        """Stream the file at ``path`` to a local file path."""
        resp = self.download(path)
        try:
            with open(destination, "wb") as stream:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        stream.write(chunk)
        finally:
            resp.close()

    def upload(self, folder_path, filename, fileobj, content_type=None):
        """Upload one file into ``folder_path``. ``fileobj`` is a binary file-like.

        plone.restapi requires the file data inline in the POST.  The content
        id is intentionally omitted so Plone derives a web-safe id from the
        title (handling collision/renaming), while the original name is kept
        as the title and download filename.
        """
        data = fileobj.read()
        if isinstance(data, str):
            data = data.encode("utf-8")

        plone_type = "Image" if (content_type or "").startswith("image/") else "File"
        field_name = "image" if plone_type == "Image" else "file"

        payload = {
            "@type": plone_type,
            "title": filename,
            field_name: {
                "data": base64.b64encode(data).decode("ascii"),
                "encoding": "base64",
                "filename": filename,
                "content-type": content_type or "application/octet-stream",
            },
        }

        # For PDFs, set the pdfjs view if collective.pdfjs is installed.
        if (content_type or "").lower().startswith("application/pdf"):
            try:
                if self.has_pdfjs():
                    payload["layout"] = PDFJS_LAYOUT
            except PloneError:
                # If we can't determine pdfjs availability, upload normally.
                pass

        resp = self._request("POST", self._url(folder_path), json=payload)
        if resp.status_code >= 400:
            self._raise_http(resp)
        return resp.json()

    def create_folder(self, parent_path, title):
        """Create a folder; Plone derives the web-safe id from ``title``."""
        resp = self._request(
            "POST",
            self._url(parent_path),
            json={"@type": "Folder", "title": title},
        )
        if resp.status_code >= 400:
            self._raise_http(resp)
        return resp.json()
