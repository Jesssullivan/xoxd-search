# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools by meaning: the kind of tool whose example searches are nearest
(TIN-8889).

A tool's own text is a poor target for a short search: "snow white" is nearer
to the snowshoes than "raquettes à neige" is. So a search is compared with
other searches. ``tool_examples.json`` holds examples for each kind of tool and
counter-examples that share their words and need no tool. ``tool_examples.vec``
holds one bge-m3 vector for each, in the same order. It ships in the image, so
the texts, the vectors and the numbers measured on them change in one commit.

:func:`vote` is the whole rule, and ``tests/relevance/near_grid.py`` measures
it with the code of this module. Nothing here calls the embedder or the
database. It imports nothing from ``searx`` and logs no query.
"""

from __future__ import annotations

import collections
import dataclasses
import functools
import hashlib
import heapq
import json
import math
import re
import time
import typing as t
from pathlib import Path

TEXTS = Path(__file__).with_name("tool_examples.json")
VECTORS = Path(__file__).with_name("tool_examples.vec")
DIMENSIONS = 1024
LANGS = ("en", "es", "fr", "pt", "so", "ar")
# The kind of a counter-example.
NONE = ""
K_MAX = 25
# A value is stored as one byte: -127 to 127, plus 127.
_STEPS = 127
# The query's values as whole numbers, which ``math.sumprod`` adds exactly.
_QUERY_STEPS = 8191
# Rows compared between two looks at the clock.
_BATCH = 64


@dataclasses.dataclass(frozen=True)
class Example:
    text: str
    lang: str
    kind: str


@functools.lru_cache(maxsize=1)
def _table() -> dict[str, t.Any]:
    return json.loads(TEXTS.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def examples() -> tuple[Example, ...]:
    """Every example and counter-example in the order of the file."""
    table = _table()
    groups = [*table["kinds"].items(), *((NONE, group) for group in table["counter"].values())]
    return tuple(Example(text, lang, kind) for kind, group in groups for lang in LANGS for text in group[lang])


@functools.lru_cache(maxsize=1)
def _patterns() -> dict[str, tuple[re.Pattern[str], ...]]:
    return {kind: tuple(map(re.compile, group["tools"])) for kind, group in _table()["kinds"].items()}


def fitting(kind: str, names: t.Sequence[str]) -> list[int]:
    """The places in ``names`` of the tools of ``kind``, the best sort first."""
    low = [name.casefold() for name in names]
    found = (at for pattern in _patterns()[kind] for at, name in enumerate(low) if pattern.search(name))
    return list(dict.fromkeys(found))


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text.casefold())


@functools.lru_cache(maxsize=1)
def _said_in() -> dict[str, frozenset[str]]:
    """The languages whose examples have each word."""
    said: dict[str, set[str]] = {}
    for example in examples():
        for word in _words(example.text):
            said.setdefault(word, set()).add(example.lang)
    return {word: frozenset(langs) for word, langs in said.items()}


def may_open(query: str, lang: str, langs: t.Collection[str]) -> bool:
    """Whether a search is in one of ``langs``, as far as its words tell.

    ``lang`` is the language the visitor searches in, such as ``fr-CA`` or
    ``all``. The vectors cross languages, so "taladro" would find the English
    examples of the drill. A word that only examples of other languages have
    says no, and so does a letter that English does not have when English
    alone may open. A word that no example has says nothing."""
    base = lang.replace("_", "-").split("-")[0].lower()
    if base not in ("", "all", "auto") and base not in langs:
        return False
    if set(langs) == {"en"} and any(c.isalpha() and not c.isascii() for c in query):
        return False
    said = _said_in()
    return all(word not in said or not said[word].isdisjoint(langs) for word in _words(query))


def parse_langs(raw: str) -> tuple[str, ...]:
    """``XOXD_LOCAL_TOOL_LANGS``: comma separated codes of ``LANGS``."""
    langs = tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
    if not langs or not set(langs) <= set(LANGS):
        raise ValueError(f"XOXD_LOCAL_TOOL_LANGS must name some of {', '.join(LANGS)}, got {raw!r}")
    return langs


def texts_sha256() -> str:
    return hashlib.sha256("\n".join(example.text for example in examples()).encode()).hexdigest()


def pack(vectors: t.Mapping[str, t.Sequence[float]], space: str) -> bytes:
    """The bytes of ``tool_examples.vec``: one line of JSON, then one row of
    bytes for each example. ``vectors`` maps each text to its vector."""
    rows = [vectors[example.text] for example in examples()]
    scale = max(abs(value) for row in rows for value in row) / _STEPS
    head = {"space": space, "dimensions": DIMENSIONS, "rows": len(rows), "scale": scale, "texts_sha256": texts_sha256()}
    body = b"".join(bytes(round(value / scale) + _STEPS for value in row) for row in rows)
    return json.dumps(head).encode() + b"\n" + body


class Vectors:
    """The vectors of :func:`examples`, read from the bytes of :func:`pack`.

    Raises ``ValueError`` when they are of another embedding space or of other
    texts than this tree has."""

    def __init__(self, data: bytes, space: str) -> None:
        first, _, body = data.partition(b"\n")
        head = json.loads(first)
        if head["space"] != space:
            raise ValueError(f"{VECTORS.name} is of the space {head['space']} and the searches are of {space}")
        if head["texts_sha256"] != texts_sha256() or head["rows"] != len(examples()):
            raise ValueError(f"{VECTORS.name} is not of the texts in {TEXTS.name}: embed them again")
        if head["dimensions"] != DIMENSIONS or len(body) != DIMENSIONS * head["rows"]:
            raise ValueError(f"{VECTORS.name} is cut short")
        self._scale = float(head["scale"]) / _QUERY_STEPS
        self._rows = [body[at : at + DIMENSIONS] for at in range(0, len(body), DIMENSIONS)]

    def near(self, vec: t.Sequence[float], until: float = math.inf) -> list[float] | None:
        """The cosine similarity of ``vec`` to each example, or None when the
        time, on the monotonic clock, is up."""
        query = [round(value * _QUERY_STEPS) for value in vec]
        offset = _STEPS * sum(query)
        out: list[float] = []
        for at in range(0, len(self._rows), _BATCH):
            if time.monotonic() >= until:
                return None
            out += [(math.sumprod(query, row) - offset) * self._scale for row in self._rows[at : at + _BATCH]]
        return out


@functools.lru_cache(maxsize=1)
def load(space: str) -> Vectors:
    """The vectors in the image, or ``ValueError`` when they cannot be used."""
    try:
        data = VECTORS.read_bytes()
    except FileNotFoundError:
        raise ValueError(f"XOXD_LOCAL_TOOL_NEAR needs {VECTORS.name}, which this image does not have") from None
    return Vectors(data, space)


def vote(near: t.Sequence[float], kinds: t.Sequence[str | None], k: int, floor: float, gap: float) -> str | None:
    """The one kind that more than half of the ``k`` nearest examples are of.
    An example whose kind is None has no part in it.

    None unless its nearest example is at ``floor`` or above and the nearest
    counter-example, wherever it ranks, is at least ``gap`` further away."""
    first = heapq.nlargest(k, (at for at, kind in enumerate(kinds) if kind is not None), key=near.__getitem__)
    counted = collections.Counter(kinds[at] for at in first).most_common(1)
    if not counted or counted[0][0] == NONE or counted[0][1] * 2 <= k:
        return None
    kind = counted[0][0]
    best = max(near[at] for at in first if kinds[at] == kind)
    against = max((value for value, other in zip(near, kinds) if other == NONE), default=-1.0)
    return kind if best >= floor and best - against >= gap else None


@functools.lru_cache(maxsize=4)
def _listed(
    names: tuple[str, ...], langs: tuple[str, ...]
) -> tuple[dict[str, list[int]], tuple[str | None, ...]]:
    """The places of the tools of each kind, and the kind of each example for
    :func:`vote`: a counter-example's for a kind that nobody lists, and None for
    an example of a tool in a language that may not open the block."""
    places = {kind: fitting(kind, names) for kind in _patterns()}
    return places, tuple((e.kind if e.lang in langs else None) if places.get(e.kind) else NONE for e in examples())


def chosen(
    near: t.Sequence[float], names: t.Sequence[str], k: int, floor: float, gap: float, langs: t.Iterable[str] = ("en",)
) -> list[int]:
    """The places in ``names``, the listed tools, of those to show. An example
    of a kind that nobody lists counts as a counter-example: "loosen a stuck
    nut" shows nothing until there is a wrench. Only examples in ``langs`` can
    open the block. Counter-examples in every language can keep it shut."""
    places, kinds = _listed(tuple(names), tuple(langs))
    kind = vote(near, kinds, k, floor, gap)
    return places[kind] if kind else []
