# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measure the floor and the margin of tools by meaning (TIN-8889).

    python tests/relevance/near_grid.py texts > texts.jsonl
    python tests/relevance/near_grid.py grid vectors.jsonl
    python tests/relevance/near_grid.py held vectors.jsonl --floor F --margin M

``texts`` prints one JSON row for each text to embed, built by the code that
runs live. ``vectors.jsonl`` is the same rows, each with a ``vector``: the
answer of bge-m3 (``bge-m3-q8_0``) for the row's ``text``, 1024 numbers of
length 1. Embed ``text`` byte for byte, one text a call, with no prefix and no
instruction:

- A query: what the engines are asked, its spaces collapsed. Case and accents
  stay.
- A tool: ``title. other names, jobs and words, use, category description``,
  cut to 1,000 characters, by ``ingest.embed_text``.

A change to ``sources/jobs.py`` changes the tools' texts. ``grid`` and ``held``
then refuse an old file of vectors and say which text is missing.

Only searches that reach the vector are asked for: the word rules open the
block for the others, or ``sources/unsafe.py`` keeps them out. ``grid`` scores
half of the needs and half of the others, picked by a hash, and proposes the point that finds
the most needs with no false block. ``held`` scores the other half at one
point. Run it once, with the point that ``grid`` proposed.

- found: a fitting tool is in the first 3 of the block.
- wrong: the block opens for a need and no fitting tool is in its first 3.
- false: the block opens for a search that must show none.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import typing as t
from pathlib import Path

HERE = Path(__file__).absolute().parent
for folder in (HERE.parents[1], HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import score  # noqa: E402  pylint: disable=wrong-import-position

from xoxd_search import ingest, local, local_block, local_index, place, toolbus  # noqa: E402  pylint: disable=wrong-import-position
from xoxd_search.embed import check_vector, normalize_query  # noqa: E402  pylint: disable=wrong-import-position
from xoxd_search.sources.registry import BY_NAME  # noqa: E402  pylint: disable=wrong-import-position
from xoxd_search.sources.toolbus import read_tools  # noqa: E402  pylint: disable=wrong-import-position

CARDS = HERE.parent / "fixtures/toolbus-cards.json"
FLOORS = [at / 100 for at in range(30, 81, 2)]
MARGINS = [at / 100 for at in range(2, 31, 2)]
Row = dict[str, t.Any]


def tools(cards: Path = CARDS) -> list[Row]:
    """The listed tools in the order of the feed, with the text of each."""
    docs = read_tools(BY_NAME["toolbus-tools"], lambda _: cards.read_bytes(), dt.datetime.now(dt.timezone.utc))
    return [
        {"kind": "tool", "title": d.title, "url": d.url, "text": ingest.embed_text(d.title, d.match_terms, d.text)}
        for d in docs
    ]


def all_queries() -> list[Row]:
    """The everyday words for tools, and the older rows for a tool or for
    nothing local."""
    old = [row for row in score.load() if not row["local"] or row["kinds"] == ["tool"]]
    return [*score.load(score.QUERIES.with_name("tools.jsonl")), *old]


def sort_out(rows: list[Row], cards: Path = CARDS) -> tuple[list[Row], list[Row], list[Row]]:
    """The rows that reach the vector, those a word rule answers and those
    that are never asked by meaning."""
    listed = toolbus.usable(toolbus.feed_rows(cards.read_bytes(), "tools"), toolbus.parse_tool, toolbus.MAX_TOOLS)
    feeds = toolbus.Feeds(tools=toolbus.match.Index(map(toolbus._tool_entry, listed)))
    now = dt.datetime.now(dt.timezone.utc)
    reach, by_words, kept_out = [], [], []
    for row in rows:
        read = place.read(row["q"], row["lang"])
        items = local.club_items(read.local_query, local_block.ASK, None, feeds, deadline_s=10.0)
        answer = local.LocalAnswer(items, any(i.score >= local.STRONG for i in items))
        if local_block.chosen(answer, read, now):
            by_words.append(row)
        elif local_block.may_ask(read):
            reach.append({**row, "text": normalize_query(read.web_query)})
        else:
            kept_out.append(row)
    return reach, by_words, kept_out


def halves(reach: list[Row]) -> tuple[list[Row], list[Row]]:
    """The rows to tune on and the rows held back: of the needs and of the
    others every second one, in the order of a hash of the text."""
    open_rows, held = [], []
    for local_ in (True, False):
        some = [row for row in reach if row["local"] is local_]
        some.sort(key=lambda row: hashlib.sha256(row["text"].encode()).digest())
        open_rows += some[::2]
        held += some[1::2]
    return open_rows, held


def nearness(reach: list[Row], listed: list[Row], vectors: dict[str, list[float]]) -> list[tuple[Row, list[float]]]:
    """Each query with its cosine similarity to every tool."""
    return [
        (row, [sum(a * b for a, b in zip(vectors[row["text"]], vectors[tool["text"]])) for tool in listed])
        for row in reach
    ]


def count(near: list[tuple[Row, list[float]]], listed: list[Row], floor: float, margin: float) -> dict[str, list[str]]:
    """The queries found, wrong and false at one point, by the live rule."""
    out: dict[str, list[str]] = {"found": [], "wrong": [], "false": []}
    for row, values in near:
        block: dict[str, local.LocalItem] = {}
        for at in local_index.ahead(values, floor, margin):
            tool = listed[at]
            block.setdefault(tool["title"].casefold(), local.LocalItem("toolbus", "tool", tool["title"], tool["url"]))
        if not block:
            continue
        if not row["local"]:
            out["false"].append(row["q"])
        else:
            out["found" if any(score.right(i, row) for i in list(block.values())[:3]) else "wrong"].append(row["q"])
    return out


def proposed(near: list[tuple[Row, list[float]]], listed: list[Row]) -> tuple[float, float] | None:
    """The point with no false block that finds the most, then is wrong the
    least, then is the strictest. None when no point finds anything."""
    best = None
    for floor in FLOORS:
        for margin in MARGINS:
            got = count(near, listed, floor, margin)
            if got["found"] and not got["false"]:
                best = max(best or (0, 0, 0.0, 0.0), (len(got["found"]), -len(got["wrong"]), margin, floor))
    return (best[3], best[2]) if best else None


def read_vectors(path: Path, wanted: t.Iterable[str]) -> dict[str, list[float]]:
    vectors = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            vectors[row["text"]] = check_vector(row["vector"], 1024)
    missing = [text for text in wanted if text not in vectors]
    if missing:
        raise SystemExit(f"{len(missing)} texts have no vector, the first is {missing[0]!r}. Run texts again.")
    return vectors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("act", choices=("texts", "grid", "held"))
    parser.add_argument("vectors", type=Path, nargs="?")
    parser.add_argument("--cards", type=Path, default=CARDS, help="a saved copy of the public tool feed")
    parser.add_argument("--floor", type=float)
    parser.add_argument("--margin", type=float)
    args = parser.parse_args(argv)
    listed = tools(args.cards)
    reach, by_words, kept_out = sort_out(all_queries(), args.cards)
    if args.act == "texts":
        for row in [*listed, *({"kind": "query", "text": row["text"]} for row in reach)]:
            print(json.dumps(row, ensure_ascii=False))
        return 0
    if args.vectors is None or (args.act == "held" and None in (args.floor, args.margin)):
        parser.error("grid needs a file of vectors, and held needs --floor and --margin too")
    vectors = read_vectors(args.vectors, [row["text"] for row in [*listed, *reach]])
    half = halves(reach)[args.act == "held"]
    near = nearness(half, listed, vectors)
    needs = sum(row["local"] for row in half)
    print(f"{args.act}: {needs} needs, {len(half) - needs} that must show nothing, {len(listed)} tools")
    print(
        f"not asked: {len(by_words)} answered by words,"
        f" {len(kept_out)} kept out, {sum(r['local'] for r in kept_out)} of them needs"
    )
    if args.act == "grid":
        print("each cell is found/wrong/false, a line is a floor and a column a margin")
        print("floor " + " ".join(f"{margin:>8.2f}" for margin in MARGINS))
        for floor in FLOORS:
            cells = (count(near, listed, floor, margin) for margin in MARGINS)
            print(f"{floor:5.2f} " + " ".join(f"{len(c['found'])}/{len(c['wrong'])}/{len(c['false'])}".rjust(8) for c in cells))
        point = proposed(near, listed)
        if point is None:
            print("no point finds a need without a false block")
            return 1
        print(f"proposed: --floor {point[0]:.2f} --margin {point[1]:.2f}")
        floor, margin = point
    else:
        floor, margin = args.floor, args.margin
    for name, found in count(near, listed, floor, margin).items():
        print(f"{name} {len(found)}:", "; ".join(found) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
