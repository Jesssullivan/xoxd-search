# SPDX-License-Identifier: AGPL-3.0-or-later
"""Near you in Lewiston-Auburn (xoxd-search overlay, TIN-8889).

The logic lives in ``xoxd_search.local_block``; this plugin adapts it to
SearXNG's hooks. ``XOXD_LOCAL=false`` turns it off for everyone, and a visitor
can turn it off in the preferences.

SearXNG keeps its plugins in a set, so their order differs by process. The
lookup therefore runs from ``after_close``, when every plugin has answered and
the container is closed. That holds for a cache hit and for a miss. It writes
one attribute of the search and never touches the container, so ``pg_cache``
never stores a local item.
"""

from __future__ import annotations

import typing as t

import babel.dates

from searx.plugins import Plugin, PluginInfo

from xoxd_search import local_block, local_index, runtime, tool_examples
from xoxd_search.cache import SearchParams

if t.TYPE_CHECKING:
    from searx.extended_types import SXNG_Request
    from searx.plugins import PluginCfg
    from searx.search import SearchWithPlugins


def date_text(at, code: str, day: bool, year: bool = False) -> str:
    """The day, its year when asked, and the hour when there is one, as the
    page's language writes them."""
    text = babel.dates.format_skeleton("yMMMEd" if year else "MMMEd", at, locale=code)
    return text if day else f"{text}, {babel.dates.format_time(at, 'short', locale=code)}"


def near_tools(search: "SearchWithPlugins") -> local_block.Near | None:
    """Tools by meaning, with the vector ``pg_cache`` already has for this
    search. None while the setting is off, for a search in a language that may
    not open the block and when the cache did not look this search up, as for a
    visitor who turned it off. It starts no embed."""
    cfg = runtime.config()
    if not cfg.local_tool_near:
        return None
    asked = search.search_query
    if not tool_examples.may_open(asked.query, asked.lang, cfg.local_tool_langs):
        return None
    # Set by pg_cache before the engines ran, on every search it looks up.
    tried = getattr(search, "_xoxd_embed_tried", None)
    cache = runtime.result_cache() if tried is not None else None
    if cache is None:
        return None
    vec, key = cache.vector_at_hand(
        SearchParams.from_search_query(asked),
        getattr(search, "_xoxd_embedding", None),
        getattr(search, "_xoxd_pending", None),
        tried,
    )
    return None if vec is None and key is None else lambda seconds: local_index.near_tools(vec, key, seconds)


class SXNGPlugin(Plugin):
    """The local block, or the slim strip, above the web results."""

    id = local_block.PLUGIN_ID
    active = True

    def __init__(self, plg_cfg: "PluginCfg") -> None:
        super().__init__(plg_cfg)
        self.info = PluginInfo(
            id=self.id,
            name="Near you in Lewiston-Auburn",
            description="Shows local tools, events and news above the results, and reads LA as Lewiston-Auburn.",
            preference_section="general",
        )

    def init(self, app) -> bool:  # pylint: disable=unused-argument
        return runtime.config().local_enabled

    def post_search(self, request: "SXNG_Request", search: "SearchWithPlugins") -> None:
        # The webapp sets xoxd_place on the searches that may show the block:
        # the first HTML page, with no engine or category picked by a bang.
        place = getattr(search, "xoxd_place", None)
        if place is None or search.result_container.redirect_url:
            return None
        locale = request.preferences.get_value("locale") or "en"

        def work() -> None:
            search.xoxd_local = local_block.build(  # type: ignore[attr-defined]
                place, locale, runtime.config().local_timeout, date_text=date_text, near=near_tools(search)
            )

        search.after_close.append(work)
        return None
