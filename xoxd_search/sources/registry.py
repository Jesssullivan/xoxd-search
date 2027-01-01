# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every source of the local index (TIN-8889).

The terms and robots notes are what was read on January 1, 2027. ``fetch.py``
reads each host's robots.txt again on every run and obeys it, so a changed
rule stops the reader with no release. The members host of the Tool Bus is the
one exception: see ``fetch.py``. A source that is off names its reason and is
never asked.

``embed`` is a choice per owner. The City of Lewiston closes its feed path to
named AI crawlers. Its file does not name this reader, which reads the feed for
word search, and the city's text stays out of the embeddings. The Sun Journal's
robots file allows search use and grants nothing on input to models, so its
text stays out too. Items of both are matched by words alone.
"""

from __future__ import annotations

import datetime as dt

from . import Source, dla, lewiston, mainepublic, sunjournal, toolbus

MINUTES = dt.timedelta(minutes=1)
HOURS = dt.timedelta(hours=1)
DAYS = dt.timedelta(days=1)

_CITY_ROBOTS = (
    "RSSFeed.aspx is open to agents the file does not name, with a 10 second crawl delay. "
    "It is closed to a list of named AI crawlers, so the city's text is never sent to the embedder."
)
_MEMBERS_ROBOTS = (
    "Allow: / when read by hand. The reader asks for the two public feeds alone, follows no redirect "
    "and does not read the file."
)
_NEWS_NOTE = "Headline, short excerpt and link only. No model summary."

SOURCES: tuple[Source, ...] = (
    Source(
        name="toolbus-tools",
        title="Great Falls Tool Bus tools",
        url="https://members.greatfallstoolbus.org/tools/cards.json",
        terms="The club publishes the feed for its public site. No separate reuse terms were found.",
        robots=_MEMBERS_ROBOTS,
        contact="https://greatfallstoolbus.org/",
        licence_note="Public tool list of the Great Falls Tool Bus.",
        area="Great Falls Tool Bus",
        interval=10 * MINUTES,
        stale_after=2 * HOURS,
        min_items=1,
        embed=True,
        read=toolbus.read_tools,
    ),
    Source(
        name="toolbus-notices",
        title="Great Falls Tool Bus notices",
        url="https://members.greatfallstoolbus.org/notices.json",
        terms="The club publishes the feed for its public site. No separate reuse terms were found.",
        robots=_MEMBERS_ROBOTS,
        contact="https://greatfallstoolbus.org/",
        licence_note="Public notices of the Great Falls Tool Bus.",
        area="Great Falls Tool Bus",
        interval=10 * MINUTES,
        stale_after=2 * HOURS,
        keep=3 * DAYS,
        embed=True,
        read=toolbus.read_notices,
    ),
    Source(
        name="dla-events",
        title="Downtown Lewiston Association events",
        url="https://downtownlewiston.com/wp-json/tribe/events/v1/events?per_page=50",
        terms="No reuse terms were found with the feed.",
        robots="Open. Only shop and admin paths are closed.",
        contact="https://downtownlewiston.com/",
        licence_note="Event facts, a short excerpt and a link to the association's page.",
        area="Downtown Lewiston",
        embed=True,
        read=dla.read,
    ),
    Source(
        name="lewiston-calendar",
        title="City of Lewiston calendar",
        url="https://www.lewistonmaine.gov/RSSFeed.aspx?ModID=58&CID=All-calendar.xml",
        terms="No reuse terms were found with the feed.",
        robots=_CITY_ROBOTS,
        contact="https://www.lewistonmaine.gov/",
        licence_note="Event facts, a short excerpt and a link to the city's page.",
        area="Lewiston",
        interval=3 * HOURS,
        stale_after=12 * HOURS,
        read=lewiston.read_calendar,
    ),
    Source(
        name="lewiston-news",
        title="City of Lewiston news",
        url="https://www.lewistonmaine.gov/RSSFeed.aspx?ModID=1&CID=All-newsflash.xml",
        terms="No reuse terms were found with the feed.",
        robots=_CITY_ROBOTS,
        contact="https://www.lewistonmaine.gov/",
        licence_note=_NEWS_NOTE,
        area="Lewiston",
        interval=3 * HOURS,
        stale_after=12 * HOURS,
        keep=30 * DAYS,
        accumulate=True,
        read=lewiston.read_news,
    ),
    Source(
        name="sunjournal",
        title="Sun Journal",
        url="https://www.sunjournal.com/feed/",
        terms=(
            "Content signals in robots.txt: search=yes, ai-train=no, use=reference. Search there means links "
            "and short excerpts, and not AI summaries. The site's terms page was not read."
        ),
        robots="Open to agents the file does not name.",
        contact="https://www.sunjournal.com/",
        licence_note=_NEWS_NOTE,
        area="Central and Western Maine",
        keep=14 * DAYS,
        min_items=1,
        accumulate=True,
        read=sunjournal.read,
    ),
    Source(
        name="mainepublic",
        title="Maine Public",
        url="https://www.mainepublic.org/news.rss",
        terms="No reuse terms were found with the feed. The site's terms page was not read.",
        robots="Open, also to named AI search crawlers. Training crawlers are refused.",
        contact="https://www.mainepublic.org/",
        licence_note=_NEWS_NOTE,
        area="Maine",
        keep=14 * DAYS,
        min_items=1,
        accumulate=True,
        embed=True,
        read=mainepublic.read,
    ),
    Source(
        name="auburn",
        title="City of Auburn",
        url="https://www.auburnmaine.gov/",
        terms="Not read.",
        robots="Not read.",
        contact="https://www.auburnmaine.gov/",
        licence_note="",
        area="Auburn",
        off_reason="Check needed: no feed was found. The calendar is a web page.",
    ),
    Source(
        name="lewiston-library",
        title="Lewiston Public Library",
        url="https://lplonline.org/events/",
        terms="Not read.",
        robots="Not read.",
        contact="https://lplonline.org/",
        licence_note="",
        area="Lewiston",
        off_reason="Check needed: the events page links no feed.",
    ),
    Source(
        name="auburn-library",
        title="Auburn Public Library",
        url="https://auburnpubliclibrary.org/",
        terms="Not read.",
        robots="Not read.",
        contact="https://auburnpubliclibrary.org/",
        licence_note="",
        area="Auburn",
        off_reason="Check needed: events are single web pages and no feed was found.",
    ),
    Source(
        name="la-metro-chamber",
        title="LA Metro Chamber",
        url="https://lametrochamber.com/",
        terms="Not read.",
        robots="Not read for this registry.",
        contact="https://lametrochamber.com/",
        licence_note="",
        area="Lewiston-Auburn",
        off_reason="Permission needed: the calendar refused scripted readers, so the Chamber is to be asked for a feed.",
    ),
)

BY_NAME = {s.name: s for s in SOURCES}
