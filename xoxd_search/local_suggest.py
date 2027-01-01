# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local words of the typeahead (TIN-8889).

``events in lew`` offers "events in Lewiston, Maine" before Lewes and Lewiston,
New York. The list is ``local_seed.json``. It holds places and public services
and never a visitor's query. It imports nothing from ``searx``.
"""

from __future__ import annotations

import datetime as dt
import json
import typing as t
from pathlib import Path

from .local_block import current
from .place import cover, elsewhere, fold

Lookup = t.Callable[[str, str, int, float], t.Any]

SEED = json.loads(Path(__file__).with_name("local_seed.json").read_text(encoding="utf-8"))
_SEEDS = [(fold(text), text) for texts in SEED["seeds"].values() for text in texts]

MIN_CHARS = 3
MAX_SEEDS = 3
MAX_TITLES = 2
TITLE_MAX = 60
# News headlines and notices are not searches.
TITLE_KINDS = frozenset({"tool", "event", "business", "page"})

TOWNS = {"lewiston": "Lewiston, Maine", "auburn": "Auburn, Maine"}
# Words after which a town name is being typed.
_BEFORE_TOWN = frozenset("in near around at downtown en à em a ee ku في".split())


def near_word(typed: str, word: str) -> bool:
    """Whether ``typed`` starts ``word`` with at most one slip: a letter
    wrong, missing, added or swapped with the next. Five letters or more."""
    if word.startswith(typed):
        return True
    if len(typed) < 5 or typed[0] != word[0]:
        return False
    for size in (len(typed) - 1, len(typed), len(typed) + 1):
        if size <= len(word) and _one_slip(typed, word[:size]):
            return True
    return False


def _one_slip(a: str, b: str) -> bool:
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    x, y = a[at:], b[at:]
    if len(x) == len(y):
        return x[1:] == y[1:] or (len(x) > 1 and x[:2] == y[1::-1] and x[2:] == y[2:])
    return x[1:] == y or x == y[1:]


def _completed(text: str) -> list[str]:
    """The typed text with its last word completed to a town here."""
    words = text.split()
    last = fold(words[-1]) if words else ""
    if len(last) < MIN_CHARS or " " in last:
        return []
    head = words[:-1]
    if head:
        found, _ = cover(fold(" ".join(head)))
        ends_here = bool(found) and found[-1] is not None and found[-1].intent is not None
        if fold(head[-1]) not in _BEFORE_TOWN and not ends_here:
            return []  # "jerry lew" is a name
    return [" ".join([*head, full]) for town, full in TOWNS.items() if near_word(last, town)]


def seeds(text: str) -> list[str]:
    """Up to ``MAX_SEEDS`` local searches for the typed text."""
    typed = fold(text)
    if len(typed) < MIN_CHARS or elsewhere(text):
        return []
    out = _completed(text)
    for folded, seed in _SEEDS:
        if folded.startswith(typed) and seed not in out:
            out.append(seed)
    return out[:MAX_SEEDS]


def titles(
    find: Lookup, text: str, lang: str, seconds: float, kept_s: float = 0.0, now: dt.datetime | None = None
) -> list[str]:
    """Titles of local items that hold every typed word, the last one as the
    start of a word. Raises what the source raises: the caller drops it.

    The caller may keep the list for ``kept_s`` seconds. An event that is over
    by then is left out."""
    typed = fold(text).split()
    if len("".join(typed)) < MIN_CHARS or elsewhere(text):
        return []
    answer = find(text, (lang or "all").split("-")[0], 8, seconds)
    until = (now or dt.datetime.now(dt.timezone.utc)) + dt.timedelta(seconds=kept_s)
    out: list[str] = []
    for item in getattr(answer, "items", ()) or ():
        title = " ".join(str(getattr(item, "title", "") or "").split())
        words = fold(title).split()
        if getattr(item, "kind", None) not in TITLE_KINDS or not title or len(title) > TITLE_MAX or title in out:
            continue
        if item.kind == "event" and not current(item, until):
            continue
        if all(w in words for w in typed[:-1]) and any(w.startswith(typed[-1]) for w in words):
            out.append(title)
    return out[:MAX_TITLES]
