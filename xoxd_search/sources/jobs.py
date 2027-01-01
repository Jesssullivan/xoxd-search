# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a kind of tool is for and what else it is called, so "make holes in a
wall" finds the drill and "power saw" the circular saw.

Most listed tools have no description, so their name is all a search can
match. ``KINDS`` is this repository's own table, reviewed by hand and not the
Tool Bus's. It is matched and embedded and never shown. A row is a kind and
not one tool, so the next drill on the list needs no edit. Kinds that are not
on the list yet, such as a wrench, are here for the day they are.

A row is read in two ways:

- :func:`terms` gives the words of the stored copy, for the full text and the
  vector. They find a tool and never open the local block alone.
- :func:`asked` and :func:`does` read a whole query, and the tools they name
  open the block under "Tools that may help". Every word of the query must be
  accounted for, so "cutting board", "slow cooker recipe", "saw movie" and
  "fix a torn meniscus" show none. A new job needs a thing that says what it is
  about: "make" and "fix" alone say nothing. A :class:`Phrase` is the same for
  words in any order: "my shelves always come out crooked". It needs two parts
  or more, so one common word opens nothing.
"""

from __future__ import annotations

import dataclasses
import functools
import re

from .. import match
from .trouble import in_trouble


def _words(text: str) -> frozenset[str]:
    return frozenset(match.tokenize(text))


@dataclasses.dataclass(frozen=True)
class Job:
    """A query for it starts with one of ``verbs`` and holds one of ``things``,
    and one of ``also`` when that is set. Only words of ``extra`` may stand
    beside them."""

    verbs: frozenset[str]
    things: frozenset[str]
    also: frozenset[str]
    extra: frozenset[str]

    def fits(self, words: tuple[str, ...]) -> bool:
        rest = set(words[1:])
        return (
            words[0] in self.verbs
            and bool(rest & self.things)
            and (not self.also or bool(rest & self.also))
            and rest <= self.things | self.also | self.extra
        )


def _job(verbs: str, things: str, also: str = "", extra: str = "") -> Job:
    return Job(_words(verbs), _words(things), _words(also), _words(extra))


# May stand in any phrase: they name no thing and no job.
_PLAIN = _words(
    "it them they this that these there where when while so just always never get getting go all any every"
    " day big heavy new own are be im m t s dont cant wont without out into onto around by not no one two"
)


@dataclasses.dataclass(frozen=True)
class Phrase:
    """How people say that they need a tool without naming it or its job: "my
    shelves always come out crooked". A query fits when it holds one word of
    each part, in any order, and every other word is of ``beside``, plain or a
    number. There are two parts or more, and no word is in two of them."""

    parts: tuple[frozenset[str], ...]
    beside: frozenset[str]

    def fits(self, words: tuple[str, ...]) -> bool:
        rest = {word for word in words if not word.isdigit()} - _PLAIN - self.beside
        return all(not part.isdisjoint(words) for part in self.parts) and rest <= frozenset().union(*self.parts)


def _said(*parts: str, beside: str = "") -> Phrase:
    return Phrase(tuple(map(_words, parts)), _words(beside))


@dataclasses.dataclass(frozen=True)
class Kind:
    # Searched for in the tool's name in lower case.
    pattern: str
    # What else people call it, separated by commas.
    names: str = ""
    # Words that may stand beside one of ``names``: "child carrier for hiking".
    beside: str = ""
    jobs: tuple[Job, ...] = ()
    # More words for the stored copy. They open no block.
    words: str = ""
    # These are not in the stored copy, where each word counts alone.
    phrases: tuple[Phrase, ...] = ()


_WOOD = "wood plywood board lumber 2x4 plank"
_ON_A_WALL = "wall drywall"
_STRAIGHT = _ON_A_WALL + " straight level"  # a job for the level and not the drill
_CLOTHES = "clothes shirt pants jeans dress skirt coat jacket"
_CLOTH = _CLOTHES + " curtain fabric quilt"
_BOARD = "wood wooden board plank lumber 2x4 2x6"
_MADE_OF_WOOD = "shelf shelves table tabletop bench"
_SHELVES = "shelf shelves bookshelf bookcase"
# Small things to build. Nothing that holds up a roof or a person.
_PROJECTS = (
    _said("build make", "birdhouse cornhole planter workbench bookcase bookshelf", beside=_BOARD + " plywood kid son daughter"),
    _said("build make", "raised", "bed", beside="garden wood wooden board"),
)
_TO_SIZE = (
    _said("cut chop", "decking picket 2x4 2x6 board", "length size height", beside="same fence"),
    _said("cut chop", "4x4 picket post", "fence"),
    _said("cut", "2x4 2x6 plywood", "ramp bench planter birdhouse", beside="wood"),
)

KINDS: tuple[Kind, ...] = (
    Kind(
        # Not the saws for metal, tile, holes or trees.
        r"^(?!.*\b(?:chain|hack|tile|wet|hole|pole) ?saw\b).*(?:saw\b|sawzall)",
        jobs=(_job("cut cutting saw trim", _WOOD, extra="sheet piece"),),
    ),
    Kind(
        r"\b(?:circular|table|miter|mitre|chop|band|scroll|reciprocating|jig|roto) ?saw\b|sawzall",
        "power saw, electric saw",
    ),
    Kind(r"\bcircular saw\b", "skill saw, skilsaw",
        phrases=(
            *_PROJECTS,
            *_TO_SIZE,
            _said("break cut rip", "sheet", "osb plywood"),
            _said("cut", "plywood osb board", "straight", beside="make long line"),
        ),
    ),
    Kind(r"\bhand ?saw\b", "handsaw",
        phrases=(
            *_TO_SIZE,
            _said("cut trim saw", "wood board dowel 2x4 plank", "no without", "power electricity", beside="hand"),
            _said("cut trim saw", "wood board dowel 2x4 plank", "quiet", beside="apartment"),
            _said("cut trim saw", "christmas", "tree", "stand", beside="trunk fit"),
        ),
    ),
    Kind(
        r"\bjig ?saw\b",
        "jig saw, jigsaw, saber saw, sabre saw",
        jobs=(_job("cut cutting", "curve wood plywood", extra="circle shape hole board"),),
        phrases=(
            _said("cut", "circle heart letter star curve shape", "wood plywood board", beside="thin wooden"),
            _said("cut", _SHELVES, "curve curved", beside="fit wall"),
            _said("cut fit", "sink", "countertop", beside="hole laminate"),
        ),
    ),
    # Not tile: that takes a bit of its own, and none is listed.
    Kind(r"\brotosaw\b", "spiral saw", jobs=(_job("cut cutting", "drywall", extra="hole opening wall"),)),
    Kind(
        r"sawzall|\breciprocating saw\b",
        "reciprocating saw, recip saw, sawsall, demolition saw",
        # Not metal alone: the blade for it is not the one for wood.
        jobs=(_job("cut cutting", "pipe", extra="metal"),),
        words="demolition",
        phrases=(
            _said("cut take", "pallet", "apart nail", beside="through fast"),
            _said("cut", "bolt", "rusty rusted", beside="off trailer"),
            _said("cut", "bed futon", "frame", beside="metal wooden broken apart rid up"),
        ),
    ),
    Kind(
        r"sawzall|\b(?:hand|pole|chain) ?saw\b|\bloppers?\b|\bpruners?\b",
        jobs=(_job("cut cutting trim trimming prune pruning", "branch", extra="tree limb"),),
    ),
    Kind(
        r"\bdrill\b(?! (?:bit|press))",
        "power drill, electric drill, cordless drill, drill driver, screw gun, electric screwdriver",
        jobs=(
            _job("make drill drilling bore put", "hole", extra="wall drywall wood board stud ceiling"),
            _job("drive put drill screw tighten loosen", "screw", extra="wall drywall wood board stud"),
            _job("drill screw", "wall drywall stud ceiling", extra="wood into"),
            _job("hang mount put install anchor", "shelf shelves", extra=_ON_A_WALL),
            _job("hang mount", "picture mirror cabinet tv curtain", extra=_ON_A_WALL),
        ),
        phrases=(
            *_PROJECTS,
            _said("drive", "screw", beside="deck decking wood board"),
            _said("put drill bore", "hole", "2x4 2x6 board plank", beside="thru through bolt screw"),
            _said("pilot", "hole", beside="drill wood oak pine maple board screw split doesnt"),
            _said("hole", "drywall wall", "anchor", beside="make drill put"),
            _said("install hang mount put", "towel coat curtain hat key shelf", "bar rack hook bracket rod", beside="wall"),
            _said("install hang mount put", "blind", beside="window"),
            _said("hang mount", "picture mirror", beside="heavy large wall"),
            _said("attach", "leg", "table bench desk"),
            _said("assemble", "furniture bed desk dresser table " + _SHELVES, beside="ikea frame"),
            _said("put", "together", "furniture bed desk dresser table " + _SHELVES, beside="ikea frame"),
            _said("fasten attach screw", "plywood board bracket", "stud", beside="wall shelf"),
            _said("shelf", "bracket", "stud", beside="wall"),
            _said("attach anchor fasten secure", "dresser " + _SHELVES, "wall", beside="keep leaning lean tip tipping"),
        ),
    ),
    Kind(r"\bscrewdrivers?\b", jobs=(_job("tighten loosen drive turn", "screw"),)),
    Kind(r"\bwrench(?:es)?\b|\bsocket set\b|\bratchet\b", jobs=(_job("tighten loosen remove", "bolt nut"),)),
    Kind(r"\bvacuum\b|\bshop ?vac\b", jobs=(_job("clean vacuum pick", "sawdust"),)),
    Kind(
        r"\bsander\b",
        "electric sander, sanding machine",
        jobs=(
            _job(
                "sand sanding refinish refinishing smooth",
                "wood floor furniture table deck door dresser chair cabinet desk",
                # Not "old": an old finish may hold lead, and sanding spreads it.
                extra="hardwood wooden rough top kitchen",
            ),
            _job("remove strip", "varnish polyurethane", extra="wood floor furniture table door from"),
        ),
        phrases=(
            # No "old" here either, and no paint. A deck's wood may be treated.
            _said("prep sand smooth", "new bare", "pine oak maple wood wooden", beside=_MADE_OF_WOOD + " before staining stain"),
            _said("refresh refinish sand smooth", "butcher", "block", beside="counter countertop"),
            _said("water", "ring", "table", beside="coffee wood wooden"),
            _said("filler", "flush smooth sand", "wood board", beside="make"),
            _said("make", _MADE_OF_WOOD, "smooth", beside="pine oak maple wood wooden feel"),
            _said("bumpy rough", "homemade handmade", _MADE_OF_WOOD, beside="edge"),
            _said("take ease", "sharp", "edge", _MADE_OF_WOOD, beside="off wood wooden"),
        ),
    ),
    Kind(
        # "router" alone is as often a box for the internet.
        r"\brouter\b",
        "trim router, wood router, palm router, laminate trimmer",
        jobs=(
            _job("round shape", "edge corner", "wood table board countertop shelf", "over wooden"),
            _job("rout cut cutting", "groove dado", extra="wood board"),
            _job("trim", "laminate", extra="countertop edge"),
        ),
        phrases=(
            _said("decorative fancy rounded", "edge", _MADE_OF_WOOD + " wood wooden board sign", beside="make give put"),
            _said("bevel chamfer", "wood wooden board " + _MADE_OF_WOOD, beside="put pine edge"),
            _said("recess mortise", "hinge", beside="door"),
            _said("carve engrave", "letter name", "wood wooden sign plaque board"),
            _said("laminate", "overhang", beside="clean trim flush glue gluing after countertop edge"),
            _said("take ease", "sharp", "edge", _MADE_OF_WOOD, beside="off wood wooden"),
        ),
    ),
    Kind(
        r"\blevel\b",
        "laser line, line laser",
        jobs=(
            _job("hang mount put install level", "shelf shelves cabinet", extra=_STRAIGHT),
            _job("hang mount level", "picture mirror", extra=_STRAIGHT),
            _job("draw mark", "line", "wall", "straight level"),
        ),
        words="tile",
        phrases=(
            _said(_SHELVES + " picture frame cabinet", "crooked uneven", beside="wall come floor or hang"),
            _said("picture frame " + _SHELVES, "wall", "even straight level", beside="hang"),
            _said("mark", "height", "wall", beside="same four"),
            _said("line arrange hang", "gallery", "wall"),
            _said("backsplash", "straight level even", beside="put row perfectly tile"),
            _said("install put hang level", "chair", "rail", beside="evenly even straight room"),
            _said("level", "row", "cabinet"),
            _said("install hang mount put", "towel coat curtain hat key shelf", "bar rack hook bracket rod", beside="wall"),
            _said("install hang mount put", "blind", beside="window"),
            _said("hang mount", "picture mirror", beside="heavy large wall"),
        ),
    ),
    Kind(
        r"\b(?:carpenter'?s?|framing|speed) square\b",
        "framing square, carpenters square",
        jobs=(_job("mark", "angle", extra="right 90 degree wood board"), _job("check", "corner", "square")),
        words="measure framing",
        phrases=(
            _said("corner", "true 90", "deck frame box degree", beside="make check sure if board square"),
            _said("mark draw", "line", "2x4 2x6 board plank lumber plywood", beside="straight across"),
            _said("stair", "stringer", beside="lay layout mark cut"),
            _said("rafter", "angle", beside="roof figure mark find"),
            _said("mark draw", "right", "angle", "board 2x4 2x6 wood plywood"),
        ),
    ),
    Kind(
        r"\bpex\b",
        "pex expander, pex tool",
        jobs=(_job("connect join install expand", "pex", extra="pipe tubing fitting water line"),),
        words="pipe plumbing water line",
        phrases=(
            _said("run replace connect install", "water", "line", beside="leaky leaking bathroom basement kitchen sink under"),
            _said("connect swap replace join", "plastic", "water", "pipe tubing", beside="copper under sink"),
            # A frozen pipe alone is to be thawed.
            _said("pipe", "burst split", "replace fix", beside="froze frozen water"),
            _said("plumb", "sink", beside="utility laundry bathroom kitchen"),
        ),
    ),
    Kind(
        r"\bsewing machine\b",
        jobs=(
            # "stitch shirt" is the cartoon.
            _job("sew sewing hem hemming alter mend mending", _CLOTH, extra="torn ripped hole seam"),
            _job("fix repair patch", _CLOTH, "torn ripped rip tear hole seam"),
            _job("patch", "jeans pants"),
            _job("make", "curtain quilt clothes"),
        ),
        phrases=(
            _said("zipper", "broke broken stuck replace fix repair", beside=_CLOTHES + " bag winter"),
            _said("too", "long", "curtain pants jeans dress skirt sleeve", beside="shirt"),
            _said("shorten", "curtain pants jeans dress skirt sleeve", beside="shirt"),
            # "ripped jeans" are for sale.
            _said("rip tear", "pants shirt coat jacket dress skirt", beside="work"),
            _said("take let", "waist", "dress skirt pants jacket"),
            _said("take", "dress skirt", "bridesmaid prom wedding"),
            _said("make sew", "cushion pillow", "cover", beside="couch sofa fabric"),
            _said("make sew", "costume", beside="halloween kid"),
            _said("make sew", "mask", "fabric cotton cloth", beside="face"),
            _said("turn make", "sheet fabric", "curtain pillowcase", beside="old"),
            _said("seam", _CLOTHES, beside="make button hole handmade homemade"),
            _said("button", "hole", _CLOTHES, beside="make sew handmade homemade"),
        ),
    ),
    Kind(
        r"\bcanning\b",
        "canning supplies, canning kit, canning equipment, canning set",
        # The plural loses its "s" alone. No vegetables: most need a pressure
        # canner, and the list does not say what the four pieces are.
        "tomato tomatoes jam pickle peach fruit",
        (_job("canning preserve", "tomato tomatoes jam pickle peach fruit"),),
        "jar",
        phrases=(
            # Sour and sweet things only: the rest needs a pressure canner.
            _said("make", "jam pickle", beside="strawberry blueberry raspberry peach dill jar gift give year keep"),
            _said("jar", "peach tomato", "seal store", beside="too many garden how"),
        ),
    ),
    Kind(
        r"\bcrock ?pot\b|\bslow cooker\b",
        "slow cooker, crockpot, crock pot",
        "potluck party",
        (_job("keep", "warm", "soup stew chili food", "potluck party"),),
        "slow cook soup stew potluck",
        phrases=(
            # No beans: some are poison when they are cooked slowly.
            _said("keep serve", "warm hot", "soup stew chili meatball cider", "party potluck guest supper", beside="church mulled"),
            _said("cook", "dinner", "work", beside="am"),
            _said("have", "ready", "soup stew chili", beside="hot dinner"),
            _said("make cook", "soup stew chili", "people crowd", beside="large"),
        ),
    ),
    Kind(r"\btent\b", "camping tent, camp tent, hiking tent", words="camping campsite sleep outdoors shelter",
        phrases=(
            # No word for winter, a stove or tonight: those need more than a tent.
            _said("camping", "gear", "two three four first own", beside="time person people"),
            # Nor "sleep" alone: that may be a person with no home.
            _said("camp", "backyard campground", beside="kid weekend"),
            _said("shelter", "canoe camping backpacking hiking", beside="sleep trip"),
        ),
    ),
    Kind(
        r"\bbackpack\b",
        "rucksack, hiking backpack, hiking pack, camping backpack, backpacking pack",
        words="hike hiking trail camping",
        phrases=(
            _said("rucksack backpack", "scout camping trek", beside="trip"),
            _said("carry haul", "camping camp trek", "gear stuff everything", beside="week long pound foot three four five"),
            _said("carry haul", "firewood", "back", beside="wood"),
        ),
    ),
    Kind(
        r"\bbaby carrier\b|\bchild carrier\b",
        "child carrier, baby carrier, kid carrier, toddler carrier, baby hiking backpack, child hiking backpack",
        "hike hiking trail walking",
        # Without the walk it is a question about pregnancy.
        (_job("carry", "baby child kid toddler", "hike hiking trail"),),
        phrases=(
            # No baby: how young a child may ride is not for a word to say.
            _said("take bring", "toddler", "hike hiking", beside="tired"),
            _said("wear", "kid toddler", "back"),
            _said("stroller", "trail", "wont work", beside="hike"),
        ),
    ),
    Kind(
        r"\bsnow ?shoes?\b",
        "snow shoes",
        # "walk in the snow" alone is a song.
        jobs=(_job("walk", "snow", "deep winter trail"), _job("hike", "snow", extra="deep winter trail")),
        words="winter hiking trail",
        phrases=(
            _said("winter snow snowy", "sink sinking", "walk walking hike hiking"),
            _said("hike walk", "deep", "powder"),
            _said("winter", "hike hiking", "gear"),
        ),
    ),
    Kind(
        r"\bdry bag\b",
        "dry sack, waterproof bag",
        "kayak kayaking canoe boat",
        (_job("keep", "dry", "gear kayak kayaking canoe boat", "clothes phone"),),
        "paddle waterproof",
        phrases=(
            _said(
                "keep protect", "dry wet rain soaked", "canoe kayak river rafting paddling",
                beside="phone wallet key lunch clothes gear stuff trip from androscoggin",
            ),
            _said("rafting canoe kayak", "stuff gear", "put", beside="trip"),
            _said("waterproof", "bag", "canoe kayak rafting", beside="trip"),
            _said("stuff", "sack", "water"),
        ),
    ),
    Kind(
        r"\bknee ?pads?\b",
        "kneepads, knee protection",
        "floor flooring tile gardening",
        (_job("protect", "knee", extra="floor flooring tile gardening working"),),
        "kneel flooring tile",
        phrases=(
            _said("kneel kneeling", "floor flooring tile garden weeding", beside="hurt put putting"),
            # The work must be named: trouble.py reads the rest as a person who is hurt.
            _said("knee leg", "hurt hurting sore protect", "lay laying install put putting", "tile carpet vinyl plank flooring", beside="floor"),
            _said("knee leg", "hurt hurting sore protect", "grouting weeding gardening garden scrubbing", beside="floor tile"),
            _said("kneel kneeling", "hurt sore", beside="knee leg"),
            _said("cushion", "scrub scrubbing", "floor", beside="knee"),
            _said("grout grouting", "floor", "comfortably comfortable", beside="bathroom tile"),
        ),
    ),
    Kind(
        r"\bmetal detector\b",
        jobs=(
            _job(
                "find locate detect",
                "coin treasure ring jewelry metal",
                "buried lost underground sand beach yard ground",
                "gold",
            ),
        ),
        words="buried",
        phrases=(
            # Small things on top of the ground. No field and no line: shells
            # and cables lie there.
            _said("lost dropped fell find", "ring earring key necklace bracelet", "grass yard garden lawn sand beach", beside="tall see lost wedding gold"),
            _said("lost dropped fell", "wedding", "band", "grass yard garden lawn sand beach"),
            _said("find look", "coin", "fairground", beside="old"),
            _said("find pick", "nail", "driveway lawn", beside="roofing after"),
            _said("find locate", "property", "pin", beside="corner"),
            _said("treasure", "hunting", "hobby", beside="kid"),
        ),
    ),
    Kind(
        r"\bkaraoke\b",
        "karaoke player, karaoke system, karaoke party",
        "home birthday kids",
        words="sing singing",
        phrases=(
            _said("sing singing", "party", beside="birthday guest entertainment everybody everyone up"),
            _said("host", "singing", "contest"),
            _said("microphone", "speaker", "sing singing"),
            _said("sing singing", "lyric", "tv"),
            _said("sing singing", "along", "machine", beside="birthday party"),
        ),
    ),
    Kind(
        r"\bladder\b",
        "step ladder, stepladder, extension ladder",
        jobs=(_job("reach clean", "gutter ceiling roof"),),
    ),
)
_COMPILED = tuple((re.compile(kind.pattern), kind) for kind in KINDS)

# Words around a job or a name.
_AROUND = _words(
    "how to do i we you need want what which something anything tool tools for a an the my our some with of in on is"
    " way use used can from and help me near nearby borrow rent lewiston auburn maine up down at home"
)
# "best way to cut plywood" asks how. "best cordless drill" asks what to buy.
_BEST_WAY = frozenset({("best", "way"), ("best", "tool")})
# Things with a name of their own that reads like a job.
_NAMES = frozenset(
    {
        ("cutting", "board"),
        ("sand", "table"),
        ("sanding", "table"),
        ("round", "table"),
        ("round", "corner"),
        ("round", "edge"),
    }
)
# Verbs too general for the stored copy, where each word counts alone.
_GENERAL = _words("make put keep fix find check remove install pick clean turn round shape reach")


def asked(query: str) -> tuple[str, ...]:
    """The words of ``query`` that may name a job or a kind of tool, in order.
    None when it names something else or reads like one of a person in trouble."""
    if in_trouble(query):
        return ()
    tokens = match.tokenize(query)
    pairs = set(zip(tokens, tokens[1:]))
    if not _NAMES.isdisjoint(pairs) or ("best" in tokens and _BEST_WAY.isdisjoint(pairs)):
        return ()
    return tuple(dict.fromkeys(word for word in tokens if word not in _AROUND and word != "best"))


@functools.lru_cache(maxsize=1024)
def _kinds(name: str) -> tuple[tuple[tuple[frozenset[str], ...], frozenset[str], tuple[Job | Phrase, ...]], ...]:
    """The other names, the words beside them, the jobs and the phrases of each kind the
    tool ``name`` is."""
    low = name.casefold()
    return tuple(
        (tuple(_words(other) for other in kind.names.split(",") if other.strip()), _words(kind.beside), (*kind.jobs, *kind.phrases))
        for pattern, kind in _COMPILED
        if pattern.search(low)
    )


def does(name: str, words: tuple[str, ...]) -> bool:
    """Whether the tool ``name`` is for the whole job, or has the other name,
    that :func:`asked` read."""
    if not words:
        return False
    said = frozenset(words)
    return any(
        any(other <= said and said - other <= beside for other in names) or any(job.fits(words) for job in jobs)
        for names, beside, jobs in _kinds(name)
    )


def terms(name: str) -> str:
    """The words of a tool's kinds for the stored copy, each once: its other
    names, what it does and to what."""
    low = name.casefold()
    found: list[str] = []
    for pattern, kind in _COMPILED:
        if pattern.search(low):
            found += match.tokenize(kind.names)
            for job in kind.jobs:
                found += sorted(job.verbs - _GENERAL) + sorted(job.things)
            found += match.tokenize(kind.words)
    return " ".join(dict.fromkeys(found))
