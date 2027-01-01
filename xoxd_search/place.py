# SPDX-License-Identifier: AGPL-3.0-or-later
"""Place sense for Lewiston-Auburn, Maine (TIN-8889).

``read`` looks at one query and says what it means here:

- "LA" is read as Lewiston-Auburn when the query also asks for something in
  town ("LA events"), or is "LA" alone. The page then links a search for Los
  Angeles. "la" in lower case is an article in French, Spanish, Portuguese
  and Italian and a particle in Somali, so it counts only beside an English
  word from the list, never before a word no list holds ("events in la
  paz") and never in a search set to one of those languages.
- A query made only of listed words and filler ("plumber near me") is searched
  in Lewiston, Maine. The page links the same search without the place.
- A query for events on a date in the past ("january 6 2021 events") asks for
  history. No place is read into it and it opens no local block.
- Every other query goes to the engines as typed.

The words are ``local_intents.json``. ``order`` puts results about Lewiston in
Idaho or New York below Maine when the query names no other place.

Nothing here keeps or logs a query. It imports nothing from ``searx``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import typing as t
from pathlib import Path

from . import day_words, local_index
from .day_words import fold
from .sources import when

PLACE = "Lewiston-Auburn"
# What the engines are asked. "Maine" keeps Idaho and New York out.
WEB_PLACE = "Lewiston Maine"
WEB_PLACE_LA = "Lewiston Auburn Maine"

WORDS = json.loads(Path(__file__).with_name("local_intents.json").read_text(encoding="utf-8"))

# The form field of "search everywhere" and its one value.
PARAM = "place"
ANYWHERE = "any"

# Search languages in which "la" is an article.
ARTICLE_LANGS = frozenset({"fr", "es", "pt", "it", "ca", "gl", "ro", "oc"})

# A query with one of these means the other LA, or a name that holds it.
NOT_HERE_LA = frozenset(
    "angeles california ca hollywood lakers dodgers rams clippers kings galaxy chargers sparks lafc lax ucla usc "
    "times county marathon fitness noire confidential fashion louisiana orleans rouge shreveport lafayette "
    "metairie kenner monroe alexandria houma slidell unified lausd lapd dtla sheriff superior philharmonic phil "
    "freeway olympics".split()
)
# Towns, quarters and sights of Los Angeles. They count only beside "LA",
# because most of these names also stand elsewhere.
_ANGELES = (
    "santa monica|koreatown|k town|venice|venice beach|beverly hills|pasadena|burbank|glendale|long beach|malibu|"
    "silver lake|silverlake|echo park|culver city|inglewood|compton|torrance|westwood|brentwood|studio city|"
    "sherman oaks|van nuys|encino|tarzana|bel air|boyle heights|highland park|eagle rock|los feliz|little tokyo|"
    "chinatown|little armenia|thai town|historic filipinotown|arts district|skid row|south central|crenshaw|"
    "leimert park|watts|san pedro|el segundo|manhattan beach|redondo beach|hermosa beach|marina del rey|"
    "playa vista|playa del rey|mar vista|century city|macarthur park|griffith park|griffith observatory|"
    "san fernando|san fernando valley|san gabriel|san gabriel valley|alhambra|monterey park|whittier|downey|"
    "norwalk|calabasas|arcadia|pomona|northridge|north hollywood|noho|reseda|woodland hills|atwater village|"
    "westlake|westside|pico|sunset strip|sunset boulevard|melrose|wilshire|topanga|anaheim|orange county|"
    "universal studios|disneyland|dodger stadium|sofi stadium|crypto arena|staples center|the getty|getty center|"
    "the grove|la brea|school district|community college district"
).split("|")
# English words that French also has, but never after the article "la".
_NO_ARTICLE = frozenset({("restaurants",), ("concerts",)})

# Places that are not Lewiston-Auburn. A query that names one gets no local
# block, and its results keep the engines' order. Maine itself is not here.
_ELSEWHERE = (
    "alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|"
    "illinois|indiana|iowa|kansas|kentucky|louisiana|maryland|massachusetts|michigan|minnesota|mississippi|"
    "missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|"
    "north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|"
    "utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|nova iorque|nueva york|"
    "los angeles|san diego|san francisco|seattle|chicago|houston|dallas|denver|atlanta|miami|philadelphia|"
    "phoenix|austin|nashville|detroit|minneapolis|boston|worcester|springfield|providence|hartford|"
    "manchester|burlington|buffalo|niagara|niagara falls|clarkston|lewis clark|nez perce|toronto|montreal|"
    "quebec|ottawa|vancouver|halifax|new brunswick|london|paris|lisbon|lisboa|madrid|mogadishu|muqdisho|"
    "nairobi|dubai|luanda|kinshasa|lewistown|portland|bangor|augusta|biddeford|brunswick|waterville|canada|somalia|"
    "kenya|france|spain|portugal|england|"
    # Named for Lewiston in Idaho or New York: papers, schools and sights.
    "lewiston tribune|lewiston morning tribune|lewiston porter|lew port|lewiston orchards|lewiston roundup|"
    "lewiston queenston|queenston|artpark"
).split("|")
# Of those, what is near here all the same: the town of Lisbon, and Lewistown as
# a slip beside the word Maine.
_NEAR_HERE = re.compile(r" (?:lisbon|lewistown) (?:maine|me) | lisbon falls ")
# A state's two letters count only after a town name: "Lewiston ID".
_TOWN_STATE = re.compile(
    r"\b(?:lewiston|auburn)\s*,?\s+(?:id|ny|n\.y\.|mn|mi|ut|nc|ca|il|ne|al|wa|ma|ks)\b(?!\s+maine)", re.IGNORECASE
)

_HERE = re.compile(r"\b(?:lewiston|lewitson|lewsiton|lewistin|lewiton|louiston|auburn|l/a|maine)\b|لويستون|أوبورن", re.IGNORECASE)

# "LA", "L.A.", "L/A" and "L-A" as a word of their own.
_LA = re.compile(r"(?<![\w./-])(?:(?P<plain>la)|(?P<marked>l\.a\.?|l/a|l-a|l&a))(?![\w/-])", re.IGNORECASE)
# "L/A" is how this area writes itself. With it, or with "Maine", no other word
# makes the query Los Angeles.
_OURS = re.compile(r"(?<![\w./-])L/A(?![\w/-])|\bmaine\b", re.IGNORECASE)
# Words that may stand right after a lower case "la" that is this place. Any
# other may be the rest of a name: "events in la paz".
_AFTER_LA = frozenset(
    "january february march april may june july august september october november december"
    " monday tuesday wednesday thursday friday saturday sunday hours with hiring open now free kids family"
    " schedule calendar tickets this next after before during until from by and or".split()
)
# Beside "events" these ask for what is on here: "community events january 6".
_OURS_WORDS = local_index.NEAR_WORDS | {"community"}
_MAINE_WORD = re.compile(r"(?<!\w),?\s*maine\b", re.IGNORECASE)
# What a search operator looks like. Such a query goes out as typed.
_OPERATOR = re.compile(r"[\"“”]|(?:^|\s)[-+]\w|\b[a-z]{2,}:\S|\b(?:OR|AND|NOT)\b")

MAX_CHARS = 120


@dataclasses.dataclass(frozen=True)
class _Phrase:
    words: tuple[str, ...]
    intent: str | None  # None: filler
    langs: frozenset[str]


def _phrases() -> dict[tuple[str, ...], _Phrase]:
    out: dict[tuple[str, ...], _Phrase] = {}

    def add(text: str, lang: str, intent: str | None) -> None:
        words = tuple(fold(text).split())
        old = out.get(words)
        if old is None or (old.intent is None and intent is not None):
            # A phrase that is filler in one list and an intent in another,
            # such as "this weekend", is the intent.
            out[words] = _Phrase(words, intent, (old.langs if old else frozenset()) | {lang})
        else:
            out[words] = dataclasses.replace(old, langs=old.langs | {lang})

    for intent in WORDS["intents"]:
        for lang, texts in intent["phrases"].items():
            for text in texts:
                add(text, lang, intent["id"])
    for lang, texts in WORDS["filler"].items():
        for text in texts:
            add(text, lang, None)
    return out


PHRASES = _phrases()
INTENTS = {i["id"]: i for i in WORDS["intents"]}
_LONGEST = max(len(w) for w in PHRASES)
_NEAR = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        re.escape(x).replace(r"\ ", r"\s+")
        for x in sorted({f for xs in WORDS["near_me"].values() for x in xs for f in (x, fold(x))}, key=len, reverse=True)
    )
    + r")(?!\w)",
    re.IGNORECASE,
)


def cover(folded: str) -> tuple[list[_Phrase | None], list[str]]:
    """The phrases in ``folded``, longest first at each word. None stands for
    a word no list holds. The second list is the folded words."""
    words = folded.split()
    found: list[_Phrase | None] = []
    at = 0
    while at < len(words):
        for size in range(min(_LONGEST, len(words) - at), 0, -1):
            hit = PHRASES.get(tuple(words[at : at + size]))
            if hit is not None:
                found.append(hit)
                at += size
                break
        else:
            found.append(None)
            at += 1
    return found, words


def _first_intent(found: t.Iterable[_Phrase | None]) -> _Phrase | None:
    hits = [p for p in found if p is not None and p.intent]
    # "this weekend" says when. Another intent beside it says what.
    return next((p for p in hits if p.intent != "events"), hits[0] if hits else None)


def elsewhere(query: str) -> bool:
    """True when the query names a place that is not Lewiston-Auburn."""
    if _TOWN_STATE.search(query):
        return True
    folded = f" {fold(query)} "
    folded = _NEAR_HERE.sub(" ", folded)
    if " lisbon " in folded and (" lewiston " in folded or " auburn " in folded):
        folded = folded.replace(" lisbon ", " ")  # the street, or the town beside ours
    return any(f" {name} " in folded for name in _ELSEWHERE)


def _other_la(rest: str) -> bool:
    """Whether the words beside "LA" make it Los Angeles or Louisiana."""
    words = fold(rest)
    return not NOT_HERE_LA.isdisjoint(words.split()) or any(f" {name} " in f" {words} " for name in _ANGELES)


@dataclasses.dataclass(frozen=True)
class Place:
    """What one query means here. ``web_query`` and ``local_query`` equal the
    typed text when nothing was read into it."""

    query: str
    web_query: str
    local_query: str
    local_lang: str
    intent: str | None = None
    kinds: tuple[str, ...] = ()
    whole_kind: bool = False
    # "la": LA was read as Lewiston-Auburn. "intent": the place was added.
    reading: str | None = None
    # The same search for Los Angeles, or the typed text again.
    other_query: str = ""
    elsewhere: bool = False
    here: bool = False
    # False: the slim strip only, as on the image tab, after a bang and for
    # events of the past.
    block: bool = True

    @property
    def orders(self) -> bool:
        """Whether Maine goes above the other Lewistons."""
        return not self.elsewhere and (self.here or self.reading is not None)


def _la(query: str, lang: str) -> tuple[re.Match, str] | None:
    """The "LA" that means Lewiston-Auburn and the query without it."""
    hits = list(_LA.finditer(query))
    if len(hits) != 1:
        return None
    hit = hits[0]
    before, after = query[: hit.start()], query[hit.end() :]
    rest = " ".join((before + " " + after).split())
    ours = bool(_OURS.search(query))
    if before.rstrip().endswith(",") or (_other_la(rest) and not ours) or elsewhere(rest):
        return None  # "Lafayette, LA" is Louisiana
    if after.strip():
        # "library in la hours" asks for "library hours".
        rest = " ".join((re.sub(r"\s+(?:in|near|at|around)\s*$", "", before, flags=re.IGNORECASE) + " " + after).split())
    left, _ = cover(fold(before))
    right, _ = cover(fold(after))
    if left and left[-1] is None:
        return None  # "Lake Charles LA news"
    typed = hit.group(0)
    shouted = len(rest) > 1 and query == query.upper() and query != query.lower()
    if hit.group("marked") or (typed == "LA" and not shouted):
        # Upper case beside lower case text is a name.
        if not fold(rest) or _first_intent([*left, *right]) is not None or _HERE.search(rest) or typed == "L/A":
            return hit, rest
        return None
    if lang in ARTICLE_LANGS:
        return None
    if right and right[0] is None and fold(after).split()[0] not in _AFTER_LA:
        return None  # "events in la paz"
    beside = [p for p in (left[-1] if left else None, right[0] if right else None) if p is not None]
    # "events in la": the word "in" stands between.
    beside += [p for p in left if p is not None and p.intent and left[-1].words in (("in",), ("near",))]
    for phrase in beside:
        if phrase.intent and (phrase.langs == {"en"} or phrase.words in _NO_ARTICLE):
            return hit, rest
    return None


def _without_near(text: str) -> str:
    """The typed text without "near me" in any of the six languages."""
    return " ".join(_NEAR.sub(" ", text).split()) or text


def _days_kept(words: list[str]) -> list[str]:
    """The words of ``words`` that say when, in their order."""
    days = local_index.day_names(words)
    return [word for at, word in enumerate(words) if word in days and word not in words[:at]]


def _past(words: list[str], found: list[_Phrase | None], ours: bool, now: dt.datetime | None) -> bool:
    """Whether a query for events names a date in the past, or a February 29
    that the year does not have. ``ours`` says that
    it names this place: then a date with no year is the next one to come."""
    events = not local_index.EVENT_WORDS.isdisjoint(words)
    if not (
        events
        or not local_index.DATED_WORDS.isdisjoint(words)
        or any(p is not None and p.intent == "events" for p in found)
    ):
        return False
    now = now or dt.datetime.now(when.UTC)
    if local_index.no_such_day(words, now):
        return True
    today = when.to_local(now).date()
    return day_words.over(words, today) or (events and not ours and day_words.remembered(words))


def read(
    query: str, lang: str = "all", anywhere: bool = False, plain: bool = False, now: dt.datetime | None = None
) -> Place:
    """Read one query.

    ``lang``     the search language, such as ``fr-CA`` or ``all``.
    ``anywhere`` the visitor chose to search everywhere.
    ``plain``    the query picks its own engine or category with a bang.
    ``now``      the time that says which dates are past, by default the clock.
    """
    query = " ".join(query.split())
    base = (lang or "all").replace("_", "-").split("-")[0].lower()
    away = elsewhere(query) or (
        bool(_LA.search(query)) and not _OURS.search(query) and _other_la(_LA.sub(" ", query))
    )
    here = bool(_HERE.search(query))
    asis = Place(query, query, query, base, elsewhere=away, here=here, block=not plain)
    if anywhere or plain or not query or len(query) > MAX_CHARS or _OPERATOR.search(query):
        return asis

    la = _la(query, base)
    text = la[1] if la else query
    # Slips in "events", "weekend" and the like are read, and sent as typed.
    # So are the words for a day in the other languages.
    typed_words = fold(text).split()
    in_english = day_words.english(typed_words)
    words = local_index.put_right(in_english)
    found, _ = cover(" ".join(words))
    ours = here or la is not None or bool(_NEAR.search(query)) or not _OURS_WORDS.isdisjoint(words)
    if _past(words, found, ours, now):
        return dataclasses.replace(asis, block=False)
    first = _first_intent(found)
    if first is not None and first.intent == "events" and None in found:
        # "events monday", "events january 4" and "events next weekend". A
        # weekday or a date counts only beside an intent that has days.
        days = local_index.day_names(words)
        found, _ = cover(" ".join(word for word in words if word not in days))
        first = _first_intent(found) or first
    whole = bool(found) and None not in found and first is not None
    if first is None or not (whole or la):
        if la is None:
            return asis
        # "LA" alone, or "LA Maine".
        rest = _MAINE_WORD.sub("", text).strip()
        return dataclasses.replace(
            asis,
            web_query=f"{rest} {WEB_PLACE_LA}".strip(),
            local_query=rest or PLACE,
            local_lang=base if rest else "en",
            reading="la",
            other_query=_angeles(query, la[0]),
        )
    if la is None and away:
        return asis

    intent = INTENTS[first.intent]
    typed = _without_near(text)
    if la:
        # "events in LA" leaves "events in".
        typed = re.sub(r"\s+(?:in|near|at|around)$", "", typed, flags=re.IGNORECASE)
    local_query, local_lang = typed, base
    other_days = intent["id"] == "events" and in_english != typed_words
    if whole and ("en" not in first.langs or other_days):
        # The sources are in English. Ask them with the English words, the
        # days of a search for events included.
        kept = _days_kept(words) if intent["id"] == "events" else []
        local_query, local_lang = " ".join([intent["canonical"], *kept]), "en"
    if la:
        web = " ".join(f"{_MAINE_WORD.sub('', typed)} {WEB_PLACE_LA}".split())
        reading, other = "la", _angeles(query, la[0])
    elif here:
        web, reading, other = query, None, ""
    else:
        web, reading, other = f"{typed} {WEB_PLACE}", "intent", query
    return Place(
        query=query,
        web_query=web,
        local_query=local_query,
        local_lang=local_lang,
        intent=intent["id"],
        kinds=tuple(intent["kinds"]),
        whole_kind=bool(intent["whole_kind"]) and whole,
        reading=reading,
        other_query=other,
        here=here,
    )


def _angeles(query: str, hit: re.Match) -> str:
    return " ".join(f"{query[: hit.start()]} Los Angeles {query[hit.end():]}".split())


# --- the other Lewistons -----------------------------------------------------

# "Lewiston, ID", "Lewiston (New York)" and the names only those towns have.
_OTHER_LEWISTON = re.compile(
    r"\blewiston[\s,(/-]+(?:id|idaho|ny|n\.y\.?|new york)\b"
    r"|\blewiston[\s-]*clarkston\b|\bclarkston\b|\bnez perce\b|\blewis[\s-]+clark (?:valley|state)\b"
    r"|\blewiston\s+(?:morning\s+)?tribune\b|\blewiston[\s-]+porter\b|\blewiston[\s-]+queenston\b"
    r"|\blewiston\s+(?:orchards|roundup)\b|\bniagara\b|\bporter cup\b",
    re.IGNORECASE,
)
_OTHER_HOSTS = ("lmtribune.com", "cityoflewiston.org", "lcsc.edu", "lew-port.com")
_LEWISTON = re.compile(r"lewiston", re.IGNORECASE)
_MAINE = re.compile(r"\bmaine\b|\b(?:lewiston|auburn)[\s,(/-]+me\b|\blewiston[\s-]+auburn\b", re.IGNORECASE)
_MAINE_HOSTS = ("lewistonmaine.gov", "auburnmaine.gov", "greatfallstoolbus.org", "sunjournal.com", "lametrochamber.com")


def _field(result: t.Any, name: str) -> str:
    value = result.get(name) if isinstance(result, dict) else getattr(result, name, "")
    return value if isinstance(value, str) else ""


def _host(url: str) -> str:
    hit = re.match(r"https?://([^/:?#]+)", url, re.IGNORECASE)
    return hit.group(1).lower() if hit else ""


def _on(host: str, names: t.Iterable[str]) -> bool:
    return any(host == n or host.endswith("." + n) for n in names)


def which(result: t.Any) -> str | None:
    """``maine``, ``other`` for Lewiston in Idaho or New York, or None."""
    url = _field(result, "url")
    host = _host(url)
    text = f"{_field(result, 'title')} {_field(result, 'content')} {url}"
    if _on(host, _MAINE_HOSTS) or _MAINE.search(text):
        return "maine"
    if _on(host, _OTHER_HOSTS) or (_LEWISTON.search(text) and _OTHER_LEWISTON.search(text)):
        return "other"
    return None


def order(results: t.Sequence[t.Any], place: Place | None) -> list[t.Any]:
    """A new list with the other Lewistons below the last Maine result. Every
    other result keeps its place. The input, which the cache may hold, is not
    changed."""
    results = list(results)
    if place is None or not place.orders:
        return results
    marks = [which(r) for r in results]
    if "maine" not in marks or "other" not in marks:
        return results
    last = max(i for i, m in enumerate(marks) if m == "maine")
    head = [r for r, m in zip(results[: last + 1], marks) if m != "other"]
    moved = [r for r, m in zip(results[: last + 1], marks) if m == "other"]
    return head + moved + results[last + 1 :]
