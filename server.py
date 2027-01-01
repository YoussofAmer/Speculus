"""Serves public/, proxies the Congress.gov API and stores annotations.

Needs only the Python standard library, plus psycopg when DATABASE_URL is set.

GET /                                               -> index.html with links to notable bills
GET /bill/119/hr/1                                  -> index.html with that bill in it, for links and search engines
GET /sitemap.xml                                    -> the bills that search engines should look at
GET /api/bills?congress=119&type=hr&offset=0        -> a page of bills
GET /api/bills?congress=119&type=hr&status=law      -> the same, but only saved bills with that status
GET /api/search?q=clean+air&type=hr&status=law      -> bills from every Congress, by name or number
GET /api/suggest?q=clean+wa                         -> ways to finish what is being typed
GET /api/document/119/hr/1?version=BILLS-119hr1enr  -> bill info + plain text
GET /api/status/119/hr/1                            -> how far a bill got: introduced, passed, vetoed...
GET /api/sources/119/hr/1                           -> committee reports and other official sources about a bill
GET /api/me                                         -> the logged-in user, or null
POST /api/signup, /api/login, /api/logout, /api/delete-account
POST /api/reset-password                            -> with a recovery code: {"username", "code", "password"}
POST /api/recovery-code                             -> a new recovery code, for your password; signing up and resetting give one too
GET /api/annotations                                -> your own annotations
GET /api/annotations?version=BILLS-119hr1enr        -> other people's public ones, without their names
PUT, DELETE /api/annotations/<id>                   -> save or delete one of yours
PUT /api/votes/<annotation id>                      -> vote 1, -1 or 0 on a public one
GET, POST /api/comments/<annotation id>             -> read the comments on a note, or add one
PUT, DELETE /api/comments/<annotation id>/<id>      -> change your comment, or delete one of yours or on your note
GET /api/notifications                              -> your inbox: comments and upvotes on your notes
PUT /api/notifications                              -> mark as read: {"id": 5} for one, {"upTo": 5} for all until then
POST /api/reports                                   -> report a note or comment: {"annotation", "comment", "reason", "details"}
GET, PUT /api/moderation                            -> moderators only: reported and hidden things, and what to do with them
                                                       or their writers: hide, keep, restore, suspend, lift
"""
import gzip
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

import auth
import bill_status
import categories
import db
import notable_bills
import profanity
import sources

ROOT = Path(__file__).resolve().parent
API = "https://api.congress.gov/v3"
GOVINFO = "https://api.govinfo.gov/search"  # Congress.gov cannot search by title
FIRST_CONGRESS = 103  # 1993, the oldest with bill text
MAX_RESULTS = 100
MAX_COMPLETIONS = 5
MAX_STATUS_CHECKS = 24  # bills looked up at Congress.gov for one list by status
STATUS_WAIT = 4  # seconds that such a list waits for them; later answers are saved for the next time
SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "that", "the", "to", "with"}
BILL_TYPES = {"hr": "H.R.", "s": "S.", "hjres": "H.J.Res.", "sjres": "S.J.Res.",
              "hconres": "H.Con.Res.", "sconres": "S.Con.Res.", "hres": "H.Res.", "sres": "S.Res."}  # also in app.js
SITE = "https://speculus.onrender.com"  # also in index.html and robots.txt
MAX_SITEMAP = 50_000  # the most that search engines accept in one file
PAGE_SIZE = 50
CACHE_SECONDS = 600
CACHE_ENTRIES = 200
MAX_BODY = 300_000  # bytes in one request
MAX_OFFSET = 10_000_000  # longer than any bill
MAX_SOURCES = 20  # per note
MAX_COMMENT = 2000  # characters
MAX_NOTE = 20_000  # characters
MAX_HIGHLIGHT = 10_000  # characters; also in app.js
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
MAX_DETAILS = 500  # characters in a report
REPORT_REASONS = {"abuse", "threat", "private", "false", "spam", "other"}  # app.js has their names
SIGNUPS_PER_DAY = 100  # per network address, when public; a class shares one, and each browser can make one account
# For each kind of request: how many per browser, how many per network, and in how many seconds.
LIMITS = {"login": (30, 300, 900), "lookup": (300, 1000, 300)}
LOOKUPS = ("/api/bills", "/api/search", "/api/suggest", "/api/document/", "/api/sources/", "/api/status/")  # may ask Congress.gov
DEVICE_DAYS = 400  # the longest that browsers allow
_random_salt = secrets.token_hex()


def is_public():
    """PUBLIC=1 accepts outside visitors, sends cookies over HTTPS only and limits sign-ups."""
    return os.environ.get("PUBLIC") == "1"


def load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class ApiError(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status = status
        self.code = code  # lets the page tell some errors apart


_cache = {}
_requests = ThreadPoolExecutor(8)
_refreshes = ThreadPoolExecutor(2)  # separate, because a refresh waits for _requests
_checks = ThreadPoolExecutor(6)  # separate, so that slow status checks do not hold up other visitors
_refreshed = {}  # (congress, type, number) -> when its last refresh started
_refresh_lock = threading.Lock()


def fetch(url, headers=None, data=None):
    """GETs a page, or POSTs data to it. Answers are kept for CACHE_SECONDS."""
    hit = _cache.get((url, data))
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    request = Request(url, data, headers={"User-Agent": "speculus/1.0", **(headers or {})})
    with urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8", "replace")
    if len(_cache) >= CACHE_ENTRIES:
        _cache.clear()
    _cache[url, data] = (time.time(), body)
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


def wanted_status(query):
    status = query.get("status", "")
    if status and status not in bill_status.NAMES:
        raise ApiError(400, "Invalid status.")
    return status


def add_categories(bills, congress):
    official = db.policy_areas(congress)
    for bill in bills:
        bill["category"] = categories.categorize(bill["title"], bill["action"].get("text") or "",
                                                 official.get((bill["type"], int(bill["number"]))))
    return bills


def add_statuses(bills):
    """Sets each bill's status, or None if only its full history can tell. The page looks those up."""
    saved, current = db.saved_statuses(bills), current_congress()
    for bill in bills:
        congress = int(bill["congress"])
        exact = saved.get((congress, bill["type"], int(bill["number"])))
        bill["status"] = bill_status.expire(exact, congress, current) if exact else \
            bill_status.from_latest(bill["action"], bill["type"], congress, current)


def check_status(bill):
    try:
        return get_status(str(bill["congress"]), bill["type"], str(bill["number"]))
    except (ApiError, *db.Errors):
        return None  # the other bills are still useful


def with_status(bills, status):
    """The bills with this status, and how many others are still unclear. Looks up the first of those."""
    add_statuses(bills)
    checks = [(b, _checks.submit(check_status, b)) for b in [b for b in bills if not b["status"]][:MAX_STATUS_CHECKS]]
    done = wait([check for _, check in checks], STATUS_WAIT).done
    for bill, check in checks:
        if check in done:
            bill["status"] = check.result()
        else:
            check.cancel()  # only stops the ones that have not started
    return [b for b in bills if b["status"] and b["status"]["name"] == status], sum(not b["status"] for b in bills)


def list_bills(query):
    congress, bill_type, offset = (query.get(k, "") for k in ("congress", "type", "offset"))
    offset = offset or "0"
    if not re.fullmatch(r"[0-9]{1,3}", congress) or not re.fullmatch(r"[0-9]{1,7}", offset) \
            or (bill_type and bill_type not in BILL_TYPES):
        raise ApiError(400, "Invalid list request.")
    status = wanted_status(query)
    if status:  # Congress.gov cannot filter by status, so this list comes from the database
        found, unchecked = with_status(db.saved_bills(congress, bill_type), status)
        return {"total": len(found), "nextOffset": int(offset) + PAGE_SIZE, "unchecked": unchecked,
                "bills": add_categories(found[int(offset):int(offset) + PAGE_SIZE], congress),
                "categories": categories.order()}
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
    add_categories(bills, congress)
    add_statuses(bills)
    return {
        "total": data.get("pagination", {}).get("count", 0),
        "nextOffset": int(offset) + PAGE_SIZE,
        "bills": bills,
        "categories": categories.order(),
    }


def govinfo_search(query):
    """[(package id, title, date)] of the best matches."""
    body = json.dumps({"query": query, "pageSize": MAX_RESULTS, "offsetMark": "*", "resultLevel": "default",
                       "sorts": [{"field": "score", "sortOrder": "DESC"}]}).encode()
    try:
        data = json.loads(fetch(GOVINFO, {"X-Api-Key": os.environ.get("CONGRESS_API_KEY") or "DEMO_KEY",
                                          "Content-Type": "application/json"}, body))
    except HTTPError as error:
        raise ApiError(429 if error.code == 429 else 502, "The search limit was reached. Try again later."
                       if error.code == 429 else f"The bill search returned an error ({error.code}). Try again shortly.")
    except (URLError, TimeoutError, ValueError):
        raise ApiError(502, "Could not reach the bill search. Try again shortly.")
    return [(r["packageId"], r.get("title") or "Untitled", r.get("dateIssued")) for r in data.get("results", [])]


def current_congress():
    now = time.gmtime()  # a Congress ends on January 3
    return (now.tm_year - (now[1:3] < (1, 3)) - 1789) // 2 + 1


def plain_words(text):
    return re.findall(r"[^\W_]+", text.lower())


@lru_cache(maxsize=1)
def title_words():
    """Words, and pairs of words, that are common in bill titles, most common first. See make_title_words.py."""
    terms = (ROOT / "title_words.txt").read_text().split("\n")
    return [t for t in terms if t and " " not in t], [t for t in terms if " " in t]


def completions(text):
    """The likeliest full words for the unfinished last word, or for the next word after a space."""
    words = plain_words(text)
    part = words.pop() if words and text[-1].isalnum() else ""
    single, pairs = title_words()
    found = []
    if words:
        start = f"{words[-1]} {part}"
        found = [p.split(" ")[1] for p in pairs if p.startswith(start)]
    if len(part) > 1:
        found += [w for w in single if w.startswith(part)]
    # After a space, "clean and" says nothing useful.
    return [w for w in dict.fromkeys(found) if part or w not in SMALL_WORDS][:MAX_COMPLETIONS]


def suggest(query):
    text = query.get("q", "")[:200].lstrip()
    if bill_number(text):
        return {"suggestions": []}
    part = plain_words(text)[-1] if text and text[-1].isalnum() else ""
    stem = text[:len(text) - len(part)]
    return {"suggestions": [stem + word for word in completions(text) if word != part]}


def bill_number(text):
    """("hr", 3684) for "H.R. 3684", or None."""
    match = re.fullmatch(f"({'|'.join(BILL_TYPES)})([0-9]{{1,5}})", re.sub(r"[\s.]", "", text.lower()))
    return match and (match[1], int(match[2]))


def match_rank(title, phrase):
    """0 if the phrase is one of the bill's names, 1 if a name contains it, 2 if its last word is
    unfinished there, 3 for anything looser."""
    names = [" ".join(plain_words(name)) for name in title.split(";")]
    if any(re.sub(r" of \d{4}$", "", name) == re.sub(r" of \d{4}$", "", phrase) for name in names):
        return 0
    if any(f" {phrase} " in f" {name} " for name in names):
        return 1
    return 2 if any(f" {phrase}" in f" {name}" for name in names) else 3


def law_bills(phrase, laws, limit):
    """Bills that became a law with this name. Some of them started under another name."""
    found = [re.fullmatch(r"PLAW-(\d+)publ(\d+)", package) for package, title, _ in laws
             if match_rank(title, phrase) < 3]
    lookups = [_requests.submit(congress_api, f"law/{law[1]}/pub/{law[2]}") for law in [m for m in found if m][:limit]]
    bills = []
    for lookup in lookups:
        try:
            bill = lookup.result()["bill"]
        except (ApiError, KeyError):
            continue  # the other results are still useful
        bills.append({"congress": bill["congress"], "type": bill["type"].lower(), "number": bill["number"],
                      "title": bill.get("title", "Untitled"), "action": bill.get("latestAction") or {}})
    return bills


def search_bills(query):
    """Finds bills by name or number in every Congress since FIRST_CONGRESS, best matches first."""
    asked, bill_type = query.get("q", "")[:200], query.get("type", "")
    status = wanted_status(query)
    words = plain_words(asked)
    if not words or (bill_type and bill_type not in BILL_TYPES):
        raise ApiError(400, "Invalid search.")
    phrase = " ".join(words)
    number = bill_number(asked)
    if number:
        chamber = number[0][0]  # h or s
        ids = [f'"BILLS-{congress}{number[0]}{number[1]}{version}"'
               for congress in range(FIRST_CONGRESS, current_congress() + 1)
               for version in (f"i{chamber}", f"r{chamber}", "pcs")]
        searches, laws, saved = [f"collection:BILLS packageid:({' OR '.join(ids)})"], None, []
    else:
        only = f" docclass:{bill_type}" if bill_type else ""
        # The exact phrase gets its own search, because loose matches can crowd it out of the first page.
        # GovInfo matches whole words only, so an unfinished last word is searched as its likeliest endings.
        endings = list(dict.fromkeys([words[-1], *(completions(asked) if asked[-1].isalnum() else [])]))
        phrases = " OR ".join(f'"{" ".join([*words[:-1], word])}"' for word in endings)
        loose = " ".join([*words[:-1], f"({' OR '.join(endings)})"])
        searches = [f"collection:BILLS title:({phrases}){only}", f"collection:BILLS title:({loose}){only}"]
        laws, saved = _requests.submit(govinfo_search, f"collection:PLAW title:({loose})"), db.find_bills(words, MAX_RESULTS)
    pages = [_requests.submit(govinfo_search, s) for s in searches]
    bills = (law_bills(phrase, laws.result(), 20 if status == "law" else 3) if laws else []) + saved
    for page in pages:
        for package, title, date in page.result():
            match = re.fullmatch(r"BILLS-(\d+)([a-z]+?)(\d+)[a-z]+\d*", package)
            if match and match[2] in BILL_TYPES:
                bills.append({"congress": int(match[1]), "type": match[2], "number": match[3], "title": title,
                              "action": {"actionDate": date}})
    if number:
        bills.sort(key=lambda b: -int(b["congress"]))
    else:
        bills.sort(key=lambda b: match_rank(b["title"], phrase))
    best = {}  # each bill once, although it can have many versions
    for bill in bills:
        if not bill_type or bill["type"] == bill_type:
            best.setdefault((int(bill["congress"]), bill["type"], int(bill["number"])), bill)
    bills = list(best.values())
    add_statuses(bills)
    if status:  # keeps the unclear ones: the page checks those when they come into view
        bills = [b for b in bills if not b["status"] or b["status"]["name"] == status]
    return {"bills": bills[:MAX_RESULTS], "more": len(bills) > MAX_RESULTS}


def get_status(congress, bill_type, number):
    path = f"bill/{congress}/{bill_type}/{number}/actions"
    data = congress_api(path, limit=250)
    actions = data.get("actions", [])
    for offset in range(250, min(data.get("pagination", {}).get("count", 0), 1000), 250):
        actions += congress_api(path, limit=250, offset=offset).get("actions", [])
    status = bill_status.from_actions(actions, bill_type, congress, current_congress())
    db.save_status(congress, bill_type, number, status)
    return status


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
            text = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", match[1])).replace("\r\n", "\n").replace("\0", " ")
            return re.sub(r"\n(?:[ \t]*\n){3,}", "\n\n\n", text).strip("\n")
    raise ApiError(502, "The text of this document could not be downloaded. Try again shortly.")


def download_document(congress, bill_type, number, wanted=None):
    """Asks Congress.gov about a bill and saves the answer. Returns the same as db.saved_document."""
    path = f"bill/{congress}/{bill_type}/{number}"
    text_request = _requests.submit(congress_api, f"{path}/text")  # at the same time as the next one
    bill = congress_api(path)["bill"]
    versions = text_versions(text_request.result())
    title = bill.get("title", "Untitled")
    current = next((v for v in versions if v["id"] == wanted), None) if wanted else \
        (versions[0] if versions else None)
    if wanted and not current:
        raise ApiError(404, "That version of the document is not available.")
    text = new_text = None
    if current:
        # A published version never changes, so one download is enough.
        text = db.get_text(current["id"])
        if text is None:
            text = new_text = download_text(current)
    db.save_document(congress, bill_type, number, title, bill.get("latestAction") or {},
                     (bill.get("policyArea") or {}).get("name"), versions, current and current["id"], new_text)
    return title, versions, current, text


def refresh_later(*bill):
    """Updates a saved bill in the background, at most once every CACHE_SECONDS."""
    with _refresh_lock:
        if time.time() - _refreshed.get(bill, 0) < CACHE_SECONDS:
            return
        if len(_refreshed) >= 10 * CACHE_ENTRIES:
            _refreshed.clear()
        _refreshed[bill] = time.time()
    _refreshes.submit(refresh, *bill)


def refresh(*bill):
    try:
        download_document(*bill)
    except Exception as error:  # the visitor already has the saved copy
        print(f"Could not refresh {'/'.join(bill)}: {error}", file=sys.stderr, flush=True)


def get_document(congress, bill_type, number, wanted):
    if wanted and not re.fullmatch(r"[\w-]{1,80}", wanted):
        raise ApiError(400, "Invalid version.")
    # Congress.gov is slow, so show the saved copy and look for news afterwards.
    found = db.saved_document(congress, bill_type, number, wanted)
    if found:
        refresh_later(congress, bill_type, number)
    title, versions, current, text = found or download_document(congress, bill_type, number, wanted)
    known_as = notable_bills.extra_name((congress, bill_type, number), title)
    heading = f"{known_as}: {title}" if known_as else title
    short = known_as if known_as and len(title) > 70 else heading  # search engines cut long titles off
    return {
        "congress": congress, "type": bill_type, "number": number,
        "title": title,
        "heading": heading,
        "pageTitle": f"{bill_name(congress, bill_type, number)}: {short} | Speculus",
        "versions": [{k: v[k] for k in ("id", "name", "date")} for v in versions],
        "version": current and current["id"],
        "sourceUrl": current and current["url"],
        "text": text,
    }


def bill_name(congress, bill_type, number):
    """Such as "H.R. 1 (119th Congress)"."""
    n = int(congress)
    ending = "th" if n % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{BILL_TYPES[bill_type]} {number} ({n}{ending} Congress)"


def notable_links():
    """The home page's list of notable bills. These are real links, so that search engines can follow them."""
    return "".join(
        f"<section><h3>{html.escape(topic)}</h3><ul>"
        + "".join(f'<li><a href="/bill/{"/".join(bill)}" title="{bill_name(*bill)}">{html.escape(name)}</a></li>' for bill, name in bills)
        + "</ul></section>\n" for topic, bills in notable_bills.BY_TOPIC.items())


def fill_page(changes=()):
    """index.html with the notable bills and some of its parts replaced. Each must be there, so that a change to the page cannot go unnoticed."""
    page = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
    for pattern, new in [(r'(?<=<div id="notable">)(?=</div>)', notable_links()), *changes]:
        page, found = re.subn(pattern, lambda _: new, page, count=1)
        if not found:
            raise RuntimeError(f"index.html has no {pattern}")
    return page


def bill_page(doc):
    """The page with a bill already in it. app.js reads the text back, so it must keep every character."""
    name = bill_name(doc["congress"], doc["type"], doc["number"])
    title, address = html.escape(doc["pageTitle"]), f"{SITE}/bill/{doc['congress']}/{doc['type']}/{doc['number']}"
    status = db.saved_statuses([doc]).get((int(doc["congress"]), doc["type"], int(doc["number"])))
    latest = f" Status: {status['text']}" if status and status["text"] else ""
    about = html.escape(f"Read, annotate and discuss the text of {name}, {doc['heading'].rstrip('.')}.{latest}")
    text = doc["text"] or ""
    # The text is only sent once. Its length in UTF-16 units tells app.js whether it arrived unchanged.
    data = json.dumps({**doc, "text": None, "textLength": len(text.encode("utf-16-le", "surrogatepass")) // 2})
    # A bare carriage return would become a line break.
    body = html.escape(text, quote=False).replace("\r", "&#13;")
    return fill_page([
        (r"<title>[^<]*</title>", f"<title>{title}</title>"),
        (r'<meta name="description" content="[^"]*">', f'<meta name="description" content="{about}">'),
        (r'<link rel="canonical" href="[^"]*">', f'<link rel="canonical" href="{address}">'),
        (r'<meta property="og:type" content="[^"]*">', '<meta property="og:type" content="article">'),
        (r'<meta property="og:title" content="[^"]*">', f'<meta property="og:title" content="{title}">'),
        (r'<meta property="og:description" content="[^"]*">', f'<meta property="og:description" content="{about}">'),
        (r'<meta property="og:url" content="[^"]*">', f'<meta property="og:url" content="{address}">'),
        (r'<section id="welcome">', '<section id="welcome" hidden>'),
        (r'<header id="doc-header" hidden>', '<header id="doc-header">'),
        (r'<span id="doc-label"></span>', f'<span id="doc-label">{html.escape(name)}</span>'),
        (r'(?<=id="doc-title">)(?=</)', html.escape(doc["heading"])),
        # Browsers do not run this kind of script, so the CSP allows it. "<" could end it early.
        (r"</body>", '<script type="application/json" id="doc-data">' + data.replace("<", "\\u003c") + "</script>\n</body>"),
        (r'<div id="doc-text"></div>', f'<div id="doc-text" class="raw">{body}</div>'),
    ])


def missing_page():
    """For a bill that cannot be shown. app.js tries once more and says what is wrong."""
    return fill_page([(r'<link rel="canonical" href="[^"]*">', '<meta name="robots" content="noindex">'),
                      (r'<section id="welcome">', '<section id="welcome" hidden>')])


def sitemap():
    pages = ["/"] + [f"/bill/{c}/{t}/{n}" for c, t, n in db.readable_bills(MAX_SITEMAP - 1)]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join(f"<url><loc>{SITE}{page}</loc></url>\n" for page in pages) + "</urlset>\n")


def download_report(citation):
    """{citation, url, text} of a committee report. The text is empty if GovInfo has no web version."""
    package, page = sources.report_ids(citation) or (None, None)
    if not package:
        return None
    url = f"https://www.govinfo.gov/content/pkg/{package}/html/{package}.htm"
    try:
        match = re.search(r"<pre[^>]*>(.*)</pre>", fetch(url), re.S | re.I)
    except (URLError, TimeoutError):
        match = None
    text = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", match[1])) if match else ""
    return {"citation": citation.replace(",Part", ", Part"), "url": url if match else page, "text": text}


def get_sources(congress, bill_type, number):
    """Official sources about a bill: links for the studies panel, and explanations of its parts."""
    path = f"bill/{congress}/{bill_type}/{number}"
    summaries = _requests.submit(congress_api, f"{path}/summaries")
    bill = congress_api(path)["bill"]
    citations = [r.get("citation", "") for r in bill.get("committeeReports", [])][:4]
    reports = [r for r in _requests.map(download_report, citations) if r]
    about, cited, explained = [], {}, []
    for report in reports:
        by = sources.committee(report["text"]) or "Congressional committee"
        about.append({"title": report["citation"], "detail": by, "url": report["url"],
                      "why": "Explains the bill and why the committee reported it."})
        for item in sources.cited(report["text"]):
            cited.setdefault(item["url"], item)
        if not explained:
            explained = [{**item, "who": by, "source": f"Committee report, {report['citation']}", "url": report["url"]}
                         for item in sources.explanations(report["text"])]
    for estimate in bill.get("cboCostEstimates", []):
        if str(estimate.get("url")).startswith("https://www.cbo.gov/"):
            about.append({"title": f"Cost estimate: {estimate.get('title')}", "url": estimate["url"],
                          "detail": f"Congressional Budget Office, {(estimate.get('pubDate') or '')[:10]}".rstrip(", "),
                          "why": "What the bill is expected to cost."})
    summary = max(summaries.result().get("summaries", []), key=lambda s: s.get("actionDate") or "", default=None)
    page = sources.bill_page(congress, bill_type, number)
    if summary:
        said = sources.summary_text(summary.get("text", ""))
        version = f"Bill summary ({summary.get('actionDesc') or 'latest'}, {summary.get('actionDate') or 'no date'})"
        about.append({"title": "Bill summary", "detail": "Congressional Research Service", "url": page,
                      "why": "A neutral summary in plain language."})
        explained.append({"number": None, "heading": "", "said": said, "who": "Congressional Research Service",
                          "source": version, "url": page})
    return {"cited": list(cited.values())[:sources.MAX_CITED], "about": about, "explained": explained}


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
            and 0 <= a["start"] < a["end"] <= MAX_OFFSET
            and isinstance(a.get("quote"), str) and isinstance(a.get("note"), str)
            and text(a.get("createdAt"), r"\d{4}-\d\d-\d\dT[\d:.]+Z")):
        raise ApiError(400, "Invalid annotation.")
    if len(a["note"]) > MAX_NOTE:
        raise ApiError(400, f"Notes can have up to {MAX_NOTE:,} characters.", "wording")
    if a["end"] - a["start"] > MAX_HIGHLIGHT:
        raise ApiError(400, f"Highlights can have up to {MAX_HIGHLIGHT:,} characters.")
    a["status"] = "published" if a.get("status") == "published" else "draft"
    a["locked"] = a.get("locked") is True
    a["sources"] = check_sources(a.get("sources", []))
    # Take the quote from the document itself, so nobody can publish words a bill does not contain.
    source = db.get_text(a["version"])
    if source is not None:
        units = source.encode("utf-16-le")
        if a["end"] * 2 > len(units):
            raise ApiError(400, "The highlight is outside the document.")
        a["quote"] = units[a["start"] * 2:a["end"] * 2].decode("utf-16-le", "replace")
    elif a["status"] == "published":
        raise ApiError(400, "Open the document before making this note public.")
    if a["status"] == "published":
        check_wording(a["note"], *(s["title"] for s in a["sources"]), links=[s["url"] for s in a["sources"]])
    return a


def check_wording(*texts, links=()):
    """Refuses swear words and slurs in what other people will see. The quote is the bill's own text."""
    found = next(filter(None, [*map(profanity.find, texts), *map(profanity.find_in_link, links)]), None)
    if found:
        raise ApiError(400, f"Swear words and slurs can't be posted. Please take out “{found}”.", "wording")


def check_sources(sources):
    """Returns the sources with only a url and a title each. Links must be plain web addresses."""
    if not isinstance(sources, list) or len(sources) > MAX_SOURCES:
        raise ApiError(400, f"A note can have up to {MAX_SOURCES} sources.")
    checked = []
    for source in sources:
        url, title = (source.get("url"), source.get("title", "")) if isinstance(source, dict) else (None, "")
        try:
            # "@" is refused because https://congress.gov@example.com opens example.com.
            usable = (isinstance(url, str) and isinstance(title, str) and len(url) <= 2000 and len(title) <= 300
                      and re.fullmatch(r"https?://[^\s\\@/?#]+\.[^\s\\@/?#]+([/?#]\S*)?", url) and urlsplit(url).hostname)
        except ValueError:
            usable = False
        if not usable:
            raise ApiError(400, "Each source needs a web link that starts with http:// or https://.")
        checked.append({"url": url, "title": title.strip()})
    return checked


def check_comment(data):
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise ApiError(400, "Write a comment first.")
    if len(text) > MAX_COMMENT:
        raise ApiError(400, f"Comments can have up to {MAX_COMMENT} characters.")
    check_wording(text)
    return text.strip()


def check_target(data):
    """The note and, if it is about a comment, the comment that a request names."""
    note, comment = (data.get("annotation"), data.get("comment")) if isinstance(data, dict) else (None, None)
    if not (isinstance(note, str) and re.fullmatch(r"[\w-]{1,64}", note)
            and (comment is None or type(comment) is int and 0 < comment < 2**31)):
        raise ApiError(400, "Invalid request.")
    return note, comment


def check_new_password(password):
    if len(password) < 8:
        raise ApiError(400, "Passwords need at least 8 characters.")


def check_account(data, signup):
    username, password = (data.get(k) if isinstance(data, dict) else None for k in ("username", "password"))
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 200:
        raise ApiError(400, "Enter a username and password.")
    if not signup and len(username) > 30:
        raise ApiError(403, "Wrong username or password.")
    if signup:
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,30}", username):
            raise ApiError(400, "Usernames need 3 to 30 letters, numbers, hyphens or underscores.")
        check_new_password(password)
        if not isinstance(data.get("party"), str) or data["party"] not in db.PARTIES:
            raise ApiError(400, "Choose the party you associate with.")
    return username, password


class Handler(SimpleHTTPRequestHandler):
    timeout = 60  # drop connections that stall
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path.startswith("/api/"):
            return self.answer(self.api_get, url)
        if not self.send_page(url):
            self.send_error(404) if "%00" in self.path else super().do_GET()

    def do_HEAD(self):
        if not self.send_page(urlsplit(self.path)):
            self.send_error(404) if "%00" in self.path else super().do_HEAD()

    def send_page(self, url):
        """Answers the addresses that are not files in public/. Returns False for all others."""
        self.new_cookies = []
        if url.path in ("/", "/index.html"):
            self.send_body(200, fill_page().encode("utf-8"), "text/html")
            return True
        bill = re.fullmatch(r"/bill/([0-9]{1,3})/([a-z]+)/([0-9]{1,6})/?", url.path)
        if url.path != "/sitemap.xml" and not (bill and bill[2] in BILL_TYPES):
            return False
        kind = "text/html" if bill else "application/xml"
        try:
            self.limit("lookup")
            if bill:
                version = parse_qs(url.query).get("version", [None])[0]
                status, page = 200, bill_page(get_document(str(int(bill[1])), bill[2], str(int(bill[3])), version))
            else:
                status, page = 200, sitemap()
        except (ApiError, *db.Errors) as error:
            status = error.status if isinstance(error, ApiError) else 500
            if status == 500:
                self.log_error("Database error: %s", error)
            page, kind = missing_page(), "text/html"
        self.send_body(status, page.encode("utf-8", "replace"), kind)
        return True

    def do_PUT(self):
        self.answer(self.api_write, urlsplit(self.path))

    do_DELETE = do_POST = do_PUT

    def answer(self, action, url):
        self.new_cookies = []
        try:
            status, data = 200, action(url)
        except ApiError as error:
            status, data = error.status, {"error": str(error), **({"code": error.code} if error.code else {})}
        except db.Refused as error:
            status, data = 403, {"error": str(error)}
        except db.Errors as error:
            self.log_error("Database error: %s", error)
            status, data = 500, {"error": "The database could not be used. See the server's output."}
        self.send_json(status, data)

    def api_get(self, url):
        if url.path.startswith(LOOKUPS):
            self.limit("lookup")
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        match = re.fullmatch(r"/api/document/([0-9]{1,3})/([a-z]+)/([0-9]{1,6})", url.path)
        about = re.fullmatch(r"/api/sources/([0-9]{1,3})/([a-z]+)/([0-9]{1,6})", url.path)
        if about and about[2] in BILL_TYPES:
            return get_sources(*about.groups())
        status = re.fullmatch(r"/api/status/([0-9]{1,3})/([a-z]+)/([0-9]{1,6})", url.path)
        if status and status[2] in BILL_TYPES:
            return get_status(*status.groups())
        if url.path == "/api/bills":
            return list_bills(query)
        if url.path == "/api/search":
            return search_bills(query)
        if url.path == "/api/suggest":
            return suggest(query)
        if url.path == "/api/annotations":
            user = self.user()
            if "version" in query:
                if not re.fullmatch(r"[\w-]{1,80}", query["version"]):
                    raise ApiError(400, "Invalid version.")
                return db.public_annotations(query["version"], user and user["id"])
            return db.own_annotations(self.require_user()["id"])
        replies = re.fullmatch(r"/api/comments/([\w-]{1,64})", url.path)
        if replies:
            user = self.user()
            found = db.comments(replies[1], user and user["id"])
            if found is None:
                raise ApiError(404, "This note is no longer public.")
            return found
        if url.path == "/api/notifications":
            return self.inbox(self.require_user())
        if url.path == "/api/moderation":
            self.require_moderator()
            return db.moderation()
        if url.path == "/api/me":
            self.device()
            user = self.user()
            return {"user": user and {"username": user["username"], "party": user["party"],
                                      "moderator": bool(user["is_moderator"]),
                                      "hasRecoveryCode": bool(user["has_recovery"]),
                                      "suspendedUntil": db.suspended_until(user["id"]),
                                      "score": db.score(user["id"])}}
        if match and match[2] in BILL_TYPES:
            return get_document(*match.groups(), query.get("version"))
        raise ApiError(404, "Not found.")

    def api_write(self, url):
        # Browsers send Origin with every write, so this stops other sites from changing notes.
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            raise ApiError(403, "Requests from other sites are not allowed.")
        replies = re.fullmatch(r"/api/comments/([\w-]{1,64})(?:/([0-9]{1,9}))?", url.path)
        if replies:
            return self.write_comment(replies[1], replies[2] and int(replies[2]))
        if url.path == "/api/notifications" and self.command == "PUT":
            return self.mark_read()
        if url.path == "/api/reports" and self.command == "POST":
            return self.report()
        if url.path == "/api/moderation" and self.command == "PUT":
            return self.moderate()
        if self.command == "POST":
            return self.api_account(url.path)
        match = re.fullmatch(r"/api/(annotations|votes)/([\w-]{1,64})", url.path)
        if not match or (match[1] == "votes" and self.command != "PUT"):
            raise ApiError(404, "Not found.")
        user_id = self.require_user()["id"]
        if match[1] == "votes":
            data = self.read_json()
            value = data.get("value") if isinstance(data, dict) else None
            if type(value) is not int or value not in (-1, 0, 1):
                raise ApiError(400, "Invalid vote.")
            score = db.vote(match[2], user_id, value)
            if score is None:
                raise ApiError(403, "You can only vote on other people's public notes.")
            return {"score": score, "myVote": value}
        if self.command == "DELETE":
            db.delete_annotation(match[2], user_id)
            return {"ok": True}
        saved = db.save_annotation(check_annotation(self.read_json(), match[2]), user_id)
        if not saved:
            raise ApiError(403, "This annotation belongs to someone else.")
        return {"ok": True, **saved}

    def write_comment(self, annotation_id, comment_id):
        if (self.command == "POST") != (comment_id is None):
            raise ApiError(404, "Not found.")
        user_id = self.require_user()["id"]
        if self.command == "DELETE":
            done = db.delete_comment(annotation_id, comment_id, user_id)
        else:
            text = check_comment(self.read_json())
            if self.command == "POST":
                db.add_comment(annotation_id, user_id, text)
                done = True
            else:
                done = db.edit_comment(annotation_id, comment_id, user_id, text)
        if not done:
            raise ApiError(403, "That comment is not yours, or it was deleted.")
        return db.comments(annotation_id, user_id) or {"locked": False, "comments": []}

    def report(self):
        user_id = self.require_user()["id"]
        data = self.read_json()
        note, comment = check_target(data)
        details = data.get("details", "")
        if not isinstance(data.get("reason"), str) or data["reason"] not in REPORT_REASONS:
            raise ApiError(400, "Choose a reason.")
        if not isinstance(details, str) or len(details) > MAX_DETAILS:
            raise ApiError(400, f"Details can have up to {MAX_DETAILS} characters.")
        db.report(note, comment, user_id, data["reason"], details.strip())
        return {"ok": True}

    def moderate(self):
        moderator = self.require_moderator()
        data = self.read_json()
        action = data.get("action") if isinstance(data, dict) else None
        if action == "lift":
            suspension = data.get("suspension")
            if type(suspension) is not int or not 0 < suspension < 2**31:
                raise ApiError(400, "Invalid suspension.")
            done = db.lift_suspension(suspension)
        else:
            note, comment = check_target(data)
            if action == "suspend":
                days = data.get("days", 0)
                if days is not None and (type(days) is not int or not 1 <= days <= 365):
                    raise ApiError(400, "Choose how long.")
                done = db.suspend(moderator["id"], note, comment, days)
            elif action in ("hide", "keep", "restore"):
                done = db.moderate(moderator["id"], note, comment, action)
            else:
                raise ApiError(400, "Invalid action.")
        if not done:
            raise ApiError(409, "This was already handled, or its author removed it.")
        return db.moderation()

    def require_moderator(self):
        user = self.require_user()
        if not user["is_moderator"]:
            raise ApiError(403, "Only moderators can do that.")
        return user

    def inbox(self, user):
        found = db.inbox(user["id"])
        return {**found, "reports": db.waiting_reports()} if user["is_moderator"] else found

    def mark_read(self):
        user = self.require_user()
        data = self.read_json()
        only = isinstance(data, dict) and "id" in data
        last = data.get("id" if only else "upTo") if isinstance(data, dict) else None
        if type(last) is not int or not 0 <= last < 2**31:
            raise ApiError(400, "Invalid notification.")
        db.mark_read(user["id"], last, only)
        return self.inbox(user)

    def api_account(self, path):
        if path == "/api/logout":
            if self.token():
                db.delete_session(auth.token_hash(self.token()))
            self.set_cookie("", 0)
            return {"ok": True}
        if path == "/api/delete-account":
            return self.delete_account()
        if path == "/api/recovery-code":
            return self.new_recovery_code()
        if path == "/api/reset-password":
            return self.reset_password()
        if path not in ("/api/signup", "/api/login"):
            raise ApiError(404, "Not found.")
        data = self.read_json()
        username, password = check_account(data, signup=path == "/api/signup")
        answer = {"ok": True}
        if path == "/api/signup":
            answer["recoveryCode"] = auth.new_recovery_code()
            user_id = self.create_user(username, password, answer["recoveryCode"], data["party"])
            if user_id is None:
                raise ApiError(409, "That username is taken.")
        else:
            user_id = self.check_login(username, password)
            db.remember_device(self.device(), user_id)
        self.start_session(user_id)
        return answer

    def start_session(self, user_id):
        token = auth.new_token()
        db.create_session(auth.token_hash(token), user_id, auth.SESSION_DAYS)
        self.set_cookie(token, auth.SESSION_DAYS * 86400)

    def reset_password(self):
        """Sets a new password for whoever has the account's recovery code, and logs them in."""
        self.limit("login")
        data = self.read_json()
        username, code, password = (data.get(k) if isinstance(data, dict) else None for k in ("username", "code", "password"))
        if not all(isinstance(value, str) and len(value) <= 200 for value in (username, code, password)):
            raise ApiError(400, "Enter your username, recovery code and a new password.")
        check_new_password(password)
        # Wrong codes do not count against the account: nobody can guess one, but anyone could lock its owner out.
        used, new_code = auth.recovery_hash(code), auth.new_recovery_code()
        user_id = None
        if db.can_recover(username, used):  # before the slow password hash
            user_id = db.reset_password(username, used, auth.hash_password(password), auth.recovery_hash(new_code))
        if user_id is None:
            raise ApiError(403, "Wrong username or recovery code.")
        auth.clear_failures(username)
        db.remember_device(self.device(), user_id)
        self.start_session(user_id)
        return {"ok": True, "recoveryCode": new_code}

    def new_recovery_code(self):
        user = self.confirm_password()
        code = auth.new_recovery_code()
        db.set_recovery(user["id"], auth.recovery_hash(code))
        return {"ok": True, "recoveryCode": code}

    def set_cookie(self, token, seconds, name="session"):
        secure = "; Secure" if is_public() else ""
        self.new_cookies.append(f"{name}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={seconds}{secure}")

    def check_login(self, username, password):
        """Returns the user's id, and raises ApiError if the password is wrong."""
        self.limit("login")
        if not auth.start_attempt(username):
            raise ApiError(429, "Too many failed attempts. Try again in 15 minutes.")
        found = db.find_login(username)
        if not auth.check_password(password, found and found["password_hash"]) or not found:
            raise ApiError(403, "Wrong username or password.")
        auth.clear_failures(username)
        return found["id"]

    def device(self):
        """The hash of a random cookie that tells browsers apart, made on the first visit.

        It is not proof: a private window or cleared cookies look like a new browser.
        """
        match = re.search(r"(?:^|;\s*)device=([\w-]{43})(?:;|$)", self.headers.get("Cookie", ""))
        token = match[1] if match else auth.new_token()
        self.set_cookie(token, DEVICE_DAYS * 86400, "device")  # also renews it
        return auth.token_hash(token)

    def limit(self, kind):
        per_browser, per_network, seconds = LIMITS[kind]
        match = re.search(r"(?:^|;\s*)device=([\w-]{43})(?:;|$)", self.headers.get("Cookie", ""))
        network = self.network()
        # Without a cookie, everyone on the network counts as one browser.
        if not auth.allow(kind, match[1] if match else f"no cookie {network}", per_browser, seconds) \
                or network and not auth.allow(f"{kind} network", network, per_network, seconds):
            raise ApiError(429, "Too many requests. Wait a few minutes and try again.")

    def network(self):
        """The visitor's network address, or None if the host does not tell."""
        if is_public():
            return self.address_hash() if self.headers.get("CF-Connecting-IP") else None
        return self.client_address[0]

    def create_user(self, username, password, recovery_code, party):
        device = self.device()
        db.check_device(device)
        address = self.address_hash() if is_public() else None
        try:
            if address and db.signups_today(address) >= SIGNUPS_PER_DAY:  # before the slow password hash
                raise db.TooManySignups
            return db.create_user(username, auth.hash_password(password), auth.recovery_hash(recovery_code), party, device,
                                  address, SIGNUPS_PER_DAY)
        except db.TooManySignups:
            raise ApiError(429, "Too many accounts were created from your network today. Try again tomorrow.")

    def address_hash(self):
        # Render sits behind Cloudflare, which sets this header itself. Visitors can put
        # anything in X-Forwarded-For, so do not use that.
        address = self.headers.get("CF-Connecting-IP", "")
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            self.log_error("No usable CF-Connecting-IP header; the sign-up limit is shared by everyone")
            ip = ipaddress.ip_address(self.client_address[0])
        if ip.version == 6:  # one household usually has a whole /64
            ip = ipaddress.ip_network(f"{ip}/64", strict=False).network_address
        salt = os.environ.get("ADDRESS_SALT") or _random_salt
        return hmac.new(salt.encode(), str(ip).encode(), hashlib.sha256).hexdigest()

    def confirm_password(self):
        """The logged-in user, if the request has their password."""
        user = self.require_user()
        data = self.read_json()
        password = data.get("password") if isinstance(data, dict) else None
        if not isinstance(password, str) or len(password) > 200:
            raise ApiError(400, "Enter your password.")
        try:
            self.check_login(user["username"], password)
        except ApiError as error:
            raise ApiError(error.status, "Wrong password." if error.status == 403 else str(error))
        return user

    def delete_account(self):
        user = self.confirm_password()
        db.delete_user(user["id"])
        self.set_cookie("", 0)
        return {"ok": True}

    def token(self):
        match = re.search(r"(?:^|;\s*)session=([\w-]+)", self.headers.get("Cookie", ""))
        return match and match[1]

    def user(self):
        return db.session_user(auth.token_hash(self.token())) if self.token() else None

    def require_user(self):
        user = self.user()
        if not user:
            raise ApiError(401, "Log in to do that.")
        return user

    def read_json(self):
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > MAX_BODY:
            # Read a somewhat larger one without keeping it, because browsers only see the answer after sending it all.
            left = int(length) if re.fullmatch(r"[0-9]{1,7}", length) else 0
            while left > 0 and (part := self.rfile.read(min(left, 65536))):
                left -= len(part)
            raise ApiError(413, "This is too long to save.", "wording")
        try:
            data = json.loads(self.rfile.read(int(length)))
            # Databases cannot store these: half of an emoji, or a NUL character.
            if "\\u0000" in json.dumps(data, ensure_ascii=False).encode().decode():
                raise ValueError
            return data
        except (ValueError, RecursionError):
            raise ApiError(400, "The request is not valid JSON.")

    def send_json(self, status, data):
        self.send_body(status, json.dumps(data).encode(), "application/json")

    def send_body(self, status, body, kind):
        compress = len(body) > 1000 and "gzip" in self.headers.get("Accept-Encoding", "")
        if compress:
            body = gzip.compress(body, 5)
        self.send_response(status)
        self.send_header("Vary", "Accept-Encoding")
        if compress:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for cookie in self.new_cookies:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        if is_public():
            self.send_header("Strict-Transport-Security", "max-age=15552000")
        super().end_headers()


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # the default of 5 drops connections when a class opens the site at once


if __name__ == "__main__":
    load_env()
    if is_public() and not os.environ.get("DATABASE_URL"):
        sys.exit("PUBLIC=1 needs DATABASE_URL. Hosts like Render erase local files, so accounts and notes would be lost.")
    db.init()
    port = int(os.environ.get("PORT", 8000))
    server = Server(("0.0.0.0" if is_public() else "127.0.0.1", port), partial(Handler, directory=str(ROOT / "public")))
    print(f"Speculus: http://localhost:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
