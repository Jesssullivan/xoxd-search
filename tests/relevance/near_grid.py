# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measure the three numbers of tools by meaning (TIN-8889).

    python tests/relevance/near_grid.py texts > texts.jsonl
    python tests/relevance/near_grid.py grid vectors.jsonl
    python tests/relevance/near_grid.py held vectors.jsonl --k K --floor F --gap G
    python tests/relevance/near_grid.py pack vectors.jsonl

``texts`` prints one JSON row for each text to embed: the examples and the
counter-examples of ``xoxd_search/tool_examples.json``, then the test queries.
``vectors.jsonl`` is the same rows, each with a ``vector``: the answer of bge-m3
(``bge-m3-q8_0``) for the row's ``text``, 1024 numbers of length 1. Embed
``text`` byte for byte, one text a call, with no prefix and no instruction. A
query's text is what the engines are asked, its spaces collapsed. Case and
accents stay.

After a change to the examples ``grid``, ``held`` and ``pack`` refuse an old
file of vectors and say which text is missing.

Only searches that reach the vector are asked for: the word rules open the
block for the others, or ``sources/unsafe.py`` keeps them out. ``grid`` scores
one half, picked by a hash and pinned in ``near_halves.json``, for each k, floor
and gap, and proposes the point that finds the most needs with no false block.
``held`` scores the other half at one point. Run it once, with the point that
``grid`` proposed. ``pack`` writes ``xoxd_search/tool_examples.vec``, the file
the image ships. Both halves are scored on the numbers of that file.

Only the languages of ``--langs``, English alone by default, can open the block,
as with ``XOXD_LOCAL_TOOL_LANGS``.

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

from xoxd_search import local, local_block, place, tool_examples, toolbus  # noqa: E402  pylint: disable=wrong-import-position
from xoxd_search.embed import check_vector, normalize_query  # noqa: E402  pylint: disable=wrong-import-position

CARDS = HERE.parent / "fixtures/toolbus-cards.json"
HALVES = HERE / "near_halves.json"
SPACE = "bge-m3-q8_0"
KS = (1, 3, 5, 7, 9)
FLOORS = [at / 100 for at in range(40, 85, 3)]
GAPS = [at / 100 for at in range(1, 20, 2)]
Row = dict[str, t.Any]
Point = tuple[int, float, float]


def tools(cards: Path = CARDS) -> list[Row]:
    """The name and the address of each listed tool in the order of the feed."""
    listed = toolbus.usable(toolbus.feed_rows(cards.read_bytes(), "tools"), toolbus.parse_tool, toolbus.MAX_TOOLS)
    return [{"title": tool.name, "url": tool.url} for tool in listed]


def example_rows() -> list[Row]:
    return [
        {"kind": "example" if e.kind else "counter", "tool": e.kind, "lang": e.lang, "text": e.text}
        for e in tool_examples.examples()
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
    """The rows to tune on and the rows held back.

    ``near_halves.json`` pins the side of each row of the first measurement by
    a hash of its text, so a row that is added or dropped moves no other. A row
    that is not in the file goes by the last bit of its hash."""
    pinned = json.loads(HALVES.read_text(encoding="utf-8"))
    sides: tuple[list[Row], list[Row]] = ([], [])
    for row in reach:
        name = hashlib.sha256(row["text"].encode()).hexdigest()
        held = name[:16] in pinned["held"] or (name[:16] not in pinned["open"] and int(name[-1], 16) % 2 == 1)
        sides[held].append(row)
    return sides


def nearness(
    half: list[Row], vectors: dict[str, list[float]], packed: tool_examples.Vectors
) -> list[tuple[Row, list[float]]]:
    """Each query with its cosine similarity to every example."""
    return [(row, packed.near(vectors[row["text"]]) or []) for row in half]


def count(
    near: list[tuple[Row, list[float]]], listed: list[Row], point: Point, langs: tuple[str, ...] = ("en",)
) -> dict[str, list[str]]:
    """The queries found, wrong and false at one point, by the live rule. A
    search in a language that may not open the block is none of them."""
    out: dict[str, list[str]] = {"found": [], "wrong": [], "false": []}
    names = [tool["title"] for tool in listed]
    for row, values in near:
        block: dict[str, local.LocalItem] = {}
        if not tool_examples.may_open(row["text"], "all", langs):
            continue
        for at in tool_examples.chosen(values, names, *point, langs):
            tool = listed[at]
            block.setdefault(tool["title"].casefold(), local.LocalItem("toolbus", "tool", tool["title"], tool["url"]))
        if not block:
            continue
        if not row["local"]:
            out["false"].append(row["q"])
        else:
            out["found" if any(score.right(i, row) for i in list(block.values())[:3]) else "wrong"].append(row["q"])
    return out


Cells = dict[Point, dict[str, list[str]]]


def grid(near: list[tuple[Row, list[float]]], listed: list[Row], langs: tuple[str, ...] = ("en",)) -> Cells:
    points = ((k, floor, gap) for k in KS for floor in FLOORS for gap in GAPS)
    return {point: count(near, listed, point, langs) for point in points}


def proposed(cells: Cells) -> Point | None:
    """The point with no false block that finds the most, then is wrong the
    least, then is the strictest: gap, floor, k. None when no point finds
    anything."""
    good = [
        (len(got["found"]), -len(got["wrong"]), gap, floor, k)
        for (k, floor, gap), got in cells.items()
        if got["found"] and not got["false"]
    ]
    if not good:
        return None
    _, _, gap, floor, k = max(good)
    return k, floor, gap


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
    parser.add_argument("act", choices=("texts", "grid", "held", "pack"))
    parser.add_argument("vectors", type=Path, nargs="?")
    parser.add_argument("--cards", type=Path, default=CARDS, help="a saved copy of the public tool feed")
    parser.add_argument("--k", type=int)
    parser.add_argument("--floor", type=float)
    parser.add_argument("--gap", type=float)
    parser.add_argument("--langs", type=tool_examples.parse_langs, default=("en",), help="may open the block")
    parser.add_argument("--out", type=Path, default=tool_examples.VECTORS, help="where pack writes")
    args = parser.parse_args(argv)
    examples = example_rows()
    wanted = [row["text"] for row in examples]
    if args.act != "texts" and args.vectors is None:
        parser.error(f"{args.act} needs a file of vectors")
    if args.act == "held" and None in (args.k, args.floor, args.gap):
        parser.error("held needs --k, --floor and --gap")
    if args.act == "pack":
        args.out.write_bytes(tool_examples.pack(read_vectors(args.vectors, wanted), SPACE))
        print(f"{args.out.name}: {len(examples)} vectors")
        return 0
    reach, by_words, kept_out = sort_out(all_queries(), args.cards)
    if args.act == "texts":
        for row in [*examples, *({"kind": "query", "text": row["text"]} for row in reach)]:
            print(json.dumps(row, ensure_ascii=False))
        return 0
    vectors = read_vectors(args.vectors, [*wanted, *(row["text"] for row in reach)])
    listed = tools(args.cards)
    half = halves(reach)[args.act == "held"]
    near = nearness(half, vectors, tool_examples.Vectors(tool_examples.pack(vectors, SPACE), SPACE))
    needs = sum(row["local"] for row in half)
    other = sum(row["local"] and not tool_examples.may_open(row["text"], "all", args.langs) for row in half)
    print(f"{args.act}: {needs} needs, {len(half) - needs} that must show nothing, {len(examples)} examples")
    print(f"only {', '.join(args.langs)} may open the block: {other} of the needs are in another language")
    print(
        f"not asked: {len(by_words)} answered by words,"
        f" {len(kept_out)} kept out, {sum(r['local'] for r in kept_out)} of them needs"
    )
    if args.act == "held":
        got = count(near, listed, (args.k, args.floor, args.gap), args.langs)
    else:
        cells = grid(near, listed, args.langs)
        print("each cell is found/wrong/false, a line is a floor and a column a gap")
        for k in KS:
            print(f"k={k}".ljust(5) + " ".join(f"{gap:>8.2f}" for gap in GAPS))
            for floor in FLOORS:
                line = (cells[k, floor, gap] for gap in GAPS)
                print(f"{floor:.2f} " + " ".join(f"{len(c['found'])}/{len(c['wrong'])}/{len(c['false'])}".rjust(8) for c in line))
        point = proposed(cells)
        if point is None:
            print("no point finds a need without a false block")
            return 1
        print(f"proposed: --k {point[0]} --floor {point[1]:.2f} --gap {point[2]:.2f}")
        got = cells[point]
    for name, found in got.items():
        print(f"{name} {len(found)}:", "; ".join(found) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
