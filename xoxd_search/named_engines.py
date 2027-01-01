# SPDX-License-Identifier: AGPL-3.0-or-later
"""The ``engines`` field of a search form (TIN-8889).

The Tool Bus site search is ``engines=gftb``. A search that names its engines
goes out as typed, and every link on its page carries the field again, so a
next page or a suggestion stays in the same search.

SearXNG adds the engines of each category a form names to the engines it names.
The links therefore carry a category only when the visitor's form had one.
It imports nothing from ``searx``.
"""

from __future__ import annotations

import typing as t

from .stage import LOCALES, page_code

FIELD = "engines"

# What the first page says when these engines found nothing. Every line that is
# not English is a model draft and needs native review.
NOTHING = {
    "text": {
        "en": "Nothing here matches that. Try fewer or other words.",
        "so": "Wax u dhigma halkan lagama helin. Isku day erayo ka yar ama kuwo kale.",
        "fr": "Rien ne correspond ici. Essayez moins de mots ou d'autres mots.",
        "pt": "Nada aqui corresponde. Tente menos palavras ou outras palavras.",
        "ar": "لا يوجد هنا ما يطابق ذلك. جرّب كلمات أقل أو كلمات أخرى.",
        "es": "Nada coincide aquí. Prueba con menos palabras o con otras.",
    },
    "link": {
        "en": "Search the whole web",
        "so": "Ka raadi shabakadda oo dhan",
        "fr": "Chercher sur tout le web",
        "pt": "Pesquisar em toda a web",
        "ar": "ابحث في الويب كله",
        "es": "Buscar en toda la web",
    },
}


def nothing(locale: str) -> dict[str, str]:
    """The words of an empty page of named engines and their language."""
    code = page_code(locale)
    return {"lang": code, "dir": LOCALES[code]["dir"], **{key: by[code] for key, by in NOTHING.items()}}


def asked(form: t.Mapping[str, str]) -> bool:
    """Whether the form names an engine, known or not."""
    return bool((form.get(FIELD) or "").strip(" ,"))


def named(form: t.Mapping[str, str], known: t.Container[str]) -> str:
    """The field for the page's links: the known engines once each, or ``""``."""
    names = (name.strip() for name in (form.get(FIELD) or "").split(","))
    return ",".join(dict.fromkeys(name for name in names if name and name in known))
