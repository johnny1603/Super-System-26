"""The client asks ליאור for music and gets music (2026-12-12) - registered into agent_actions.ACTIONS.

Client 27 asked for a theme song for the brand and was told there is no action that makes music. There was: the
production house has made music on request since 2026-12-07 (`core/production_house.music`, on uallak's own media
key) - but only another AGENT could ask for it (core/work_requests). The media agent's own chat had no card.

`create_music`: ONE card. The click runs `production_house.music` - the SAME function the other agents' requests
run, so the client's library is checked first (a track that fits is used again, said so), the cost row is written the
same way, and every new piece lands in the client's media folder and on the music shelf. Nothing is published.

A piece of music is a FILE the client may use. It is not a decision about the brand: what becomes the brand's
standing sound is the client's, settled with the account manager (support_agent STANDING DIRECTION).

The vendor call (`elevenlabs_service.compose_music`) was written from the vendor's reference (read again 2026-12-12:
POST /v1/music, `prompt`, `music_length_ms` 3000-600000, `force_instrumental`) and HAS NOT RUN LIVE: the first click
is its first call. A failure is said as a failure, with no file, and reaches the operator like any fault.
"""

ACTION = "create_music"
BRIEF_MAX = 900
SECONDS_MIN, SECONDS_MAX, SECONDS_DEFAULT = 10, 180, 30
NAME_MAX = 60


def build(aa) -> dict:
    _txt, ActionFailed = aa._txt, aa.ActionFailed

    refusals = {
        "could_not_make": _txt(
            "לא הצלחתי ליצור את המוזיקה הפעם, ולא נוצר שום קובץ. לא נספר לכם על זה כלום.",
            "I could not make the music this time, and no file was created. Nothing was counted for it.",
            "Je n'ai pas réussi à créer la musique cette fois, et aucun fichier n'a été créé. Rien n'a été compté.",
            "لم أتمكن من إنشاء الموسيقى هذه المرة، ولم يُنشأ أي ملف. لم يُحتسب عليكم شيء.",
            "В этот раз создать музыку не получилось, файл не создан. Ничего не списано."),
    }
    ready = _txt(
        # the place is named by the name the screen shows (core/destinations "sounds")
        "המוזיקה מוכנה ✓ היא מחכה לכם בלשונית מוזיקה וקולות, ושום דבר לא פורסם.",
        "The music is ready ✓ It is waiting for you in the Music & voices tab, and nothing was published.",
        "La musique est prête ✓ Elle vous attend dans l'onglet Musique et voix, et rien n'a été publié.",
        "الموسيقى جاهزة ✓ وهي بانتظاركم في تبويب الموسيقى والأصوات، ولم يُنشر شيء.",
        "Музыка готова ✓ Она ждёт вас на вкладке Музыка и голоса, ничего не опубликовано.")
    reused = _txt(
        "מצאתי בספריית המדיה שלכם יצירה שכבר מתאימה לזה, אז השתמשתי בה ולא יצרתי חדשה. אם אתם רוצים יצירה חדשה לגמרי, כתבו לי.",
        "I found a track in your media library that already fits, so I used it and made no new one. If you want a brand-new one, tell me.",
        "J'ai trouvé dans votre médiathèque un morceau qui convient déjà ; je l'ai utilisé sans en créer un nouveau. Si vous en voulez un tout nouveau, dites-le-moi.",
        "وجدت في مكتبة الوسائط مقطوعة مناسبة بالفعل، فاستخدمتها ولم أنشئ جديدة. إن أردتم مقطوعة جديدة تمامًا فاكتبوا لي.",
        "В вашей медиатеке уже есть подходящая композиция, я взял её и не создавал новую. Если нужна совсем новая, напишите мне.")
    named = _txt("שם היצירה: {name}.", "Its name: {name}.", "Son nom : {name}.", "اسمها: {name}.", "Название: {name}.")
    length = _txt("אורך: {seconds} שניות.", "Length: {seconds} seconds.", "Durée : {seconds} secondes.",
                  "المدة: {seconds} ثانية.", "Длительность: {seconds} с.")
    kinds = {True: _txt("שיר עם שירה", "a song with vocals", "une chanson chantée", "أغنية مع غناء", "песня с вокалом"),
             False: _txt("מוזיקה בלי שירה", "music without vocals", "une musique sans chant", "موسيقى بلا غناء",
                         "музыка без вокала")}

    def v_brief(value, client_id):
        return aa._v_short_text(value, BRIEF_MAX)

    def v_seconds(value, client_id):
        try:
            seconds = int(float(value))
        except (TypeError, ValueError):
            raise ValueError("seconds must be a number")
        return max(SECONDS_MIN, min(SECONDS_MAX, seconds))

    def v_bool(value, client_id):
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in ("true", "yes", "1")

    def v_name(value, client_id):
        return aa._v_short_text(value, NAME_MAX)

    def display(client_id, params):
        lang = "he"
        try:
            from core import client_language
            lang = client_language.of(client_id)
        except Exception:
            pass
        return {"brief": str(params.get("brief") or ""), "seconds": str(params.get("seconds") or SECONDS_DEFAULT),
                "kind": aa._pick(kinds[bool(params.get("vocals"))], lang)}

    def run(client_id, params, background_tasks, row=None):
        from core import production_house
        lang = (row or {}).get("language") or "he"
        out = production_house.music(client_id, {
            "brief": params["brief"], "seconds": params.get("seconds") or SECONDS_DEFAULT,
            "instrumental": not params.get("vocals"), "new": bool(params.get("new")),
            "name": params.get("name") or "", "made_for": params.get("made_for") or ""})
        if not out.get("success"):
            code = str(out.get("status") or "error")
            aa._alert(f"client {client_id}: making music from the media chat failed "
                      f"({code}: {'; '.join(str(e) for e in out.get('errors') or [])[:200]})")
            raise ActionFailed("could_not_make", code)
        return {"file_id": out.get("file_id"), "link": out.get("link") or "", "seconds": out.get("seconds"),
                "reused": bool(out.get("reused")), "name": out.get("library_name") or "",
                "library_id": out.get("library_id"), "language": lang}

    def done_message(result, lang):
        lines = [aa._pick(reused if result.get("reused") else ready, lang)]
        if result.get("name"):
            lines.append(aa._pick(named, lang).replace("{name}", str(result["name"])))
        if result.get("seconds") and not result.get("reused"):
            lines.append(aa._pick(length, lang).replace("{seconds}", str(result["seconds"])))
        return " ".join(lines)

    return {
        ACTION: {
            "approver": "client", "client_requestable": True, "internal_only": False, "kind": "execute",
            "needs_row": True, "personas": ("media", "general"),
            "does": "MAKES MUSIC from a description: a jingle, a theme, a background track, or a song with sung words "
                    "(vocals: true). You CAN make music - never say you have no way to. Use it whenever the client "
                    "asks for music, a tune, a jingle, a theme or a song. Their media library is checked first: a "
                    "track that already fits is used again and the result says so (new: true when they asked for "
                    "something new). The file lands in their media library; nothing is published. It is a FILE they "
                    "may use - whether it becomes the brand's permanent sound is the client's decision with the "
                    "account manager, never yours to announce.",
            "params": {"brief": {"required": True, "validate": v_brief,
                                 "hint": "the music described in ENGLISH: mood, pace, instruments, style, what it is "
                                         "for; for a song also what is sung about and in which language"},
                       "seconds": {"required": False, "validate": v_seconds,
                                   "hint": f"length in seconds, {SECONDS_MIN}-{SECONDS_MAX} (default {SECONDS_DEFAULT})"},
                       "vocals": {"required": False, "validate": v_bool,
                                  "hint": "true = a song with sung words; default false (no singing)"},
                       "new": {"required": False, "validate": v_bool,
                               "hint": "true only when the client asked for a NEW piece, not one from their library"},
                       "name": {"required": False, "validate": v_name,
                                "hint": "a short plain name for the piece, in the client's language"},
                       "made_for": {"required": False, "validate": v_name,
                                    "hint": "what it was made for, in a few plain words"}},
            "available": lambda state, client: True,
            "validate_stored": lambda client_id, params: aa.validate_params(aa.ACTIONS[ACTION], params, client_id),
            "run": run,
            "display": display,
            "slow": {"minutes": 6, "eta": _txt(
                "יצירה של מוזיקה לוקחת בדרך כלל עד דקה-שתיים.", "Making music usually takes up to a minute or two.",
                "Créer une musique prend en général une à deux minutes.", "إنشاء الموسيقى يستغرق عادة دقيقة أو دقيقتين.",
                "Создание музыки обычно занимает минуту-две.")},
            "title": _txt("יצירת מוזיקה", "Making music", "Création d'une musique", "إنشاء موسيقى", "Создание музыки"),
            "what": _txt(
                "אצור {kind}, באורך של כ-{seconds} שניות, לפי התיאור: {brief}\nהקובץ ייכנס לספריית המדיה שלכם. שום דבר לא מתפרסם.",
                "I'll make {kind}, about {seconds} seconds long, from this description: {brief}\nThe file goes into your media library. Nothing is published.",
                "Je crée {kind}, d'environ {seconds} secondes, d'après cette description : {brief}\nLe fichier va dans votre médiathèque. Rien n'est publié.",
                "سأنشئ {kind} بطول نحو {seconds} ثانية وفق هذا الوصف: {brief}\nيدخل الملف إلى مكتبة الوسائط. لا يُنشر شيء.",
                "Я создам {kind} длиной около {seconds} секунд по описанию: {brief}\nФайл попадёт в вашу медиатеку. Ничего не публикуется."),
            "done": ready,
            "done_message": done_message,
            "refusals": refusals,
        },
    }
