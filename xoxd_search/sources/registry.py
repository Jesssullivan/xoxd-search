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
text stays out too. The Maine Morning Star's file says the same and its text
stays out. Items of all three are matched by words alone.
"""

from __future__ import annotations

import datetime as dt

from . import Source, auburn, dla, lewiston, lpl, mainepublic, morningstar, sunjournal, toolbus

MINUTES = dt.timedelta(minutes=1)
HOURS = dt.timedelta(hours=1)
DAYS = dt.timedelta(days=1)

_CITY_TERMS = (
    "No reuse terms were found with the feed. https://www.lewistonmaine.gov/site/copyright says: "
    "\"All content © 2006-2027 Lewiston, ME and its representatives. All rights reserved.\""
)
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
        terms=_CITY_TERMS,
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
        terms=_CITY_TERMS,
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
        name="lewiston-alerts",
        title="City of Lewiston alerts",
        url="https://www.lewistonmaine.gov/RSSFeed.aspx?ModID=63&CID=All-0",
        terms=_CITY_TERMS,
        robots=_CITY_ROBOTS,
        contact="https://www.lewistonmaine.gov/AlertCenter.aspx",
        licence_note="Alert title, a short excerpt and a link to the city's page.",
        area="Lewiston",
        # An alert that is over must not stay. An empty feed takes no row away,
        # so each one goes this soon after it was last read.
        interval=MINUTES * 30,
        stale_after=2 * HOURS,
        keep=3 * HOURS,
        read=lewiston.read_alerts,
    ),
    Source(
        name="auburn",
        title="City of Auburn calendar",
        url=(
            "https://www.auburnmaine.gov/_assets_/plugins/revizeCalendar/calendar_data_handler.php"
            "?webspace=auburnme&relative_revize_url=%2F%2Fcms2.revize.com&protocol=https%3A"
        ),
        terms="No reuse terms were found. It is the JSON that the public calendar page loads, and no feed is announced.",
        robots="The site has no robots.txt: it answers 404.",
        contact="https://www.auburnmaine.gov/",
        licence_note="Event facts, a short excerpt and a link to the city's page.",
        area="Auburn",
        interval=3 * HOURS,
        stale_after=12 * HOURS,
        min_items=1,
        embed=True,
        read=auburn.read,
    ),
    Source(
        name="lewiston-library",
        title="Lewiston Public Library events",
        url=(
            "https://lplonline.org/wp-json/wp/v2/event"
            "?per_page=100&orderby=modified&_fields=link,title,meta,content,class_list"
        ),
        terms="No reuse terms were found with the feed or under the library's policies.",
        robots="Open. Only one image crawler is refused.",
        contact="https://lplonline.org/",
        licence_note="Event facts, a short excerpt and a link to the library's page.",
        area="Lewiston Public Library",
        interval=3 * HOURS,
        stale_after=12 * HOURS,
        min_items=1,
        embed=True,
        read=lpl.read,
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
        name="maine-morning-star",
        title="Maine Morning Star",
        url="https://mainemorningstar.com/feed/localFeed/",
        terms=(
            "Content signals in robots.txt: search=yes, ai-train=no, use=reference. Its stories are CC BY-NC-ND 4.0 "
            "with credit and a link."
        ),
        robots="Open to agents the file does not name.",
        contact="https://mainemorningstar.com/",
        licence_note=_NEWS_NOTE,
        area="Maine",
        interval=3 * HOURS,
        stale_after=12 * HOURS,
        keep=14 * DAYS,
        min_items=1,
        accumulate=True,
        read=morningstar.read,
    ),
    Source(
        name="auburn-news",
        title="City of Auburn news",
        url="https://www.auburnmaine.gov/newslist.php",
        terms="Not read.",
        robots="The site has no robots.txt: it answers 404.",
        contact="https://www.auburnmaine.gov/",
        licence_note="",
        area="Auburn",
        off_reason="Check needed: news, parking and trash are web pages and no feed was found.",
    ),
    Source(
        name="auburn-library",
        title="Auburn Public Library",
        url="https://www.auburnpubliclibrary.org/events/upcoming",
        terms="Not read.",
        robots="Closed to every agent the file does not name.",
        contact="https://www.auburnpubliclibrary.org/",
        licence_note="",
        area="Auburn",
        off_reason="Permission needed: robots.txt is open to named search engines only.",
    ),
    Source(
        name="mainemonitor",
        title="The Maine Monitor",
        url="https://themainemonitor.org/feed/",
        terms="Its republication policy is for approved outlets and rules out automatic republication.",
        robots="Open, with a 10 second crawl delay.",
        contact="https://themainemonitor.org/",
        licence_note="",
        area="Maine",
        off_reason="Permission needed: its policy allows no automatic republication.",
    ),
    Source(
        name="bangordailynews",
        title="Bangor Daily News",
        url="https://www.bangordailynews.com/feed/",
        terms="The terms of service forbid any robot or automatic means without written consent.",
        robots="Open to agents the file does not name.",
        contact="https://www.bangordailynews.com/",
        licence_note="",
        area="Maine",
        off_reason="Permission needed: its terms ask for written consent.",
    ),
    Source(
        name="maine-gov",
        title="State of Maine news and alerts",
        url="https://www.maine.gov/",
        terms="Not read.",
        robots="Not read: the site answered 403.",
        contact="https://www.maine.gov/",
        licence_note="",
        area="Maine",
        off_reason="Permission needed: the site refused a scripted reader.",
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
