"""Serves public/, proxies the Congress.gov API and stores annotations. Python standard library only.

GET /api/bills?congress=119&type=hr&offset=0        -> a page of bills
GET /api/document/119/hr/1?version=BILLS-119hr1enr  -> bill info + plain text
GET /api/annotations                                -> every annotation
PUT, DELETE /api/annotations/<id>                   -> save or delete one
"""
import html
import json
import os
import re
import sqlite3
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

import db

ROOT = Path(__file__).resolve().parent
API = "https://api.congress.gov/v3"
BILL_TYPES = {"hr", "s", "hjres", "sjres", "hconres", "sconres", "hres", "sres"}
PAGE_SIZE = 50
CACHE_SECONDS = 600
CACHE_ENTRIES = 200
MAX_BODY = 10_000_000


def load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


_cache = {}


def fetch(url, headers=None):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    request = Request(url, headers={"User-Agent": "congress-reader/1.0", **(headers or {})})
    with urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8", "replace")
    if len(_cache) >= CACHE_ENTRIES:
        _cache.clear()
    _cache[url] = (time.time(), body)
    return body


def congress_api(path, **params):
    url = f"{API}/{path}?{urlencode({'format': 'json', **params})}"
    try:
        # The key travels in a header so it never shows up in URLs or logs.
        return json.loads(fetch(url, {"X-Api-Key": os.environ.get("CONGRESS_API_KEY") or "DEMO_KEY"}))
    except HTTPError as error:
        if error.code == 429:
            raise ApiError(429, "Congress.gov rate limit reached. DEMO_KEY allows very few requests; "
                                "put your own key in .env, then restart the server.")
        if error.code in (401, 403):
            raise ApiError(502, "Congress.gov rejected the API key. Check CONGRESS_API_KEY in .env.")
        if error.code == 404:
            raise ApiError(404, "Congress.gov has no record of that document.")
        raise ApiError(502, f"Congress.gov returned an error ({error.code}). Try again shortly.")
    except (URLError, TimeoutError, ValueError):
        raise ApiError(502, "Could not reach Congress.gov. Check your connection and try again.")


def list_bills(query):
    congress, bill_type, offset = (query.get(k, "") for k in ("congress", "type", "offset"))
    offset = offset or "0"
    if not re.fullmatch(r"[0-9]{1,3}", congress) or not re.fullmatch(r"[0-9]{1,7}", offset) \
            or (bill_type and bill_type not in BILL_TYPES):
        raise ApiError(400, "Invalid list request.")
    path = f"bill/{congress}" + (f"/{bill_type}" if bill_type else "")
    data = congress_api(path, limit=PAGE_SIZE, offset=offset, sort="updateDate desc")
    bills = [{
        "congress": bill["congress"],
        "type": bill["type"].lower(),
        "number": bill["number"],
        "title": bill.get("title", "Untitled"),
        "action": bill.get("latestAction") or {},
    } for bill in data.get("bills", [])]
    db.save_bills(bills)
    return {
        "total": data.get("pagination", {}).get("count", 0),
        "nextOffset": int(offset) + PAGE_SIZE,
        "bills": bills,
    }


def text_versions(data):
    """Versions with a formatted-text file, newest first as the API lists them."""
    versions = []
    for version in data.get("textVersions", []):
        for item in version.get("formats", []):
            match = re.fullmatch(r"https://www\.congress\.gov/.*/([\w-]+)\.htm", item.get("url", ""))
            if item.get("type") == "Formatted Text" and match:
                versions.append({"id": match[1], "name": version.get("type") or match[1],
                                 "date": version.get("date"), "url": item["url"]})
    return versions


def document_text(version):
    # A published version never changes, so one download is enough.
    text = db.get_text(version["id"])
    if text is None:
        text = download_text(version)
        db.save_text(version["id"], text)
    return text


def download_text(version):
    # GovInfo publishes the same files, so use it if Congress.gov blocks us.
    mirror = f"https://www.govinfo.gov/content/pkg/{version['id']}/html/{version['id']}.htm"
    for url in (version["url"], mirror):
        try:
            page = fetch(url)
        except (URLError, TimeoutError):  # HTTPError is a URLError
            continue
        match = re.search(r"<pre[^>]*>(.*)</pre>", page, re.S | re.I)
        if match:
            text = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", match[1])).replace("\r\n", "\n")
            return re.sub(r"\n(?:[ \t]*\n){3,}", "\n\n\n", text).strip("\n")
    raise ApiError(502, "The text of this document could not be downloaded. Try again shortly.")


def get_document(congress, bill_type, number, wanted):
    path = f"bill/{congress}/{bill_type}/{number}"
    bill = congress_api(path)["bill"]
    versions = text_versions(congress_api(f"{path}/text"))
    db.save_bills([{"congress": congress, "type": bill_type, "number": number,
                    "title": bill.get("title", "Untitled"), "action": bill.get("latestAction") or {}}])
    db.save_versions(congress, bill_type, number, versions)
    current = next((v for v in versions if v["id"] == wanted), None) if wanted else \
        (versions[0] if versions else None)
    if wanted and not current:
        raise ApiError(404, "That version of the document is not available.")
    return {
        "congress": congress, "type": bill_type, "number": number,
        "title": bill.get("title", "Untitled"),
        "versions": [{k: v[k] for k in ("id", "name", "date")} for v in versions],
        "version": current and current["id"],
        "sourceUrl": current and current["url"],
        "text": current and document_text(current),
    }


def check_annotation(a, annotation_id):
    """Returns the annotation if every field is usable, and raises ApiError if not."""
    def text(value, pattern):
        return isinstance(value, str) and re.fullmatch(pattern, value)

    doc = a.get("doc") if isinstance(a, dict) else None
    if not (isinstance(doc, dict)
            and a.get("id") == annotation_id
            and text(str(doc.get("congress")), r"[0-9]{1,3}")
            and isinstance(doc.get("type"), str) and doc["type"] in BILL_TYPES
            and text(str(doc.get("number")), r"[0-9]{1,6}")
            and isinstance(doc.get("title"), str)
            and text(a.get("version"), r"[\w-]{1,80}")
            and type(a.get("start")) is int and type(a.get("end")) is int
            and 0 <= a["start"] < a["end"] <= MAX_BODY
            and isinstance(a.get("quote"), str) and isinstance(a.get("note"), str)
            and a.get("color") in ("red", "blue")
            and text(a.get("createdAt"), r"\d{4}-\d\d-\d\dT[\d:.]+Z")):
        raise ApiError(400, "Invalid annotation.")
    return a


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return super().do_GET()
        self.answer(self.api_get, url)

    def do_PUT(self):
        self.answer(self.api_write, urlsplit(self.path))

    do_DELETE = do_PUT

    def answer(self, action, url):
        try:
            status, data = 200, action(url)
        except ApiError as error:
            status, data = error.status, {"error": str(error)}
        except sqlite3.Error as error:
            self.log_error("Database error: %s", error)
            status, data = 500, {"error": "The database could not be used. See the server's output."}
        self.send_json(status, data)

    def api_get(self, url):
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        match = re.fullmatch(r"/api/document/([0-9]{1,3})/([a-z]+)/([0-9]{1,6})", url.path)
        if url.path == "/api/bills":
            return list_bills(query)
        if url.path == "/api/annotations":
            return db.list_annotations()
        if match and match[2] in BILL_TYPES:
            return get_document(*match.groups(), query.get("version"))
        raise ApiError(404, "Not found.")

    def api_write(self, url):
        # Browsers send Origin with every write, so this stops other sites from changing notes.
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            raise ApiError(403, "Requests from other sites are not allowed.")
        match = re.fullmatch(r"/api/annotations/([\w-]{1,64})", url.path)
        if not match:
            raise ApiError(404, "Not found.")
        if self.command == "DELETE":
            db.delete_annotation(match[1])
        else:
            db.save_annotation(check_annotation(self.read_json(), match[1]))
        return {"ok": True}

    def read_json(self):
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > MAX_BODY:
            raise ApiError(413, "The request is too large or has no length.")
        try:
            return json.loads(self.rfile.read(int(length)))
        except ValueError:
            raise ApiError(400, "The request is not valid JSON.")

    def send_json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


if __name__ == "__main__":
    load_env()
    db.init()
    port = int(os.environ.get("PORT", 8000))
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(ROOT / "public")))
    print(f"Congress reader: http://localhost:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
