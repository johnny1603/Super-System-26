"""The client hands over a file and gets it back EDITED (2026-12-07, docs/MEDIA-EDIT.md) - registered into
agent_actions.ACTIONS.

`edit_media_file`: ONE card. The file is the client's own (proven by Drive's parents walk at the proposal and again at
the click); the request is the client's words. The click runs `core/production_house.edit` -> `core/media_edit`:
the agent turns the words into a checked plan, our own editor runs it, and a NEW file lands in the client's media
folder (sub-folder "edited") for review. The original is never changed. Nothing is published. No credits.

What the editor cannot do is SAID on the result, in the client's language, never approximated. NEVER RUN LIVE.
"""
from core import media_edit

ACTION = "edit_media_file"
REQUEST_MAX = 600


def build(aa) -> dict:
    _txt, ActionFailed = aa._txt, aa.ActionFailed

    refusals = {
        "too_large": _txt(
            "הקובץ הזה גדול מדי לעריכה אצלי כרגע (עד {mb} מ״ב), אז לא נגעתי בו. אפשר לשלוח גרסה קלה יותר או קטע ממנו.",
            "This file is too large for me to edit right now (up to {mb} MB), so I left it untouched. You can send a lighter version or a part of it.",
            "Ce fichier est trop lourd pour que je le monte pour l'instant (jusqu'à {mb} Mo) ; je n'y ai pas touché. Envoyez une version plus légère ou un extrait.",
            "هذا الملف أكبر مما أستطيع تحريره حاليًا (حتى {mb} ميغابايت)، لذلك لم ألمسه. يمكنكم إرسال نسخة أخف أو مقطع منه.",
            "Этот файл слишком большой для монтажа сейчас (до {mb} МБ), я его не трогал. Пришлите облегчённую версию или фрагмент."),
        "cannot_do": _txt(
            "את מה שביקשתם אני עדיין לא יודע לעשות בעריכה, אז לא שיניתי כלום. מה שאני כן עושה היום: קיצור, חיתוך קטעים, הידוק שתיקות, התאמה לפורמט של רשת, איזון סאונד, מוזיקת רקע, קריינות וחיבור קטעים.",
            "I can't do what you asked in editing yet, so I changed nothing. What I do today: shortening, cutting parts out, tightening pauses, fitting a platform's format, levelling sound, background music, narration and joining clips.",
            "Je ne sais pas encore faire ce que vous demandez au montage ; je n'ai donc rien modifié. Ce que je fais aujourd'hui : raccourcir, couper des passages, resserrer les silences, adapter au format d'un réseau, équilibrer le son, musique de fond, voix off et assemblage de clips.",
            "لا أستطيع بعد تنفيذ ما طلبتموه في التحرير، لذلك لم أغيّر شيئًا. ما أفعله اليوم: التقصير، قصّ مقاطع، شدّ فترات الصمت، الملاءمة لصيغة المنصة، موازنة الصوت، موسيقى خلفية، تعليق صوتي ودمج مقاطع.",
            "То, что вы просили, я пока не умею делать в монтаже, поэтому ничего не менял. Что я делаю сегодня: сокращение, вырезание фрагментов, удаление пауз, подгонка под формат площадки, выравнивание звука, фоновая музыка, озвучка и склейка клипов."),
        "nothing_left": _txt(
            "לפי הזמנים שביקשתם לא נשאר כלום מהסרטון, אז לא יצרתי קובץ. כתבו לי שוב מאיזו שנייה עד איזו שנייה להשאיר.",
            "With the times you gave, nothing of the video is left, so I made no file. Tell me again from which second to which second to keep.",
            "Avec les temps indiqués, il ne reste rien de la vidéo ; je n'ai donc créé aucun fichier. Redites-moi de quelle seconde à quelle seconde garder.",
            "وفق الأوقات التي طلبتموها لا يبقى شيء من الفيديو، لذلك لم أنشئ ملفًا. اكتبوا لي مجددًا من أي ثانية إلى أي ثانية أُبقي.",
            "С указанным временем от видео ничего не остаётся, поэтому файл я не создал. Напишите ещё раз, с какой по какую секунду оставить."),
        "took_too_long": _txt(
            "העריכה לקחה יותר מדי זמן ועצרתי אותה. הקובץ המקורי לא השתנה. קטע קצר יותר יעבור.",
            "The edit took too long and I stopped it. The original file is unchanged. A shorter part will go through.",
            "Le montage a pris trop de temps et je l'ai arrêté. Le fichier d'origine est intact. Un extrait plus court passera.",
            "استغرق التحرير وقتًا أطول من اللازم فأوقفته. الملف الأصلي لم يتغير. مقطع أقصر سيمرّ.",
            "Монтаж занял слишком много времени, я его остановил. Исходный файл не изменён. Более короткий фрагмент пройдёт."),
    }
    ready = _txt(
        "הגרסה הערוכה מוכנה ✓ היא מחכה לבדיקה שלכם בתיקיית ה-Drive שלכם, בתיקייה edited. הקובץ המקורי לא השתנה ושום דבר לא פורסם.",
        "The edited version is ready ✓ It is waiting for your review in your Drive folder, under edited. The original file is unchanged and nothing was published.",
        "La version montée est prête ✓ Elle vous attend dans votre dossier Drive, sous edited. Le fichier d'origine est intact et rien n'a été publié.",
        "النسخة المحرَّرة جاهزة ✓ وهي بانتظار مراجعتكم في مجلد Drive الخاص بكم، داخل edited. الملف الأصلي لم يتغير ولم يُنشر شيء.",
        "Смонтированная версия готова ✓ Она ждёт вашей проверки в вашей папке Drive, в разделе edited. Исходный файл не изменён, ничего не опубликовано.")
    length = _txt("אורך: {to} שניות (במקור {from}).", "Length: {to} seconds (originally {from}).",
                  "Durée : {to} secondes ({from} à l'origine).", "المدة: {to} ثانية (في الأصل {from}).",
                  "Длительность: {to} с (было {from}).")
    not_done = _txt("מה שלא עשיתי, כי אין לי עדיין את היכולת:", "What I did not do, because I can't yet:",
                    "Ce que je n'ai pas fait, faute de pouvoir le faire pour l'instant :", "ما لم أفعله لأنني لا أستطيع بعد:",
                    "Что я не сделал, потому что пока не умею:")

    def v_file(value, client_id):
        file_id, meta = aa._media_file(client_id, value)
        if not str(meta.get("mimeType") or "").startswith(("video/", "image/")):
            raise ValueError("not a video or an image")
        return file_id

    def v_request(value, client_id):
        return aa._v_short_text(value, REQUEST_MAX)

    def display(client_id, params):
        try:
            name = str(aa._media_file(client_id, params.get("drive_file_id"))[1].get("name") or "")
        except Exception:
            name = ""
        return {"file": name[:120] or "-", "request": str(params.get("request") or "")}

    def run(client_id, params, background_tasks, row=None):
        from core import production_house
        lang = (row or {}).get("language") or "he"
        meta = aa._media_file(client_id, params["drive_file_id"])[1]
        kind = "edit_video" if str(meta.get("mimeType") or "").startswith("video/") else "edit_image"
        out = production_house.edit(client_id, {"file_id": params["drive_file_id"], "request": params["request"],
                                                "language": lang}, kind.split("_")[1])
        if not out.get("success"):
            code = str(out.get("status") or "error")
            if code not in refusals:
                aa._alert(f"client {client_id}: editing the client's file {params['drive_file_id']} failed "
                          f"({code}: {'; '.join(out.get('errors') or [])[:200]})")
            raise ActionFailed(code if code in refusals else "error", "; ".join(out.get("errors") or []))
        return {"file_id": out.get("file_id"), "done": out.get("done") or {}, "not_done": out.get("not_done") or [],
                "kind": kind, "language": lang}

    def done_message(result, lang):
        lines = [aa._pick(ready, lang)]
        done = result.get("done") or {}
        if result.get("kind") == "edit_video" and done.get("to_seconds") is not None:
            lines.append(aa._pick(length, lang).replace("{to}", str(done.get("to_seconds")))
                         .replace("{from}", str(done.get("from_seconds"))))
        if result.get("not_done"):
            lines.append(aa._pick(not_done, lang) + " " + "; ".join(str(x) for x in result["not_done"]))
        return " ".join(lines)

    for key in refusals:
        refusals[key] = {lang: text.replace("{mb}", str(media_edit.MAX_INPUT_MB)) for lang, text in refusals[key].items()} \
            if isinstance(refusals[key], dict) else refusals[key]

    return {
        ACTION: {
            "approver": "client", "client_requestable": True, "internal_only": False, "kind": "execute",
            "needs_row": True, "personas": ("media", "general"),
            "does": "EDITS a video or photo the client ALREADY HAS in their media folder and returns a new edited file "
                    "(the original is never changed; nothing is published; no credits). Real editing: shorten, cut parts "
                    "out, remove dead air, fit a platform format, speed, fades, level the sound, mute, background music, "
                    "a narration track, join clips; for a photo: fit a format, enhance, brightness / contrast. It cannot "
                    "see or hear the file: no captions, no titles on the video, no choosing the best moments, no "
                    "removing objects or retouching - say so when asked for those, never promise them. Use it whenever "
                    "the client asks to edit / cut / trim / tidy THEIR OWN file; never generate a new one in its place.",
            "params": {"drive_file_id": {"required": True, "validate": v_file,
                                         "hint": "the id of the client's own video or image, from the media list"},
                       "request": {"required": True, "validate": v_request,
                                   "hint": "what to do to it, in the client's own words, with any times they stated "
                                           "(seconds from the start) and the platform if they named one"}},
            "available": lambda state, client: True,
            "validate_stored": lambda client_id, params: aa.validate_params(aa.ACTIONS[ACTION], params, client_id),
            "run": run,
            "display": display,
            "slow": {"minutes": 8, "eta": _txt(
                "עריכה של סרטון קצר לוקחת בדרך כלל דקה-שתיים.", "Editing a short video usually takes a minute or two.",
                "Le montage d'une courte vidéo prend en général une à deux minutes.", "تحرير فيديو قصير يستغرق عادة دقيقة أو دقيقتين.",
                "Монтаж короткого видео обычно занимает минуту-две.")},
            "title": _txt("עריכת הקובץ שלכם", "Editing your file", "Montage de votre fichier", "تحرير ملفكم", "Монтаж вашего файла"),
            "what": _txt(
                "אערוך את הקובץ ״{file}״ לפי הבקשה: {request}\nתקבלו קובץ חדש לבדיקה. הקובץ המקורי לא משתנה, שום דבר לא מתפרסם, וזה לא עולה קרדיטים.",
                "I'll edit the file \"{file}\" as asked: {request}\nYou get a new file to review. The original is not changed, nothing is published, and it uses no credits.",
                "Je monte le fichier « {file} » comme demandé : {request}\nVous recevez un nouveau fichier à vérifier. L'original n'est pas modifié, rien n'est publié et aucun crédit n'est utilisé.",
                "سأحرّر الملف \"{file}\" كما طُلب: {request}\nستحصلون على ملف جديد للمراجعة. الملف الأصلي لا يتغير، لا يُنشر شيء، ولا تُستخدم أي أرصدة.",
                "Я смонтирую файл «{file}» по вашей просьбе: {request}\nВы получите новый файл на проверку. Исходный не меняется, ничего не публикуется, кредиты не расходуются."),
            "done": ready,
            "done_message": done_message,
            "refusals": refusals,
        },
    }
