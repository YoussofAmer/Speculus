"""Rebuilds title_words.txt, which the search uses to finish half-typed words. Run it by hand, about once a year.

It reads up to 1,000 bill titles from every second month since 1993 (about 200 GovInfo requests, one minute)
and lists the words and word pairs they use, most common first.
"""
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import server

URL = "https://api.govinfo.gov/published/{0}-{1:02}-01/{0}-{1:02}-28?collection=BILLS&pageSize=1000&offsetMark=*"
MIN_WORD, MIN_PAIR = 6, 12  # how many titles must use a word or pair


def titles(month):
    for _ in range(2):
        try:
            data = json.loads(server.fetch(URL.format(*month), {"X-Api-Key": os.environ["CONGRESS_API_KEY"]}))
            return [p.get("title") or "" for p in data["packages"]]
        except (OSError, ValueError, KeyError) as error:
            problem = error
    print("Skipped", month, type(problem).__name__, file=sys.stderr)
    return []


def main():
    server.load_env()
    now = time.gmtime()
    months = [(y, m) for y in range(1993, now.tm_year + 1) for m in range(1, 13, 2) if (y, m) <= now[:2]]
    found = Counter()
    seen = set()  # a title often returns in another version or a later year; count it once
    with ThreadPoolExecutor(6) as pool:
        for page in pool.map(titles, months):
            seen.update(page)
    for title in seen:
        words = server.plain_words(title)
        good = [len(w) > 1 and w.isalpha() and w.isascii() for w in words]
        found.update({w for w, ok in zip(words, good) if ok})
        found.update({f"{a} {b}" for a, b, x, y in zip(words, words[1:], good, good[1:]) if x and y})
    lines = [term for term, n in found.most_common() if n >= (MIN_PAIR if " " in term else MIN_WORD)]
    (server.ROOT / "title_words.txt").write_text("\n".join(lines) + "\n")
    print(f"{len(seen)} titles, {len(lines)} words and pairs")


if __name__ == "__main__":
    main()
