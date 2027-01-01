# SPDX-License-Identifier: AGPL-3.0-or-later
"""One lookup over what this service knows about Lewiston-Auburn (TIN-8889).

:func:`lookup` is the one interface. Its providers are the names in
``PROVIDERS``. The first, :func:`memory_items`, answers from memory: the tools
and notices of the Great Falls Tool Bus (``toolbus.py``) and the pages of its
public site (``gftb.py``). A provider with a store of its own lives in its own
file and adds one line to ``PROVIDERS``.

A provider is ``f(query, lang, limit, deadline_s) -> list[LocalItem]``. It
returns within ``deadline_s`` seconds: ``lookup`` runs providers in turn on
the caller's thread and cannot cut one short. One that raises gives nothing
and never stops the others.

``score`` runs from 0 to 1 and means the same for every provider. At
``STRONG`` or above, the item answers the query itself. Below it the item only
shares words with the query, and a general search should not lead with it.

Nothing here logs or stores a query. It imports nothing from ``searx``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import functools
import importlib
import logging
import re
import time
import typing as t

from . import gftb, match, toolbus

log = logging.getLogger("xoxd_search.local")
log.setLevel(logging.INFO)

Kind = t.Literal["tool", "event", "business", "news", "page", "notice"]

STRONG = 0.6
MAX_QUERY_CHARS = 200
MAX_LIMIT = 50


@dataclasses.dataclass(frozen=True)
class LocalItem:
    """One result. Every text is plain text, never markup."""

    # Who published it: "toolbus" here.
    source: str
    kind: Kind
    title: str
    url: str
    snippet: str = ""
    place: str | None = None
    # With a time zone, or None.
    starts_at: dt.datetime | None = None
    ends_at: dt.datetime | None = None
    score: float = 0.0


@dataclasses.dataclass(frozen=True)
class LocalAnswer:
    """``items`` best first. ``strong``: at least one is at ``STRONG`` or above."""

    items: list[LocalItem] = dataclasses.field(default_factory=list)
    strong: bool = False


Provider = t.Callable[[str, str, int, float], list[LocalItem]]

# "module:function" names, asked in this order. Each loads at the first lookup.
PROVIDERS: list[str] = [
    "xoxd_search.local:memory_items",
    "xoxd_search.local_index:stored_items",
]


@functools.cache
def _load(name: str) -> Provider:
    module, _, attr = name.partition(":")
    return getattr(importlib.import_module(module), attr)


def start() -> None:
    """Start the refresh threads of the in-memory provider, once a process."""
    gftb.INDEX.start()
    toolbus.FEEDS.start()


def lookup(query: str, lang: str = "en", limit: int = 5, deadline_s: float = 0.2) -> LocalAnswer:
    """What the providers know about ``query``, each address once, best first.
    It never raises. A provider whose turn comes after the deadline is not
    asked. ``lang`` is the visitor's language tag, a hint for a provider."""
    text = " ".join((query or "").split())[:MAX_QUERY_CHARS]
    limit = min(limit, MAX_LIMIT)
    if not text or limit < 1:
        return LocalAnswer()
    end = time.monotonic() + deadline_s
    best: dict[str, LocalItem] = {}
    for name in PROVIDERS:
        left = end - time.monotonic()
        if left <= 0:
            break
        try:
            for item in _load(name)(text, lang, limit, left):
                if item.url not in best or item.score > best[item.url].score:
                    best[item.url] = item
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("local provider %s gave no answer: %s", name, type(exc).__name__)
    items = sorted(best.values(), key=lambda item: -item.score)[:limit]
    return LocalAnswer(items, any(item.score >= STRONG for item in items))


# --- the in-memory provider ---------------------------------------------------

SOURCE = "toolbus"
CLUB = "Great Falls Tool Bus"


def _stems(text: str) -> frozenset[str]:
    return frozenset(match.singular(word) for word in text.split())


# Words that ask to borrow. They say nothing about which tool.
LENDING = _stems("borrow borrowing borrowed lend lending lender loan loaner loaning rent renting rental tool toolbus")
# Words around the tool's name. Dropped with the joining words of match.py.
FILLER = (
    LENDING
    | match.JOINING_WORDS
    | _stems("i me we you us is are be do does can could would any some there it this that please")
    | _stems("need want get find have use using look looking search where what which who how free")
    | _stems("near nearby nearest here local locally around close by at from library bus")
    | _stems("lewiston auburn maine la great falls")
)
# A slip in one of these, such as "borow", is still that word. The list is
# short: "blender" is one letter from "lender".
_MISSPELT = ("borrow", "borrowing", "library", "lewiston", "auburn", "nearby")
_CLUB_NAMED = re.compile(r"\b(?:tool ?bus|tool library|lending library|gftb)\b")


def _is_slip(token: str, word: str) -> bool:
    return match.edit_distance(token, word, 1) == 1 and match.is_sure(token, word, match.FUZZY_ONE)


def _tool_words(query: str, known: match.Index) -> tuple[list[str], bool, bool]:
    """The words that name a tool, whether the query asks to borrow and
    whether it says "tool". Filler goes, misspelled filler too unless a
    tool carries that word."""
    words, lending, says_tool = [], False, False
    for token in dict.fromkeys(match.tokenize(match.cap_query(query))):
        said = token if token in FILLER else None
        if said is None and len(token) >= 5 and token not in known:
            said = next((w for w in _MISSPELT if _is_slip(token, w)), None)
        if said is None:
            words.append(token)
            continue
        lending = lending or said in LENDING
        says_tool = says_tool or said in ("tool", "toolbus")
    return words, lending, says_tool


def _last_word(name: str) -> str:
    """The word that says what the tool is: "drill" of "Cordless Drill (18v)"."""
    words = match.tokenize(re.sub(r"\([^)]*\)", " ", name)) or match.tokenize(name)
    return words[-1] if words else ""


def _is_strong_tool(hit: match.Hit[toolbus.Tool], words: list[str], lending: bool) -> bool:
    """Every word is a sure match. A query that asks to borrow may match any
    field. Any other must match the name, and one word alone must be the word
    that says what the tool is: "drill" and not "metal"."""
    if lending:
        return all(m is not None and m.sure for m in hit.matches)
    if not all(m is not None and m.sure_name for m in hit.matches):
        return False
    if len(words) > 1:
        return True
    last = _last_word(hit.item.name)
    return match.is_sure(words[0], last, match.token_match(words[0], last))


def _cut(text: str) -> str:
    most = gftb.SNIPPET_CHARS
    return text if len(text) <= most else text[: most - 3].rstrip() + "..."


def _line(*parts: str) -> str:
    return _cut(" ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts if p))


def _tools(query: str, feeds: toolbus.Feeds, now: float) -> list[LocalItem]:
    if not len(feeds.tools):
        return []
    words, lending, says_tool = _tool_words(query, feeds.tools)
    if not words:
        if not lending:
            return []
        # "borrow a tool", "tool library": the whole list answers.
        asked = says_tool and len(match.normalize(query).split()) > 1
        count = len(feeds.tools)
        snippet = f"{count} tool{'' if count == 1 else 's'} on the {CLUB} Tools page."
        return [LocalItem(SOURCE, "tool", "Tools to borrow", toolbus.TOOLS_PAGE, snippet, score=0.75 if asked else 0.55)]
    out = []
    top = 4.0 * len(words) + match.NAME_EXACT_BONUS
    for hit in feeds.tools.search(query, words):
        # With a word left over, a loose match of the rest is chance.
        if None in hit.matches and not any(m and m.sure_name for m in hit.matches):
            continue
        part = min(hit.score / top, 1.0)
        tool = hit.item
        out.append(
            LocalItem(
                SOURCE,
                "tool",
                tool.name,
                tool.url,
                _line(f"Tool to borrow from the {CLUB}", feeds.availability(tool, now), tool.category, tool.description),
                score=0.8 + 0.2 * part if _is_strong_tool(hit, words, lending) else 0.2 + 0.2 * part,
            )
        )
    return out


def _notices(query: str, feeds: toolbus.Feeds, now: float) -> list[LocalItem]:
    """Notices that hold every word of the query. Strong: two words or more,
    each a sure match in the title."""
    words = match.query_tokens(query)
    top = 4.0 * len(words) + match.NAME_EXACT_BONUS
    out = []
    for hit in feeds.notices.search(query, words):
        notice = hit.item
        if None in hit.matches or not all(m.sure for m in hit.matches) or not toolbus.is_current(notice, now):
            continue
        strong = len(words) > 1 and all(m.sure_name for m in hit.matches)
        out.append(
            LocalItem(
                SOURCE,
                "event" if notice.is_event else "notice",
                notice.title,
                notice.url,
                _line(f"{'Event' if notice.is_event else 'Notice'} from the {CLUB}", notice.body),
                notice.place or None,
                notice.starts_at,
                notice.ends_at,
                (0.7 if strong else 0.1) + 0.05 * min(hit.score / top, 1.0),
            )
        )
    return out


def _pages(query: str, index: gftb.Index | None, limit: int) -> list[LocalItem]:
    """Pages of the public site, in that index's own order. Strong only when
    the query names the club: its pages use many everyday words."""
    first = 0.65 if _CLUB_NAMED.search(match.normalize(query)) else 0.5
    return [
        LocalItem(SOURCE, "page", page["title"], page["url"], page["content"], score=first - 0.04 * at / limit)
        for at, page in enumerate(gftb.search(index, query, limit))
        if gftb.refusal(page["url"]) is None
    ]


def club_items(
    query: str, limit: int, index: gftb.Index | None, feeds: toolbus.Feeds, now: float | None = None
) -> list[LocalItem]:
    """Tools, notices and pages that match, best first: sure matches, then
    pages, then tools and notices that share some words."""
    now = time.time() if now is None else now
    found = _tools(query, feeds, now) + _notices(query, feeds, now) + _pages(query, index, limit)
    found = [item for item in found if item.kind == "page" or toolbus.is_public_link(item.url)]
    return sorted(found, key=lambda item: -item.score)[:limit]


def memory_items(query: str, lang: str, limit: int, deadline_s: float) -> list[LocalItem]:
    """The provider over this process's memory. It waits on nothing. The feeds
    and the site are in English, so ``lang`` changes nothing."""
    return club_items(query, limit, gftb.INDEX.index, toolbus.FEEDS.current)
