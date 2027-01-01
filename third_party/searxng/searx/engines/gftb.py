# SPDX-License-Identifier: AGPL-3.0-or-later
"""Great Falls Tool Bus site search (xoxd-search overlay, TIN-8889).

Answers from the public pages that greatfallstoolbus.org/sitemap.xml lists and
from the club's public tool and notice feeds. Jess chose "Site search via search.xoxd.ai" (Linear TIN-3814,
``2c94aef3``). The crawler, the host rule and the page index are
``xoxd_search.gftb``, the feeds ``xoxd_search.toolbus`` and the order of the
results ``xoxd_search.local``. A search reads memory and never waits on a
request.

The stable request is ``GET /search?q=<text>&engines=gftb``. The default
settings.yml sets ``disabled: true``, so a general search does not send it.
"""

from xoxd_search import gftb as _site
from xoxd_search import local as _local
from xoxd_search import toolbus as _toolbus

engine_type = "offline"
categories = ["general"]
paging = False

about = {
    "website": _site.ORIGIN,
    "wikidata_id": None,
    "official_api_documentation": None,
    "use_official_api": False,
    "require_api_key": False,
    "results": "HTML",
}


def init(engine_settings=None):  # pylint: disable=unused-argument
    """Start this process's refresh threads. It returns at once: the first
    reads run on the threads, and searches before they end find nothing."""
    _local.start()
    return True


def search(query, params):  # pylint: disable=unused-argument
    found = _local.club_items(query, _site.MAX_RESULTS, _site.INDEX.index, _toolbus.FEEDS.current)
    return [{"url": r.url, "title": r.title, "content": r.snippet} for r in found]
