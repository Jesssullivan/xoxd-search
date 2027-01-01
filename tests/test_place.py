# SPDX-License-Identifier: AGPL-3.0-or-later
"""Place sense: LA as Lewiston-Auburn, the intent list and the other Lewistons (TIN-8889)."""

from __future__ import annotations

import pytest

from xoxd_search import place

LANGS = {"en", "so", "fr", "pt", "ar", "es"}


@pytest.mark.parametrize(
    "query, web, other",
    [
        ("LA events", "events Lewiston Auburn Maine", "Los Angeles events"),
        ("la events", "events Lewiston Auburn Maine", "Los Angeles events"),
        ("events in la", "events Lewiston Auburn Maine", "events in Los Angeles"),
        ("la events this weekend", "events this weekend Lewiston Auburn Maine", "Los Angeles events this weekend"),
        ("la restaurants", "restaurants Lewiston Auburn Maine", "Los Angeles restaurants"),
        ("LA pizza", "pizza Lewiston Auburn Maine", "Los Angeles pizza"),
        ("L/A chamber", "chamber Lewiston Auburn Maine", "Los Angeles chamber"),
        ("LA Maine", "Lewiston Auburn Maine", "Los Angeles Maine"),
        ("LA", "Lewiston Auburn Maine", "Los Angeles"),
        ("LA Maine school district jobs", "school district jobs Lewiston Auburn Maine", "Los Angeles Maine school district jobs"),
        ("LA superior court Maine", "superior court Lewiston Auburn Maine", "Los Angeles superior court Maine"),
        ("L/A school district jobs", "school district jobs Lewiston Auburn Maine", "Los Angeles school district jobs"),
        ("L/A school district", "school district Lewiston Auburn Maine", "Los Angeles school district"),
        ("events in la january", "events january Lewiston Auburn Maine", "events in Los Angeles january"),
        ("library in la hours", "library hours Lewiston Auburn Maine", "library in Los Angeles hours"),
        ("jobs in la hiring now", "jobs hiring now Lewiston Auburn Maine", "jobs in Los Angeles hiring now"),
        ("things to do in la with kids", "things to do with kids Lewiston Auburn Maine", "things to do in Los Angeles with kids"),
    ],
)
def test_la_is_lewiston_auburn_with_a_way_to_los_angeles(query, web, other):
    got = place.read(query, "en-US")
    assert (got.reading, got.web_query, got.other_query) == ("la", web, other)
    # The link's own search is not read as local again.
    assert place.read(other, "en-US").web_query == other or "maine" in other.lower()


@pytest.mark.parametrize(
    "query, lang",
    [
        ("la biblioteca", "es"),
        ("la bibliothèque", "fr"),
        ("la biblioteca", "all"),
        ("LA BIBLIOTECA", "all"),
        ("la events", "fr"),
        ("la pizza", "en"),
        ("la pizza", "all"),
        ("la bibliothèque", "all"),
        ("la boulangerie", "en"),
        ("events in la paz", "en"),
        ("events in la jolla january", "en"),
        ("eventos en la biblioteca enero", "all"),
        ("L.A. school district jobs", "en"),
        ("Restaurants in La Crosse", "en"),
        ("LA restaurants Santa Monica", "en"),
        ("LA pizza Koreatown", "en"),
        ("la restaurants venice beach", "en"),
        ("LA Unified School District jobs", "en"),
        ("LA school district jobs", "en"),
        ("LAUSD jobs", "en"),
        ("LA sheriff jobs", "en"),
        ("wax la cuno", "all"),
        ("la", "en"),
        ("LA Lakers news", "en"),
        ("LA Times", "en"),
        ("LA county jobs", "en"),
        ("LA riots", "en"),
        ("Lafayette, LA events", "en"),
        ("Lake Charles LA news", "en"),
        ("new orleans LA events", "en"),
    ],
)
def test_the_article_los_angeles_names_and_louisiana_stay_as_typed(query, lang):
    got = place.read(query, lang)
    assert (got.reading, got.web_query, got.local_query) == (None, query, query)


@pytest.mark.parametrize(
    "query, lang, web, local, intent",
    [
        ("plumber near me", "en", "plumber Lewiston Maine", "plumber", "plumber"),
        ("events this weekend", "en", "events this weekend Lewiston Maine", "events this weekend", "events"),
        ("snow ban", "en", "snow ban Lewiston Maine", "snow ban", "snow_ban"),
        ("plombier près de moi", "fr", "plombier Lewiston Maine", "plumber", "plumber"),
        ("plomero cerca de mí", "es", "plomero Lewiston Maine", "plumber", "plumber"),
        ("wararka maanta", "all", "wararka maanta Lewiston Maine", "news", "news"),
        ("أخبار محلية", "ar", "أخبار محلية Lewiston Maine", "news", "news"),
        ("câmara de comércio", "pt", "câmara de comércio Lewiston Maine", "chamber of commerce", "chamber"),
    ],
)
def test_a_query_of_listed_words_only_is_searched_here(query, lang, web, local, intent):
    got = place.read(query, lang)
    assert (got.web_query, got.local_query, got.intent, got.reading) == (web, local, intent, "intent")
    assert got.other_query == query


@pytest.mark.parametrize(
    "query",
    [
        "python tutorial",
        "news about ukraine",
        "javascript events",
        "events in boston",
        "plumber seattle",
        '"snow ban"',
        "news site:example.org",
        "events -concerts",
        "x" * 200,
        "",
    ],
)
def test_any_other_word_or_operator_leaves_the_query_alone(query):
    got = place.read(query, "en")
    assert got.web_query == query and got.reading is None


def test_search_everywhere_and_a_bang_switch_the_reading_off():
    for got in (place.read("plumber", "en", anywhere=True), place.read("plumber", "en", plain=True)):
        assert got.web_query == "plumber" and got.reading is None
    assert place.read("plumber", "en", anywhere=True).block
    assert not place.read("plumber", "en", plain=True).block


def test_a_query_that_names_the_town_goes_out_as_typed():
    got = place.read("events in lewiston", "en")
    assert got.web_query == "events in lewiston" and got.reading is None
    assert got.intent == "events" and got.whole_kind and got.orders


@pytest.mark.parametrize("query", ["LA restaurants Santa Monica", "LA Lakers news", "LA Unified jobs", "LA jobs orleans"])
def test_the_other_la_is_another_place(query):
    assert place.read(query, "en").elsewhere


@pytest.mark.parametrize(
    "query", ["lewiston tribune", "Lewiston Morning Tribune news", "lewiston porter school", "Lewiston-Porter events"]
)
def test_papers_and_schools_of_the_other_lewistons_are_not_ours(query):
    got = place.read(query, "en")
    assert got.web_query == query and got.elsewhere and not got.orders
    found = rows("Lewiston Tribune", "Lewiston-Porter schools", "Lewiston, Maine")
    assert names(place.order(found, got)) == names(found)
    ours = place.order(found, place.read("lewiston news", "en"))
    assert names(ours) == ["Lewiston, Maine", "Lewiston Tribune", "Lewiston-Porter schools"]


@pytest.mark.parametrize("query", ["LA Maine school district jobs", "L/A school district jobs", "LA superior court Maine"])
def test_maine_or_l_slash_a_wins_over_a_los_angeles_word(query):
    got = place.read(query, "en")
    assert not got.elsewhere and got.orders and got.block


@pytest.mark.parametrize("query", ["evnts in lewiston", "events this weeknd lewiston", "events tonite"])
def test_a_misspelled_search_for_events_is_read_and_sent_as_typed(query):
    got = place.read(query, "en")
    assert got.intent == "events" and got.whole_kind and got.web_query.startswith(query)


@pytest.mark.parametrize(
    "query, local",
    [
        ("eventos hoy", "events today"),
        ("eventos mañana", "events tomorrow"),
        ("qué hacer este fin de semana", "events weekend"),
        ("événements ce week-end", "events weekend"),
        ("sorties demain", "events tomorrow"),
        ("concerts ce soir", "events tonight"),
        ("eventos hoje", "events today"),
        ("o que fazer amanhã", "events tomorrow"),
        ("eventos no próximo fim de semana", "events next weekend"),
        ("فعاليات اليوم", "events today"),
        ("فعاليات غدا", "events tomorrow"),
        ("فعاليات نهاية الأسبوع", "events weekend"),
        ("dhacdooyin maanta", "events today"),
        ("dhacdooyinka berri", "events tomorrow"),
        ("dhacdooyin dhammaadka toddobaadka", "events weekend"),
        ("eventos", "events"),
    ],
)
def test_a_search_for_events_keeps_its_day_in_every_language(query, local):
    got = place.read(query, "all")
    assert (got.local_query, got.intent, got.whole_kind) == (local, "events", True)
    assert got.web_query == f"{query} Lewiston Maine"


@pytest.mark.parametrize(
    "query", ["events monday", "events on saturday", "events january 4", "events next weekend", "what to do today", "events in may"]
)
def test_a_weekday_or_a_date_is_read_beside_events(query):
    got = place.read(query, "en")
    assert got.whole_kind and got.local_query == query and got.reading == "intent"


@pytest.mark.parametrize("query", ["news monday", "pizza friday", "friday", "black friday events", "what to do with old paint", "the weeknd news"])
def test_a_weekday_beside_anything_else_is_a_word_like_any_other(query):
    got = place.read(query, "en")
    assert got.reading is None and not got.whole_kind and got.web_query == query


@pytest.mark.parametrize(
    "query, away",
    [
        ("lisbon maine events", False),
        ("Lisbon, ME events", False),
        ("lisbon falls events", False),
        ("lisbon street lewiston", False),
        ("lisbon events", True),
        ("lisbon portugal", True),
        ("portland maine events", True),
        ("lewistown events", True),
        ("lewistown montana", True),
        ("lewistown maine events", False),
    ],
)
def test_lisbon_in_maine_is_near_and_lewistown_is_elsewhere(query, away):
    got = place.read(query, "en")
    assert got.elsewhere is away and not (away and got.orders)


def test_every_list_has_the_six_languages_and_marks_the_drafts():
    for intent in place.WORDS["intents"]:
        assert set(intent["phrases"]) == LANGS, intent["id"]
        assert set(intent["kinds"]) <= {"tool", "event", "business", "news", "page", "notice"}
        assert place.read(intent["canonical"], "en").intent, intent["id"]
    assert {k for k, v in place.WORDS["review"].items() if v == "needs native review"} == LANGS - {"en"}


def test_no_somali_word_that_is_an_english_word_is_listed():
    # "war" is news in Somali and war in English.
    assert ("war",) not in place.PHRASES


def rows(*titles):
    return [{"title": t, "url": f"https://r{i}.test/", "content": ""} for i, t in enumerate(titles)]


def names(results):
    return [r["title"] for r in results]


def test_idaho_and_new_york_go_below_maine_and_nothing_else_moves():
    found = rows("Lewiston, Idaho", "a", "Lewiston NY hotels", "Lewiston, Maine", "b", "Lewiston (New York)")
    before = list(found)
    got = place.order(found, place.read("lewiston hotels", "en"))
    assert names(got) == ["a", "Lewiston, Maine", "Lewiston, Idaho", "Lewiston NY hotels", "b", "Lewiston (New York)"]
    assert found == before and got is not found


@pytest.mark.parametrize("query", ["lewiston idaho hotels", "lewiston ny", "lewiston clarkston bridge", "hotels"])
def test_a_named_place_or_no_place_keeps_the_order(query):
    found = rows("Lewiston, Idaho", "Lewiston, Maine")
    assert names(place.order(found, place.read(query, "en"))) == names(found)


def test_order_needs_a_maine_result_and_a_reading():
    found = rows("Lewiston, Idaho", "a")
    assert names(place.order(found, place.read("lewiston", "en"))) == names(found)
    assert names(place.order(found, None)) == names(found)


def test_order_reads_hosts_and_result_objects():
    class Result:
        def __init__(self, url):
            self.url, self.title, self.content = url, "City", None

    found = [Result("https://www.cityoflewiston.org/"), Result("https://www.lewistonmaine.gov/")]
    assert place.order(found, place.read("lewiston", "en")) == found[::-1]
