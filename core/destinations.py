"""A place we name is a place the client can reach in one tap (the owner, 2026-12-05).

WHAT HAPPENED. The website specialist wrote to client 27 "your organic report
is ready. It is waiting for you in the organic area". No tab, page or area of
the client's screen carries that name, and the message gave no way to get
there. A client must never have to search for something an agent announced.

THE RULE. `REGISTRY` is the ONE list of the places a client can be sent to:
the real view of the dashboard, the section inside it, and the name the SCREEN
shows there (the dashboard's own translation key, `name_key`; `NAMES` is the
same words for the text the server writes - a test fails when the two differ).
An agent may name only a place that is in it, by that name.

A message that sends the client somewhere carries the destination as a mark at
its end (`mark`); the chat draws it as a "take me there" button and, beside it,
a plain link with the place's on-screen name. Both labels come from the
dashboard's translation table.

Naming a place is a STATE CLAIM (core/state_claims): `guard` runs after the
model on every message a client reads.
- a sentence that says something waits in a place the registry holds, by its
  on-screen name -> kept, and the destination is attached;
- a sentence that uses a known WRONG name (`ALIASES`: "the organic area") ->
  replaced by the fixed line with the registry's name, destination attached;
- a sentence that sends the client to a place the registry does not hold ->
  removed (there is no real place to put in its stead).
The owner hears each case once (`report`).

WHAT THIS IS NOT. Like the state-claims check it is a net of word patterns in
five languages. It catches "it waits for you in the X section / tab / area";
a place named some other way passes. Measured, not trusted.
"""
import re

SERVICE_NAME = "destinations"
LANGS = ("he", "en", "fr", "ar", "ru")
MAX_PER_MESSAGE = 2


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


# key -> the dashboard view (showView), the element inside it to scroll to, the dashboard's translation key of the
# name the screen shows there, and what to open on top of it ("panel"). Keep in step with dashboard/client/index.html:
# tests/test_destinations.py reads the page and fails on a view, an element or a name that is not there.
REGISTRY = {
    "home": {"view": "home", "anchor": "", "name_key": "nav_home"},
    "performance": {"view": "performance", "anchor": "", "name_key": "nav_perf"},
    "leads": {"view": "leads", "anchor": "", "name_key": "nav_leads"},
    "landing": {"view": "landing", "anchor": "", "name_key": "nav_landing"},
    "media": {"view": "media", "anchor": "", "name_key": "nav_media"},
    # The music / voices / sounds shelves (core/audio_library): their own tab since 2026-12-12
    "sounds": {"view": "sounds", "anchor": "", "name_key": "nav_sounds"},
    "social": {"view": "social", "anchor": "", "name_key": "nav_social"},
    "brand": {"view": "brand", "anchor": "", "name_key": "nav_brand"},
    "google": {"view": "google", "anchor": "", "name_key": "nav_google"},
    "avatars": {"view": "avatars", "anchor": "", "name_key": "nav_avatars"},
    "personal": {"view": "personal", "anchor": "", "name_key": "nav_personal"},
    "ownership": {"view": "ownership", "anchor": "", "name_key": "nav_ownership"},
    "support": {"view": "support", "anchor": "", "name_key": "nav_support"},
    # The organic report: the box on the Performance page, and the report itself opened over it
    "organic_report": {"view": "performance", "anchor": "seoBox", "name_key": "seo_box_title", "panel": "seo_audit"},
}

# The on-screen names, word for word as the dashboard's table has them
NAMES = {
    "nav_home": _five("בית", "Home", "Accueil", "الرئيسية", "Главная"),
    "nav_perf": _five("ביצועים", "Performance", "Performance", "الأداء", "Результаты"),
    "nav_leads": _five("לידים", "Leads", "Prospects", "العملاء المحتملون", "Лиды"),
    "nav_landing": _five("דפי נחיתה", "Landing pages", "Pages de destination", "صفحات هبوط", "Лендинги"),
    "nav_media": _five("מדיה", "Media", "Médias", "الوسائط", "Медиа"),
    "nav_sounds": _five("מוזיקה וקולות", "Music & voices", "Musique et voix", "الموسيقى والأصوات", "Музыка и голоса"),
    "nav_social": _five("סושיאל", "Social", "Réseaux sociaux", "سوشيال", "Соцсети"),
    "nav_brand": _five("מיתוג", "Branding", "Identité", "الهوية", "Бренд"),
    "nav_google": _five("גוגל", "Google", "Google", "جوجل", "Google"),
    "nav_avatars": _five("אווטרים", "Avatars", "Avatars", "الأفاتارات", "Аватары"),
    "nav_personal": _five("אזור אישי", "My account", "Mon compte", "المنطقة الشخصية", "Личный кабинет"),
    "nav_ownership": _five("חשבונות ונכסים", "Accounts & assets", "Comptes et actifs", "الحسابات والأصول", "Аккаунты и активы"),
    "nav_support": _five("תמיכה", "Support", "Assistance", "الدعم", "Поддержка"),
    "seo_box_title": _five("דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל", "Status report and action plan — your presence on Google", "État des lieux et plan d'action — votre présence sur Google",
                           "تقرير الوضع وخطة العمل — حضوركم في Google", "Отчёт о состоянии и план действий — ваше присутствие в Google"),
}

T = {
    "waiting_at": _five("זה מחכה לכם כאן: {name}.", "It is waiting for you here: {name}.", "Cela vous attend ici : {name}.",
                        "ينتظركم هنا: {name}.", "Это ждёт вас здесь: {name}."),
}

# Names an agent has used for a real place that the screen does NOT show: said, they are replaced by the real one
ALIASES = {
    "organic_report": re.compile(
        r"ה?(?:אזור|חלק|מדור|לשונית|עמוד) ה?אורגני|organic (?:section|area|tab|zone|page)|"
        r"(?:section|espace|onglet|page) organique|(?:ال)?قسم العضوي|органическ\w+ раздел\w*|раздел\w* органик\w*", re.I),
}

def name(key: str, lang: str) -> str:
    table = NAMES[REGISTRY[key]["name_key"]]
    return table.get(lang) or table["en"]


RULE = """

PLACES IN THE CLIENT'S SCREEN: the only places you may send the client to, each with the exact name their screen shows
(he / en / fr / ar / ru - use the one in the language you reply in, word for word):
""" + "\n".join("- " + " / ".join(name(key, lang) for lang in LANGS) for key in REGISTRY) + """
When you tell the client that something waits for them somewhere, name that place by this name and say it is in that
tab or section - the message then carries a button that takes them there. The report in the Performance tab has ONE name, the one in the list above: never call it an organic report or an SEO
report, in any language (a client does not know what organic means), and never a business status report (it covers
their presence on Google only: not social, campaigns or sales). A place that is not in this list does not
exist for the client: never name a tab, section, area or page of your own. A sentence that does is corrected or
deleted before the client sees the message."""


def t(key: str, lang: str, **values) -> str:
    table = T[key]
    return (table.get(lang) or table["en"]).format(**values)


def table() -> dict:
    """The registry as the dashboard reads it (GET /api/dashboard `.destinations`)."""
    return {key: {"view": d["view"], "anchor": d.get("anchor") or "", "name_key": d["name_key"], "panel": d.get("panel") or ""}
            for key, d in REGISTRY.items()}


def places(lang: str) -> list:
    """`places` for a prompt: the keys and the on-screen names in the client's language."""
    return [{"key": key, "name": name(key, lang)} for key in REGISTRY]


# ─── The mark a message carries ──────────────────────────────────────────────

_MARK = re.compile(r"[ \t]*\[\[go:([a-z_]{1,40})\]\]")


def mark(key: str) -> str:
    """The destination a message carries, appended to its text. Raises on a place that is not in the registry."""
    if key not in REGISTRY:
        raise KeyError(f"{key} is not a registered destination")
    return f" [[go:{key}]]"


def split(text: str) -> tuple:
    """(the text without its marks, the registered destinations it carries, in order)."""
    keys = []
    for key in _MARK.findall(str(text or "")):
        if key in REGISTRY and key not in keys:
            keys.append(key)
    return _MARK.sub("", str(text or "")).rstrip(), keys


# ─── The check ───────────────────────────────────────────────────────────────

# "...in the X section / tab / area / screen / menu": a place inside our screen is being named.
# ("page" is left out on purpose: "your landing page" is the client's own page, not a place of ours.)
AREA = re.compile(
    r"באזור ה|בלשונית|בטאב|במסך ה|בתפריט|"
    r"\b(?:in|on|under|at) (?:the|your) [^.,;:!?]{0,40}?\b(?:section|tab|area|screen|menu)\b|"
    r"\b(?:dans|sous|sur) (?:la |le |l['’]|votre )[^.,;:!?]{0,40}?\b(?:section|onglet|espace|écran|menu)\b|"
    r"في (?:ال)?(?:قسم|تبويب|منطقة|قائمة)|"
    r"в(?:о)? [^.,;:!?]{0,30}?(?:разделе|вкладке|меню)|на (?:вкладке|экране)", re.I)
WAITING = re.compile(
    r"מחכ|ממתינ|ממתין|תמצאו|\bתמצא\b|נמצא|זמינ|זמין|מוכנ|מוכן|"
    r"\bwaiting\b|you(?:['’]ll| will| can) (?:find|see)|\bis available\b|\bare available\b|\bis ready\b|\bare ready\b|can be found|"
    r"\battend(?:ent)?\b|trouverez|\bdisponibles?\b|\bprêt(?:e|s|es)?\b|"
    r"ينتظر|تجدون|متاح|جاهز|"
    r"ждёт|ждет|ждут|найд[её]те|доступ|готов", re.I)
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")
_PREFIX = "(?<!\\w)[בלהמשוכ]{0,2}[\"'״”“]?"            # a Hebrew particle and an opening quote may stand before a name


def _named(sentence: str) -> str:
    """The registered place this sentence names by an on-screen name (any language), longest name first; or ""."""
    found = []
    for key, entry in REGISTRY.items():
        for word in set(NAMES[entry["name_key"]].values()):
            if re.search(_PREFIX + re.escape(word) + r"(?!\w)", sentence, re.I):
                found.append((len(word), key))
    return max(found)[1] if found else ""


def guard(text: str, lang="he") -> tuple:
    """(the text a client may read, with its destination marks; the cases found).
    cases: [{"kind": "wrong_name" | "unknown_place", "sentence", "key"}]. A text
    that already carries a mark was built by code and is left as it is (an
    unregistered mark is dropped)."""
    raw = str(text or "")
    if _MARK.search(raw):
        clean, keys = split(raw)
        return clean + "".join(mark(k) for k in keys[:MAX_PER_MESSAGE]), []
    cases, keys, lines = [], [], []
    for line in raw.split("\n"):
        kept = []
        for sentence in _SENTENCE.split(line):
            if not sentence.strip() or sentence.rstrip().endswith("?"):
                kept.append(sentence)
                continue
            alias = next((key for key, pattern in ALIASES.items() if pattern.search(sentence)), "")
            if alias and not _named(sentence) == alias:
                cases.append({"kind": "wrong_name", "sentence": sentence.strip(), "key": alias})
                keys.append(alias)
                lang = lang() if callable(lang) else lang          # read only when a line of ours is written
                kept.append(t("waiting_at", lang, name=name(alias, lang)))
                continue
            if AREA.search(sentence) and WAITING.search(sentence):
                key = _named(sentence)
                if not key:
                    cases.append({"kind": "unknown_place", "sentence": sentence.strip(), "key": ""})
                    continue
                keys.append(key)
            kept.append(sentence)
        joined = " ".join(s for s in kept if s.strip()).strip()
        if joined or not line.strip():
            lines.append(joined)
    clean = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip())
    keys = list(dict.fromkeys(keys))[:MAX_PER_MESSAGE]
    return (clean + "".join(mark(k) for k in keys)) if clean else "", cases


def report(client_id, where: str, cases: list):
    """The owner hears that a message named a place the client's screen does not have - once a case."""
    for case in cases or []:
        print(f"[{SERVICE_NAME}] client {client_id}: {where} named a place the screen does not show "
              f"({case['kind']}) - sentence {'replaced' if case['kind'] == 'wrong_name' else 'removed'}")
        try:
            import hashlib
            from core import chat_fallback
            digest = hashlib.sha256(case["sentence"].encode("utf-8")).hexdigest()[:12]
            chat_fallback.alert_once(
                SERVICE_NAME, client_id, f"destination:{case['kind']}:{digest}",
                f"client {client_id}: a message ({where}) sent the client to a place their screen does not show "
                f"({case['kind']}" + (f", meant: {case['key']}" if case["key"] else "") + "). The sentence was "
                + ("replaced with the registry's name and the button" if case["kind"] == "wrong_name"
                   else "removed - there is no registered place to put in its stead; add the place to "
                        "core/destinations.REGISTRY if it is real")
                + f": \"{case['sentence'][:200]}\"", 7)
        except Exception as e:
            print(f"[{SERVICE_NAME}] report failed ({type(e).__name__})")


def outbound(text: str, client_id, where: str, lang: str = None) -> str:
    """The one call a sender makes: the guarded text, the owner told of every case. Never raises
    (a failure of the check leaves the text as it was, without marks it did not verify)."""
    try:
        def language():
            from core import client_language
            return client_language.resolve(client_id, None)
        clean, cases = guard(text, lang or language)
        report(client_id, where, cases)
        return clean
    except Exception as e:
        print(f"[{SERVICE_NAME}] check failed for client {client_id} ({type(e).__name__})")
        return split(text)[0]
