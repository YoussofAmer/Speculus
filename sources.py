"""Finds official sources about a bill: committee reports, what they cite and how they explain each section.

These functions only read text. server.py downloads it.
"""
import html
import re
from urllib.parse import urlsplit

MAX_SAID = 1500  # characters of one explanation
MAX_CITED = 40
BILL_PAGES = {"hr": "house-bill", "s": "senate-bill", "hjres": "house-joint-resolution", "sjres": "senate-joint-resolution",
              "hconres": "house-concurrent-resolution", "sconres": "senate-concurrent-resolution",
              "hres": "house-resolution", "sres": "senate-resolution"}
_ANALYSIS = re.compile(r"^ +(?:\S+ )*section.by.section\b.*$", re.I | re.M)
_SECTION = re.compile(r"^ {0,4}(?:Section|Sec\.) +(\d+[A-Z]?)(?:\.|:|--) *(\S.*)$", re.I)
_FOOTNOTES = re.compile(r"^ *-{40,} *\n(.*?)^ *-{40,} *$", re.S | re.M)
# Reports break long links across lines, so go on while the next line still looks like part of the link.
_URL = re.compile(r"https?://\S+(?:(?<=[-/=&?_%])\n *(?!https?:)\S+|(?<=\.)\n *(?:html?|pdf|aspx?|php)\b|"
                  r"(?<![.,;:)\]])\n *(?!https?:)(?=\S*(?:/|\.pdf|\.html?))\S+)*")
_AFTER = re.compile(r"^ *(changes in existing law|(in|for purposes of) compl|exchange of|(minority|dissenting|additional|supplemental) views|\[graphic)", re.I)


def ordinal(n):
    n = int(n)
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def bill_page(congress, bill_type, number):
    return f"https://www.congress.gov/bill/{ordinal(congress)}-congress/{BILL_PAGES[bill_type]}/{number}"


def report_ids(citation):
    """("CRPT-119hrpt439-pt1", its Congress.gov page) for "H. Rept. 119-439,Part 1", or None."""
    match = re.fullmatch(r"([HS])\. ?Rept\. (\d+)-(\d+)(?:, ?Part (\d+))?", citation)
    if not match:
        return None
    chamber, congress, number, part = match.groups()
    return (f"CRPT-{congress}{chamber.lower()}rpt{number}" + (f"-pt{part}" if part else ""),
            f"https://www.congress.gov/committee-report/{ordinal(congress)}-congress/"
            f"{'house' if chamber == 'H' else 'senate'}-report/{number}" + (f"/{part}" if part else ""))


def tidy(text):
    """One line of ordinary prose, without footnote marks and typewriter quotes."""
    text = re.sub(r"\\\d+\\", "", text)
    text = re.sub(r"(?<=\w)-\n *(?=[a-z])", "-", text)
    return re.sub(r"\s+", " ", text).replace("``", "“").replace("''", "”").replace("`", "‘").strip()


def shorten(text):
    return text if len(text) <= MAX_SAID else text[:MAX_SAID].rsplit(" ", 1)[0] + "…"


def summary_text(page):
    """A summary's HTML as plain text, without the bill's name that it starts with."""
    page = re.sub(r"^\s*<p>\s*<(strong|b)>.*?</\1>\s*</p>", "", page, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return shorten(re.sub(r"\s+([.,;)])", r"\1", re.sub(r"\s+", " ", text)).strip())


def committee(report):
    match = re.search(r"from the (Committee on [^\n]+(?:\n[^\n]+)??),\s+submitted", report)
    return tidy(match[1]) if match else None


def explanations(report):
    """[{number, heading, said}]: the committee's own explanation of each section."""
    text = _FOOTNOTES.sub("", report)
    starts = [m for m in _ANALYSIS.finditer(text) if "...." not in m[0]]
    if not starts:
        return []
    found, lines, i = [], text[starts[-1].end():].split("\n"), 0
    while i < len(lines):
        line = lines[i]
        match = _SECTION.match(line)
        # "Section 2 amends" is prose; a heading has a blank line above it.
        if match and (i == 0 or not lines[i - 1].strip()):
            heading = [match[2]]
            while i + 1 < len(lines) and lines[i + 1].strip():
                i += 1
                heading.append(lines[i])
            found.append({"number": match[1].upper(), "heading": tidy("\n".join(heading)), "said": []})
        elif _AFTER.match(line):
            break
        elif re.match(r" {10,}\S", line) and i and not lines[i - 1].strip() and not re.match(r" +(sub)?(title|part|chapter|division)\b", line, re.I):
            break  # the next centred heading ends the analysis
        elif found:
            found[-1]["said"].append(line)
        i += 1
    for item in found:
        item["said"] = shorten(tidy("\n".join(item["said"])))
    return [item for item in found if item["said"]]


def cited(report):
    """[{title, detail, url}]: the footnotes that link to something."""
    found = {}
    for block in _FOOTNOTES.findall(report):
        for note in re.split(r"^ *\\\d+\\", block, flags=re.M):
            for match in _URL.finditer(note):
                url = re.sub(r"\s+", "", match[0]).rstrip(".,;)]'\"")
                # Only Congress can open crs.gov. The same reports are public on Congress.gov.
                url = re.sub(r"^https?://(?:www\.)?crs\.gov/Reports/(\w+).*", r"https://www.congress.gov/crs-report/\1", url)
                if "." not in (urlsplit(url).hostname or ""):
                    continue  # broken by the report's typesetting
                before = tidy(note[:match.start()]).rstrip(" ,;:(")
                before = re.sub(r"^.*https?://\S+\s*", "", before)  # an earlier link in the same note
                before = re.sub(r"^See,?( e\.g\.,?| also| generally)? ", "", before)
                title = re.search(r"“(.+?),?”", before)
                rest = before.replace(title[0], "").strip(" ,.") if title else ""
                title = title[1] if title else before
                if len(title) < 8:
                    continue
                found.setdefault(url, {"title": title[:200], "detail": rest[:300], "url": url})
    return list(found.values())[:MAX_CITED]
