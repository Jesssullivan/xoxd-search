# SPDX-License-Identifier: AGPL-3.0-or-later
""".. _botdetection.ip_limit:

Method ``ip_limit``
-------------------

Kubernetes-hardened fork: rate limit constants are configurable via limiter.toml.

Add to limiter.toml to override defaults:

.. code:: toml

   [botdetection.ip_limit]
   burst_window = 20
   burst_max = 15
   burst_max_suspicious = 2
   long_window = 600
   long_max = 150
   long_max_suspicious = 10
   api_window = 3600
   api_max = 4
   suspicious_ip_window = 2592000
   suspicious_ip_max = 3

"""

import threading
import time
from ipaddress import (
    IPv4Network,
    IPv6Network,
)

import flask
import valkey
import werkzeug

from searx.valkeylib import incr_sliding_window, drop_counter
from xoxd_search import runtime as xoxd_runtime

from . import link_token
from . import config
from . import valkeydb
from ._helpers import (
    log_error_only_once,
    too_many_requests,
    logger,
)


logger = logger.getChild('ip_limit')

# Defaults — overridable via limiter.toml [botdetection.ip_limit]
BURST_WINDOW = 20
BURST_MAX = 15
BURST_MAX_SUSPICIOUS = 2
LONG_WINDOW = 600
LONG_MAX = 150
LONG_MAX_SUSPICIOUS = 10
API_WINDOW = 3600
API_MAX = 4
SUSPICIOUS_IP_WINDOW = 3600 * 24 * 30
SUSPICIOUS_IP_MAX = 3

# xoxd-search (TIN-8889): the limits of GET /widget/gftb/search, in counters of
# their own. The search element asks once per typing pause of 250 ms, so typing
# in one box stays under 40 requests in 10 seconds. 600 in 10 minutes is one a
# second: 24 searches of 25 letters, each letter typed after a pause.
WIDGET_BURST_WINDOW = 10
WIDGET_BURST_MAX = 40
WIDGET_LONG_WINDOW = 600
WIDGET_LONG_MAX = 600
# time.monotonic() before which widget_allowed asks Valkey nothing.
_WIDGET_PAUSED_UNTIL = 0.0
_WIDGET_PAUSE_LOCK = threading.Lock()
# Valkey gave no answer, or one that valkey-py raises as a ConnectionError:
# LOADING, "max number of clients reached" and the login errors, such as NOAUTH
# and WRONGPASS. OSError covers a socket error that reaches the caller
# unwrapped, and the TimeoutError and ConnectionError of Python itself.
_NO_ANSWER = (valkey.exceptions.TimeoutError, valkey.exceptions.ConnectionError, OSError)


def _get_limit(cfg: config.Config, key: str, default: int) -> int:
    """Read a rate limit value from config, falling back to module default."""
    try:
        val = cfg.get(f'botdetection.ip_limit.{key}')
        if val is not None:
            return int(val)
    except (KeyError, TypeError, ValueError):
        pass
    return default


def filter_request(
    network: IPv4Network | IPv6Network,
    request: flask.Request,
    cfg: config.Config,
) -> werkzeug.Response | None:

    # pylint: disable=too-many-return-statements
    valkey_client = valkeydb.get_valkey_client()
    if valkey_client is None:
        # xoxd-search (TIN-9053): no Valkey, no rate limit. Fail open.
        return None

    if network.is_link_local and not cfg['botdetection.ip_limit.filter_link_local']:
        logger.debug("network %s is link-local -> not monitored by ip_limit method", network.compressed)
        return None

    # Read configurable limits
    burst_window = _get_limit(cfg, 'burst_window', BURST_WINDOW)
    burst_max = _get_limit(cfg, 'burst_max', BURST_MAX)
    burst_max_suspicious = _get_limit(cfg, 'burst_max_suspicious', BURST_MAX_SUSPICIOUS)
    long_window = _get_limit(cfg, 'long_window', LONG_WINDOW)
    long_max = _get_limit(cfg, 'long_max', LONG_MAX)
    long_max_suspicious = _get_limit(cfg, 'long_max_suspicious', LONG_MAX_SUSPICIOUS)
    api_window = _get_limit(cfg, 'api_window', API_WINDOW)
    api_max = _get_limit(cfg, 'api_max', API_MAX)
    suspicious_ip_window = _get_limit(cfg, 'suspicious_ip_window', SUSPICIOUS_IP_WINDOW)
    suspicious_ip_max = _get_limit(cfg, 'suspicious_ip_max', SUSPICIOUS_IP_MAX)

    if request.args.get('format', 'html') != 'html':
        c = incr_sliding_window(valkey_client, 'ip_limit.API_WINDOW:' + network.compressed, api_window)
        if c > api_max:
            return too_many_requests(network, "too many request in API_WINDOW")

    if cfg['botdetection.ip_limit.link_token']:

        suspicious = link_token.is_suspicious(network, request, True)

        if not suspicious:
            # this IP is no longer suspicious: release ip again / delete the counter of this IP
            drop_counter(valkey_client, 'ip_limit.SUSPICIOUS_IP_WINDOW' + network.compressed)
            return None

        # this IP is suspicious: count requests from this IP
        c = incr_sliding_window(
            valkey_client, 'ip_limit.SUSPICIOUS_IP_WINDOW' + network.compressed, suspicious_ip_window
        )
        if c > suspicious_ip_max:
            logger.error("BLOCK: too many request from %s in SUSPICIOUS_IP_WINDOW (redirect to /)", network)
            response = flask.redirect(flask.url_for('index'), code=302)
            response.headers["Cache-Control"] = "no-store, max-age=0"
            return response

        c = incr_sliding_window(valkey_client, 'ip_limit.BURST_WINDOW' + network.compressed, burst_window)
        if c > burst_max_suspicious:
            return too_many_requests(network, "too many request in BURST_WINDOW (BURST_MAX_SUSPICIOUS)")

        c = incr_sliding_window(valkey_client, 'ip_limit.LONG_WINDOW' + network.compressed, long_window)
        if c > long_max_suspicious:
            return too_many_requests(network, "too many request in LONG_WINDOW (LONG_MAX_SUSPICIOUS)")

        return None

    # vanilla limiter without extensions counts burst_max and long_max
    c = incr_sliding_window(valkey_client, 'ip_limit.BURST_WINDOW' + network.compressed, burst_window)
    if c > burst_max:
        return too_many_requests(network, "too many request in BURST_WINDOW (BURST_MAX)")

    c = incr_sliding_window(valkey_client, 'ip_limit.LONG_WINDOW' + network.compressed, long_window)
    if c > long_max:
        return too_many_requests(network, "too many request in LONG_WINDOW (LONG_MAX)")

    return None


def widget_allowed(network: IPv4Network | IPv6Network) -> bool:
    """xoxd-search (TIN-8889): count one request of the site search widget and
    say whether its client network is under both limits. A refused request
    counts too, so a flood stays refused until it slows. The /search counters
    are not touched. Without Valkey, or when Valkey fails, it allows, as
    :py:func:`filter_request` does without Valkey.

    A Valkey can answer the ping and hang on the count. After a count that
    timed out or lost its connection this function allows without asking for
    ``XOXD_VALKEY_RETRY_PAUSE`` seconds, the pause ``searx.valkeydb.client``
    makes after a failed reconnect. The pause is this function's own, so
    /search keeps its count. The replies that valkey-py raises as a
    ConnectionError start it too (``_NO_ANSWER``). Any other failure, such as
    WRONGTYPE, OOM or READONLY, costs no wait, so the next request asks again."""
    if time.monotonic() < _WIDGET_PAUSED_UNTIL:
        return True
    valkey_client = valkeydb.get_valkey_client()
    if valkey_client is None:
        return True
    try:
        c = incr_sliding_window(
            valkey_client, 'ip_limit.WIDGET_BURST_WINDOW' + network.compressed, WIDGET_BURST_WINDOW
        )
        if c > WIDGET_BURST_MAX:
            return False
        c = incr_sliding_window(valkey_client, 'ip_limit.WIDGET_LONG_WINDOW' + network.compressed, WIDGET_LONG_WINDOW)
        return c <= WIDGET_LONG_MAX
    except _NO_ANSWER as exc:
        _pause_widget_count(exc)
        return True
    except Exception as exc:  # pylint: disable=broad-except
        _log_failed_count(exc)
        return True


def _log_failed_count(exc: Exception) -> None:
    """A failed count with no pause after it: one line for each error class."""
    log_error_only_once(f"widget count failed, the request is allowed: {exc.__class__.__name__}")


def _pause_widget_count(exc: Exception) -> None:
    """Start the pause of :py:func:`widget_allowed` and log it. Requests that
    were waiting when it started fail after it and neither start nor log
    another. The line names the error's class alone. A pause of 0 seconds is
    none, so the next request asks again and nothing floods the log."""
    global _WIDGET_PAUSED_UNTIL  # pylint: disable=global-statement
    pause = xoxd_runtime.config().valkey_retry_pause
    if pause <= 0:
        _log_failed_count(exc)
        return
    with _WIDGET_PAUSE_LOCK:
        now = time.monotonic()
        if now < _WIDGET_PAUSED_UNTIL:
            return
        _WIDGET_PAUSED_UNTIL = now + pause
    logger.warning("widget rate limit off for %g seconds, requests are allowed: %s", pause, exc.__class__.__name__)
