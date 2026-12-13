# SPDX-License-Identifier: AGPL-3.0-or-later
"""The pilot banner and the feedback form (TIN-8889).

Jess, December 13 2026, TIN-8889: "add a banner looking for pilot testers and
fedback (add feedback form just like we have / identical to our xoxd.ai form
/ validation / injest". The banner shows on the home page and the result
page. Its link opens ``/feedback``, which the About page links too.

The form is the xoxd.ai services intake form (xoxd-ai/xoxd.ai ``9b8e32f5``,
``src/lib/components/ServicesIntakeForm.svelte`` and
``src/lib/services-intake.ts``) with three fields: the tool, the message and
the email. It posts the same JSON body to the same handler,
``https://forms.xoxd.ai/api/waitlist``, from the browser. The handler's
contract still asks for an organization and a scale, so the page sends the
fixed values ``ORGANIZATION`` and ``SCALE``. The tool's English label and the
message make ``build``, as the offer heading and the detail do on xoxd.ai.

``waitlist-bounds.json`` is a byte copy of xoxd.ai
``src/lib/waitlist-bounds.json``, itself a byte copy of glorious-build-infra
``contracts/waitlist-bounds.json``. ``BOUNDS_SHA256`` pins the bytes. Every
limit the page and its script use is read from it.

``STRINGS`` holds the drafted copy, as given, in the six languages. Each key
names its xoxd.ai source in the seat's copy notes. ``VERIFY`` is the xoxd.ai
``form.verify.*`` catalogue, byte for byte, for the verification widget.

It imports nothing from ``searx``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from xoxd_search.stage import LOCALES, page_code

BOUNDS_PATH = Path(__file__).with_name("waitlist-bounds.json")
BOUNDS_BYTES = BOUNDS_PATH.read_bytes()
BOUNDS_SHA256 = "c50242e655e0636f8d58e50bae03ea6c1408b80f05312e83c7efec43019a54ab"
BOUNDS = json.loads(BOUNDS_BYTES)
FIELDS = BOUNDS["fields"]

# The handler's addr-spec regex (services-intake.ts EMAIL_RE), as the browser
# script reads it from the page.
EMAIL_RE = r"^[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+$"

# The handler's contract asks every intent for these two. The form has no such
# fields, so the page sends fixed values the bounds allow.
ORGANIZATION = "search.xoxd.ai"
SCALE = FIELDS["scale"]["minimum"]
# What separates the tool's English label from the message in ``build``.
SEPARATOR = ": "
# The browser gives up after this many milliseconds (ServicesIntakeForm).
TIMEOUT_MS = 15_000
INGEST_ORIGIN = "https://forms.xoxd.ai"

# The dismissal cookie. With it set, no page renders the banner.
COOKIE = "xoxd_pilot"
COOKIE_VALUE = "closed"
COOKIE_MAX_AGE = 365 * 24 * 3600

LANGS = ["en", "so", "fr", "pt", "ar", "es"]

STRINGS = {
    "banner.search.text": {
        "en": "This search engine is a pilot. We are looking for testers and feedback.",
        "so": "Mashiinkan raadinta waa tijaabo. Waxaan raadinaynaa dad tijaabiya oo aragtidooda nala wadaaga.",
        "fr": "Ce moteur de recherche est un projet pilote. Nous cherchons des testeurs et des retours.",
        "pt": "Este motor de pesquisa é um projeto-piloto. Procuramos quem o queira testar e comentar.",
        "ar": "محرك البحث هذا في مرحلة تجريبية. نبحث عن أشخاص يجرّبونه ويخبروننا برأيهم.",
        "es": "Este buscador es un piloto. Buscamos personas que lo prueben y nos den su opinión.",
    },
    "banner.link": {
        "en": "Give feedback",
        "so": "Aragtidaada noo sheeg",
        "fr": "Donner votre avis",
        "pt": "Dar a sua opinião",
        "ar": "شاركنا رأيك",
        "es": "Danos tu opinión",
    },
    "banner.dismiss": {"en": "Close", "so": "Xir", "fr": "Fermer", "pt": "Fechar", "ar": "إغلاق", "es": "Cerrar"},
    "banner.dismiss.aria": {
        "en": "Close pilot notice",
        "so": "Xir ogeysiiska tijaabada",
        "fr": "Fermer l’avis du projet pilote",
        "pt": "Fechar o aviso do projeto-piloto",
        "ar": "أغلق إشعار المرحلة التجريبية",
        "es": "Cerrar el aviso del piloto",
    },
    "feedback.title": {"en": "Feedback", "so": "Aragtidaada", "fr": "Votre avis", "pt": "A sua opinião", "ar": "رأيك", "es": "Tu opinión"},
    "feedback.intro": {
        "en": "Tell us what worked, what did not and what you expected instead.",
        "so": "Noo sheeg waxa shaqeeyay, waxa aan shaqayn iyo waxa aad filaysay.",
        "fr": "Dites-nous ce qui a fonctionné, ce qui n’a pas fonctionné et ce que vous attendiez.",
        "pt": "Diga-nos o que funcionou, o que não funcionou e o que esperava.",
        "ar": "أخبرنا بما نجح وما لم ينجح وما كنت تتوقعه.",
        "es": "Cuéntanos qué funcionó, qué no y qué esperabas.",
    },
    "feedback.app.label": {
        "en": "Which tool is this about?",
        "so": "Qalabkee ayay tani ku saabsan tahay?",
        "fr": "De quel outil s’agit-il ?",
        "pt": "A que ferramenta se refere?",
        "ar": "ما الأداة التي يتعلق بها هذا؟",
        "es": "¿Sobre qué herramienta es?",
    },
    "feedback.app.choose": {"en": "Choose one", "so": "Mid dooro", "fr": "Choisissez-en un", "pt": "Escolha um", "ar": "اختر واحدة", "es": "Elige uno"},
    "feedback.app.search": {
        "en": "Search (search.xoxd.ai)",
        "so": "Raadinta (search.xoxd.ai)",
        "fr": "Recherche (search.xoxd.ai)",
        "pt": "Pesquisa (search.xoxd.ai)",
        "ar": "البحث (search.xoxd.ai)",
        "es": "Búsqueda (search.xoxd.ai)",
    },
    "feedback.app.translator": {
        "en": "Live translation rooms",
        "so": "Qolalka turjumaadda tooska ah",
        "fr": "Salles de traduction en direct",
        "pt": "Salas de tradução em direto",
        "ar": "غرف الترجمة المباشرة",
        "es": "Salas de traducción en vivo",
    },
    "feedback.message.label": {
        "en": "What would you like to tell us?",
        "so": "Maxaad doonaysaa inaad noo sheegto?",
        "fr": "Que souhaitez-vous nous dire ?",
        "pt": "O que nos quer dizer?",
        "ar": "ما الذي تودّ إخبارنا به؟",
        "es": "¿Qué quieres contarnos?",
    },
    "feedback.message.placeholder": {
        "en": "For example: what you searched for, or which languages the room used.",
        "so": "Tusaale: waxa aad raadisay, ama luqadaha qolka lagu isticmaalay.",
        "fr": "Par exemple : ce que vous avez cherché, ou les langues utilisées dans la salle.",
        "pt": "Por exemplo: o que pesquisou, ou as línguas usadas na sala.",
        "ar": "مثلًا: ما الذي بحثت عنه، أو اللغات المستخدمة في الغرفة.",
        "es": "Por ejemplo: qué buscaste, o qué idiomas se usaron en la sala.",
    },
    "feedback.email.label": {"en": "Email", "so": "Iimayl", "fr": "E-mail", "pt": "Email", "ar": "البريد الإلكتروني", "es": "Correo electrónico"},
    "feedback.email.placeholder": {lang: "name@example.org" for lang in ("en", "so", "fr", "pt", "ar", "es")},
    "feedback.email.help": {
        "en": "We reply to this address.",
        "so": "Cinwaankan ayaan kuugu soo jawaabaynaa.",
        "fr": "Nous répondons à cette adresse.",
        "pt": "Respondemos para este endereço.",
        "ar": "نردّ على هذا العنوان.",
        "es": "Respondemos a esta dirección.",
    },
    "feedback.check.label": {
        "en": "Human verification",
        "so": "Xaqiijinta bini-aadamnimada",
        "fr": "Vérification humaine",
        "pt": "Verificação humana",
        "ar": "التحقق البشري",
        "es": "Verificación humana",
    },
    "feedback.privacy": {
        "en": "Read the privacy page for what the feedback form sends and keeps.",
        "so": "Akhri bogga asturnaanta si aad u ogaato waxa foomka aragtidu diro iyo waxa uu hayo.",
        "fr": "Lisez la page de confidentialité pour savoir ce que le formulaire d’avis envoie et conserve.",
        "pt": "Leia a página de privacidade para saber o que o formulário de opinião envia e guarda.",
        "ar": "اقرأ صفحة الخصوصية لمعرفة ما يرسله نموذج إبداء الرأي وما يحتفظ به.",
        "es": "Lee la página de privacidad para saber qué envía y conserva el formulario de opinión.",
    },
    "feedback.privacy.link": {
        "en": "privacy page",
        "so": "bogga asturnaanta",
        "fr": "page de confidentialité",
        "pt": "página de privacidade",
        "ar": "صفحة الخصوصية",
        "es": "página de privacidad",
    },
    "feedback.send": {"en": "Send the feedback", "so": "Dir aragtidaada", "fr": "Envoyer votre avis", "pt": "Enviar a sua opinião", "ar": "أرسل رأيك", "es": "Enviar tu opinión"},
    "feedback.sending": {"en": "Sending", "so": "Waa la dirayaa", "fr": "Envoi en cours", "pt": "A enviar", "ar": "جارٍ الإرسال", "es": "Enviando"},
    "feedback.retry": {"en": "Try again", "so": "Isku day mar kale", "fr": "Réessayer", "pt": "Tentar de novo", "ar": "حاول مرة أخرى", "es": "Intentar de nuevo"},
    "feedback.invalid.app": {
        "en": "Choose the tool you are writing about.",
        "so": "Dooro qalabka aad wax ka qorayso.",
        "fr": "Choisissez l’outil concerné.",
        "pt": "Escolha a ferramenta sobre a qual escreve.",
        "ar": "اختر الأداة التي تكتب عنها.",
        "es": "Elige la herramienta sobre la que escribes.",
    },
    "feedback.invalid.message": {
        "en": "Say a little more, at least {min} characters.",
        "so": "Wax yar oo dheeraad ah noo sheeg, ugu yaraan {min} xaraf.",
        "fr": "Dites-en un peu plus, au moins {min} caractères.",
        "pt": "Diga um pouco mais, pelo menos {min} caracteres.",
        "ar": "أخبرنا بالمزيد قليلًا، {min} أحرف على الأقل.",
        "es": "Cuéntanos un poco más, al menos {min} caracteres.",
    },
    "feedback.invalid.too-long": {
        "en": "Keep this under {max} characters.",
        "so": "Ka dhig wax ka yar {max} xaraf.",
        "fr": "Restez sous {max} caractères.",
        "pt": "Mantenha abaixo de {max} caracteres.",
        "ar": "اجعل النص أقل من {max} حرفًا.",
        "es": "Mantenlo por debajo de {max} caracteres.",
    },
    "feedback.invalid.email": {
        "en": "That email does not look right. Check it and try again.",
        "so": "Iimaylkaasi uma muuqdo mid sax ah. Hubi oo isku day mar kale.",
        "fr": "Cette adresse e-mail ne semble pas correcte. Vérifiez-la et réessayez.",
        "pt": "Esse email não parece correto. Verifique-o e tente de novo.",
        "ar": "لا يبدو هذا البريد الإلكتروني صحيحًا. تحقّق منه وحاول مرة أخرى.",
        "es": "Ese correo no parece correcto. Revísalo e inténtalo de nuevo.",
    },
    "feedback.sent.title": {
        "en": "Thanks, it is on its way.",
        "so": "Mahadsanid, waa socdaa.",
        "fr": "Merci, c’est en route.",
        "pt": "Obrigado, já vai a caminho.",
        "ar": "شكرًا، إنه في الطريق.",
        "es": "Gracias, ya va en camino.",
    },
    "feedback.sent.body": {
        "en": "It reaches us as one email. The reply comes to the address you gave.",
        "so": "Wuxuu noogu yimaadaa hal iimayl ahaan. Jawaabtu waxay ku imanaysaa cinwaanka aad bixisay.",
        "fr": "Il nous parvient sous la forme d’un seul e-mail. La réponse arrive à l’adresse que vous avez indiquée.",
        "pt": "Chega-nos como um único email. A resposta segue para o endereço que indicou.",
        "ar": "يصلنا في رسالة بريد إلكتروني واحدة. ويأتيك الرد على العنوان الذي قدّمته.",
        "es": "Nos llega como un solo correo. La respuesta llega a la dirección que indicaste.",
    },
    "feedback.error.unreachable": {
        "en": "We could not reach our server, so the feedback was not sent.",
        "so": "Waan gaari kari waynay server-kayaga, sidaas darteed aragtidaada lama dirin.",
        "fr": "Nous n’avons pas pu joindre notre serveur, votre avis n’a donc pas été envoyé.",
        "pt": "Não conseguimos contactar o nosso servidor, por isso a sua opinião não foi enviada.",
        "ar": "تعذّر علينا الوصول إلى خادمنا، فلم يُرسَل رأيك.",
        "es": "No pudimos conectar con nuestro servidor, así que tu opinión no se envió.",
    },
    "feedback.error.timeout": {
        "en": "Our server took too long to answer, so the feedback was not sent.",
        "so": "Server-kayagu aad buu u daahay inuu jawaabo, sidaas darteed aragtidaada lama dirin.",
        "fr": "Notre serveur a mis trop de temps à répondre, votre avis n’a donc pas été envoyé.",
        "pt": "O nosso servidor demorou demasiado a responder, por isso a sua opinião não foi enviada.",
        "ar": "تأخّر خادمنا كثيرًا في الرد، فلم يُرسَل رأيك.",
        "es": "Nuestro servidor tardó demasiado en responder, así que tu opinión no se envió.",
    },
    "feedback.error.refused": {
        "en": "Our server could not take the feedback, so it was not sent.",
        "so": "Server-kayagu ma qaadan karin aragtidaada, sidaas darteed lama dirin.",
        "fr": "Notre serveur n’a pas pu accepter votre avis, il n’a donc pas été envoyé.",
        "pt": "O nosso servidor não pôde aceitar a sua opinião, por isso não foi enviada.",
        "ar": "لم يتمكن خادمنا من قبول رأيك، فلم يُرسَل.",
        "es": "Nuestro servidor no pudo aceptar tu opinión, así que no se envió.",
    },
}

# xoxd.ai src/lib/i18n/ui-labels*.ts form.verify.*, byte for byte: the
# verification widget's status words (theme/altcha/altcha.js reads them).
VERIFY = {
    "en": {"ready": "Ready.", "verifying": "Verifying you are human...", "verified": "Verified.",
           "unavailable": "Verification unavailable. You can still send.", "unconfigured": "Not configured."},
    "so": {"ready": "Diyaar.", "verifying": "Waxaa la xaqiijinayaa inaad tahay qof...", "verified": "La xaqiijiyay.",
           "unavailable": "Xaqiijintu lama heli karo. Weli waad diri kartaa.", "unconfigured": "Lama habayn."},
    "fr": {"ready": "Prêt.", "verifying": "Vérification que vous êtes humain...", "verified": "Vérifié.",
           "unavailable": "Vérification indisponible. Vous pouvez quand même envoyer.", "unconfigured": "Non configuré."},
    "pt": {"ready": "Pronto.", "verifying": "A verificar que é humano...", "verified": "Verificado.",
           "unavailable": "Verificação indisponível. Pode enviar mesmo assim.", "unconfigured": "Não configurado."},
    "ar": {"ready": "جاهز.", "verifying": "جارٍ التحقق من أنك إنسان...", "verified": "تم التحقق.",
           "unavailable": "التحقق غير متاح. لا يزال بإمكانك الإرسال.", "unconfigured": "غير مُعدّ."},
    "es": {"ready": "Listo.", "verifying": "Verificando que eres humano...", "verified": "Verificado.",
           "unavailable": "Verificación no disponible. Aún puedes enviar.", "unconfigured": "Sin configurar."},
}


def words(code: str) -> dict:
    """Every string in one language, with dots in the keys as underscores so
    a template reads ``w.feedback_send``."""
    return {key.replace(".", "_").replace("-", "_"): by[code] for key, by in STRINGS.items()}


def translator_url(env=os.environ) -> str:
    """``XOXD_TRANSLATOR_URL``: the live translation rooms' public address.
    Empty by default, and then no page links the translator and the form
    offers search alone. Jess, December 10 2026: "Add it when it is live".
    Only an absolute https address counts."""
    value = (env.get("XOXD_TRANSLATOR_URL") or "").strip()
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc or any(c in value for c in "\"'<> "):
        return ""
    return value


def ingest_origin(env=os.environ) -> str:
    """``XOXD_FEEDBACK_ORIGIN``: where the form posts, the xoxd.ai handler by
    default. A local test points it at a fake. http or https only."""
    value = (env.get("XOXD_FEEDBACK_ORIGIN") or "").strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.path or parts.query:
        return INGEST_ORIGIN
    return value


def intent(env=os.environ) -> str:
    """``XOXD_FEEDBACK_INTENT``: the handler lane, ``services`` by default,
    the one the handler takes today. ``feedback`` counts only once the bounds
    copy lists it. Any value the bounds do not list is ``services``."""
    value = (env.get("XOXD_FEEDBACK_INTENT") or "").strip()
    return value if value in FIELDS["intent"]["values"] else "services"


def closed(cookies) -> bool:
    """Whether the visitor closed the banner."""
    return (cookies or {}).get(COOKIE) == COOKIE_VALUE


def safe_next(target: str) -> str:
    """Where the no-script close sends the visitor back: a path on this site,
    else the home page."""
    target = target or ""
    if not target.startswith("/") or target.startswith("//") or "\\" in target or re.search(r"[\x00-\x1f]", target):
        return "/"
    return target


def privacy_url(code: str) -> str:
    """The xoxd.ai privacy page in the page's language. Each of the five
    other languages has a twin under its code."""
    return "https://xoxd.ai/privacy" if code == "en" else f"https://xoxd.ai/{code}/privacy"


def _lang(locale: str) -> tuple[str, bool]:
    code = page_code(locale)
    base = (locale or "en").replace("_", "-").split("-")[0].lower()
    return code, base != code


def banner(locale: str, cookies, back: str) -> dict | None:
    """The banner for a home or result page, or None once it is closed."""
    if closed(cookies):
        return None
    code, english = _lang(locale)
    w = STRINGS
    return {
        "lang": code,
        "dir": LOCALES[code]["dir"],
        "english": english,
        "text": w["banner.search.text"][code],
        "link": w["banner.link"][code],
        "dismiss": w["banner.dismiss"][code],
        "dismiss_aria": w["banner.dismiss.aria"][code],
        "next": safe_next(back),
    }


def links(locale: str, env=os.environ) -> dict:
    """The footer's translator link and the About page's feedback link."""
    code, english = _lang(locale)
    return {
        "english": english,
        "feedback": STRINGS["banner.link"][code],
        "translator": translator_url(env),
        "translator_label": STRINGS["feedback.app.translator"][code],
    }


def tools(env=os.environ) -> list[dict]:
    """The tool choices: search, and the translator when it is linked. Each
    value's ``heading`` is its English label, the one ``build`` carries, so
    the mail names the tool the same way in every language."""
    out = [{"value": "search", "key": "feedback.app.search"}]
    if translator_url(env):
        out.append({"value": "translator", "key": "feedback.app.translator"})
    return [dict(t, heading=STRINGS[t["key"]]["en"]) for t in out]


def detail_max(heading: str) -> int:
    """How much the visitor may type once the tool's label has taken its
    share of the ``build`` limit (services-intake.ts detailMaxLength)."""
    return FIELDS["build"]["max_length"] - len(heading) - len(SEPARATOR)


def feedback(locale: str, chosen: str = "", env=os.environ) -> dict:
    """What feedback.html and theme/xoxd-feedback.js need for one page."""
    code, english = _lang(locale)
    choices = [dict(t, label=STRINGS[t["key"]][code]) for t in tools(env)]
    values = {t["value"] for t in choices}
    origin = ingest_origin(env)
    return {
        "lang": code,
        "english": english,
        "w": words(code),
        "choices": choices,
        "chosen": chosen if chosen in values else "",
        "endpoint": origin + BOUNDS["endpoint"],
        "challenge": origin + BOUNDS["challenge_endpoint"],
        "privacy": privacy_url(code),
        "verify": json.dumps(VERIFY[code], ensure_ascii=False),
        "message_max": max(detail_max(t["heading"]) for t in choices),
        "bounds": FIELDS,
        "data": {
            "endpoint": origin + BOUNDS["endpoint"],
            "method": BOUNDS["method"],
            "type": BOUNDS["content_type"],
            "timeout": TIMEOUT_MS,
            "email": EMAIL_RE,
            "emailMax": FIELDS["email"]["max_length"],
            "min": FIELDS["build"]["min_length"],
            "buildMax": FIELDS["build"]["max_length"],
            "sep": SEPARATOR,
            "organization": ORGANIZATION,
            "scale": SCALE,
            "intent": intent(env),
            "headings": {t["value"]: t["heading"] for t in choices},
            "say": {
                "app": STRINGS["feedback.invalid.app"][code],
                "message": STRINGS["feedback.invalid.message"][code],
                "long": STRINGS["feedback.invalid.too-long"][code],
                "email": STRINGS["feedback.invalid.email"][code],
                "send": STRINGS["feedback.send"][code],
                "sending": STRINGS["feedback.sending"][code],
                "unreachable": STRINGS["feedback.error.unreachable"][code],
                "timeout": STRINGS["feedback.error.timeout"][code],
                "refused": STRINGS["feedback.error.refused"][code],
            },
        },
    }


def payload(values: dict, env=os.environ) -> dict | None:
    """The JSON body the page sends for these field values, as the script
    builds it, or None when a field fails. The tests compare it with the
    handler's contract."""
    heads = {t["value"]: t["heading"] for t in tools(env)}
    heading = heads.get(values.get("tool", ""))
    message = (values.get("message") or "").strip()
    email = (values.get("email") or "").strip()
    if heading is None or not FIELDS["build"]["min_length"] <= len(message) <= detail_max(heading):
        return None
    if len(email) > FIELDS["email"]["max_length"] or not re.match(EMAIL_RE, email):
        return None
    body = {
        "organization": ORGANIZATION,
        "build": heading + SEPARATOR + message,
        "scale": SCALE,
        "email": email,
        "code_access": False,
        "website": values.get("website", ""),
        "intent": intent(env),
    }
    if values.get("altcha"):
        body["altcha"] = values["altcha"]
    return body


def bounds_digest() -> str:
    return hashlib.sha256(BOUNDS_BYTES).hexdigest()
