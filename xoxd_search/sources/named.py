# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether a search holds the whole name of a tool and asks for that tool:
"need a cordless drill tomorrow", "knee pads for gardening".

A name is often a part of something else: "sewing machine repair", "slow cooker
recipes", "level 2 charger". A list of those never ends, so the list here is the
other way round. Every word beside the name must be known:

- a word of asking, of time or of this place, on either side of the name,
- after "for", a word of ``_PURPOSE`` or what the kind is used for (``Kind.uses``
  and ``Kind.beside`` in ``jobs.py``),
- after "to" or "for", a whole job of that tool: "a hand saw to cut plywood".

One word that nobody listed closes it. So a purpose that is not listed shows
nothing, and a wrong tool is rare. A name of one word is more often something
else. It must come right after a word of asking: "borrow a jigsaw on friday".

Nothing here opens for a person in trouble or a search of ``unsafe.py``. It reads
English only. ``jobs.py`` calls it, and its words are not in the stored copy.
"""

from __future__ import annotations

import dataclasses
import re
import typing as t

from .. import match
from .trouble import in_trouble
from .unsafe import unsafe


def words_of(name: str) -> list[str]:
    """The words of a name without its brackets: "Cordless Drill (18v)"."""
    words = match.tokenize(re.sub(r"\([^)]*\)", " ", name)) or match.tokenize(name)
    return [word for word in words if word not in match.JOINING_WORDS]


def _words(text: str) -> frozenset[str]:
    return frozenset(match.tokenize(text))


_BORROW = _words("borrow borrowing lend lending loan loaning")
_NEED = _words("need needing")
_SMALL = _words("a an the my your our some any of me us to")
_ASK = _BORROW | _NEED | _SMALL | _words(
    "want how i im id we you u is are be do does can could would will may there it this that please pls plz"
    " d m ll ve s like love hoping trying looking look find get have has where who someone somebody anyone anybody"
    " rent renting rental free available tool toolbus library bus from at in on and for hi hello hey thanks thank"
    " near nearby nearest here local locally around close by lewiston auburn maine area"
)
_TIME = _words(
    "today tomorrow tonight weekend week month day hour morning afternoon evening night monday tuesday wednesday thursday"
    " friday saturday sunday mon tue tues wed thu thur thurs fri sat sun next until till before after during through soon asap"
    " now later just quick quickly few couple whole all"
)
_BESIDE = _ASK | _TIME
# After "for" alone: "sewing machine project" asks for a pattern.
_PURPOSE = _words(
    "project home house garage yard basement apartment trip friend neighbor small quick big little"
)
# "until 5", "two days". Any other number is part of a name or a size. A tent
# is for so many people.
_NUMBERS = _words("two three four five six")
_NUMBER_AFTER = _words("until till by before after next")
_NUMBER_BEFORE = _words("day night hour week")
_PEOPLE = _words("people person family")
# A tent for right now may be for somebody with no place to sleep.
_AT_ONCE = _words("today tonight now asap")
# In the table for the block, and as often an event.
_EVENTS = frozenset({("karaoke", "party")})
# A question about a tool is no search for one.
_QUESTION = _words("how what which why when")
# Of one word and hardly ever anything else. "snowshoe" is a hare and a resort.
_CLEAR = _words("sawzall sawsall rotosaw handsaw crockpot kneepads rucksack stepladder snowshoes")


def _same(word: str, token: str) -> bool:
    """A word of a name as typed, with a slip that is no other word."""
    if word == token:
        return True
    short = token.startswith(word) and len(token) > len(word) + 1
    return len(token) >= 5 and not short and match.is_sure(word, token, match.token_match(word, token))


def _asked_for(before: tuple[str, ...], verbs: frozenset[str]) -> bool:
    """Whether the last word before the name, small ones aside, is of ``verbs``."""
    return next((word in verbs for word in reversed(before) if word not in _SMALL), False)


def _known(said: tuple[str, ...], uses: frozenset[str], linked: bool) -> bool:
    """Whether every word of one side of the name is known. ``linked`` says that
    it is the side after the name, where "for" may bring a purpose."""
    purpose = False
    for at, word in enumerate(said):
        if word.isdigit() or word in _NUMBERS:
            last, following = said[at - 1] if at else "", said[at + 1] if at + 1 < len(said) else ""
            people = last == "for" and not _PEOPLE.isdisjoint(uses) and (word in _NUMBERS or len(word) == 1)
            if not (last in _NUMBER_AFTER or following in _NUMBER_BEFORE or people):
                return False
        elif word not in _BESIDE and not (purpose and word in _PURPOSE | uses):
            return False
        purpose = purpose or (linked and word == "for")
    return True


def _said(query: str) -> tuple[str, ...]:
    """The words of a search that may hold a name, or none."""
    if in_trouble(query) or unsafe(query):
        return ()
    said = tuple(match.tokenize(query))
    if not _QUESTION.isdisjoint(said) and _BORROW.isdisjoint(said):
        return ()
    if "snowshoe" in said and "snowshoes" not in match.normalize(query).split():
        return ()
    return said


def _no_tent(name: tuple[str, ...], said: tuple[str, ...]) -> bool:
    return "tent" in name and not _AT_ONCE.isdisjoint(said)


@dataclasses.dataclass(frozen=True)
class Around:
    """The words that may stand beside the names of one kind of tool."""

    uses: frozenset[str]
    # Before the name too: "kayak dry bag".
    beside: frozenset[str]
    # Whether some words are a whole job of the tool.
    job: t.Callable[[str], bool]


class Query:
    """One search, read once for the whole list of tools. Nothing of it is kept
    after that."""

    def __init__(self, query: str):
        self._words = _said(query)
        self._slips: dict[str, frozenset[int]] = {}

    def _at(self, token: str) -> frozenset[int]:
        if token not in self._slips:
            self._slips[token] = frozenset(at for at, word in enumerate(self._words) if _same(word, token))
        return self._slips[token]

    def _spot(self, name: tuple[str, ...]) -> int | None:
        if not name or not self._words:
            return None
        starts = self._at(name[0])
        for step, token in enumerate(name[1:], start=1):
            if not starts:
                return None
            starts = frozenset(at for at in starts if at + step in self._at(token))
        return min(starts, default=None)

    def asks_for(self, name: tuple[str, ...], around: Around) -> bool:
        """Whether it asks for the tool called ``name``."""
        at = self._spot(name)
        if at is None or name in _EVENTS or _no_tent(name, self._words):
            return False
        if len(name) == 1 and name[0] not in _CLEAR and not _asked_for(self._words[:at], _BORROW | _NEED):
            return False
        return _fits(self._words[:at], self._words[at + len(name) :], around)

    def asks_to_borrow(self, word: str, needs: bool, around: Around) -> bool:
        """The same for the one word that people say for a kind: "borrow a drill
        on friday". ``needs`` says that "need a" is enough: "need a router" may be
        about the internet."""
        at = self._spot((word,))
        if at is None or _no_tent((word,), self._words):
            return False
        verbs = _BORROW | _NEED if needs else _BORROW
        return _asked_for(self._words[:at], verbs) and _fits(self._words[:at], self._words[at + 1 :], around)


def _fits(before: tuple[str, ...], after: tuple[str, ...], around: Around) -> bool:
    if not _known(tuple(word for word in before if word not in around.beside), frozenset(), False):
        return False
    if _known(after, around.uses | around.beside, True):
        return True
    for at, word in enumerate(after):
        if word in ("to", "for") and _known(after[:at], frozenset(), False):
            # The time may stand after the job: "to cut plywood tomorrow".
            if around.job(" ".join(w for w in after[at + 1 :] if w not in _TIME)):
                return True
    return False
