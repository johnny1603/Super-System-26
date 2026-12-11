"""Code checks on a chat reply, AFTER the model and before the client sees it
(2026-11-22, client 27 / ליאור). Each one removes whole sentences only — it
never writes new claims into the reply.

1. scope (`drop_plan_talk`) — a SPECIALIST answers the request it was asked.
   "I want a post of 3 reasons why custom design is a special gift… 3 posts,
   one reason each" was answered with the weekly content plan. When the
   client's message did not ask for a plan / the week / a calendar, sentences
   that pitch the weekly content plan are dropped (only the manager
   orchestrates), and `plan_card_off_request` tells the caller to drop a plan
   card the model proposed.
2. repeats (`dedupe_sentences`) — the same sentence twice in ONE reply
   ("outside this would cost thousands of shekels", twice, 2026-11-16 02:33):
   the later copies are dropped.
3. connected channels (`drop_connected_offers`) — "Let's connect TikTok. Do you
   already have an account?" while TikTok IS connected (client 27, nine times):
   a sentence offering to connect a channel whose LIVE state is connected is
   dropped (core/connection_catalog.live_state).
4. lanes (`lane_payload`, `card_allowed`, `drop_organic_pitch`) — the
   paid-search specialist never presents the organic plan and never offers
   the organic package (2026-12-02); a package is the account manager's.

Patterns live in per-language tables (he, en, fr, ar, ru) and are matched in
every language at once: a client may write in one language and be answered in
another.
"""
import re

# The client asked for a plan / the week / a calendar → plan talk is on-request
PLAN_ASK = {
    "he": r"תוכני(?:ת|ות)|תכני(?:ת|ות)|לוח (?:ה)?תוכן|גאנט|שבוע|שבועי|חודשי|לחודש|יומן (?:ה)?תוכן",
    "en": r"\bplan\b|\bplans\b|\bplanning\b|\bweek|\bmonth|calendar|schedule",
    "fr": r"\bplan\b|planning|semaine|hebdo|mois|calendrier",
    "ar": r"خطة|خطط|أسبوع|اسبوع|أسبوعي|شهر|تقويم|جدول",
    "ru": r"план|недел|месяц|календар|расписан",
}
# A sentence that pitches the weekly content plan
PLAN_MENTION = {
    "he": (r"תוכני(?:ת|ות) (?:ה)?תוכן|תכני(?:ת|ות) (?:ה)?תוכן|(?:ה)?תוכנית (?:ה)?שבועית|(?:ה)?תכנית (?:ה)?שבועית"
           r"|תוכן (?:ה)?שבועי|תוכנית ל(?:ה)?שבוע|תכנית ל(?:ה)?שבוע|לוח (?:ה)?תוכן|(?:ה)?פוסטים של השבוע"
           r"|[מבל]התוכנית|[מבל]התכנית"),
    "en": (r"(?:weekly|content) plan|plan for (?:the|this|next) week|week'?s (?:content|posts)|content calendar"
           r"|(?:from|in|into|of) the plan\b"),
    "fr": r"plan (?:de contenu|hebdomadaire)|planning (?:de contenu|de la semaine)|calendrier (?:de|éditorial)",
    "ar": r"خطة (?:ال)?محتوى|(?:ال)?خطة (?:ال)?أسبوعية|محتوى (?:ال)?أسبوع|جدول (?:ال)?محتوى",
    "ru": r"контент[- ]план|план (?:контента|на неделю|публикаций)|недельн\w* план",
}
PLAN_CARDS = ("build_content_plan", "approve_content_plan")

# An offer to connect <name> / "do you have an account there?"
CONNECT_OFFER = {
    "he": r"(?:נחבר|לחבר|שנחבר|תחברו|חברו)(?: עכשיו)? (?:את )?(?:ה)?{name}",
    "en": r"\bconnect (?:your |the )?{name}",
    "fr": r"connect(?:er|ons|ez) (?:votre |le |la )?{name}",
    "ar": r"(?:ربط|نربط|اربطوا) (?:حساب )?{name}",
    "ru": r"подключ(?:им|ить|ите) (?:ваш |ваш аккаунт )?{name}",
}
# "Do you already have an account there?" — dropped with the offer it follows
ACCOUNT_QUESTION = {
    "he": r"יש לכם (?:כבר )?חשבון",
    "en": r"\bhave an account\b",
    "fr": r"avez-vous (?:déjà )?un compte",
    "ar": r"لديكم حساب",
    "ru": r"есть (?:там )?аккаунт",
}
# The names a reply may use for each connection (core/connection_catalog keys)
CHANNEL_NAMES = {
    "tiktok": ("TikTok", "טיקטוק", "تيك توك", "تيك_توك"),
    "youtube": ("YouTube", "יוטיוב", "يوتيوب"),
    "meta": ("Facebook", "Instagram", "פייסבוק", "אינסטגרם", "فيسبوك", "إنستغرام"),
    "google_ads": ("Google Ads",),
    "search_console": ("Search Console",),
    "analytics": ("Google Analytics",),
    "google_drive": ("Google Drive",),
    "gmail": ("Gmail",),
}

_SPLIT = re.compile(r"((?<=[.!?…؟])[ \t]+|\n+)")
MIN_REPEAT_CHARS = 12


def _pieces(text: str) -> list:
    """[sentence, separator, sentence, separator, …] — joined back exactly."""
    return _SPLIT.split(text or "")


def _join(pieces: list) -> str:
    out = "".join(pieces)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _drop(text: str, kill) -> tuple:
    """Remove the sentences `kill(sentence)` is true for. (text, dropped)."""
    pieces = _pieces(text)
    dropped = 0
    for i in range(0, len(pieces), 2):
        if pieces[i].strip() and kill(pieces[i]):
            pieces[i] = ""
            if i + 1 < len(pieces) and not pieces[i + 1].startswith("\n"):
                pieces[i + 1] = ""
            dropped += 1
    return (_join(pieces), dropped) if dropped else (text, 0)


def _any(table: dict, text: str, **fmt) -> bool:
    for pattern in table.values():
        if re.search(pattern.format(**fmt) if fmt else pattern, text or "", re.IGNORECASE):
            return True
    return False


# ─── 1. scope ────────────────────────────────────────────────────────────────

def asked_for_plan(message: str) -> bool:
    return _any(PLAN_ASK, message)


def plan_card_off_request(persona_id: str, proposed: str, message: str) -> bool:
    """A specialist proposed the content plan card for a message that did not
    ask for a plan: the caller drops the card. The manager ("general") keeps it."""
    return (persona_id or "general") != "general" and proposed in PLAN_CARDS and not asked_for_plan(message)


def drop_plan_talk(reply: str, message: str) -> tuple:
    """(reply, dropped). Nothing is dropped when the client asked for a plan,
    or when every sentence would go (the reply is left as it was)."""
    if not reply or asked_for_plan(message):
        return reply, 0
    out, dropped = _drop(reply, lambda s: _any(PLAN_MENTION, s))
    return (out, dropped) if out.strip() else (reply, 0)


# ─── 2. repeats ──────────────────────────────────────────────────────────────

def _norm(sentence: str) -> str:
    s = re.sub(r"[\s‏‎]+", " ", sentence or "").strip().casefold()
    return re.sub(r"[^\w ]+", "", s).strip()


def dedupe_sentences(reply: str) -> tuple:
    """(reply, dropped): a sentence already said in this reply is not said again."""
    seen = set()

    def kill(sentence):
        key = _norm(sentence)
        if len(key) < MIN_REPEAT_CHARS:
            return False
        if key in seen:
            return True
        seen.add(key)
        return False
    return _drop(reply, kill)


# ─── 3. connected channels ───────────────────────────────────────────────────

def _offers(sentence: str, names: tuple) -> bool:
    for name in names:
        if name.casefold() not in sentence.casefold():
            continue
        if _any(CONNECT_OFFER, sentence, name=re.escape(name)):
            return True
    return False


def drop_connected_offers(client_id: int, reply: str, is_live=None) -> tuple:
    """(reply, dropped keys). `is_live(client_id, key)` → True when connected
    (default: connection_catalog.live_state == "connected"). Only channels the
    reply names are checked — no read for a reply that names none."""
    if not reply:
        return reply, []
    named = {key: names for key, names in CHANNEL_NAMES.items()
             if any(n.casefold() in reply.casefold() for n in names)}
    if not named:
        return reply, []
    if is_live is None:
        from core import connection_catalog

        def is_live(cid, key):
            return connection_catalog.live_state(cid, key)["state"] == "connected"
    connected = {}
    for key, names in named.items():
        try:
            if is_live(client_id, key):
                connected[key] = names
        except Exception:
            continue   # unreadable: leave the sentence (the connect flow itself checks again)
    if not connected:
        return reply, []
    hit = set()
    last = {"dropped": False}

    def kill(sentence):
        drop = False
        for key, names in connected.items():
            if _offers(sentence, names) or (any(n.casefold() in sentence.casefold() for n in names)
                                            and _any(ACCOUNT_QUESTION, sentence)):
                hit.add(key)
                drop = True
                break
        if not drop and last["dropped"] and _any(ACCOUNT_QUESTION, sentence):
            drop = True   # the question that belonged to the offer just dropped
        last["dropped"] = drop
        return drop
    out, dropped = _drop(reply, kill)
    return (out, sorted(hit)) if dropped and out.strip() else (reply, [])


# ─── 4. lanes: who owns organic, and who sells a package (2026-12-02) ────────
# The paid-search specialist (יואב, persona "google") supplies keyword volumes
# as a SERVICE. The organic plan, the choice of phrases and everything the
# client reads about organic belong to the website specialist (אורי). A package
# or a price is offered by the account manager, never by a channel specialist.
# On 2026-12-02 יואב presented the organic plan and pitched the organic package
# at its monthly price: he runs neither.
ORGANIC_OWNER = "website"
ORGANIC_BLOCKS = ("organic_plan", "seo_report")                 # data the paid-search specialist is not handed
ORGANIC_CARDS = ("advance_organic_plan", "approve_organic_keywords", "build_seo_report", "upgrade_to_organic")
PACKAGE_CARDS = ("upgrade_to_organic", "upgrade_to_branding")   # the account manager's ("general") only
# ONE VOICE ON COMMERCIAL TERMS (owner, 2026-12-02): a specialist answers what a service is and what
# it involves, in full. A price and a formal upgrade offer come from the account manager only — what a
# model writes AND what the code opens (a priced card is a commercial term). The client is never sent
# to another chat: the specialist closes with a promise and the manager opens it himself in the main
# chat (core/manager_initiative).
BRANDING_WORD = r"\bbrand|\blogo\b|mock-?up|מיתוג|לוגו"
PRICE_WORD = r"₪|ש\"ח|שקל|\bNIS\b|\bILS\b|shekel|шекел|شيكل|شيقل"
# Whose organic is, with no word about the package (the promise line follows it)
ORGANIC_OWNER_LINE = {
    "he": "קידום אורגני הוא התחום של אורי, והוא זה שמציג אותו.",
    "en": "Organic search is Uri's area, and he is the one who presents it.",
    "fr": "Le référencement naturel est le domaine d'Uri, et c'est lui qui le présente.",
    "ar": "الظهور في نتائج البحث غير المدفوعة هو مجال أوري، وهو من يقدّمه لكم.",
    "ru": "Органическое продвижение ведёт Ури, и представляет его он.",
}


def package_card_for(text: str) -> str:
    """The priced card a wish to add a service maps to ("" = no card: a
    written quote)."""
    if _any(ORGANIC_WORD, text):
        return "upgrade_to_organic"
    if re.search(BRANDING_WORD, text or "", re.IGNORECASE):
        return "upgrade_to_branding"
    return ""


def drop_prices(reply: str) -> tuple:
    """(reply, dropped): a specialist's sentence that names a price is
    removed (the price is the account manager's). Left as it was when every
    sentence would go."""
    out, dropped = _drop(reply, lambda s: bool(re.search(PRICE_WORD, s or "", re.IGNORECASE)))
    return (out, dropped) if dropped and out.strip() else (reply, 0)
NO_ORGANIC = ("google",)                                        # personas that never present organic
ORGANIC_WORD = {
    "he": r"אורגני|קידום אתרים|\bSEO\b",
    "en": r"\borganic\b|\bSEO\b",
    "fr": r"organique|référencement naturel|\bSEO\b",
    "ar": r"عضوي|تحسين محركات البحث|التحسين المجاني",
    "ru": r"органическ|\bSEO\b",
}
# A plan, a package or a price in the same sentence as the organic word
ORGANIC_OFFER = {
    "he": r"חביל|תוכני(?:ת|ות)|תכני(?:ת|ות)|אסטרטגי|₪|ש\"ח|שקל|לחודש|שדרוג|לשדרג|להוסיף|נוסיף|מציע|השלב|שלבים",
    "en": r"\bpackage|\bplan\b|strategy|₪|shekel|\bILS\b|a month|per month|monthly|upgrade|\badd\b|\boffer|\bstep",
    "fr": r"forfait|formule|\bplan\b|stratégie|₪|par mois|mensuel|ajouter|\boffre|étape",
    "ar": r"باقة|خطة|استراتيجي|₪|شهري|ترقية|إضافة|عرض|مرحلة",
    "ru": r"пакет|план|стратеги|₪|в месяц|ежемесячн|расшир|добав|предлож|этап",
}
ORGANIC_LANE_LINE = {
    "he": "קידום אורגני הוא התחום של אורי, והוא זה שמציג אותו. שינוי בחבילה סוגרים מול מנהל הלקוח שלכם.",
    "en": "Organic search is Uri's area, and he is the one who presents it. A change to your package is settled with your account manager.",
    "fr": "Le référencement naturel est le domaine d'Uri, et c'est lui qui le présente. Un changement de formule se règle avec votre responsable de compte.",
    "ar": "الظهور في نتائج البحث غير المدفوعة هو مجال أوري، وهو من يعرضه. أي تغيير في الباقة يُتفق عليه مع مدير حسابكم.",
    "ru": "Органическое продвижение ведёт Ури, и представляет его он. Изменение пакета согласуется с вашим менеджером.",
}


# ─── 5. a standing direction is the client's, with the account manager (2026-12-12) ──────────────
# ליאור told client 27 a song would be "הצליל הקבוע של SHIN SEKAI בכל סרטון". A specialist delivers a piece; what the
# business will ALWAYS do (its sound, look, tone) is a brand decision. A sentence in which a specialist states one as
# settled is removed - a QUESTION to the client ("רוצים ש...?") is not a statement and stays.
_THING = {
    "he": r"צליל|סאונד|מנגינ|ג'ינגל|שיר|מוזיק|מראה|סגנון|עיצוב|צבע|פלטה|גופן|פונט|לוגו|טון|סלוגן|חתימה|שפה",
    "en": r"sound|jingle|song|music|look|style|design|colou?r|palette|font|typeface|logo|tone|slogan|signature",
    "fr": r"son|jingle|chanson|musique|style|design|couleur|palette|police|logo|ton|slogan|signature",
    "ar": r"صوت|لحن|أغنية|موسيق|مظهر|أسلوب|تصميم|لون|خط|شعار|نبرة|توقيع",
    "ru": r"звук|джингл|песн|музык|стил|дизайн|цвет|палитр|шрифт|логотип|тон|слоган|подпись",
}
# "permanent / from now on / in every video" - counts ONLY in a sentence that also names a brand THING
# ("our regular customers" and "from now on I send drafts here" are not brand decisions)
STANDING = {
    "he": (r"ה?קבוע(?:ה|ים|ות)?(?![א-ת])|(?:מעכשיו|מהיום)(?:\s+והלאה)?|בכל\s+(?:סרטון|פוסט|פרסום|תוכן|מודעה)"),
    "en": (r"\b(?:permanent(?:ly)?|signature|official|standing)\b|\bfrom now on\b|\bgoing forward\b|"
           r"\bin (?:every|all (?:your|the)) (?:videos?|posts?|ads?|pieces?)\b"),
    "fr": (r"\b(?:permanente?s?|officiel(?:le)?s?|attitrée?s?)\b|désormais|dorénavant|"
           r"dans (?:chaque|toutes? (?:les|vos)) (?:vidéos?|publications?)"),
    "ar": r"دائم|ثابت|رسمي|من الآن فصاعد|في كل (?:فيديو|منشور)",
    "ru": r"постоянн|фирменн|официальн|отныне|с этого момента|в каждом (?:видео|ролике|посте)",
}
_QUESTION = re.compile(r"[?؟]\s*$")


def is_standing_claim(sentence: str) -> bool:
    """A statement (not a question) that fixes a standing direction for the business: a standing word AND a brand
    thing in the same sentence."""
    s = (sentence or "").strip()
    if not s or _QUESTION.search(s):
        return False
    return any(re.search(STANDING[lang], s, re.IGNORECASE) and re.search(_THING[lang], s, re.IGNORECASE)
               for lang in STANDING)


def drop_standing_claims(reply: str) -> tuple:
    """(reply, [the removed sentences]). When every sentence would go the reply is the removed list's remainder:
    empty - the caller's fixed line is then all the client reads about it."""
    removed = []

    def kill(sentence):
        if is_standing_claim(sentence):
            removed.append(sentence.strip())
            return True
        return False
    out, dropped = _drop(reply or "", kill)
    return (out, removed) if dropped else (reply, [])


def lane_payload(persona_id: str, part: dict) -> dict:
    """The account data without what belongs to another specialist's lane:
    the paid-search specialist is not handed the organic plan or the organic
    report, so he has nothing of them to present. Changes `part` in place."""
    if persona_id in NO_ORGANIC:
        for key in ORGANIC_BLOCKS:
            part.pop(key, None)
        part["organic_lane"] = ("Organic search (the organic plan, the keyword choice, the organic report, anything the client "
                                "reads about organic) is Uri's, the website specialist. You do not present it, summarise it or "
                                "offer it. Keyword Planner volumes are a service you supply to him, nothing more.")
    return part


def card_allowed(persona_id: str, card: str) -> bool:
    """May this chat propose this card? Organic cards: not the paid-search
    specialist. A package offer: the account manager only."""
    persona_id = persona_id or "general"
    if card in PACKAGE_CARDS and persona_id != "general":
        return False
    return not (card in ORGANIC_CARDS and persona_id in NO_ORGANIC)


def is_organic_offer(text: str) -> bool:
    return _any(ORGANIC_WORD, text) and _any(ORGANIC_OFFER, text)


def drop_organic_pitch(persona_id: str, reply: str, lang: str = "he") -> tuple:
    """(reply, dropped). From a persona that does not own organic: every
    sentence that presents an organic plan, package or price is removed, and
    ONE fixed line says whose it is (the only text this module ever adds: it
    states a lane, not a fact about the account)."""
    if persona_id not in NO_ORGANIC or not reply:
        return reply, 0
    out, dropped = _drop(reply, is_organic_offer)
    if not dropped:
        return reply, 0
    line = ORGANIC_LANE_LINE.get(lang) or ORGANIC_LANE_LINE["he"]
    return (f"{out}\n\n{line}" if out.strip() else line), dropped
