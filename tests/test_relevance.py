# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local query set and its scorer (TIN-8889). The scores of a real source
come from ``python tests/relevance/score.py``, not from this test."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent / "relevance"))

import near_grid  # noqa: E402
import score  # noqa: E402

from xoxd_search import place  # noqa: E402
from xoxd_search.sources import jobs  # noqa: E402

ROWS = score.load()
LOCAL = [r for r in ROWS if r["local"]]
NOW = dt.datetime(2027, 1, 6, 17, 0, tzinfo=dt.timezone.utc)


@dataclasses.dataclass
class Item:
    kind: str
    title: str
    url: str
    snippet: str = ""
    place: str = ""
    starts_at: object = None
    ends_at: object = None
    score: float = 1.0


@dataclasses.dataclass
class Answer:
    items: list
    strong: bool


def test_the_set_covers_kinds_typos_and_six_languages():
    assert len(LOCAL) >= 100 and len(ROWS) - len(LOCAL) >= 25
    assert len({r["q"] for r in ROWS}) == len(ROWS)
    assert set(Counter(r["lang"] for r in LOCAL)) == {"en", "so", "fr", "pt", "ar", "es"}
    assert sum(bool(r.get("typo")) for r in LOCAL) >= 15
    assert {k for r in LOCAL for k in r["kinds"]} == {"tool", "event", "business", "news", "page", "notice"}


def test_every_row_that_is_not_english_waits_for_a_native_reader():
    for row in ROWS:
        assert (row.get("review") == "needs native review") is (row["lang"] != "en"), row["q"]


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["q"])
def test_the_place_module_reads_each_row_as_the_set_says(row):
    got = place.read(row["q"], row["lang"])
    if row["local"]:
        assert got.intent == row.get("intent") and not got.elsewhere
    else:
        # A name of this area that no source answers, such as "auburn public
        # library events", has an intent and still must show no block.
        assert got.intent == row.get("intent") and got.reading is None and got.web_query == row["q"]



# Everyday words for the Tool Bus's tools, written before sources/jobs.py was
# tuned on the rows that are not held.
TOOLS = score.load(score.QUERIES.with_name("tools.jsonl"))
LISTED = [
    row["name"]
    for row in json.loads((Path(__file__).absolute().parent / "fixtures/toolbus-cards.json").read_text())["tools"]
]


# Rows of an independent reader, who had not seen the table.
THEIRS = [r for r in TOOLS if r.get("by") == "written by another person"]


def test_the_tool_set_has_many_other_queries_and_holds_a_third_back():
    assert len({r["q"] for r in TOOLS}) == len(TOOLS) >= 140
    assert not {r["q"] for r in TOOLS} & {r["q"] for r in ROWS}
    ours = [r for r in TOOLS if "by" not in r]
    assert len(THEIRS) >= 50 and len(THEIRS) + len(ours) == len(TOOLS) and not any(r.get("held") for r in THEIRS)
    for half in (True, False):
        some = [r for r in ours if r["local"] is half]
        assert len(some) >= 44 and 0.29 <= sum(bool(r.get("held")) for r in some) / len(some) <= 0.35
    for row in TOOLS:
        assert (row.get("review") == "needs native review") is (row["lang"] != "en"), row["q"]


def test_the_grid_texts_are_the_live_ones_and_its_halves_do_not_meet(tmp_path, capsys):
    assert near_grid.main(["texts"]) == 0
    texts = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    named = {r["title"]: r["text"] for r in texts if r["kind"] == "tool"}
    assert set(named) == set(LISTED)
    assert named["Hand saw"].startswith("Hand saw. ") and named["Hand saw"].endswith(" Build and fix")
    asked = {r["text"] for r in texts if r["kind"] == "query"}
    # Words answer the first two, and the deny list keeps out the next two.
    assert asked.isdisjoint({"power saw", "drill", "sand old floor", "cut a gas pipe"}) and "taladro" in asked
    reach, _, _ = near_grid.sort_out(near_grid.all_queries())
    tune, held = near_grid.halves(reach)
    assert len(tune) + len(held) == len(reach) and not {r["q"] for r in tune} & {r["q"] for r in held}

    # Made-up vectors: a need points at its tool, a saw film halfway at a saw.
    def vector(*on):
        return [1 / len(on) ** 0.5 if at in on else 0.0 for at in range(1024)]

    spot = {title: at for at, title in enumerate(named)}
    made = {r["text"]: vector(spot[r["title"]]) for r in texts if r["kind"] == "tool"}
    listed = near_grid.tools()
    rows = [
        {"q": "taladro", "text": "taladro", "local": True, "kinds": ["tool"], "words": ["drill"]},
        {"q": "saw movie", "text": "saw movie", "local": False},
    ]
    made |= {"taladro": vector(spot["DeWalt Cordless Drill (18v)"]), "saw movie": vector(spot["Hand saw"], 900, 901, 902)}
    near = near_grid.nearness(rows, listed, made)
    assert near_grid.count(near, listed, 0.3, 0.1) == {"found": ["taladro"], "wrong": [], "false": ["saw movie"]}
    assert near_grid.count(near, listed, 0.6, 0.1) == {"found": ["taladro"], "wrong": [], "false": []}
    point = near_grid.proposed(near, listed)
    assert point and not near_grid.count(near, listed, *point)["false"]
    stale = tmp_path / "v.jsonl"
    stale.write_text(json.dumps({"text": "taladro", "vector": made["taladro"]}) + "\n")
    with pytest.raises(SystemExit, match="have no vector"):
        near_grid.main(["grid", str(stale)])


@pytest.mark.parametrize("row", [r for r in TOOLS if not r["local"]], ids=lambda r: r["q"])
def test_a_query_for_something_else_names_no_tool(row):
    assert not [name for name in LISTED if jobs.does(name, jobs.asked(row["q"]))]
    assert place.read(row["q"], "en").web_query == row["q"]


def test_ndcg_by_hand():
    assert score.ndcg([True], 1) == 1
    assert score.ndcg([False, True], 1) == pytest.approx(1 / math.log2(3))
    assert score.ndcg([True, True], 1) == 1  # no more than the full answer
    assert score.ndcg([True], 3) == pytest.approx(1 / (1 + 1 / math.log2(3) + 0.5))
    assert score.ndcg([], 2) == 0
    assert score.ndcg([False] * 10 + [True], 1) == 0


ROWS_SMALL = [
    {"q": "drill", "lang": "en", "local": True, "kinds": ["tool"], "words": ["drill"], "want": 1},
    {"q": "dril", "lang": "en", "local": True, "kinds": ["tool"], "words": ["drill"], "want": 1, "typo": True},
    {"q": "python tutorial", "lang": "en", "local": False},
    {"q": "table of elements", "lang": "en", "local": False},
]


def test_the_scorer_counts_hits_ranks_and_false_blocks():
    saw = Item("tool", "Table saw", "https://t.example.org/saw")
    drill = Item("tool", "Cordless drill", "https://t.example.org/drill")
    answers = {"drill": Answer([saw, drill], True), "table of elements": Answer([saw], True)}
    got = score.score(lambda q, *_: answers.get(q, Answer([], False)), ROWS_SMALL, NOW)
    assert got["all"] == {"queries": 2, "hit_at_3": 0.5, "ndcg_at_10": round(1 / math.log2(3) / 2, 4), "block": 0.5,
                          "right_block": 0.5}  # fmt: skip
    assert got["typo"]["hit_at_3"] == 0
    assert got["false_block"] == {"queries": 2, "share": 0.5}
    assert got["needs_native_review"]["queries"] == 0


def test_a_right_item_needs_the_kind_and_a_word():
    row = ROWS_SMALL[0]
    assert score.right(Item("tool", "Dríll", "https://t.example.org/"), row)
    assert not score.right(Item("page", "Drill", "https://t.example.org/"), row)
    assert not score.right(Item("tool", "Saw", "https://t.example.org/"), row)


def test_the_command_says_when_no_source_is_there(monkeypatch, capsys):
    monkeypatch.setattr(score.local_block, "lookup", lambda: None)
    assert score.main([]) == 2
    assert "local.py" in capsys.readouterr().err
