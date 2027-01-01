# SPDX-License-Identifier: AGPL-3.0-or-later
"""Typo-tolerant matching over a short list held in memory (TIN-8889).

A port of the one tool matcher of the Tool Bus members site,
``src/lib/tools/search.ts`` in ``Great-Falls-Tool-Bus/greatfallstoolbus.org``,
so a word finds the same tool here as there. ``tests/test_toolbus.py`` runs
that file's table of queries against this one.

- Text is NFKD, without accents, lower case, and cut into words of letters
  and digits. A word loses a simple English plural.
- A query word scores against each distinct word of the list: the same word
  1, the start of it 0.8, a part of it 0.6 from three letters, one edit 0.5
  from four letters, two edits 0.35 from eight, one edit against the start of
  a longer word 0.4. Two swapped neighbours are one edit.
- The score is multiplied by the weight of the best field that holds the word.
- Joining words such as "and" are never in the index, so "land" is no slip of
  the "and" in a label.
- An item must match every query word but one. A name that holds the whole
  query gains a bonus.
- Order: score, then name, then id.

It differs in three ways. :class:`Hit` also says how each query word matched,
so a caller can tell a sure match from a loose one. Joining words are left out
of the index as well as the query. A search can be given a time to stop at. It
has no exact keys: the public feed carries no tool number.

It imports nothing from ``searx`` and reads no network.
"""

from __future__ import annotations

import dataclasses
import re
import time
import typing as t
import unicodedata

QUERY_MAX = 80
TOKENS_MAX = 12
TOKEN_MAX = 32

NAME = 4.0
CATEGORY = 2.0
DESCRIPTION = 1.0

EXACT = 1.0
PREFIX = 0.8
SUBSTRING = 0.6
FUZZY_ONE = 0.5
FUZZY_TWO = 0.35
FUZZY_PREFIX = 0.4
NAME_PHRASE_BONUS = 2.0
NAME_EXACT_BONUS = 3.0

JOINING_WORDS = frozenset("a an and or the of for to with in on my".split())
# Everyday words one slip or a few letters from the word for a tool: "dill"
# and "drill", "wench" and "wrench". Names one slip from a word of this area
# are here too. They are never a sure match of another word.
REAL_WORDS = frozenset(
    (
        "bower clam clap cord croc defector dill hater heather plan plane planet planner route sand sandier sandler"
        " saner saunder slander snow stander swing wench"
        # Towns in Montana and Pennsylvania, and the singer.
        " lewistown weeknd"
    ).split()
)

_ASCII = re.compile(r"[a-z]+")
_ES = re.compile(r"(?:ches|shes|sses|xes|zes)$")


def normalize(text: str) -> str:
    """Case, accents and punctuation folded away, one space between words."""
    marks_off = (c for c in unicodedata.normalize("NFKD", text) if not unicodedata.category(c).startswith("M"))
    lowered = "".join(marks_off).lower()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LN" else " " for c in lowered).split())


def singular(token: str) -> str:
    """A simple English plural to its singular. Short words and "-ss" words stay."""
    if len(token) <= 3 or not _ASCII.fullmatch(token):
        return token
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if _ES.search(token):
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    return [singular(word[:TOKEN_MAX]) for word in normalize(text).split()]


def cap_query(raw: str) -> str:
    return raw.strip()[:QUERY_MAX].strip()


def query_tokens(raw: str) -> list[str]:
    """The query's words, each once. Joining words go when others remain."""
    tokens = list(dict.fromkeys(tokenize(cap_query(raw))))
    content = [token for token in tokens if token not in JOINING_WORDS]
    return (content or tokens)[:TOKENS_MAX]


def edit_distance(a: str, b: str, most: int) -> int:
    """Optimal string alignment distance, or ``most + 1`` once it must exceed
    ``most``."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        row = [i]
        for j in range(1, len(b) + 1):
            value = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                value = min(value, before[j - 2] + 1)
            row.append(value)
        if min(row) > most:
            return most + 1
        before, prev = prev, row
    return prev[-1]


def _one_edit(a: str, b: str) -> bool:
    """``edit_distance(a, b, 1) <= 1`` without the table. Most pairs of words
    fail it after one or two comparisons."""
    if abs(len(a) - len(b)) > 1:
        return False
    at = 0
    for x, y in zip(a, b):
        if x != y:
            break
        at += 1
    rest_a, rest_b = a[at:], b[at:]
    if len(a) != len(b):
        return rest_a[1:] == rest_b if len(a) > len(b) else rest_a == rest_b[1:]
    return rest_a[1:] == rest_b[1:] or (rest_a[:2] == rest_b[1::-1] and rest_a[2:] == rest_b[2:])


def _two_edits(a: str, b: str) -> bool:
    """``edit_distance(a, b, 2) <= 2``. One edit takes out at most one letter
    and brings in at most one, which settles most pairs without the table."""
    if abs(len(a) - len(b)) > 2:
        return False
    in_a, in_b = set(a), set(b)
    return len(in_a - in_b) <= 2 and len(in_b - in_a) <= 2 and edit_distance(a, b, 2) <= 2


def token_match(query: str, token: str) -> float:
    """How well one query word matches one word of the list, 0 to 1."""
    if query == token:
        return EXACT
    size = len(query)
    if token.startswith(query):
        return PREFIX
    if size < 3:
        return 0.0
    if query in token:
        return SUBSTRING
    if size < 4:
        return 0.0
    if _one_edit(query, token):
        return FUZZY_ONE
    if size >= 8 and _two_edits(query, token):
        return FUZZY_TWO
    if len(token) > size and _one_edit(query, token[:size]):
        return FUZZY_PREFIX
    return 0.0


def is_sure(query: str, token: str, quality: float) -> bool:
    """True when the match is unlikely to be another real word. "dril" is sure
    of "drill". Not sure are "test" of "tent", one letter for another in a
    short word, "slaw" of "saw", a letter more or less in a very short one,
    "scanning" of "canning", another first letter, and "director" of
    "detector", two edits in fewer than ten letters."""
    if quality == EXACT:
        return True
    if query in REAL_WORDS:
        return False
    if quality == PREFIX:
        return len(query) >= 4
    if sorted(query) == sorted(token):
        return quality == FUZZY_ONE
    if query[0] != token[0]:
        return False
    if quality == FUZZY_TWO:
        return len(query) >= 10
    if quality == FUZZY_ONE:
        return len(query) >= 7 or (len(query) != len(token) and len(token) >= 5)
    return False


@dataclasses.dataclass(frozen=True)
class Match:
    """The best match of one query word in one item."""

    score: float
    # A sure match in any field, and in a field of weight ``NAME``.
    sure: bool
    sure_name: bool


T = t.TypeVar("T")


@dataclasses.dataclass(frozen=True)
class Hit(t.Generic[T]):
    item: T
    score: float
    # One per query word, in order. None: the word did not match.
    matches: tuple[Match | None, ...]


@dataclasses.dataclass(frozen=True)
class Entry(t.Generic[T]):
    """One item as the index reads it."""

    item: T
    id: str
    name: str
    # (text, weight) pairs.
    fields: tuple[tuple[str, float], ...]


class Index(t.Generic[T]):
    """Built once per list and read by every query. Never changed after."""

    def __init__(self, entries: t.Iterable[Entry[T]]):
        self.entries = tuple(entries)
        self._names = [normalize(e.name) for e in self.entries]
        self._postings: dict[str, list[tuple[int, float]]] = {}
        for doc, entry in enumerate(self.entries):
            best: dict[str, float] = {}
            for text, weight in entry.fields:
                for token in tokenize(text):
                    if token not in JOINING_WORDS:
                        best[token] = max(best.get(token, 0.0), weight)
            for token, weight in best.items():
                self._postings.setdefault(token, []).append((doc, weight))
        # Words of names first, so a search that runs out of time has read them.
        heaviest = {token: max(weight for _, weight in docs) for token, docs in self._postings.items()}
        self._postings = dict(sorted(self._postings.items(), key=lambda kv: -heaviest[kv[0]]))

    def __len__(self) -> int:
        return len(self.entries)

    def __contains__(self, token: str) -> bool:
        return token in self._postings

    def search(self, raw: str, tokens: list[str] | None = None, until: float | None = None) -> list[Hit[T]]:
        """Best first. ``tokens`` replaces the words of ``raw`` when the caller
        dropped some. At ``until``, a time of ``time.monotonic``, it stops
        reading words and ranks what it has."""
        words = query_tokens(raw) if tokens is None else tokens[:TOKENS_MAX]
        if not words:
            return []
        found: dict[int, list[Match | None]] = {}
        for token, docs in self._postings.items():
            if until is not None and time.monotonic() >= until:
                break
            for at, word in enumerate(words):
                quality = token_match(word, token)
                if not quality:
                    continue
                sure = is_sure(word, token, quality)
                for doc, weight in docs:
                    row = found.setdefault(doc, [None] * len(words))
                    had = row[at] or Match(0.0, False, False)
                    row[at] = Match(
                        max(had.score, quality * weight),
                        had.sure or sure,
                        had.sure_name or (sure and weight >= NAME),
                    )
        phrase = normalize(cap_query(raw)) if tokens is None else " ".join(words)
        needed = max(1, len(words) - 1)
        hits = []
        for doc, row in found.items():
            if sum(m is not None for m in row) < needed:
                continue
            score = sum(m.score for m in row if m)
            if phrase == self._names[doc]:
                score += NAME_EXACT_BONUS
            elif phrase in self._names[doc]:
                score += NAME_PHRASE_BONUS
            hits.append((-score, self._names[doc], self.entries[doc].id, doc, tuple(row)))
        hits.sort(key=lambda h: h[:3])
        return [Hit(self.entries[doc].item, -score, row) for score, _, _, doc, row in hits]
