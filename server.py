"""Serves public/ and proxies the Congress.gov API. Python standard library only.

GET /api/bills?congress=119&type=hr&offset=0        -> a page of bills
GET /api/document/119/hr/1?version=BILLS-119hr1enr  -> bill info + plain text
"""
import html
import json
import os
import re
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
API = "https://api.congress.gov/v3"
BILL_TYPES = {"hr", "s", "hjres", "sjres", "hconres", "sconres", "hres", "sres"}
PAGE_SIZE = 50
CACHE_SECONDS = 600
CACHE_ENTRIES = 200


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
    return {
        "total": data.get("pagination", {}).get("count", 0),
        "nextOffset": int(offset) + PAGE_SIZE,
        "bills": [{
            "congress": bill["congress"],
            "type": bill["type"].lower(),
            "number": bill["number"],
            "title": bill.get("title", "Untitled"),
            "action": bill.get("latestAction") or {},
        } for bill in data.get("bills", [])],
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


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return super().do_GET()
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            match = re.fullmatch(r"/api/document/([0-9]{1,3})/([a-z]+)/([0-9]{1,6})", url.path)
            if url.path == "/api/bills":
                self.send_json(200, list_bills(query))
            elif match and match[2] in BILL_TYPES:
                self.send_json(200, get_document(*match.groups(), query.get("version")))
            else:
                raise ApiError(404, "Not found.")
        except ApiError as error:
            self.send_json(error.status, {"error": str(error)})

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
    port = int(os.environ.get("PORT", 8000))
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(ROOT / "public")))
    print(f"Congress reader: http://localhost:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
