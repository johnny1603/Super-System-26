"""The organic plan's cards (core/organic_plan) — registered into agent_actions.ACTIONS.

Two client decisions, nothing else to click:
- `advance_organic_plan`      runs the automatic steps up to the next decision:
                              the state report, then the keyword research. IN THE PACKAGE: starts when proposed, no approval. FREE
                              (part of the organic service); a package without
                              organic is answered with the upgrade card.
- `approve_organic_keywords`  the client approves a small set (1-5) of the
                              RESEARCHED candidates; the same click runs the
                              backlink check and the strategy with its time
                              estimate. Then the 3-month goals may be agreed.
"""
from core import organic_plan

LANGS = ("he", "en", "fr", "ar", "ru")


def build(aa) -> dict:
    _txt, ActionFailed = aa._txt, aa.ActionFailed

    def _pick(texts, lang):
        return aa._pick(texts, lang)

    refusals = {
        "package_unreadable": _txt(
            "כרגע אני לא מצליח לראות מה כלול בחבילה שלכם, אז לא התחלתי. נסו שוב בעוד כמה דקות.",
            "I can't see what your package includes right now, so I didn't start. Please try again in a few minutes.",
            "Je ne vois pas ce que comprend votre formule pour l'instant ; je n'ai rien lancé. Réessayez dans quelques minutes.",
            "لا أستطيع الآن رؤية ما تتضمنه باقتكم، لذلك لم أبدأ. حاولوا بعد دقائق.",
            "Сейчас я не вижу, что входит в ваш пакет, поэтому не начал. Попробуйте через несколько минут."),
        "no_site": _txt(
            "כדי לבדוק את מצב האתר הוא צריך להיות מחובר. בכרטיס שמתחת מחברים אותו, ואז נמשיך.",
            "To check the site's state it needs to be connected. The card below connects it, and then we continue.",
            "Pour analyser le site, il doit être connecté. La carte ci-dessous le connecte, puis nous continuons.",
            "لفحص حالة الموقع يجب أن يكون مربوطًا. البطاقة أدناه تربطه ثم نكمل.",
            "Чтобы проверить сайт, его нужно подключить. Карточка ниже подключит его, и мы продолжим."),
        "error": _txt(
            "השלב הזה נתקע אצלנו גם בניסיון שני, אז עצרתי אותו. הצוות כבר קיבל על זה התראה. אתם לא צריכים לעשות כלום, אעדכן כאן.",
            "This step got stuck on our side on the second try too, so I stopped it. The team has already been alerted. There is nothing you need to do; I'll update you here.",
            "Cette étape s'est bloquée chez nous au deuxième essai aussi, je l'ai donc arrêtée. L'équipe est déjà prévenue. Vous n'avez rien à faire, je vous tiens au courant ici.",
            "تعثّرت هذه الخطوة لدينا في المحاولة الثانية أيضًا فأوقفتها. تم تنبيه الفريق. لا يلزمكم فعل شيء، وسأبلغكم هنا.",
            "Этот шаг завис у нас и со второй попытки, поэтому я его остановил. Команда уже уведомлена. Вам ничего делать не нужно, я сообщу здесь."),
        # ran ONCE and stopped (a stop the code decided, or a report that was not written): never "a second try"
        "stopped": _txt(
            "השלב הזה נעצר אצלנו לפני שהסתיים. הצוות כבר קיבל על זה התראה. אתם לא צריכים לעשות כלום, אעדכן כאן.",
            "This step stopped on our side before it finished. The team has already been alerted. There is nothing you need to do; I'll update you here.",
            "Cette étape s'est arrêtée chez nous avant la fin. L'équipe est déjà prévenue. Vous n'avez rien à faire, je vous tiens au courant ici.",
            "توقفت هذه الخطوة لدينا قبل أن تكتمل. تم تنبيه الفريق. لا يلزمكم فعل شيء، وسأبلغكم هنا.",
            "Этот шаг остановился у нас до завершения. Команда уже уведомлена. Вам ничего делать не нужно, я сообщу здесь."),
    }

    def where(e) -> str:
        """file:line function of the frame that raised - for the owner's alert and the stored reason, never a client."""
        try:
            import os
            import traceback
            frame = traceback.extract_tb(e.__traceback__)[-1]
            return f"{os.path.basename(frame.filename)}:{frame.lineno} {frame.name}"
        except Exception:
            return ""
    choose_first = _txt(
        "המחקר מוכן, ועכשיו ההחלטה שלכם: איזה ביטויים (עד 5) נבחר לעבוד ולהימדד עליהם?\n{lines}\n{basis}",
        "The research is ready, and now it's your call: which phrases (up to 5) do we work on and measure?\n{lines}\n{basis}",
        "La recherche est prête ; à vous de choisir : quelles expressions (5 au plus) travaillons-nous et mesurons-nous ?\n{lines}\n{basis}",
        "البحث جاهز، والآن القرار لكم: أي عبارات (حتى 5) نعمل عليها ونقيسها؟\n{lines}\n{basis}",
        "Исследование готово, теперь решаете вы: какие фразы (до 5) продвигаем и измеряем?\n{lines}\n{basis}")
    advanced = _txt("{next}", "{next}", "{next}", "{next}", "{next}")
    strategy_done = _txt(
        "התוכנית מוכנה ✓ זה מה שנעשה, לפי הסדר:\n{steps}\n{estimate}",
        "The plan is ready ✓ This is what we'll do, in order:\n{steps}\n{estimate}",
        "Le plan est prêt ✓ Voici ce que nous ferons, dans l'ordre :\n{steps}\n{estimate}",
        "الخطة جاهزة ✓ هذا ما سنفعله بالترتيب:\n{steps}\n{estimate}",
        "План готов ✓ Вот что мы сделаем, по порядку:\n{steps}\n{estimate}")
    started = _txt(
        "התחלתי לעבור על האתר ועל מה שמחפשים בתחום שלכם. בעוד כמה דקות אחזור לכאן עם רשימה קצרה של ביטויים, והבחירה ביניהם שלכם.",
        "I've started going over the site and what people search for in your field. In a few minutes I'll be back here with a short list of phrases, and the choice between them is yours.",
        "J'ai commencé à passer en revue le site et ce que les gens recherchent dans votre domaine. Dans quelques minutes je reviens ici avec une courte liste d'expressions ; le choix vous appartient.",
        "بدأتُ بمراجعة الموقع وما يبحث عنه الناس في مجالكم. خلال دقائق أعود إلى هنا بقائمة قصيرة من العبارات، والاختيار بينها لكم.",
        "Я начал разбирать сайт и то, что ищут в вашей сфере. Через несколько минут вернусь сюда с коротким списком фраз — выбор между ними за вами.")

    def goals_next(client_id, lang):
        """After the plan is ready the ONE decision left is the goals: code offers the card (never 'write goals')."""
        from core import quarter_goals_actions
        return quarter_goals_actions.offer(client_id, lang)

    def coverage_answer(client_id, lang):
        from core import seo_report
        cover = seo_report.coverage(client_id)
        if not cover["readable"]:
            return {"refuse": _pick(refusals["package_unreadable"], lang)}
        if not cover["covered"]:
            return {"switch_to": "upgrade_to_organic", "switch_params": {}}
        return None

    def prepare_advance(client_id, params, context, rows):
        lang = (context or {}).get("language") or "he"
        blocked = coverage_answer(client_id, lang)
        if blocked:
            return blocked
        value = organic_plan.current(client_id)
        step = organic_plan.stage(value)
        if step == "state":
            waiting = organic_plan.audit_gate(client_id, lang)      # the full audit comes before any phrase or target
            if waiting:
                return {"clarify": waiting}
        if step == "approve":
            return {"clarify": choose_line(value, lang)}
        if step == "ready":
            return {"switch_to": "agree_quarter_goals", "switch_params": {}}      # the plan is ready: the goals card itself
        if rows:
            return {"existing": rows[0]}
        return {"params": {}}

    def choose_line(value, lang):
        research = value.get("research") or {}
        basis = "" if research.get("basis") == "measured" else organic_plan.pick(organic_plan.TEXT["basis_judgment"], lang)
        return (_pick(choose_first, lang).replace("{lines}", organic_plan.candidate_lines(research.get("candidates") or [], lang))
                .replace("{basis}", basis).strip())

    def run_advance(client_id, params, background_tasks, row=None):
        lang = (row or {}).get("language") or "he"
        step, tries = "", 0
        try:
            value = organic_plan.current(client_id)
            while organic_plan.stage(value) in ("state", "keywords"):
                step = organic_plan.stage(value)
                try:
                    value = organic_plan.advance(client_id, lang)
                except organic_plan.PlanError:
                    raise
                except Exception as e:
                    from core import seo_report
                    if isinstance(e, seo_report.ReportError) or tries >= 1 or aa._run_stopped():
                        raise
                    # A step that broke is run ONCE more by us: the client is never asked to type "try again"
                    tries += 1
                    aa._log(f"client {client_id}: organic plan step '{step}' broke ({type(e).__name__}: {str(e)[:200]} @ {where(e)}), "
                            f"running it once more", client_id=client_id)
                    organic_plan.note_failure(client_id, step, f"{type(e).__name__}: {str(e)[:300]}", 1, where(e), final=False)
                    value = organic_plan.current(client_id)
        except organic_plan.PlanError as e:
            said = e.code + (f": {e.detail}" if getattr(e, "detail", "") else "")
            organic_plan.note_failure(client_id, step, said, 1, where(e))
            aa._alert(f"client {client_id}: organic plan step '{step}' stopped ({said}), ran once")
            raise ActionFailed("stopped", e.code)
        except Exception as e:
            from core import seo_report
            if isinstance(e, seo_report.ReportError) and e.code in ("no_site", "package_unreadable"):
                raise ActionFailed(e.code, e.code)
            organic_plan.note_failure(client_id, step, f"{type(e).__name__}: {str(e)[:300]}", tries + 1, where(e))
            aa._alert(f"client {client_id}: organic plan step '{step}' failed after {tries + 1} run(s) "
                      f"({type(e).__name__}: {str(e)[:200]} @ {where(e)})")
            # the client reads what happened: "a second try" only when there was one
            raise ActionFailed("error" if tries else "stopped", f"{type(e).__name__}")
        return {"text": choose_line(value, lang)}

    def v_keywords(value, client_id):
        return organic_plan.check_approval(value, (organic_plan.current(client_id).get("research") or {}).get("candidates") or [])

    def prepare_approve(client_id, params, context, rows):
        lang = (context or {}).get("language") or "he"
        blocked = coverage_answer(client_id, lang)
        if blocked:
            return blocked
        value = organic_plan.current(client_id)
        if not value.get("research"):
            # Never a keyword choice before the research
            return {"switch_to": "advance_organic_plan", "switch_params": {},
                    "notice": organic_plan.next_line(client_id, lang)}
        if rows:
            return {"params": params, "supersedes": rows[0].get("id")}
        return {"params": params}

    def display_approve(client_id, params):
        lang = aa._lang(client_id)
        candidates = (organic_plan.current(client_id).get("research") or {}).get("candidates") or []
        chosen = {organic_plan._norm(k) for k in params.get("keywords") or []}
        rows = [c for c in candidates if organic_plan._norm(c["keyword"]) in chosen]
        research = organic_plan.current(client_id).get("research") or {}
        basis = "" if research.get("basis") == "measured" else organic_plan.pick(organic_plan.TEXT["basis_judgment"], lang)
        return {"lines": organic_plan.candidate_lines(rows, lang), "basis": basis}

    def run_approve(client_id, params, background_tasks, row=None):
        lang = (row or {}).get("language") or "he"
        try:
            organic_plan.approve(client_id, params["keywords"])
            organic_plan.check_backlinks(client_id)
            value = organic_plan.build_strategy(client_id, lang)
        except ValueError as e:
            raise ActionFailed("error", str(e))
        except Exception as e:
            aa._alert(f"client {client_id}: organic strategy failed after the keyword approval "
                      f"({type(e).__name__}: {str(e)[:200]})")
            raise ActionFailed("error", type(e).__name__)
        s = value["strategy"]
        steps = "\n".join(f"{i}. {x['what']} — {x['why']}" for i, x in enumerate(s["steps"], 1))
        estimate = organic_plan.pick(organic_plan.TEXT["estimate_line"], lang) \
            .replace("{i}", f"{s['internal_months']:g}").replace("{c}", f"{s['committed_months']:g}")
        text = _pick(strategy_done, lang).replace("{steps}", steps).replace("{estimate}", estimate)
        nxt = goals_next(client_id, lang)
        out = {"text": "\n".join(t for t in (text, nxt.get("text") or "") if t)}
        if nxt.get("card"):
            out["next_card"] = nxt["card"]
        return out

    slow_eta = _txt("השלב הזה לוקח בדרך כלל כמה דקות.", "This step usually takes a few minutes.",
                    "Cette étape prend en général quelques minutes.", "تستغرق هذه الخطوة عادةً بضع دقائق.",
                    "Этот шаг обычно занимает несколько минут.")
    return {
        "advance_organic_plan": {
            "approver": "client", "client_requestable": True, "internal_only": False, "kind": "execute",
            "needs_row": True,
            "started": started,
            "does": "ORGANIC PLAN, step by step (organic_plan.stage): runs the next automatic steps — the site's state "
                    "report (what it shows today, who the competitors are), then the professional keyword research "
                    "(the client's own phrases + Google's related searches + competitor terms, each with intent, volume "
                    "and competition) — and stops at the client's choice. Propose it when the client wants organic "
                    "growth / to be found on Google and organic_plan.stage is state or keywords. NEVER propose a keyword "
                    "in your own words before this research ran.",
            "params": {},
            "available": lambda state, client: True,
            "prepare": prepare_advance,
            "validate_stored": lambda client_id, params: {},
            "run": run_advance,
            "follow_up": {"no_site": "connect_website"},
            "slow": {"minutes": 8, "eta": slow_eta},
            "title": _txt("תוכנית אורגנית: דוח מצב ומחקר ביטויים", "Organic plan: state report and keyword research",
                          "Plan organique : état des lieux et recherche de mots-clés", "الخطة العضوية: تقرير الحالة وبحث الكلمات",
                          "Органический план: отчёт о состоянии и подбор фраз"),
            "what": _txt(
                "אני בודק מה האתר מראה היום ומי המתחרים, ואז עושה מחקר ביטויים: הביטויים שלכם, החיפושים הקשורים בגוגל ומה שהמתחרים מכוונים אליו. בסוף תבחרו סט קטן, ורק עליו נעבוד ונמדוד.",
                "I'm checking what the site shows today and who the competitors are, then researching phrases: yours, Google's related searches and what competitors target. At the end you choose a small set, and only that set is worked on and measured.",
                "Je regarde ce que montre le site aujourd'hui et qui sont les concurrents, puis je fais la recherche d'expressions : les vôtres, les recherches associées de Google et ce que visent les concurrents. À la fin vous choisissez un petit ensemble, le seul travaillé et mesuré.",
                "أفحص ما يُظهره الموقع اليوم ومن المنافسون، ثم أجري بحث العبارات: عباراتكم، وعمليات البحث المرتبطة في Google وما يستهدفه المنافسون. في النهاية تختارون مجموعة صغيرة نعمل عليها ونقيسها وحدها.",
                "Я проверяю, что показывает сайт сегодня и кто конкуренты, затем подбираю фразы: ваши, связанные запросы Google и то, на что нацелены конкуренты. В конце вы выберете небольшой набор — только его продвигаем и измеряем."),
            "done": advanced,
            "done_message": lambda result, lang: result.get("text") or organic_plan.pick(organic_plan.TEXT["next_approve"], lang),
            "refusals": refusals,
        },
        "approve_organic_keywords": {
            "approver": "client", "client_requestable": True, "internal_only": False, "kind": "execute",
            "needs_row": True,
            "does": "The client's CHOICE of the organic keywords: 1-5 phrases taken ONLY from organic_plan.candidates "
                    "(the research). Only these are measured and worked on, and the goals and the management-fee "
                    "commitment are measured on them. Propose it with exactly the phrases the client picked. The same "
                    "click runs the backlink check and writes the strategy with its time estimate.",
            "params": {"keywords": {"required": True, "validate": v_keywords,
                                    "hint": "comma-separated, 1-5 phrases copied exactly from organic_plan.candidates"}},
            "available": lambda state, client: True,
            "prepare": prepare_approve,
            "validate_stored": lambda client_id, params: {"keywords": v_keywords((params or {}).get("keywords"), client_id)},
            "display": display_approve,
            "run": run_approve,
            "slow": {"minutes": 6, "eta": slow_eta},
            "button": _txt("אלה הביטויים שלנו", "These are our phrases", "Ce sont nos expressions", "هذه عباراتنا",
                           "Это наши фразы"),
            "title": _txt("הביטויים שנעבוד עליהם", "The phrases we'll work on", "Les expressions que nous travaillerons",
                          "العبارات التي سنعمل عليها", "Фразы, которые продвигаем"),
            "what": _txt(
                "אלה הביטויים שבחרתם לעבוד ולהימדד עליהם:\n{lines}\n{basis}\nרק עליהם נמדוד את ההתקדמות ואת היעדים. אחרי האישור אבדוק את הקישורים שלכם ושל המתחרים ואכתוב אסטרטגיה עם הערכת זמן.",
                "These are the phrases you chose to work on and be measured on:\n{lines}\n{basis}\nOnly these are used to measure progress and the goals. After you approve, I'll check your links and the competitors' and write a strategy with a time estimate.",
                "Voici les expressions choisies pour être travaillées et mesurées :\n{lines}\n{basis}\nSeules celles-ci servent à mesurer les progrès et les objectifs. Après validation, j'analyse vos liens et ceux des concurrents et j'écris une stratégie avec une estimation de durée.",
                "هذه العبارات التي اخترتم العمل عليها وقياسها:\n{lines}\n{basis}\nعليها فقط نقيس التقدم والأهداف. بعد الموافقة سأفحص روابطكم وروابط المنافسين وأكتب استراتيجية مع تقدير زمني.",
                "Вот фразы, которые вы выбрали для продвижения и измерения:\n{lines}\n{basis}\nТолько по ним измеряем прогресс и цели. После одобрения я проверю ваши ссылки и ссылки конкурентов и напишу стратегию с оценкой сроков."),
            "done": advanced,
            "done_message": lambda result, lang: result.get("text") or organic_plan.pick(organic_plan.TEXT["ready"], lang),
            "then": "agree_quarter_goals",
            "refusals": refusals,
        },
    }
