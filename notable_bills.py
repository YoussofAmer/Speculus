"""The bills that the home page links to, by topic, under the names that people know them by.

Where Congress.gov's title does not contain the name, the bill's own page shows the name before the title.
Each bill should also be in load_notable_bills.py, which saves its text and can check its number.
"""
import re

TOPICS = """
# In the news
119 hr1 One Big Beautiful Bill Act
119 hr22 SAVE Act
119 s5 Laken Riley Act
119 hr4405 Epstein Files Transparency Act
119 s146 TAKE IT DOWN Act
119 s1582 GENIUS Act

# Economy and taxes
117 hr5376 Inflation Reduction Act
117 hr3684 Infrastructure Investment and Jobs Act
117 hr4346 CHIPS and Science Act
116 hr748 CARES Act
115 hr1 Tax Cuts and Jobs Act
111 hr4173 Dodd-Frank
110 hr1424 Emergency Economic Stabilization Act of 2008 (TARP)

# Health
111 hr3590 Affordable Care Act (Obamacare)
117 hr1976 Medicare for All Act
117 hr3755 Women's Health Protection Act
117 s3373 PACT Act
104 hr3103 HIPAA
103 hr1 Family and Medical Leave Act

# Rights and justice
117 hr8404 Respect for Marriage Act
117 hr5 Equality Act
119 hr28 Protection of Women and Girls in Sports Act
117 hr4 John R. Lewis Voting Rights Advancement Act
117 hr1280 George Floyd Justice in Policing Act
115 s756 First Step Act
103 hr3355 1994 Crime Bill

# Security, guns and borders
118 hr2 Secure the Border Act
117 s2938 Bipartisan Safer Communities Act
103 hr1025 Brady Handgun Violence Prevention Act
107 hr3162 USA PATRIOT Act
107 hjres114 Iraq War Resolution
113 s744 Gang of Eight immigration bill

# Technology, climate and trade
118 s1409 Kids Online Safety Act
118 hr7521 TikTok divestiture bill
112 hr3261 SOPA
116 hres109 Green New Deal
116 hr5430 USMCA
103 hr3450 NAFTA
"""


def _read():
    topics = {}
    for line in filter(None, TOPICS.splitlines()):
        if line.startswith("# "):
            bills = topics[line[2:]] = []
        else:
            congress, bill, name = line.split(" ", 2)
            bills.append(((congress, *re.fullmatch(r"([a-z]+)([0-9]+)", bill).groups()), name))
    return topics


BY_TOPIC = _read()  # {topic: [((congress, type, number), name)]}
NAMES = {bill: name for bills in BY_TOPIC.values() for bill, name in bills}


def plain(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("\u2019", "").replace("'", "")).strip()


def extra_name(bill, title):
    """The name people know a bill by, or None if there is none or the title already has it."""
    name = NAMES.get(bill)
    return name if name and plain(name) not in plain(title) else None
