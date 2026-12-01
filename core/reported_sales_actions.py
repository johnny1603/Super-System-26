"""Reporting a sale in chat (core/reported_sales) — registered into agent_actions.ACTIONS.

- `report_sale`       "sold a pair for 650": ONE card with what was understood
                      (how many, how much, when, the source if one was said).
                      The reporter's click records it. The line that follows
                      asks where the customer came from ONCE, in code — the
                      model never asks it, so nobody is interrogated.
- `set_sale_source`   the answer to that one question, for the newest sale
                      still waiting for it. "No" needs no card at all.

Available to the client, not only to the owner. A reported sale is business
revenue; it never counts toward a committed target (reported_sales docstring).
"""
from core import reported_sales


def build(aa) -> dict:
    _txt = aa._txt

    def v_amount(value, client_id):
        return reported_sales.clean({"amount_ils": value})["amount_ils"]

    def v_count(value, client_id):
        return reported_sales.clean({"amount_ils": 1, "count": value})["count"]

    def v_date(value, client_id):
        return reported_sales.clean({"amount_ils": 1, "date": value})["date"]

    def v_choice(allowed):
        def check(value, client_id):
            value = str(value or "").strip().lower()
            if value not in allowed:
                raise ValueError("not one of the allowed values")
            return value
        return check

    def v_text(limit):
        return lambda value, client_id: aa._v_short_text(value, limit)

    source_params = {
        "channel": {"required": False, "validate": v_choice(reported_sales.CHANNELS),
                    "hint": "ONLY when the reporter SAID where the customer came from: " + " | ".join(reported_sales.CHANNELS)
                            + ". Never your own guess — leave it out when nothing was said"},
        "channel_label": {"required": False, "validate": v_text(40), "hint": "with channel=other: the reporter's own word for it"},
        "said_by": {"required": False, "validate": v_choice(reported_sales.SAID_BY),
                    "hint": "customer = the customer told them so; owner = it is the reporter's own belief"},
        "evidence_kind": {"required": False, "validate": v_choice(reported_sales.EVIDENCE),
                          "hint": "ONLY with real evidence the reporter gave: code | tracked_link | ad_call"},
        "evidence": {"required": False, "validate": v_text(80), "hint": "the coupon code, the link's name, or which ad the call came from"},
        "source_count": {"required": False, "validate": v_count,
                         "hint": "when the source is known for only SOME of the sales: how many (\"one of them came from Instagram\" = 1)"},
        "source_amount_ils": {"required": False, "validate": v_amount,
                              "hint": "only when the reporter said the amount of those sourced sales separately"},
    }

    def lines(entry, lang):
        return "\n".join(["• " + reported_sales.sale_line(entry, lang), "• " + reported_sales.source_line(entry, lang)])

    # ── report_sale ──

    def prepare(client_id, params, context, rows):
        try:
            clean = reported_sales.clean(params)
        except (ValueError, TypeError):
            return {"clarify": aa._pick(ask_amount, (context or {}).get("language") or "he")}
        # stored as given (never the derived state): the click re-derives it from the same fields
        kept = {k: v for k, v in clean.items() if k != "attribution"}
        for row in rows:                       # the same report said twice is one card; a DIFFERENT sale never replaces an unclicked one
            if row.get("status") == "proposed" and (row.get("params") or {}) == kept:
                return {"existing": row}
        return {"params": kept}

    def validate_stored(client_id, params):
        params = params if isinstance(params, dict) else {}
        if set(params) - {"amount_ils", "count", "date", *source_params}:
            raise ValueError("unknown params")
        return {k: v for k, v in reported_sales.clean(params).items() if k != "attribution"}

    def display(client_id, params):
        return {"lines": lines(reported_sales.clean(params), aa._lang(client_id))}

    def run(client_id, params, background_tasks):
        result = reported_sales.record(client_id, params, by="client")
        return {"sale": result["sale"], "ask_source": result["ask_source"], "client_id": int(client_id)}

    def done_message(result, lang):
        return reported_sales.confirmation(result["client_id"], result, lang)

    # ── set_sale_source ──

    def prepare_source(client_id, params, context, rows):
        lang = (context or {}).get("language") or "he"
        sale = reported_sales.last_open(client_id)
        if not sale:
            return {"refuse": aa._pick(no_open, lang)}
        try:
            reported_sales.clean({**params, "amount_ils": sale["amount_ils"], "count": sale["count"], "date": sale["date"]})
        except (ValueError, TypeError):
            return {"refuse": aa._pick(no_source, lang)}
        if not params.get("channel"):
            return {"refuse": aa._pick(no_source, lang)}
        return {"params": {**{k: v for k, v in params.items() if k in source_params}, "sale_id": sale["id"]},
                "supersedes": rows[0].get("id") if rows else None}

    def _sale(client_id, sale_id):
        return next((s for s in reported_sales.sales(client_id) if s.get("id") == sale_id), None)

    def validate_source(client_id, params):
        params = params if isinstance(params, dict) else {}
        sale = _sale(client_id, params.get("sale_id"))
        if not sale or not params.get("channel"):
            raise ValueError("no such sale, or no source")
        reported_sales.clean({**{k: v for k, v in params.items() if k in source_params},
                              "amount_ils": sale["amount_ils"], "count": sale["count"], "date": sale["date"]})
        return {k: v for k, v in params.items() if k in source_params or k == "sale_id"}

    def display_source(client_id, params):
        sale = _sale(client_id, params.get("sale_id")) or {}
        shown = reported_sales.clean({**{k: v for k, v in params.items() if k in source_params}, "amount_ils": sale.get("amount_ils", 1),
                                      "count": sale.get("count", 1), "date": sale.get("date")})
        return {"lines": lines(shown, aa._lang(client_id))}

    def run_source(client_id, params, background_tasks):
        entry = reported_sales.set_source(client_id, params["sale_id"], {k: v for k, v in params.items() if k in source_params})
        return {"sale": entry}

    def done_source(result, lang):
        return aa._pick(source_done, lang) + " " + reported_sales.source_line(result["sale"], lang)

    ask_amount = _txt("כמה נמכר ובאיזה סכום? כתבו לי את הסכום ואני רושם.", "How many were sold, and for how much? Give me the amount and I will record it.",
                      "Combien de ventes, et pour quel montant ? Donnez-moi le montant et je l'enregistre.",
                      "كم بيع وبأي مبلغ؟ اكتبوا لي المبلغ وسأسجّله.", "Сколько продано и на какую сумму? Напишите сумму — и я запишу.")
    no_open = _txt("אין מכירה שמחכה למקור. אם מדובר במכירה חדשה, כתבו לי אותה עם הסכום.",
                   "No sale is waiting for a source. If this is a new sale, write it to me with the amount.",
                   "Aucune vente n'attend de source. S'il s'agit d'une nouvelle vente, écrivez-la-moi avec le montant.",
                   "لا توجد عملية بيع تنتظر مصدرًا. إن كانت عملية بيع جديدة فاكتبوها لي مع المبلغ.",
                   "Нет продажи, ожидающей источника. Если это новая продажа — напишите её с суммой.")
    no_source = _txt("לא הבנתי מאיפה הגיע הלקוח. אם לא ידוע, זה בסדר: המכירה נשארת רשומה כ״לא ידוע״.",
                     "I did not catch where the customer came from. If it is not known, that is fine: the sale stays recorded as \"unknown\".",
                     "Je n'ai pas compris d'où venait le client. Si ce n'est pas connu, aucun souci : la vente reste « inconnue ».",
                     "لم أفهم من أين جاء العميل. إن لم يكن معروفًا فلا بأس: تبقى عملية البيع مسجلة \"غير معروف\".",
                     "Я не понял, откуда пришёл клиент. Если неизвестно — ничего страшного: продажа останется «неизвестно».")
    source_done = _txt("עודכן ✓", "Updated ✓", "Mis à jour ✓", "تم التحديث ✓", "Обновлено ✓")
    what = _txt("זה מה שהבנתי. אשרו רק אם זה מדויק:\n{lines}\nמשהו לא מדויק? אל תאשרו, כתבו לי מה לתקן.",
                "This is what I understood. Approve only if it is accurate:\n{lines}\nSomething off? Don't approve; tell me what to correct.",
                "Voici ce que j'ai compris. Validez seulement si c'est exact :\n{lines}\nUne erreur ? Ne validez pas ; dites-moi quoi corriger.",
                "هذا ما فهمته. وافقوا فقط إن كان دقيقًا:\n{lines}\nشيء غير دقيق؟ لا توافقوا؛ اكتبوا لي ما يجب تصحيحه.",
                "Вот что я понял. Подтвердите, только если всё точно:\n{lines}\nЧто-то неточно? Не подтверждайте — напишите, что исправить.")
    button = _txt("נכון, לרשום", "Correct, record it", "C'est exact, enregistrer", "صحيح، سجّلوا", "Верно, записать")

    return {
        "report_sale": {
            "approver": "client", "client_requestable": True, "internal_only": False, "kind": "execute",
            "does": "A SALE THAT HAPPENED OUTSIDE THE SITE (in person, on WhatsApp, by phone, a returning customer): when the client "
                    "tells you about one (\"sold a pair for 650\", \"two sales today, 1,200 together, one came from Instagram\"), put "
                    "exactly what they said on this card: amount_ils = the TOTAL they named, count, the date if not today, and the "
                    "source ONLY if they said one. Their click records it. NEVER ask where the customer came from, before or "
                    "after: the system asks once by itself, and \"no\" is a full answer. NEVER guess a source from what was "
                    "posted or advertised. Do not use this for sales that went through the site's own checkout (those are "
                    "already counted). These sales are the business's revenue; they never count toward the agreed targets.",
            "params": {
                "amount_ils": {"required": True, "validate": v_amount, "hint": "the total amount in ILS of the sales in this report, as said"},
                "count": {"required": False, "validate": v_count, "hint": "how many sales (default 1)"},
                "date": {"required": False, "validate": v_date, "hint": "YYYY-MM-DD, only when it was not today"},
                **source_params,
            },
            "available": lambda state, client: True,
            "prepare": prepare, "validate_stored": validate_stored, "display": display, "run": run,
            "button": button,
            "title": _txt("מכירה מחוץ לאתר", "A sale outside the site", "Une vente hors site", "عملية بيع خارج الموقع", "Продажа вне сайта"),
            "what": what,
            "done": _txt("נרשם ✓", "Recorded ✓", "Enregistré ✓", "تم التسجيل ✓", "Записано ✓"),
            "done_message": done_message,
        },
        "set_sale_source": {
            "approver": "client", "client_requestable": True, "internal_only": False, "kind": "execute",
            "does": "THE ANSWER to the system's one question about a reported sale (\"do you know how they found you?\"): when the "
                    "client now NAMES a source, put it here — it is attached to the newest sale still waiting for one. When they "
                    "say no / don't know: propose NOTHING, just acknowledge; the sale stays unknown and is not asked about again.",
            "params": dict(source_params),
            "available": lambda state, client: True,
            "prepare": prepare_source, "validate_stored": validate_source, "display": display_source, "run": run_source,
            "button": button,
            "title": _txt("מאיפה הגיע הלקוח", "Where the customer came from", "D'où venait le client", "من أين جاء العميل", "Откуда пришёл клиент"),
            "what": what,
            "done": source_done,
            "done_message": done_source,
        },
    }
