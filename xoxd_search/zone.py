# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one clock of Lewiston-Auburn (TIN-8889).

Every day and hour this service shows or compares is read on ``EASTERN``. It
comes from the system's time zone data, which the image's base has, or from
the ``tzdata`` package, which the tests have. With neither, this module does
not import: a fixed offset would show a wrong hour for eight months a year.

It imports nothing from ``searx``.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

NAME = "America/New_York"


def load(name: str = NAME) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(f"no time zone data for {name}: install the system's zoneinfo files or tzdata") from exc


EASTERN = load()
