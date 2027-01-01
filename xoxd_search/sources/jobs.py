# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jobs a tool does, so "cut plywood" finds the saw.

Most listed tools have no description, so their name is all a search can
match. These words are this repository's, not the Tool Bus's. They are matched
and never shown. A word here must be one a person types for the job itself: a
general word such as "find" or "table" would pull the tool into other searches.
"""

from __future__ import annotations

import re

from .. import match

JOBS: tuple[tuple[str, str], ...] = (
    (r"saw\b|sawzall", "cut cutting wood plywood board lumber"),
    (r"sawzall", "demolition pipe branch prune"),
    (r"rotosaw", "drywall tile opening"),
    (r"jigsaw", "curve shape"),
    (r"\bdrill\b", "hole screw bolt shelf mount anchor wall"),
    (r"\bsander\b", "sand sanding smooth wood refinish furniture floor table deck"),
    (r"\brouter\b", "edge groove laminate wood"),
    (r"\blevel\b", "hang straight shelf picture tile wall"),
    (r"\bsquare\b", "measure mark angle framing"),
    (r"\bpex\b", "pipe plumbing water line"),
    (r"\bsewing\b", "sew hem mend clothes curtain fabric"),
    (r"\bcanning\b", "preserve jam pickle jar"),
    (r"\bcrock ?pot\b|slow cooker", "slow cook cooker soup stew potluck"),
    (r"\btent\b", "camping campsite sleep outdoors"),
    (r"\bbackpack\b|carrier pack", "hike hiking trail"),
    (r"\bsnowshoes?\b", "winter hike snow trail"),
    (r"\bdry bag\b", "kayak canoe paddle"),
    (r"\bknee pads?\b", "kneel flooring tile"),
    (r"\bmetal detector\b", "coin ring buried treasure"),
    (r"\bkaraoke\b", "sing singing party"),
    (r"\bladder\b", "gutter roof reach ceiling"),
)


# A search is about a job when it starts with one of these, after words such as
# "how to", and every other word is a job word of the same tool: "cut plywood"
# and not "cut hair", "cutting board" or "drill sergeant".
VERBS = frozenset("cut sand hang mount sew hem mend refinish drill screw anchor prune".split())
_AROUND = frozenset(
    "how to do i we you need want what which something anything tool tools for a an the my our some with of in on is"
    " best way use used can from and help me near borrow lewiston auburn maine".split()
)


def asked(query: str) -> frozenset[str]:
    """The words of the job ``query`` is about, or none when it is not."""
    words = [word for word in match.tokenize(query) if word not in _AROUND]
    return frozenset(words) if len(set(words)) > 1 and words[0] in VERBS else frozenset()


def does(name: str, job: frozenset[str]) -> bool:
    """Whether the tool ``name`` is for the whole job that :func:`asked` read."""
    return bool(job) and job <= set(match.tokenize(terms(name)))


def terms(name: str) -> str:
    """The job words of a tool, each once."""
    low = name.casefold()
    found = " ".join(words for pattern, words in JOBS if re.search(pattern, low))
    return " ".join(dict.fromkeys(found.split()))
