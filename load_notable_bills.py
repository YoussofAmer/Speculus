"""Saves the text of notable bills, so that they open fast and the sitemap lists them for search engines.

    .venv/bin/python load_notable_bills.py --dry-run     # only lists them
    .venv/bin/python load_notable_bills.py               # into the database that .env names: the live one
    .venv/bin/python load_notable_bills.py --limit 500   # up to 500 bills in all; the default is 300

It takes the well-known bills below first, then public laws, newest first, without the ones that only name a
building or make a coin. Bills that are already saved are skipped, so it is safe to stop it and run it again.
Each new bill takes about three requests of the 5,000 an hour that Congress.gov allows, which the live site shares.
"""
import argparse
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import db
import server

# Congress: bills. The words after each bill must be in its official title or one of its short titles,
# which --check compares, because a wrong number would look right.
WELL_KNOWN = """
119 hr1 reconciliation
119 hr22 SAVE Act
119 s5 Laken Riley
119 s1582 GENIUS
119 s146 TAKE IT DOWN
119 hr4405 Epstein Files
119 hr3633 CLARITY
119 hr28 Protection of Women and Girls in Sports
118 hr2 Secure the Border
118 hr3746 Fiscal Responsibility
118 hr82 Social Security Fairness
118 hr7521 Foreign Adversary Controlled Applications
118 s1409 Kids Online Safety
118 hr2670 National Defense Authorization
117 hr3684 Infrastructure Investment and Jobs
117 hr5376 Inflation Reduction
117 hr1319 American Rescue Plan
117 hr4346 CHIPS
117 s2938 Bipartisan Safer Communities
117 hr8404 Respect for Marriage
117 s3373 PACT
117 hr1 For the People
117 hr4 John R. Lewis Voting Rights
117 hr5 Equality Act
117 hr842 Protecting the Right to Organize
117 hr1280 George Floyd Justice in Policing
117 hr1976 Medicare for All
117 hr3755 Women's Health Protection
117 hr55 Emmett Till Antilynching
117 s475 Juneteenth
116 hr748 CARES
116 hr6201 Families First
116 hr133 Consolidated Appropriations
116 hres109 Green New Deal
116 hr1044 Fairness for High-Skilled Immigrants
116 hr5430 United States-Mexico-Canada
116 hr1865 Further Consolidated Appropriations
115 hr1 reconciliation
115 s756 First Step
115 hr1628 American Health Care
115 hr6 SUPPORT for Patients
115 s2155 Economic Growth, Regulatory Relief
114 s1177 Every Student Succeeds
114 hr2048 USA FREEDOM
114 hr34 21st Century Cures
113 s744 Border Security, Economic Opportunity
113 hr3230 Veterans Access, Choice
112 hr3261 Stop Online Piracy
112 hr3606 Jumpstart Our Business
112 s365 Budget Control
111 hr3590 Patient Protection and Affordable Care
111 hr4173 Dodd-Frank
111 hr1 American Recovery and Reinvestment
111 s181 Lilly Ledbetter
111 hr2454 Clean Energy and Security
111 hr2965 Don't Ask, Don't Tell
110 hr1424 Emergency Economic Stabilization
110 s3406 ADA Amendments
110 hr6304 FISA Amendments
109 hr6 Energy Policy
109 hr9 Voting Rights Act Reauthorization
108 hr1 Medicare Prescription Drug
107 hr3162 USA PATRIOT
107 hr1 No Child Left Behind
107 hr3763 Sarbanes-Oxley
107 hr5005 Homeland Security
107 hjres114 Iraq
106 s900 Gramm-Leach-Bliley
104 hr3734 Personal Responsibility and Work Opportunity
104 hr3103 Health Insurance Portability
104 s652 Telecommunications
104 hr3396 Defense of Marriage
103 hr1 Family and Medical Leave
103 hr1025 Brady Handgun
103 hr3355 Violent Crime Control
103 hr3450 North American Free Trade
"""
# Laws that few people look for.
MINOR = re.compile(r"postal service|post office|\bcoin\b|gold medal|commemorative|outpatient clinic|courthouse|"
                   r"^(a bill |an act |a joint resolution )?(to (re)?(name|designate)|providing for the (re)?appointment)", re.I)


def well_known():
    for line in WELL_KNOWN.strip().splitlines():
        congress, bill, words = line.split(" ", 2)
        yield (congress, *re.fullmatch(r"([a-z]+)([0-9]+)", bill).groups()), words


def laws(congress):
    """[(bill, title)] of one Congress's public laws, newest first, without the minor ones."""
    found, offset = [], 0
    while True:
        page = server.congress_api(f"law/{congress}/pub", limit=250, offset=offset).get("bills", [])
        found += [((str(b["congress"]), b["type"].lower(), str(b["number"])), b.get("title", "")) for b in page]
        offset += 250
        if len(page) < 250:
            return [(bill, title) for bill, title in found if bill[1] in server.BILL_TYPES and not MINOR.search(title)]


def choose(limit):
    chosen = dict(list(well_known())[:limit])
    for congress in range(server.current_congress(), server.FIRST_CONGRESS - 1, -1):
        if len(chosen) >= limit:
            break
        for bill, title in laws(congress):
            if len(chosen) < limit:
                chosen.setdefault(bill, title)
    return chosen


def plain(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("’", "").replace("'", ""))


def check(item):
    """Says if a well-known bill's number belongs to another bill."""
    bill, words = item
    path = "bill/" + "/".join(bill)
    titles = [t.get("title") or "" for t in server.congress_api(f"{path}/titles", limit=250).get("titles", [])]
    if any(plain(words) in plain(title) for title in titles):
        return None
    return f"{server.bill_name(*bill)} is not “{words}” but “{titles[0] if titles else 'untitled'}”"


def load(bill):
    """Returns "saved", "skipped", "no text", or the reason it failed."""
    try:
        if db.saved_document(*bill):
            return "skipped"
        text = server.download_document(*bill)[3]
        server.get_status(*bill)  # shown in search results
        return "saved" if text else "no text"
    except (server.ApiError, *db.Errors) as error:
        return str(error)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--dry-run", action="store_true", help="only list the bills")
    parser.add_argument("--check", action="store_true", help="only check the numbers of the well-known bills")
    options = parser.parse_args()
    server.load_env()
    with ThreadPoolExecutor(4) as pool:  # few at a time, to go easy on Congress.gov
        if options.check:
            wrong = [w for w in pool.map(check, well_known()) if w]
            sys.exit("\n".join(wrong) or 0)
        bills = choose(options.limit)
        if options.dry_run:
            for bill, title in bills.items():
                print(f"{server.bill_name(*bill)}: {title}")
            return
        db.init()
        print(f"Loading {len(bills)} bills into {'PostgreSQL' if os.environ.get('DATABASE_URL') else 'SQLite'}.", flush=True)
        counts = {}
        for i, (bill, result) in enumerate(zip(bills, pool.map(load, bills)), 1):
            kind = result if result in ("saved", "skipped", "no text") else "failed"
            counts[kind] = counts.get(kind, 0) + 1
            print(f"{i}/{len(bills)} {server.bill_name(*bill)}: {result}", flush=True)
    print(", ".join(f"{n} {kind}" for kind, n in counts.items()))
    if counts.get("failed"):
        sys.exit("Run it again to retry the ones that failed.")


if __name__ == "__main__":
    main()
