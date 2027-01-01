# SPDX-License-Identifier: AGPL-3.0-or-later
"""The readers of the local index over recorded feeds (TIN-8889).

The fixtures were recorded on January 1, 2027 and cut to a few items. Mail
addresses, phone numbers and author names in them are made up."""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

from xoxd_search.sources import SourceError, fetch, jobs, rss, text, when  # noqa: E402
from xoxd_search.sources.registry import BY_NAME, SOURCES  # noqa: E402

FIXTURES = ROOT / "tests/fixtures"
UTC = dt.timezone.utc
NOW = dt.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)
FILES = {
    "toolbus-tools": "toolbus-cards.json",
    "toolbus-notices": "toolbus-notices.json",
    "dla-events": "local/dla-events.json",
    "lewiston-calendar": "local/lewiston-calendar.xml",
    "lewiston-news": "local/lewiston-news.xml",
    "sunjournal": "local/sunjournal.xml",
    "mainepublic": "local/mainepublic.xml",
}


def read(name: str, body: bytes | None = None):
    src = BY_NAME[name]
    body = (FIXTURES / FILES[name]).read_bytes() if body is None else body
    asked = []

    def get(url):
        asked.append(url)
        return body

    docs = src.read(src, get, NOW)
    assert asked == [src.url]
    return docs


# --- registry -----------------------------------------------------------------


def test_every_source_states_its_terms_and_every_off_one_its_reason():
    assert {s.name for s in SOURCES if s.enabled} == set(FILES)
    assert {s.name for s in SOURCES if not s.enabled} == {
        "auburn", "lewiston-library", "auburn-library", "la-metro-chamber",
    }
    for s in SOURCES:
        assert s.url.startswith("https://") and s.contact.startswith("https://") and s.terms and s.robots, s.name
        assert s.interval < s.stale_after < s.keep, s.name
        if s.enabled:
            assert s.read and s.licence_note, s.name
        else:
            assert re.match(r"(Check|Permission) needed: ", s.off_reason), s.name


def test_sources_whose_owner_limits_model_use_are_not_embedded():
    assert {s.name for s in SOURCES if s.embed} == {"toolbus-tools", "toolbus-notices", "dla-events", "mainepublic"}


# --- readers ------------------------------------------------------------------


@pytest.mark.parametrize("name", FILES)
def test_no_doc_holds_a_contact_detail_an_author_or_markup(name):
    for doc in read(name):
        shown = " ".join((doc.title, doc.text, doc.place, doc.match_terms))
        assert not re.search(r"@|\d{3}[-. ]\d{4}|https?:|<|A Reporter|&\w+;", shown), shown
        assert doc.expires_at > NOW and doc.title and doc.url.startswith("https://")


def test_tools_carry_their_page_and_the_jobs_they_do():
    docs = {d.title: d for d in read("toolbus-tools")}
    saw = docs["Circular Saw"]
    assert saw.kind == "tool" and saw.url == "https://members.greatfallstoolbus.org/tools/circular-saw"
    assert {"cut", "plywood"} <= set(saw.match_terms.split())
    assert saw.expires_at == NOW + dt.timedelta(days=7)
    assert "Singer" in docs["Sewing machine"].text
    # Availability changes by the minute and is not stored.
    assert all("vailable" not in d.text for d in docs.values())


def test_a_card_with_a_bad_slug_or_no_name_is_left_out():
    body = b'{"tools": [{"slug": "../admin", "name": "A"}, {"slug": "b", "name": ""}, 3, {"slug": "c", "name": "C"}]}'
    assert [d.title for d in read("toolbus-tools", body)] == ["C"]


def test_a_notice_becomes_an_event_when_it_has_one():
    (notice,) = read("toolbus-notices")
    assert notice.kind == "notice" and notice.starts_at is None
    # It leaves at the end of the day it is about.
    assert when.to_local(notice.expires_at).time() == dt.time(0)
    body = b"""{"notices": [{"title": "Sharpening night", "body": "Bring a blade.",
      "url": "https://members.greatfallstoolbus.org/notices/00000000-0000-4000-8000-000000000001", "date": "2027-01-07",
      "event": {"start": "2027-01-07T20:00:00.000Z", "end": null, "place": "The shop"}},
      {"title": "Elsewhere", "body": "", "date": "2027-01-07", "url": "https://example.org/1"}]}"""
    (event,) = read("toolbus-notices", body)
    assert (event.kind, event.place, event.ends_at) == ("event", "The shop", None)
    # No end given: it leaves the list at the end of its Eastern day.
    assert event.expires_at == dt.datetime(2027, 1, 8, 5, 0, tzinfo=UTC)


def test_downtown_events_keep_time_and_place():
    (event,) = read("dla-events")
    assert event.title == "Rod Stewart tribute concert Feb. 13"
    assert event.place == "Franco Center, 46 Cedar Street, Lewiston"
    assert event.starts_at == dt.datetime(2027, 2, 14, 0, 0, tzinfo=UTC)
    assert event.expires_at == event.ends_at == dt.datetime(2027, 2, 14, 2, 0, tzinfo=UTC)
    assert len(event.text) <= 300


def test_downtown_events_follow_pages_on_the_same_host_only():
    src = BY_NAME["dla-events"]
    asked = []

    def get(url):
        asked.append(url)
        following = "https://downtownlewiston.com/2" if len(asked) == 1 else "https://example.org/3"
        return b'{"events": [], "next_rest_url": "%s"}' % following.encode()

    assert src.read(src, get, NOW) == []
    assert asked == [src.url, "https://downtownlewiston.com/2"]


def test_city_calendar_times_are_eastern_and_a_filler_end_is_no_end():
    first, second, third = read("lewiston-calendar")
    assert first.title == "Inauguration for Elected Officials"
    assert first.starts_at == dt.datetime(2027, 1, 5, 0, 30, tzinfo=UTC)
    assert first.ends_at is None and first.expires_at == dt.datetime(2027, 1, 5, 5, 0, tzinfo=UTC)
    assert first.place == "The Clarion Hotel, 490 Pleasant Street, Lewiston, ME 04240"
    assert second.ends_at == second.expires_at == dt.datetime(2027, 1, 5, 21, 0, tzinfo=UTC)
    assert second.text == "" and third.title == "City Council Workshop & Meeting"


def test_an_empty_news_flash_is_an_empty_list():
    assert read("lewiston-news") == []


def test_news_is_headline_short_excerpt_and_link():
    docs = read("sunjournal")
    assert [d.title[:11] for d in docs] == ["Coast Guard", "Maine Marin"]  # the obituary is left out
    for doc in docs + read("mainepublic"):
        assert doc.kind == "news" and len(doc.text) <= rss.EXCERPT_CHARS and doc.published_at
        assert doc.expires_at == doc.published_at + dt.timedelta(days=14)


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("body", [b"", b"<html>Just a moment...</html>", b"{}", b"[]", b'{"tools": 1}'])
def test_a_reply_that_is_not_the_feed_is_a_failure(name, body):
    with pytest.raises(SourceError):
        read(name, body)


def test_a_feed_with_an_entity_is_refused():
    with pytest.raises(SourceError):
        rss.items(b'<!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>')


# --- text and time ------------------------------------------------------------


def test_scrub_takes_contact_details_and_leaves_numbers():
    assert text.scrub("Call (555) 555-0100, 555.555.0100 or +1 555 555 0100 now") == "Call , or now"
    assert text.scrub("Write a.b+c@mail.example.org or see www.example.org/x") == "Write or see"
    assert text.scrub("Route 202, 2026-2027, $1,200, January 4, 2027") == "Route 202, 2026-2027, $1,200, January 4, 2027"


def test_eastern_time_turns_with_the_clocks():
    for local, utc_hour in (
        (dt.datetime(2027, 3, 14, 1, 59), 6), (dt.datetime(2027, 3, 14, 3, 0), 7),
        (dt.datetime(2027, 10, 31, 12, 0), 16), (dt.datetime(2027, 11, 7, 12, 0), 17),
    ):
        moment = when.to_utc(local)
        assert moment.hour == utc_hour and when.to_local(moment) == local


def test_job_words_follow_the_name():
    assert "plywood" in jobs.terms("Jigsaw") and "pipe" in jobs.terms("Sawzall")
    assert jobs.terms("Karaoke machine") == "sing singing party"
    assert jobs.terms("Carpenter") == ""


# --- robots and fetching --------------------------------------------------------


def test_robots_groups_join_and_the_longest_rule_wins():
    r = fetch.Robots("User-agent: *\nDisallow: /a\n\nUser-agent: other\nDisallow: /\n\nUser-agent: *\nAllow: /a/b$\nDisallow: /*?x=\n")
    assert [r.allows(p) for p in ("/", "/a", "/a/b", "/a/bc", "/z?x=1")] == [True, False, True, False, False]
    assert not fetch.Robots("User-agent: XOXD-search-local\nDisallow: /\nUser-agent: *\nAllow: /").allows("/")


def test_the_city_file_opens_the_feed_to_us_and_closes_rss_aspx():
    r = fetch.Robots((FIXTURES / "local/lewiston-robots.txt").read_text())
    path = "/RSSFeed.aspx?ModID=58&CID=All-calendar.xml"
    assert r.allows(path) and not r.allows("/RSS.aspx") and r.delay == 10
    assert not fetch.Robots((FIXTURES / "local/lewiston-robots.txt").read_text(), "OAI-SearchBot").allows(path)


class Web:
    def __init__(self, pages):
        self.pages, self.asked, self.time, self.waits = pages, [], 0.0, []

    def __call__(self, host, path, max_bytes):
        self.asked.append(host + path)
        return fetch.Reply(*self.pages.get(host + path, (404, "", b"")))

    def pause(self, seconds):
        self.waits.append(seconds)
        self.time += seconds

    def fetcher(self):
        return fetch.Fetcher(self, clock=lambda: self.time, pause=self.pause)


def test_fetch_reads_robots_once_and_keeps_the_crawl_delay():
    web = Web({"a.org/robots.txt": (200, "", b"User-agent: *\nCrawl-delay: 10\nDisallow: /no"), "a.org/x": (200, "", b"X")})
    f = web.fetcher()
    assert f.get("https://a.org/x") == f.get("https://a.org/x") == b"X"
    assert web.asked == ["a.org/robots.txt", "a.org/x", "a.org/x"] and web.waits == [10, 10]
    with pytest.raises(SourceError, match="robots"):
        f.get("https://a.org/no")
    assert len(web.asked) == 3


def test_no_robots_file_is_no_rule_and_an_unreadable_one_closes_the_host():
    assert Web({"a.org/x": (200, "", b"X")}).fetcher().get("https://a.org/x") == b"X"
    for status in (500, 429):
        web = Web({"a.org/robots.txt": (status, "", b""), "a.org/x": (200, "", b"X")})
        f = web.fetcher()
        for _ in range(2):
            with pytest.raises(SourceError):
                f.get("https://a.org/x")
        assert web.asked == ["a.org/robots.txt"]


def test_redirects_stay_on_the_host_and_under_the_rules():
    web = Web({
        "a.org/robots.txt": (200, "", b"User-agent: *\nDisallow: /no"),
        "a.org/ok": (301, "/x", b""), "a.org/x": (200, "", b"X"),
        "a.org/off": (302, "https://b.org/x", b""), "a.org/plain": (302, "http://a.org/x", b""),
        "a.org/closed": (302, "/no", b""), "a.org/loop": (302, "/loop", b""),
    })
    f = web.fetcher()
    assert f.get("https://a.org/ok") == b"X"
    for path in ("off", "plain", "closed", "loop", "missing"):
        with pytest.raises(SourceError):
            f.get("https://a.org/" + path)
    with pytest.raises(SourceError):
        f.get("http://a.org/x")
    assert not [a for a in web.asked if a.startswith("b.org") or a == "a.org/no"]


def test_a_doc_has_no_field_for_an_author_or_a_picture():
    from xoxd_search.sources import Doc

    assert {f.name for f in dataclasses.fields(Doc)} == {
        "kind", "title", "url", "expires_at", "text", "match_terms", "place", "starts_at", "ends_at", "published_at",
    }
