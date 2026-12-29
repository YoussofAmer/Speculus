"""Finds swear words and slurs in what people post, including common ways to disguise them.

WARNING: the lists below contain offensive words. Edit them to tune the filter:
STRONG words are found anywhere, even inside other words. WORDS only count as whole words.
ALLOWED is ordinary language that would otherwise be caught; it always wins.

Caught: capitals, accents, look-alike letters from other alphabets, invisible characters, digits and
symbols for letters (sh1t, a$$), stretched words, spaced or dotted letters, words cut in two, starred-out
letters (f**k), and the misspellings listed. No list is complete, which is why notes and comments can
also be reported.
"""
import re
import unicodedata
from urllib.parse import unquote

STRONG = """
fuck phuck phuk fucc fuxk shit cunt bitch biatch beotch asshole azzhole arsehole motherfuk
nigger nigga niqqa niqqer nigguh faggot cocksuck dickhead whore wetback towelhead raghead
""".split()

WORDS = """
fuk fuks fuking fukin fukn fuker fukker fukkin fuq fuqq fux fuckin fck fcks fcking fckin fckn fcker fcked fcuk
wtf stfu gtfo mofo mofos milf kcuf
shyt shyte shiet sheit sht shite tihs btch btches bytch bich biotch b1ch
ass asses azz azzes arse arses dumbass dumbasses jackass jackasses smartass fatass badass asshat asswipe assclown lardass
bastard bastards bollocks bugger wank wanker wankers wanking twat twats prick pricks piss pissed pissing pisses pissoff
pussy pussies slut sluts slutty tits titties jizz cumshot cumshots blowjob blowjobs handjob dildo dildos
d1ck d1cks dickwad dickface dickless c0ck c0cks kunt kunts goddamn goddamned goddam
nigg niggs nigra nigras nggr reggin coon jigaboo jiggaboo darkie darkies pickaninny
fag fags fagot fagots phag phags faggy dyke dykes tranny trannies shemale shemales
spic spics spick spicks beaner beaners gook gooks chink chinks chinky chinaman jap japs paki pakis wop wops dago dagos
kike kikes heeb heebs mudslime mudslimes muzzie muzzies sandnigger zipperhead zipperheads injun injuns
retard retards retarded libtard libtards republitard fucktard conservatard conservatards tardo
""".split()

PHRASES = ["porch monkey", "jungle bunny", "camel jockey", "sand monkey", "ass hole", "suck my dick", "suck my cock"]

# Names, idioms and legal terms. "Dick", "Dicks", "Coons" and "cock" are not in the lists above at all:
# they are members of Congress, and cockfighting is the subject of real laws.
ALLOWED = """
shiite shiites shiitake shiitakes shittim peshitta cushite cushites cushitic kushite kushites mishit mishits
assess retarder retarders yamashita matsushita takeshita kinoshita morishita miyashita woops
snigger sniggers sniggered sniggering sniggerer sniggerers sniggeringly
niggard niggards niggardly niggardliness scunthorpe
van dyke|van dykes|dyke van|dick van dyke|chink in the armor|chink in the armour|chinks in the armor
spic and span|spick and span|mentally retarded|skin prick|finger prick|pin prick|prick test|prick tests
s hit|s hits
"""

LOOKALIKES = str.maketrans({
    # Cyrillic, Greek and other letters drawn like Latin ones
    **dict(zip("авеёзіїјкмнорсѕтухцшԁԛԝһӏ", "abeeziijkmhopcstyxuwdqwhl")),
    **dict(zip("αβγδεηικνορστυχωϲ", "abydenikvopotuxwc")),
    **dict(zip("ցհոսօ", "ghnuo")),
    **dict(zip("øłđðħıɡɪʟʀᴀʙᴄᴅᴇɢʜᴋᴍɴᴏᴘᴛᴜᴠᴡʏᴢſ", "olddhigilrabcdeghkmnoptuvwyzs")),
    "æ": "ae", "œ": "oe", "þ": "th", "€": "e", "£": "l", "¢": "c", "¡": "i", "¥": "y",
    "’": "'", "‘": "'", "ʼ": "'", "`": "'", "´": "'", "•": "*", "●": "*", "×": "*", "█": "*",
})
# Letters in squares and circles, and flag letters, which Unicode does not map to plain ones.
for _first in (0x1F130, 0x1F150, 0x1F170, 0x1F1E6):
    LOOKALIKES.update({_first + i: chr(97 + i) for i in range(26)})

DISGUISES = {"a": "a4@", "b": "b8", "e": "e3", "g": "g9", "i": "i1!|", "o": "o0", "s": "s5$", "t": "t7+", "u": "uv"}
MASK = "*#%_"
START, END = r"(?<![a-z0-9])", r"(?![a-z0-9])"
SUFFIX = "(?:s|z|es|ed|er|ers|in|ing|y|head|face|hole)?"


def _letters(word, strong=False, extra=""):
    """The word as a list of patterns, one for each different letter in a row: "ass" -> a, ss."""
    parts = []
    for run in re.finditer(r"(.)\1*", word):
        letter, count = run[1], len(run[0])
        options = DISGUISES.get(letter, letter)
        if len(word) < 4:  # "A55" and "F4G" are more often codes than words
            options = re.sub(r"\d", "", options) or letter
        if strong and letter == "i":
            options += "l"
        parts.append(f"[{re.escape(options + extra)}]{{{count},}}")
    return parts


def _any(patterns):
    return re.compile("|".join(patterns))


_plain_words = _any([START + "".join(_letters(w)) + END for w in WORDS]
                    + [START + r"\W+".join("".join(_letters(w)) for w in p.split()) + END for p in PHRASES])
_strong_words = _any("".join(_letters(w, True)) for w in STRONG)

_SPLIT = [w for w in STRONG if len(w) < 8] + ["slut", "twat", "kike", "retard"]


def _apart(word):
    letters = [_letters(c, True)[0].replace("{1,}", "+") for c in word]
    spaced = r"[\W_]{1,3}".join(letters)  # f u c k, f.u.c.k
    joined = r"[-._/|~*+=]?".join(letters)  # f-uck, sh.it
    yield from (START + p + SUFFIX + END for p in (spaced, joined))


def _cut(word):  # fu ck; both parts need two letters, because "Shi T" is how papers name an author
    for i in range(2, len(word) - 1):
        yield START + re.escape(word[:i]) + " {1,3}" + re.escape(word[i:]) + SUFFIX + END


_apart_words = _any([p for w in _SPLIT for p in _apart(w)]
                    + [p for w in ("fuck", "shit", "cunt", "bitch", "nigger", "nigga", "faggot") for p in _cut(w)])


def _masked(word):
    """The word with some letters starred out. The first letter must show, and the last one or a second one."""
    options = [_letters(c)[0][:-4] for c in word]  # without the "{1,}"
    hidden = [o[:-1] + re.escape(MASK) + "]" for o in options]
    middle = "".join(hidden[1:-1])
    yield options[0] + middle + options[-1]
    yield options[0] + options[1] + "".join(hidden[2:])


_masked_words = re.compile(
    START + r"(?:mother|bull|dumb|horse|dip|chicken|bat)?(?:"
    + "|".join(p for w in [*STRONG, *(w for w in WORDS if len(w) > 3)] for p in _masked(w))
    + r"|f\*{3,}|n\*{5,}|f\*k)" + SUFFIX + END)

_allowed = re.compile(START + "(?:" + "|".join(
    re.escape(p).replace(r"\ ", r"[\s-]+") for line in ALLOWED.strip().splitlines()
    for p in (line.split("|") if "|" in line else line.split())) + ")" + END)


def _normal(text):
    text = unicodedata.normalize("NFKD", text).casefold().translate(LOOKALIKES)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Mn", "Me", "Cf"))
    text = text.replace("who're", "who are")
    text = re.sub(r"(?<=[a-z])'(?=[a-z])", "", text)  # it's hit
    # U.S. becomes us, so "the U.S. hit" is not read as one word. F.U.C.K. becomes one.
    text = re.sub(START + r"(?:[a-z]\.){2,}[a-z]?" + END, lambda m: m[0].replace(".", "") + " ", text)
    text = re.sub(r"(?<=[a-z])\((?=k)", "c", text)  # fu(k
    return re.sub(r"([a-z0-9])\1{3,}", r"\1\1\1", text)


def find_in_link(url):
    """Like find, but only for STRONG words in plain letters: links are full of codes that look like words."""
    match = _strong_words.search(re.sub(r"[^a-z]+", " ", _allowed.sub(" ", _normal(unquote(url)))))
    return match and match[0]


def find(text):
    """The first swear word or slur in the text, or None. Takes about 1 second for 150,000 characters."""
    text = _allowed.sub(" , ", _normal(text))
    for pattern in (_plain_words, _strong_words, _apart_words, _masked_words):
        for match in pattern.finditer(text):
            if pattern is _masked_words and not re.search(f"[{re.escape(MASK)}]", match[0]):
                continue
            letters = len(re.findall("[a-z]", match[0]))
            if letters >= (2 if re.search(r"\d", match[0]) else 1):  # not a number such as 455
                return " ".join(match[0].split())
    return None
