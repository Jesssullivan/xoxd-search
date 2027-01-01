# SPDX-License-Identifier: AGPL-3.0-or-later
"""Places in town that have no feed yet: a name and a link (TIN-8889).

:func:`link_items` is a provider of ``xoxd_search/local.py``. It reads no page
and waits on nothing. The LA Metro Chamber's calendar refuses scripted
readers, so until the Chamber gives a feed, a search for it gets its own home
page. Only the name and the address are kept here. Both were read on the page
itself on January 1, 2027.
"""

from __future__ import annotations

from . import match
from .local import LocalItem

CHAMBER = LocalItem(
    "la-metro-chamber", "business", "LA Metropolitan Chamber of Commerce", "https://lametrochamber.com/", score=0.9
)

# What may stand beside "chamber" when it is this one. "boston chamber of
# commerce", "chamber music" and "torture chamber" hold another word.
_BESIDE = frozenset(
    match.singular(w)
    for w in "commerce metro metropolitan event member membership business local near nearby here downtown me city".split()
    + "l a la lewiston auburn maine".split()
)


def _is(word: str, name: str) -> bool:
    return word == name or (len(word) >= 6 and word[0] == name[0] and match.edit_distance(word, name, 1) <= 1)


def link_items(query: str, lang: str, limit: int, deadline_s: float) -> list[LocalItem]:  # pylint: disable=unused-argument
    words = match.query_tokens(query)
    rest = [word for word in words if not _is(word, "chamber")]
    asked = len(rest) < len(words) and all(w in _BESIDE or _is(w, "commerce") for w in rest)
    return [CHAMBER][:limit] if asked else []
