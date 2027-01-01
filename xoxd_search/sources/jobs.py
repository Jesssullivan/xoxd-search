# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jobs a tool does, so "cut plywood" finds the saw.

Most listed tools have no description, so their name is all a search can
match. These words are this repository's, not the Tool Bus's. They are matched
and never shown. A word here must be one a person types for the job itself: a
general word such as "find" or "table" would pull the tool into other searches.
"""

from __future__ import annotations

import re

JOBS: tuple[tuple[str, str], ...] = (
    (r"saw\b|sawzall", "cut cutting wood plywood board lumber"),
    (r"sawzall", "demolition pipe branch prune"),
    (r"rotosaw", "drywall tile opening"),
    (r"jigsaw", "curve shape"),
    (r"\bdrill\b", "hole screw bolt shelf mount anchor"),
    (r"\bsander\b", "sand sanding smooth wood refinish furniture"),
    (r"\brouter\b", "edge groove laminate wood"),
    (r"\blevel\b", "hang straight shelf picture tile"),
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


def terms(name: str) -> str:
    """The job words of a tool, each once."""
    low = name.casefold()
    found = " ".join(words for pattern, words in JOBS if re.search(pattern, low))
    return " ".join(dict.fromkeys(found.split()))
