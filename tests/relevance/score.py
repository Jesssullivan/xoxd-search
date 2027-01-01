# SPDX-License-Identifier: AGPL-3.0-or-later
"""Score a local source against ``queries.jsonl`` (TIN-8889).

    python tests/relevance/score.py                  # xoxd_search.local.lookup
    python tests/relevance/score.py --json out.json  # and every query's row
    python tests/relevance/score.py --queries tests/relevance/tools.jsonl

``tools.jsonl`` holds everyday words for the tools of the Tool Bus. Its rows
marked ``held`` are left out, and ``--held`` scores them alone. Tune on the
others, and score the held ones once, at the end.

A row holds the query, its language, and for a local query the ``kinds`` and
``words`` a right item has: a listed kind, and one of the words in its title,
snippet, place or address. No words means any item of the kind. ``want`` is
how many right items a full answer holds.

Three numbers, over what the page would show:

- ``hit_at_3``: the share of local queries with a right item in the first 3.
- ``ndcg_at_10``: each right item up to ``want`` gains 1, discounted by rank.
  The ideal is ``want`` right items on top, so a source with too few loses.
- ``false_block``: the share of the other queries that got a local block.

``block`` is the share of local queries whose page shows the block and not
the strip. ``right_block`` is the share whose block has a right item in its
first 3: a tool the page does not show helps nobody. ``hit_at_3`` counts an
item that was found and not shown, so the command also names those queries. Rows marked ``needs native review`` are counted apart as well.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import typing as t
from pathlib import Path

ROOT = Path(__file__).absolute().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xoxd_search import local_block, place  # noqa: E402  pylint: disable=wrong-import-position

QUERIES = Path(__file__).with_name("queries.jsonl")
TOP = 10


def load(path: Path = QUERIES) -> list[dict[str, t.Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def right(item: t.Any, row: dict[str, t.Any]) -> bool:
    if getattr(item, "kind", None) not in row["kinds"]:
        return False
    text = place.fold(" ".join(str(getattr(item, f, "") or "") for f in ("title", "snippet", "place", "url")))
    return not row["words"] or any(place.fold(w) in text for w in row["words"])


def ndcg(rights: t.Sequence[bool], want: int) -> float:
    gain, counted = 0.0, 0
    for rank, good in enumerate(rights[:TOP], start=1):
        if good and counted < want:
            counted += 1
            gain += 1 / math.log2(rank + 1)
    return gain / sum(1 / math.log2(rank + 1) for rank in range(1, min(want, TOP) + 1))


def ranked(answer: t.Any, read: place.Place, now) -> list[t.Any]:
    """The answer's items in the page's order, past the block's own limit."""
    shown = local_block.chosen(answer, read, now)
    rest = [i for i in getattr(answer, "items", ()) or () if i not in shown]
    return [*shown, *rest]


def score(find: local_block.Lookup, rows: list[dict[str, t.Any]], now, seconds: float = 1.0) -> dict[str, t.Any]:
    out = []
    for row in rows:
        read = place.read(row["q"], row["lang"])
        started = time.monotonic()
        answer = find(read.local_query, read.local_lang, TOP, seconds)
        took = time.monotonic() - started
        one = {"q": row["q"], "lang": row["lang"], "local": row["local"], "seconds": round(took, 4)}
        one["block"] = bool(local_block.chosen(answer, read, now))
        if row["local"]:
            rights = [right(i, row) for i in ranked(answer, read, now)]
            one |= {"hit": any(rights[:3]), "ndcg": ndcg(rights, row["want"])}
            one["right_block"] = one["block"] and one["hit"]
            one |= {"typo": bool(row.get("typo")), "draft": "review" in row}
        out.append(one)

    def mean(key: str, some: list[dict[str, t.Any]]) -> float | None:
        return round(sum(float(o[key]) for o in some) / len(some), 4) if some else None

    local = [o for o in out if o["local"]]

    def group(some: list[dict[str, t.Any]]) -> dict[str, t.Any]:
        return {
            "queries": len(some),
            "hit_at_3": mean("hit", some),
            "ndcg_at_10": mean("ndcg", some),
            "block": mean("block", some),
            "right_block": mean("right_block", some),
        }

    other = [o for o in out if not o["local"]]
    return {
        "all": group(local),
        "typo": group([o for o in local if o["typo"]]),
        "needs_native_review": group([o for o in local if o["draft"]]),
        "false_block": {"queries": len(other), "share": mean("block", other)},
        "slowest_seconds": max((o["seconds"] for o in out), default=None),
        "rows": out,
    }


def main(argv: list[str] | None = None) -> int:
    import datetime as dt  # pylint: disable=import-outside-toplevel

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path, help="write every query's row here")
    parser.add_argument("--queries", type=Path, default=QUERIES, help="the set to score")
    parser.add_argument("--held", action="store_true", help="score only the rows marked held")
    args = parser.parse_args(argv)
    find = local_block.lookup()
    if find is None:
        print("no local source: xoxd_search/local.py is not in this tree", file=sys.stderr)
        return 2
    rows = [row for row in load(args.queries) if bool(row.get("held")) is args.held]
    result = score(find, rows, dt.datetime.now(dt.timezone.utc))
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    missed = [o["q"] for o in result["rows"] if o["local"] and not o["hit"]]
    hidden = [o["q"] for o in result["rows"] if o["local"] and o["hit"] and not o["block"]]
    false = [o["q"] for o in result["rows"] if not o["local"] and o["block"]]
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))
    print("missed:", "; ".join(missed) or "none")
    print("found, not shown:", "; ".join(hidden) or "none")
    print("false block:", "; ".join(false) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
