"""Works out how far a bill got.

from_actions() reads the standard codes in a bill's full history and is exact. from_latest() reads only the
wording of the latest action, which is all that a list of bills has, and returns None if that is not clear.
"""
import re

# The colours are in style.css and the meanings in app.js (STATUSES), under the same names.
FINAL = {"law", "vetoed", "adopted", "failed"}
UNFINISHED = {"introduced", "waiting", "house", "senate"}
NAMES = FINAL | UNFINISHED | {"both", "expired"}
SIMPLE = {"hres", "sres"}  # one chamber decides
CONCURRENT = {"hconres", "sconres"}  # both chambers decide, but not the President

_PASSED = {"8000": "house", "17000": "senate"}
_LAW = {"36000", "39000"}
_VETOED = {"31000"}
_FAILED = {"9000", "18000"}
_REPORTED = {"5000", "14000"}


def _result(name, action, congress, current):
    date, text = (action or {}).get("actionDate"), (action or {}).get("text") or ""
    # Everything unfinished ends with its Congress. A bill both chambers passed may be with the President.
    return expire({"name": name, "date": date, "text": text}, congress, current)


def expire(status, congress, current):
    """The same status, or "expired" if its Congress ended first. Saved statuses can be from before that."""
    if int(congress) < current and status["name"] in UNFINISHED:
        return {**status, "name": "expired", "reached": status["name"]}
    return status


def from_actions(actions, bill_type, congress, current):
    first = {}  # code -> the action; the newest comes first, so the earliest wins
    for action in actions:
        first[str(action.get("actionCode"))] = action
    find = lambda codes: next((first[c] for c in codes if c in first), None)
    passed = {_PASSED[c]: first[c] for c in _PASSED if c in first}
    if find(_LAW):
        name = "law"  # say "Became Public Law No: 117-58" if it is there
        action = next((a for a in actions if (a.get("text") or "").startswith("Became P")), find(_LAW))
    elif find(_VETOED):
        name, action = "vetoed", find(_VETOED)
    elif passed and bill_type in SIMPLE:
        name, action = "adopted", next(iter(passed.values()))
    elif len(passed) == 2:
        action = max(passed.values(), key=lambda a: a.get("actionDate") or "")
        name = "adopted" if bill_type in CONCURRENT else "both"
    elif passed:
        name, action = next(iter(passed.items()))
    elif find(_FAILED):
        name, action = "failed", find(_FAILED)
    elif find(_REPORTED):
        name, action = "waiting", find(_REPORTED)
    else:
        calendar = next((a for a in actions if a.get("type") == "Calendars"
                         or (a.get("text") or "").startswith("Ordered to be Reported")), None)
        name, action = ("waiting", calendar) if calendar else ("introduced", actions[0] if actions else None)
    return _result(name, action, congress, current)


def from_latest(action, bill_type, congress, current):
    text = (action.get("text") or "").lower()
    in_house = bill_type.startswith("h")
    has = lambda pattern: re.search(pattern, text)
    if has(r"became (public|private) law"):
        name = "law"
    elif has(r"^vetoed by"):
        name = "vetoed"
    elif has(r"^presented to president"):
        name = "both"
    elif bill_type in SIMPLE and has(r"agreed to in (house|senate)|considered, and agreed to"):
        name = "adopted"
    elif has(r"\bveto|see h\.|see s\.|motion|message|failed|passed|agreed to|cloture|amendment"):
        return None
    # A House bill in the Senate has passed the House, and the other way round.
    elif in_house and has(r"^received in the senate|^read twice|^read the (first|second) time|senate legislative calendar"):
        name = "house"
    elif not in_house and has(r"^referred to the house committee|union calendar|house calendar|^held at the desk"):
        name = "senate"
    elif has(r"placed on .*calendar|^ordered to be reported|^reported (by|to)"):
        name = "waiting"
    elif has(r"^referred to the (subcommittee|house committee|committee)|^introduced in|^read twice and referred|^sponsor introductory"):
        if not in_house and has(r"subcommittee"):
            return None  # it could be a subcommittee of either chamber
        name = "introduced"
    else:
        return None
    return _result(name, action, congress, current)
