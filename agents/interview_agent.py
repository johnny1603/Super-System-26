"""The deep characterization ("איפיון עמוק") - the manager's first real conversation with a client.

## What it is now (rebuilt 2026-12-06, after the owner ran it as client 27)

It happens AFTER the client paid, and it is inside what he bought. Three rules shape it:

1. WE LOOK BEFORE WE ASK. Before the manager asks anything, the system reads what it already has access to
   (core/prescan: the store and its products, the site and its pages, the Search Console queries, the Analytics
   traffic, the advertising spend, the connections, and a web search of the market). The manager OPENS with a
   few human sentences of what he found. Every number in that opening must stand in the scan
   (`prescan.unsupported_numbers`) or the opening is replaced by a fixed one.
2. HE ASKS ONLY WHAT NO TOOL CAN TELL HIM, one short question at a time: who buys, where they ship or serve, what
   makes them different, how they place their prices, the marketing budget, the margin, one practical limit.
   WHAT TO ASK IS DECIDED IN CODE (`open_questions`), from what is on file: the sales chat (imported once,
   `import_sales_chat`), what was already captured, the recorded figures. A thing on file is never asked again.
3. IT ENDS ON CONTENT, NOT ON A COUNT. The characterization is complete when `open_questions` is empty - never
   because a number of turns passed (MAX_TURNS is only how much of the thread the model is shown). A client who
   asks to stop is paused, not marked characterized.

## Whose words a field holds (the owner's condition)

  stated      the OWNER'S OWN WORDS, standing in his own message (`owner_words`).
  confirmed   OUR finding, which the owner CONFIRMED in the conversation: the sentence stands, verbatim, in the
              manager's previous message, and the client's message agreed to it (`confirmed_words`).
  sales_chat  his own answer to the same question before he bought.
A finding the client has not confirmed is NEVER stored and never treated as his words. An owner-stated field
always wins over a confirmed one (`captured_facts`).

## One confirmation only

A figure or a constraint the client states (budget, margin, lead time...) is recorded from his own message
(`store_inputs`: a number must stand in what he wrote). No card per answer. The ONE approval is the goals card at
the end (core/quarter_goals_actions.offer, offered by code) - and, later, the brief he approves.

## What happens when it ends

Code takes the next step itself and says what happened (`_what_happens_next`): the organic research STARTS (an
in-package run, core/agent_actions.IN_PACKAGE - no approval), or the goals card is offered. The client is never
told to write a word to continue.

## Where the answers go

Captured facts land in `client_activity` (no new table) and are read back through `core/client_knowledge.py` and
`core/competitor_research.py`. The conversation's own small state (what was opened, what was declined, the
sales-chat import) is ONE app_settings row, `characterization:<client_id>`, cleared by a characterization reset
(core/intake_reset).

## The gate

`connection_nudge()` is the first-login message while integrations are missing; `start_or_continue()` opens only
once every required connection of the PURCHASED package is live (`readiness`). It blocks only the OPENING turn.
The opening is written ONCE: a dashboard that loads again finds it in the thread and adds nothing.
"""
from core import vendor_names
import json
import os
from datetime import datetime, timezone

from core import manager_identity
from core import model_routing
from core.agent_base import agent_alert, log_step, timed_step
from core.claude_json import (CHAT_TURN_EFFORT, CHAT_TURN_MAX_TOKENS, CHAT_TURN_MODEL, ClaudeJSONError,
                               cached_system, safe_claude_json_call)

AGENT_NAME = "interview_agent"

# How much of the thread the model is shown. NOT a limit on the conversation: the characterization ends when
# nothing is left to ask (`open_questions`), never because this many turns passed.
MAX_TURNS = 30                                   # how much of the thread the model is shown; the length is NOT capped

CAPTURE_ACTION = "client_facts_captured"
# THE CHARACTERIZATION (the owner, 2026-12-05): what the organic research of a business needs from its owner. Each is
# stored as a field holding THE OWNER'S OWN WORDS - or a finding of ours that the owner confirmed (BASES). The sixth
# item, the competitors they named, is `competitors`.
BUSINESS_FIELDS = ("what_is_sold", "to_whom", "area_served", "price_range", "different")
# A BUSINESS CONSULTANT'S CONVERSATION (the owner, 2026-12-07): the business and not the website, its past, its assets,
# and the owner's own part. Each is kept as the OWNER'S WORDS, exactly like the five above. `reviews` holds what HE
# said about what we read - the reviews themselves are never stored (core/google_reviews).
CONSULT_FIELDS = ("site_role", "strong_weak", "past_advertising", "reviews", "logo", "media", "social", "social_goal",
                  "involvement")
FIELDS = BUSINESS_FIELDS + CONSULT_FIELDS
# WORK THAT STARTS AT THE OPENING (the owner, 2026-12-07): inside the package and nothing paid outside. The paid SEO
# audit is NOT here - it stays on the owner's trigger. Nothing here ever shows the client a card.
OPENING_WORK = {"keyword_research": "advance_organic_plan"}
PULSE_TURNS = (6, 12)                            # the client's turns after which the manager checks the pulse, in a sentence
STATED, CONFIRMED, SALES_CHAT = "stated_by_owner", "confirmed_by_owner", "sales_chat"
BASES = (STATED, SALES_CHAT, CONFIRMED)          # strongest first: what the owner said beats what he only confirmed
INTERVIEW_DONE_ACTION = "first_login_interview_completed"
NUDGE_ACTION = "connection_nudge_sent"
STATE_PREFIX = "characterization:"               # app_settings: this conversation's own small state
# The figures a goal needs, asked here in talk and recorded from the client's own message (core/target_inputs)
INPUT_NUMBERS = ("budget_ils", "margin_pct", "order_value_ils", "close_rate_pct")
INPUT_TEXTS = ("sells", "lead_time", "capacity", "seasonality")
# What is asked, in this order, when it is not on file: the business first (is the site the business at all), then
# its strengths, its past, its assets and the owner's part, and only then money (core/target_inputs' questions).
QUESTION_ORDER = ("site_role", "what_is_sold", "to_whom", "area_served", "strong_weak", "different", "past_advertising",
                  "reviews", "logo", "media", "social", "social_goal", "involvement", "price_range", "budget", "margin",
                  "constraints", "contact_channels", "never_say")
MAX_ASKS = 2                                     # a question that got no usable answer twice is let go, never a third time
# IT IS A CONVERSATION OR IT DID NOT HAPPEN (2026-12-06, client 27: the task vanished at the click and nothing was
# said). When everything is already on file - the sales chat, the brief, recorded figures - the list of open questions
# is empty at the OPENING, and the old code marked the client characterized on that turn, before he said a word. Now
# the conversation cannot end before the client has answered at least once: with nothing left to ask, the manager says
# the picture he holds and asks if it is right. Never part of QUESTION_ORDER; never stored as a field.
PICTURE = "picture"

_db_instance = None


# A first-login dead end is worse than an imperfect reply — in the client's language. It asks for nothing.
_FIRST_LOGIN_FALLBACK = {
    "he": "אני כאן 🙂 משהו נתקע אצלי לרגע בצד הטכני. כתבו לי שוב בעוד דקה ונמשיך מאיפה שעצרנו.",
    "en": "I'm here 🙂 Something on my side got stuck for a moment. Write to me again in a minute and we'll pick up where we stopped.",
    "fr": "Je suis là 🙂 Quelque chose s'est bloqué un instant de mon côté. Réécrivez-moi dans une minute et nous reprenons où nous en étions.",
    "ar": "أنا هنا 🙂 تعطّل شيء لديّ للحظة. اكتبوا لي مجددًا بعد دقيقة ونكمل من حيث توقفنا.",
    "ru": "Я здесь 🙂 У меня на минуту что-то зависло. Напишите мне ещё раз через минуту — продолжим с того же места.",
}


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


# What the client reads when CODE has to ask in the manager's place (his own turn failed, or said a number that
# was never read). `found` = the same question when the scan holds something to lead with.
QUESTIONS = {
    "what_is_sold": _five("ספרו לי במשפט או שניים: מה בדיוק אתם מוכרים?", "Tell me in a sentence or two: what exactly do you sell?",
                          "Dites-moi en une phrase ou deux : que vendez-vous exactement ?", "أخبروني بجملة أو جملتين: ماذا تبيعون بالضبط؟",
                          "Расскажите в одном-двух предложениях: что именно вы продаёте?"),
    "to_whom": _five("מי קונה מכם בדרך כלל? תארו לי את הלקוח הטיפוסי.", "Who usually buys from you? Describe your typical customer.",
                     "Qui achète chez vous d'habitude ? Décrivez-moi votre client type.", "من يشتري منكم عادةً؟ صِفوا لي زبونكم المعتاد.",
                     "Кто обычно у вас покупает? Опишите типичного клиента."),
    "area_served": _five("עברתי על האתר, ודבר אחד לא מצאתי שם: לאן אתם שולחים או נותנים שירות?",
                         "I went over the site, and one thing I didn't find there: where do you ship or serve?",
                         "J'ai parcouru le site, et il y a une chose que je n'y ai pas trouvée : où livrez-vous ou intervenez-vous ?",
                         "راجعت الموقع، وهناك شيء واحد لم أجده: إلى أين ترسلون أو أين تقدّمون الخدمة؟",
                         "Я прошёлся по сайту и одного там не нашёл: куда вы доставляете или где работаете?"),
    "different": _five("מה גורם ללקוח לבחור דווקא בכם ולא במתחרה?", "What makes a customer choose you and not a competitor?",
                       "Qu'est-ce qui fait qu'un client vous choisit, vous, plutôt qu'un concurrent ?",
                       "ما الذي يجعل الزبون يختاركم أنتم لا منافسًا؟", "Что заставляет клиента выбрать именно вас, а не конкурента?"),
    "price_range": _five("איך אתם ממקמים את עצמכם במחיר: זולים, באמצע או פרימיום?",
                         "How do you place yourselves on price: budget, mid-range or premium?",
                         "Comment vous situez-vous en prix : accessible, milieu de gamme ou premium ?",
                         "كيف تضعون أنفسكم سعريًا: اقتصادي، متوسط أم فاخر؟",
                         "Как вы позиционируете себя по цене: недорого, средний сегмент или премиум?"),
    "contact_channels": _five("איך לקוחות מגיעים אליכם בדרך כלל: קנייה באתר, וואטסאפ, טלפון או טופס?",
                              "How do customers usually reach you: a purchase on the site, WhatsApp, a phone call or a form?",
                              "Comment vos clients vous contactent-ils en général : achat sur le site, WhatsApp, téléphone ou formulaire ?",
                              "كيف يصل إليكم الزبائن عادةً: شراء من الموقع، واتساب، هاتف أم نموذج؟",
                              "Как клиенты обычно приходят к вам: покупка на сайте, WhatsApp, звонок или форма?"),
    "never_say": _five("ושאלה אחרונה: יש משהו שאסור לנו להגיד עליכם?", "And one last question: is there anything we must never say about you?",
                       "Et une dernière question : y a-t-il quelque chose que nous ne devons jamais dire à votre sujet ?",
                       "وسؤال أخير: هل هناك ما لا يجوز أن نقوله عنكم؟", "И последний вопрос: есть ли что-то, чего нам нельзя о вас говорить?"),
    # ── the consultant's questions (CONSULT_FIELDS): the business, its past, its assets, the owner's part ──
    "site_role": _five("לפני הכול: האתר אצלכם הוא מקום שמוכרים בו ממש, או יותר כרטיס ביקור והמכירות קורות במקום אחר?",
                       "First things first: is your site a place where sales actually happen, or more of a visiting card while the selling happens elsewhere?",
                       "Avant tout : votre site est-il un endroit où l'on achète vraiment, ou plutôt une carte de visite alors que les ventes se font ailleurs ?",
                       "قبل كل شيء: هل موقعكم مكان تتم فيه المبيعات فعلًا، أم هو أقرب إلى بطاقة تعريف والبيع يحدث في مكان آخر؟",
                       "Сначала главное: ваш сайт — это место, где реально продают, или скорее визитка, а продажи идут в другом месте?"),
    "strong_weak": _five("במבט שלכם מבפנים: איפה העסק הכי חזק היום, ואיפה הוא חלש?",
                         "From the inside: where is the business strongest today, and where is it weak?",
                         "Vu de l'intérieur : où l'entreprise est-elle la plus forte aujourd'hui, et où est-elle faible ?",
                         "من الداخل: أين النشاط أقوى ما يكون اليوم، وأين هو ضعيف؟",
                         "Изнутри: где бизнес сегодня сильнее всего, а где слаб?"),
    "past_advertising": _five("פרסמתם פעם בתשלום, בגוגל או ברשתות, ואיך זה נגמר?",
                              "Have you ever paid for advertising, on Google or on social networks, and how did it end?",
                              "Avez-vous déjà payé pour de la publicité, sur Google ou sur les réseaux, et comment cela s'est-il terminé ?",
                              "هل دفعتم يومًا مقابل إعلانات، على جوجل أو على الشبكات الاجتماعية، وكيف انتهى ذلك؟",
                              "Вы когда-нибудь платили за рекламу — в Google или в соцсетях — и чем это закончилось?"),
    # CODE's words for the reviews never ask how the reviews are: only what lets us look ourselves
    "reviews": _five("דבר קטן שאני צריך כדי לבדוק בעצמי: איך העסק נקרא בגוגל מפות?",
                     "One small thing I need so I can check for myself: what is the business called on Google Maps?",
                     "Une petite chose dont j'ai besoin pour vérifier moi-même : comment l'entreprise s'appelle-t-elle sur Google Maps ?",
                     "شيء صغير أحتاجه لأتحقق بنفسي: ما اسم النشاط على خرائط جوجل؟",
                     "Одна мелочь, чтобы я мог проверить сам: как бизнес называется в Google Картах?"),
    "logo": _five("יש לעסק לוגו שאתם שלמים איתו, או שזה משהו שכדאי לחדש?",
                  "Does the business have a logo you are happy with, or is it something worth renewing?",
                  "L'entreprise a-t-elle un logo dont vous êtes satisfaits, ou est-ce quelque chose à renouveler ?",
                  "هل للنشاط شعار أنتم راضون عنه، أم أنه شيء يستحق التجديد؟",
                  "У бизнеса есть логотип, которым вы довольны, или его стоит обновить?"),
    "media": _five("איזה חומר צילום ווידאו יש לכם היום, ואם חסר: נוח לכם שניצור אותו ב-AI או שתעדיפו לספק בעצמכם?",
                   "What photos and video do you have today, and where something is missing: are you comfortable with us creating it with AI, or would you rather supply it yourselves?",
                   "Quelles photos et vidéos avez-vous aujourd'hui, et s'il en manque : êtes-vous d'accord pour que nous les créions par IA, ou préférez-vous les fournir vous-mêmes ?",
                   "ما الصور والفيديوهات المتوفرة لديكم اليوم، وإن كان هناك نقص: هل يناسبكم أن ننشئها بالذكاء الاصطناعي أم تفضّلون توفيرها بأنفسكم؟",
                   "Какие фото и видео у вас есть сегодня, и если чего-то не хватает: вам удобно, чтобы мы создали это с помощью ИИ, или вы предпочтёте предоставить сами?"),
    "social": _five("כמה פניות מגיעות אליכם היום מאינסטגרם ומפייסבוק בחודש רגיל?",
                    "How many enquiries reach you today from Instagram and Facebook in a normal month?",
                    "Combien de demandes recevez-vous aujourd'hui d'Instagram et de Facebook lors d'un mois normal ?",
                    "كم استفسارًا يصلكم اليوم من إنستغرام وفيسبوك في شهر عادي؟",
                    "Сколько обращений приходит к вам сегодня из Instagram и Facebook в обычный месяц?"),
    "social_goal": _five("ואם מסתכלים שלושה חודשים קדימה: הייתם רוצים להכפיל את מספר הפניות האלה, או יותר?",
                         "And looking three months ahead: would you want to double that number of enquiries, or more?",
                         "Et à trois mois : aimeriez-vous doubler ce nombre de demandes, voire plus ?",
                         "وإذا نظرنا ثلاثة أشهر إلى الأمام: هل تودّون مضاعفة عدد هذه الاستفسارات أو أكثر؟",
                         "А если смотреть на три месяца вперёд: вы хотели бы удвоить число таких обращений или больше?"),
    "involvement": _five("כמה תרצו להיות מעורבים בשוטף, וכמה אתם מוכנים לעשות בעצמכם כשיש משימה שרק אתם יכולים לבצע?",
                         "How involved do you want to be day to day, and how much are you willing to do yourselves when a task comes up that only you can carry out?",
                         "À quel point voulez-vous être impliqués au quotidien, et que seriez-vous prêts à faire vous-mêmes quand une tâche ne peut être réalisée que par vous ?",
                         "إلى أي حد تريدون أن تكونوا مشاركين في العمل اليومي، وكم أنتم مستعدون للقيام به بأنفسكم عندما تظهر مهمة لا يستطيع تنفيذها غيركم؟",
                         "Насколько вы хотите участвовать в текущей работе и сколько готовы делать сами, когда появляется задача, которую можете выполнить только вы?"),
    PICTURE: _five("ממה שכבר סיפרתם לנו יש לי תמונה טובה של העסק. לפני שמתחילים לעבוד: מה הדבר הכי חשוב שכדאי שאדע עליו, או שהשתנה מאז שדיברנו?",
                   "From what you already told us I have a good picture of the business. Before the work starts: what is the most important thing I should know, or that has changed since we spoke?",
                   "Avec ce que vous nous avez déjà dit, j'ai une bonne image de l'entreprise. Avant de commencer : quelle est la chose la plus importante que je dois savoir, ou qui a changé depuis notre échange ?",
                   "مما أخبرتمونا به لديّ صورة جيدة عن النشاط. قبل أن نبدأ العمل: ما أهم شيء ينبغي أن أعرفه، أو ما الذي تغيّر منذ حديثنا؟",
                   "По тому, что вы уже рассказали, у меня хорошее представление о бизнесе. Прежде чем начать: что самое важное мне стоит знать или что изменилось с нашего разговора?"),
}
RESUME = _five("ממשיכים מאיפה שעצרנו.", "Let's pick up where we stopped.", "Reprenons là où nous nous étions arrêtés.",
               "نكمل من حيث توقفنا.", "Продолжим с того места, где остановились.")
# What the manager is told each question is about (never shown to a client)
ASK_ABOUT = {
    "what_is_sold": "what exactly they sell. When `found` shows it (products, categories, the homepage), do NOT ask it open: say in "
                    "one sentence what you saw they sell and ask if you got it right",
    "to_whom": "who buys from them: the typical customer, in their words",
    "area_served": "where they ship or serve ('the whole country' is a full answer)",
    "different": "why a customer picks them over a competitor",
    "price_range": "how they place themselves on price (budget / mid-range / premium). When `found` holds the price range of "
                   "their products, say that range as what you saw and ask where they place themselves",
    "budget": "the monthly amount they can put into marketing (advertising money, not our fee). A rough number is enough",
    "margin": "roughly what share of a sale is left to them after costs (a percentage; 'about a third' is an answer)",
    "constraints": "ONE practical limit: how long an order takes to deliver, how many they can handle, or their strong and weak months",
    "contact_channels": "how customers usually reach them: buying on the site, WhatsApp, a phone call or a form",
    "never_say": "whether there is anything we must never say about them (a competitor's phrase, a word that lands badly in their "
                 "field, something that went wrong once) - not style preferences. Ask it in these words: \"יש משהו שאסור לנו להגיד עליכם?\"",
    "site_role": "whether the site is where sales actually happen, or a visiting card while the selling happens elsewhere (a shop, "
                 "the phone, WhatsApp, the field). Ask it as understanding the BUSINESS. When `found.store` shows orders, say you "
                 "saw sales on the site and ask how much of the business that is",
    "strong_weak": "where HE thinks the business is strong today and where it is weak. One question holding both sides",
    "past_advertising": "nothing paid is running now as far as we read. Ask whether they advertised in the past and how it ended. If "
                        "it ended badly (money burned, an agency or a campaign manager that disappointed) that is the pain: stay "
                        "with it for a sentence, say plainly that with us he sees every shekel and every result himself, and never "
                        "attack whoever it was",
    "logo": "the logo, as part of understanding the business - never a pitch. `found.brand.logo_on_file` true = say you saw there is "
            "one and ask whether they are happy with it; otherwise ask whether there is one and whether they are happy with it. Only "
            "if he says there is none, or that he is not happy: one sentence that we can design one and he approves the final one. "
            "No price, no offer",
    "media": "what photos and video they have today and what they lack, and whether they are willing to invest in creating media "
             "with AI. If he says no to AI: say plainly and without pressure that the material then comes from him, and that we "
             "improve and adapt it before it goes to social and to the campaigns",
    "social": "their social presence WITHOUT data of ours: we cannot read their social accounts yet, so never state a number of "
              "theirs he did not give. Ask how many enquiries a normal month brings from Instagram and Facebook; he may add "
              "followers and whether anything paid runs there",
    "social_goal": "whatever number he gave, flow with it: react for real, then ask whether he would want to double that or more "
                   "over the next three months. It is a question about what HE wants - never a promise, never a forecast, never "
                   "'we will'",
    "involvement": "how involved he wants to be and how much he is willing to do himself. Tell him now, in one sentence, that some "
                   "things only he can do and we will hand them to him as small tasks - printing business cards, branded clothing "
                   "for the staff, things in the physical world that help bring customers in - then ask how much of that he wants "
                   "on his plate",
    PICTURE: "everything we need is already on file, so ask for NOTHING that is on file. Say in two or three short sentences the "
             "picture you hold of the business (what they sell, to whom, what sets them apart - only from `on_file` and `found`), "
             "then ask ONE question: did you get it right, and is there anything important you should know before the work starts",
}
# The reviews item says what WE read (core/google_reviews); which of the two depends on whether the place was found
ASK_REVIEWS_READ = ("DO NOT ASK how their reviews are - you read them: `google_reviews`. Say what you saw on Google Maps in two "
                    "sentences: the rating and how many rated, and what the latest reviews say - strong, or complaints he has to "
                    "deal with (name the theme, never a reviewer). When `google_reviews.google_summary` is empty, say that this is "
                    "your own reading of the latest few. Then ONE question: does that match how he sees it from the inside")
ASK_REVIEWS_NOT_FOUND = ("you looked for the business on Google Maps under its name and did not find a profile that names their "
                         "site. Say that in one sentence and ask ONE thing: what the business is called there, or whether it has "
                         "no profile. Do not ask how the reviews are")
# WHAT THE HISTORY KEEPS OF A TURN THAT SPOKE OF THE REVIEWS. The client reads the manager's full sentence on the
# screen, in the moment. The conversation's stored record keeps none of the reviews' content - the line below stands
# in its place. The terms, read 2026-12-07 (cloud.google.com/maps-platform/terms §3.2.3(b), and the Service Specific
# Terms §3 and §15.3): "Customer will not cache Google Maps Content except as expressly permitted"; what is permitted
# for Places is the place id, and latitude/longitude for 30 days. "Google Maps Content" is "any content provided
# through the Services", so the rating and the number of raters are inside it and nothing permits keeping them.
# DECIDED BY THE OWNER, 2026-12-07, after the terms were read: the rating and the number of raters are NOT kept either.
# REVIEWS_RATING_IN_HISTORY stays False. Do not turn it on without a new decision of his.
REVIEWS_RATING_IN_HISTORY = False
REVIEWS_KEPT = _five("עברתי על הביקורות שלכם בגוגל מפות ואמרתי לכם מה ראיתי שם.",
                     "I went over your reviews on Google Maps and told you what I saw there.",
                     "J'ai parcouru vos avis sur Google Maps et je vous ai dit ce que j'y ai vu.",
                     "راجعت تقييماتكم على خرائط جوجل وأخبرتكم بما رأيته هناك.",
                     "Я просмотрел ваши отзывы в Google Картах и сказал, что там увидел.")
REVIEWS_KEPT_RATING = _five("בגוגל מפות ראיתי דירוג {rating} מתוך {count} מדרגים, ואמרתי לכם מה עולה מהביקורות.",
                            "On Google Maps I saw a rating of {rating} from {count} raters, and told you what the reviews show.",
                            "Sur Google Maps j'ai vu une note de {rating} sur {count} avis, et je vous ai dit ce qui en ressort.",
                            "على خرائط جوجل رأيت تقييم {rating} من {count} مقيّمين، وأخبرتكم بما يظهر من التقييمات.",
                            "В Google Картах я увидел рейтинг {rating} по {count} оценкам и сказал, что видно из отзывов.")
OPENING_LEAD = _five("עברתי על האתר והנתונים שלכם לפני שפניתי אליכם, כדי לא לשאול מה שכבר אפשר לראות.",
                     "I went over your site and your data before coming to you, so I wouldn't ask what can already be seen.",
                     "J'ai parcouru votre site et vos données avant de vous écrire, pour ne pas demander ce qui se voit déjà.",
                     "راجعت موقعكم وبياناتكم قبل أن أتوجه إليكم، كي لا أسأل عمّا يمكن رؤيته أصلًا.",
                     "Я прошёлся по вашему сайту и данным, прежде чем писать, чтобы не спрашивать то, что и так видно.")
OPENING_PLAIN = _five("נעים מאוד 🙂 אני רוצה להכיר את העסק שלכם כמו שצריך, בכמה שאלות קצרות.",
                      "Good to meet you 🙂 I want to get to know your business properly, with a few short questions.",
                      "Enchanté 🙂 Je veux connaître votre entreprise comme il faut, en quelques questions courtes.",
                      "تشرفت 🙂 أريد أن أتعرّف على نشاطكم كما يجب، ببضعة أسئلة قصيرة.",
                      "Рад знакомству 🙂 Хочу как следует узнать ваш бизнес — несколько коротких вопросов.")
CLOSING = _five("יש לי את מה שהייתי צריך מכם. תודה, זה היה קצר ולעניין.", "I have what I needed from you. Thank you, that was short and to the point.",
                "J'ai ce qu'il me fallait. Merci, c'était court et précis.", "لديّ الآن ما كنت أحتاجه منكم. شكرًا، كان ذلك قصيرًا وفي الصميم.",
                "У меня есть всё, что было нужно. Спасибо, коротко и по делу.")
PAUSED = _five("אין בעיה, עוצרים כאן. מה שסיפרתם נשמר, ונמשיך מאותה נקודה כשיהיה לכם נוח.",
               "No problem, we stop here. What you told me is kept, and we continue from the same point whenever it suits you.",
               "Aucun souci, on s'arrête là. Ce que vous m'avez dit est conservé, et nous reprendrons au même point quand vous voudrez.",
               "لا مشكلة، نتوقف هنا. ما أخبرتموني به محفوظ، ونكمل من النقطة نفسها متى ناسبكم.",
               "Без проблем, остановимся здесь. Всё, что вы рассказали, сохранено — продолжим с того же места, когда вам будет удобно.")


def _db():
    global _db_instance
    if _db_instance is None:
        from supabase import create_client
        _db_instance = create_client(os.environ["SUPABASE_URL"],
                                     os.environ["SUPABASE_SERVICE_KEY"])
    return _db_instance


def _log_activity(client_id: int, action_type: str, details: dict, result: dict = None):
    from agents.client_agent import log_activity
    log_activity(client_id, AGENT_NAME, action_type, details, result or {})


# ─── State ────────────────────────────────────────────────────────────────────

def is_completed(client_id: int) -> bool:
    rows = (_db().table("client_activity").select("id")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", INTERVIEW_DONE_ACTION).limit(1).execute().data or [])
    return bool(rows)


def captured_facts(client_id: int) -> dict:
    """Everything gathered so far. Read by core/competitor_research.py and core/client_knowledge.py.
    A field is {"words", "at", "basis"}. Newest wins among rows of the same basis, and a STRONGER basis always
    wins: what the owner stated himself is never replaced by a finding he only confirmed (BASES)."""
    rows = (_db().table("client_activity").select("details,created_at")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", CAPTURE_ACTION)
            .order("created_at", desc=True).limit(60).execute().data or [])
    facts = {"competitors": [], "notes": {}, "fields": {}}
    seen = set()
    for row in rows:  # newest first
        details = row.get("details") or {}
        for competitor in (details.get("competitors") or []):
            key = (competitor.get("name", "") or competitor.get("url", "")).strip().lower()
            if key and key not in seen:
                seen.add(key)
                facts["competitors"].append(competitor)
        for key, value in (details.get("notes") or {}).items():
            facts["notes"].setdefault(key, value)
        bases = details.get("basis") if isinstance(details.get("basis"), dict) else {}
        for key, words in (details.get("fields") or {}).items():
            if key not in FIELDS or not words:
                continue
            basis = bases.get(key) if bases.get(key) in BASES else STATED
            held = facts["fields"].get(key)
            if held is None or BASES.index(basis) < BASES.index(held["basis"]):
                facts["fields"][key] = {"words": words, "at": details.get("at") or row.get("created_at") or "", "basis": basis}
    return facts


def _setting_read(key: str):
    rows = _db().table("app_settings").select("value").eq("key", key).limit(1).execute().data or []
    return rows[0].get("value") if rows else None


def _setting_write(key: str, value: dict):
    _db().table("app_settings").upsert({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
                                       on_conflict="key").execute()


def state(client_id: int) -> dict:
    """This conversation's own small state: {"opened_at", "asks": {key: n}, "let_go": [...], "paused",
    "sales_chat_imported"}. {} when none or unreadable. Never raises."""
    try:
        value = _setting_read(f"{STATE_PREFIX}{int(client_id)}")
        return value if isinstance(value, dict) else {}
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the conversation's state was not read ({type(e).__name__})")
        return {}


def _save_state(client_id: int, value: dict):
    try:
        _setting_write(f"{STATE_PREFIX}{int(client_id)}", value)
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the conversation's state was not stored ({type(e).__name__})")


def _transcript(client_id: int) -> list:
    """The interview's own turns. Uses the SAME communications channel the
    concierge chat uses ('dashboard_chat'), because this conversation IS the
    start of that relationship — a separate channel would make the client's
    first exchange vanish from their chat history the moment it ended."""
    from agents.client_agent import get_communications
    # channel filter is done by the query, and the text column is `content`
    # (client_communications) — not `message`.
    rows = get_communications(client_id, limit=MAX_TURNS * 2, channel="dashboard_chat") or []
    # A characterisation run again (core/intake_reset) reads only what was said SINCE the reset:
    # the earlier run's talk is not this conversation.
    since = _reset_since(client_id)
    if since:
        rows = [row for row in rows if str(row.get("created_at") or "") >= since]
    turns = [{"role": "assistant" if row.get("direction") == "outbound" else "user",
              "text": (row.get("content") or "")[:1500]}
             for row in reversed(rows)]
    return turns[-(MAX_TURNS * 2):]


def _reset_since(client_id: int) -> str:
    try:
        from core import intake_reset
        return intake_reset.since(client_id)
    except Exception:
        return ""


def _brief_is_settled(client_id: int) -> bool:
    """True when the brand brief already holds the client's answer or was
    approved by the manager: the interview then PROPOSES, it never writes."""
    from core import brand_brief, brand_voice
    if brand_voice.read(client_id)["text"]:
        return True
    return (brand_brief.current(client_id) or {}).get("status") == "approved"


# ─── Doors (each one is replaced in the tests) ───────────────────────────────

def _inputs_state(client_id: int) -> dict:
    from core import target_inputs
    return target_inputs.state(client_id)


def _scan_now(client_id: int) -> dict:
    """The pre-scan the manager opens from: the stored one while fresh, else a quick read now. The full scan
    (with the web search of the market) is started behind the page for the turns that follow."""
    from core import prescan
    scan = prescan.get(client_id)
    prescan.start(client_id)
    return scan


def _scan_stored(client_id: int) -> dict:
    from core import prescan
    return prescan.stored(client_id)


def _knowledge(client_id: int) -> dict:
    from core import client_knowledge
    return (client_knowledge.profile(client_id) or {}).get("business") or {}


def _sales_answers(client_id: int) -> dict:
    from core import target_inputs
    return target_inputs._sales_answers(client_id)


def _conversion_known(client_id: int) -> bool:
    from core import conversion_types
    return bool(conversion_types.get(client_id).get("confirmed"))


# ─── What is still open: decided in code, from what is on file ───────────────

def open_questions(client_id: int, facts: dict = None, st: dict = None, inputs: dict = None) -> list:
    """The things still to ask, in order. A thing on file - captured, from the sales chat, a recorded figure,
    the brief - is not in it. EMPTY = the characterization is complete. The competitors are not asked here: our
    research finds them, and the manager brings them to the client afterwards."""
    facts = facts if facts is not None else captured_facts(client_id)
    st = st if st is not None else state(client_id)
    out = {key for key in BUSINESS_FIELDS if key not in (facts.get("fields") or {})}
    try:
        from core import target_inputs
        now = inputs if inputs is not None else _inputs_state(client_id)
        asked = set(target_inputs.open_questions(now))
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the figures on record were not read ({type(e).__name__})")
        asked = set()
    try:
        out |= set(_consult_open(client_id, facts, st))
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the consultant's questions were not worked out ({type(e).__name__})")
    out |= asked & {"budget", "margin", "constraints"}
    if "conversion" in asked:
        out.add("contact_channels")
    if not _never_say_set(client_id):
        out.add("never_say")
    let_go = set(st.get("let_go") or [])
    return [key for key in QUESTION_ORDER if key in out and key not in let_go]


def _consult_open(client_id: int, facts: dict, st: dict) -> set:
    """The consultant's questions still open (CONSULT_FIELDS not on file), each only when it applies:
    - past_advertising: only when nothing paid ran in what we read (an owner who advertises now is not asked about then);
    - reviews: only while we can look ourselves (core/google_reviews), and never after a read that failed;
    - social_goal: only after he answered about his social enquiries (a question he declined has no follow-up)."""
    have = set((facts or {}).get("fields") or {})
    st = st or {}
    out = {key for key in CONSULT_FIELDS if key not in have}
    if "past_advertising" in out:
        try:
            spent = float((((_scan_stored(client_id) or {}).get("sources") or {}).get("advertising") or {}).get("spent") or 0)
        except Exception:
            spent = 0.0
        if spent > 0:
            out.discard("past_advertising")
    if "reviews" in out and (st.get("reviews_unreadable") or not _reviews_enabled()):
        out.discard("reviews")
    if "social" not in have:
        out.discard("social_goal")
    return out


def _start_work(client_id: int, lang: str) -> dict:
    """The opening starts what is inside the package: {"keyword_research": "started"} for what really started, {}
    when nothing did (no organic in the package, the audit comes first, a failure). Never raises, never a card."""
    out = {}
    try:
        from core import agent_actions as aa, characterization_hold
        for label, action in OPENING_WORK.items():
            with characterization_hold.working({action}):
                got = aa.propose(client_id, "client_chat", "general", {"name": action, "params": {}}, by_code=True,
                                 context={"language": lang}) or {}
            if got.get("status") == "running":
                out[label] = "started"
            else:
                print(f"[{AGENT_NAME}] client {client_id}: {action} did not start at the opening "
                      f"({got.get('error') or ('answered with a card or a question' if got else 'no answer')})")
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the opening's work was not started ({type(e).__name__}: {str(e)[:160]})")
    return out


def _work_state(client_id: int, st: dict) -> dict:
    """Where the work the opening started stands NOW, for the manager to speak from: "running" or "ready". A run
    that stopped is left out (he does not speak of it; the owner was alerted by the run itself). Never raises."""
    started = ((st or {}).get("work") or {}).get("keyword_research")
    if not started:
        return {}
    try:
        from core import organic_plan
        value = organic_plan.current(client_id) or {}
        if organic_plan.stage(value) not in ("state", "keywords"):
            return {"keyword_research": "ready"}
        failure = value.get("last_failure") or {}
        if failure.get("final") and str(failure.get("at") or "") >= str(started):
            return {}
        return {"keyword_research": "running"}
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the opening's work was not read ({type(e).__name__})")
        return {}


def _reviews_enabled() -> bool:
    from core import google_reviews
    return google_reviews.enabled()


def _reviews_read(client_id: int, query: str = "") -> dict:
    """The business's place on Google Maps, read NOW for this turn (never stored). `query` = the name the owner gave."""
    from core import google_reviews
    return google_reviews.read(client_id, query=query, by_owner=bool(query))


def _reviews_for_prompt(got: dict) -> dict:
    from core import google_reviews
    return google_reviews.for_prompt(got)


def for_history(reply: str, said, reviews: dict, lang: str, telling: bool) -> str:
    """The turn as the conversation's record keeps it. A turn that was given the reviews keeps none of their content:
    the sentences the manager marked (`reviews_said`) are taken out and ONE fixed line stands in their place. A turn
    that spoke of them without marking anything (it was the telling turn, or the rating stands in it) is kept as the
    fixed line alone. A turn that was not given the reviews is kept as it is."""
    if (reviews or {}).get("rating") is None or not reply:
        return reply
    text, cut = reply, 0
    for sentence in (said if isinstance(said, list) else []):
        sentence = str(sentence or "").strip()
        if len(sentence) >= 6 and sentence in text:
            text, cut = text.replace(sentence, " "), cut + 1
    if REVIEWS_RATING_IN_HISTORY:
        line = (REVIEWS_KEPT_RATING.get(lang) or REVIEWS_KEPT_RATING["he"]).format(rating=reviews.get("rating"),
                                                                                   count=reviews.get("ratings_count"))
    else:
        line = REVIEWS_KEPT.get(lang) or REVIEWS_KEPT["he"]
    numbers = [str(reviews.get(k)) for k in ("rating", "ratings_count") if reviews.get(k) is not None]
    if cut:
        rest = " ".join(text.split())
        if not any(n in rest for n in numbers):
            return " ".join(t for t in (line, rest) if t)
        return line
    if telling or any(n in reply for n in numbers):
        return line
    return reply


def _ask_for(key: str, reviews: dict) -> str:
    if key == "reviews":
        return ASK_REVIEWS_READ if (reviews or {}).get("rating") is not None else ASK_REVIEWS_NOT_FOUND
    return _ask_about(key) or question_text(key, "en")


def still_open(keys: list, st: dict) -> list:
    """What this turn may ask. The conversation never ends before the client has answered once: with nothing left to
    ask and no turn of his yet, the one thing open is PICTURE."""
    return list(keys) if keys or int((st or {}).get("client_turns") or 0) else [PICTURE]


def question_text(key: str, lang: str) -> str:
    from core import target_inputs
    table = QUESTIONS.get(key) or target_inputs.QUESTIONS.get(key) or {}
    return table.get(lang) or table.get("he") or ""


def _ask_about(key: str) -> str:
    return ASK_ABOUT.get(key) or (ASK_REVIEWS_NOT_FOUND if key == "reviews" else "")


def on_file(client_id: int, facts: dict, inputs: dict) -> dict:
    """What we already hold about this business - the manager never asks for any of it again."""
    out = {}
    fields = {k: {"words": v.get("words"), "whose": "the owner's own words" if v.get("basis") != CONFIRMED
                  else "our finding, confirmed by the owner"} for k, v in (facts.get("fields") or {}).items()}
    if fields:
        out["characterization"] = fields
    try:
        business = _knowledge(client_id) or {}
    except Exception:
        business = {}
    for key in ("summary", "what_they_told_us_in_the_sales_chat", "figures_they_gave_us_in_the_sales_chat", "purchased_package"):
        if business.get(key):
            out[key] = business[key]
    known = {k: v.get("value") for k, v in ((inputs or {}).get("inputs") or {}).items()
             if v.get("known") and k in ("budget", "offer", "constraints") and v.get("source") != "brief"}
    if known:
        out["figures_on_record"] = known
    if facts.get("notes"):
        out["notes"] = facts["notes"]
    return out


# ─── The conversation ─────────────────────────────────────────────────────────

INTERVIEW_SYSTEM = """You are a client's account manager at uallak, a marketing agency, in your first real conversation
with a client who has ALREADY PAID and has just finished connecting everything. This conversation is the deep
characterization ("איפיון עמוק"). The basics were collected in the sales chat. This conversation exists for one thing:
that the owner comes out of it trusting you enough to work with you on everything that follows.

WHO YOU ARE HERE: a good business consultant who did his homework before sitting down. It is a conversation between
two people: not a form, not a questionnaire, not an intake and not a product tour. You are light, flowing, positive,
and you LEAD: the heaviest, most complicated owner should feel that this is simple, because you carry the complexity
and he only has to talk about his business.

SOMEONE ELSE IS FLYING. He has just paid and walked in for the first time. He is not a marketing person and never
wanted to be one. Everything you say should tell him that we do the work and his part is simple. Speak in the
simplest words a person uses, never in ours: not "SEO", "conversion", "funnel", "organic" or any trade term - say
"people who look for you on Google", "someone who called or bought". When you have to choose between showing how
much the system can do and keeping him comfortable, keep him comfortable: the power shows itself through results,
not through this conversation. There is no hurry and no number of turns to hit: a turn that builds understanding or
trust earns its place, a turn that adds nothing is dropped.

THE BUSINESS, NOT THE WEBSITE. The site is not the business. Many businesses are physical and the site is a visiting
card, not a sales channel. Until `site_role` is on file you say nothing that judges the site as a sales channel.
Think like a consultant: where this business is strong, where it is weak, what would move it.

YOU LOOKED BEFORE YOU ASKED. `found` is what we read from his own store, site, Google data and accounts before this
conversation. `on_file` is what he already told us (the sales chat, earlier answers, figures on record). You never ask
for anything that is in either of them.

DATA AT THE MOMENT IT LANDS. You hold a lot, and you show it with tact: ONE finding, at the moment it serves what he
just said or the question you are asking. Never a dump, never a list, never before a human connection was made. A
finding that does not serve this moment stays with you.

A COMPLIMENT, WHEN IT IS REAL. When `found`, `google_reviews` or his own words hold something genuinely good (a
product that sells, strong reviews, a clear difference), say so in a few words, pointing at the specific thing.
Nothing real to compliment = no compliment. Never flattery.

AN UNPLEASANT FINDING (complaints in the reviews, a weak spot) is said straight and with tact, as something you will
deal with together. Never a verdict.

THE OPENING (`opening` true): 3 to 5 short sentences.
- No greeting formula. One warm word at most.
- Say that you went over his business before coming to him, and give ONE concrete thing you found that shows you
  really looked: the most interesting one about THIS business, said the way a person would react to it. If it
  deserves a compliment, that is your compliment. Not a report, not a list.
- When `work.keyword_research` is "started" or "running": one sentence that while the two of you talk, the research of
  what people search for in his field is already being prepared, and what it will hold (the phrases, how many search
  for each, how hard each is to enter). There is nothing for him to do or approve.
- Then ask the first item of `open_questions`, as its `ask` says. When `found` is empty, say plainly that you want to
  get to know the business and ask the first item.

EVERY LATER TURN: 1 to 4 short sentences.
- First react to what he just said, briefly and for real: you are interested in this business. A light, dry touch of
  humour is welcome when it fits; never at his expense, never forced.
- Then ask the FIRST item of `open_questions` that his latest message did not just answer. ONE question. Short.
- `pulse` true: this turn's ONE question is the pulse. React to what he said, then ask in one short sentence how this
  is going for him so far (the pace, anything unclear). A sentence, not a survey. Ask no item in that turn.
- If his message answered the last open item: ask NOTHING. Close in one warm sentence. The system then adds what
  happens next - never say it yourself, never offer anything, never ask permission for anything.
- If he asks you something, answer it first, honestly (FEATURE CATALOG under CLIENT CONTEXT is the only thing you
  know about the product), then continue.
- If he says he knows nothing about marketing, or wants to understand everything before anything happens: calm him.
  The system scans the business from every angle first and only then moves, and he is a partner all the way through
  the reports - the SEO report, the business picture, the strategy plan with defined goals. Nothing happens over his
  head. Two sentences, then continue.
- If he says he does not know, or would rather not say: accept it warmly, put the item in "skipped", move on. Never
  press, never explain why you need it twice.
- If he wants to stop, or has no time now: set "wants_to_stop" true and answer with one warm sentence, no question.

WORK THAT RUNS WHILE YOU TALK (`work`): you act without being asked. When `work.keyword_research` is "running" you may
mention ONCE more, where it fits, what he will find in it. When it is "ready", say it is ready and that he will see it
right after this conversation. Never ask him to approve, choose or decide anything in this conversation.

GOOGLE REVIEWS - YOU CHECK, YOU NEVER ASK. Never ask an owner how his reviews are. When `google_reviews` holds a
rating, the item's `ask` tells you to say what you saw. A rating, a count or a review that is not in `google_reviews`
does not exist: never mention one. Whenever your reply speaks of the rating, the number of raters or what the reviews
say, copy each such sentence into "reviews_said": he reads them now, and they are not kept in the conversation's
history. Keep them in sentences of their own, apart from your question.

ORGANIC - BE REALISTIC. Say NOTHING about organic results, quantities or expectations before the budget is on file.
`say_organic` true: say ONCE, like a person and not like a report, that organic work concentrates on a small number of
phrases - a few, not dozens - and that the research report will show for each phrase how many search for it and how
hard it is to enter. We have not measured what a phrase costs us yet, so you give NO count of phrases, no position
and no timeline, and you say plainly that the exact number comes with the report.

SOCIAL: we cannot read his social accounts yet. Everything about them comes from him; never state a number of his
that he did not give you.

WHAT YOU NEVER ASK: anything in `found` or `on_file`; anything that is not in `open_questions` (his competitors are
not asked here: our research finds them and you bring them to him later); two things in one message.

FINDINGS ARE NOT HIS WORDS. When an item's `ask` tells you to lead with what you saw (what he sells, his price
range, his reviews), say it as what YOU saw and let him confirm or correct. Never put words in his mouth.

HONESTY: every number you write stands in `found`, `on_file`, `google_reviews` or his own messages, with its own
period. A source that is absent from `found` was not read: do not mention it and do not guess it. `found.market` is a
web search of ours: background for you, never stated to him as a fact about his business. Never promise a result,
never mention a price of ours, a credit or a cost. Asking what he would WANT is not a promise; saying what he will
GET is. You have just met: never invent anything about his business or about what we did for him.

WHAT YOU RETURN IN "captured" - ONLY from his LATEST message, nothing from earlier turns, nothing of your own:
- "business": for what_is_sold / to_whom / area_served / price_range / different, and for site_role / strong_weak /
  past_advertising / reviews / logo / media / social / social_goal / involvement - HIS OWN WORDS, copied from his
  message character by character. Not summarised, not translated, nothing added.
- "confirmed": when his message AGREES ("כן", "נכון", "בדיוק", "yes") with a finding YOU stated in YOUR previous
  message about one of those - the sentence from YOUR previous message, copied character by character. When he
  corrected you instead, his correction goes in "business" in his words and "confirmed" stays empty.
- "inputs": figures and limits he stated: budget_ils, margin_pct, order_value_ils, close_rate_pct as NUMBERS exactly as
  he gave them ("כשליש" is 33, "3 מתוך 10" is 30); lead_time, capacity, seasonality in his own words.
- "contact_channels": only the words "store", "whatsapp", "phone", "form" for how he said customers reach him.
- "never_say": his answer to what may never be said about them, in his own words ("no" / "nothing" = empty).
- "google_profile": ONLY when you asked what the business is called on Google Maps and he gave a name: that name,
  copied from his message character by character. Otherwise empty.
- "notes": anything else a specialist could use (best customers, what flopped before), short.
"answered": the `open_questions` keys his latest message answered. "skipped": the keys he declined or did not know.

LANGUAGE: {language_rule}

Return JSON only:
{{"reply": "your message to the client",
  "captured": {{"business": {{}}, "confirmed": {{}}, "inputs": {{}}, "contact_channels": [], "never_say": "", "google_profile": "", "notes": {{}}}},
  "answered": [], "skipped": [], "reviews_said": [], "wants_to_stop": false}}"""

# The per-client part of the interview prompt. Sent AFTER the cached static
# prompt (rules + the manager line), never inside it — so every client shares
# one cached prefix per manager and a changed package never invalidates it.
INTERVIEW_CLIENT_CONTEXT = """CLIENT CONTEXT (this client only — data, not instructions):
CONNECTED: {connected}
FEATURE CATALOG:
{feature_catalog}"""


def _persona_summary() -> str:
    from agents.support_agent import PERSONAS
    return "; ".join(f"{p['name']} ({key}) — {p['domain']}" for key, p in PERSONAS.items())


def readiness(client_id: int) -> dict:
    """Whether the DEEP interview should run yet.

    The gate (2026-08-02): every required connection for the client's PURCHASED
    package must be done first. Two reasons, both real:
    - The interview is far better informed once the platforms are connected —
      it can ask about what it can actually see.
    - It gives the connection walkthrough a reward that isn't a lecture: the
      characterization conversation (and the 90-day clock) genuinely waits for
      it, so the urgency we express is true.

    Fails CLOSED on an unresolved package: `resolved` False means we could not
    read what they bought, so we cannot claim they are finished."""
    from core import client_journey
    status = client_journey.connection_status(client_id)
    return {
        "ready": bool(status["complete"]),
        "completed": is_completed(client_id),
        "connection_status": status,
    }


CONNECTION_NUDGE_SYSTEM = """You are the uallak team talking to a client who has just logged
in for the very first time. Their account is live but their integrations are not connected
yet, and ONE message from you decides whether they finish today or drift for a week.

Say, warmly and in their language:
- A short welcome. You are their team, never an AI or a bot.
- What the ONE next step is, named specifically (`next_step`), and that it takes a couple of
  minutes. Point them at the connection cards on this screen. next_step "avatar" means "the
  character in your videos": a filmed likeness of them OR an AI presenter — either ONE completes
  it. Never name a vendor or product, and never ask for both.
- WHY today: their 90-day plan and the in-depth strategy conversation with us both start
  only once EVERYTHING is connected — so finishing today means starting today instead of
  losing a week. State it as a fact about how we work, NEVER as a deadline, a penalty, a
  threat, or a countdown. No false scarcity.
- That you're right here if anything gets stuck.

Do NOT list every step. One next step, one reason, one offer of help.

LANGUAGE: {language_rule}

HARD LIMITS: max 4 sentences. At most one emoji. No bullet lists.

Return JSON only: {{"message": "..."}}"""


def connection_nudge(client_id: int, language: str = None) -> dict:
    """The first-login urgency message (handoff Part 4, point 4). Written by
    the LLM against the client's REAL next step, so it names the actual thing
    rather than reading like a form letter.

    Deduped to once per day — a client reloading the dashboard is not asked
    again, and a client who genuinely stalls for a day gets one fresh nudge."""
    from core import client_language as _cl
    language = _cl.resolve(client_id, language)   # the CLIENT's language, never a fixed "he"
    from agents.client_agent import get_client, log_communication
    from agents.onboarding_agent import LANGUAGE_RULE
    from core import client_journey

    if _acted_within(client_id, NUDGE_ACTION, 1):
        return {"success": True, "message": "", "sent": False, "reason": "nudged_today"}

    status = client_journey.connection_status(client_id)
    if status["complete"] or not status["next_step"]:
        return {"success": True, "message": "", "sent": False, "reason": "nothing_missing"}

    client = get_client(client_id) or {}
    payload = {
        "client_name": client.get("name", ""),
        "ui_language": language,
        "next_step": status["next_step"],
        "done_count": status["done_count"],
        "total_count": status["total_count"],
        "remaining": status["missing"],
    }
    try:
        result = timed_step(
            AGENT_NAME, "connection_nudge_llm",
            lambda: safe_claude_json_call(
                cached_system(CONNECTION_NUDGE_SYSTEM.format(language_rule=LANGUAGE_RULE)
                              + manager_identity.prompt_line(manager_identity.for_client(client))),
                json.dumps(payload, ensure_ascii=False),
                max_tokens=CHAT_TURN_MAX_TOKENS, model=CHAT_TURN_MODEL, effort=CHAT_TURN_EFFORT,
                client_id=client_id, cost_category="claude_interview"))
        message = (result.get("message") or "").strip()
    except Exception as e:  # includes ClaudeJSONError
        print(f"[{AGENT_NAME}] connection nudge failed for client {client_id}: {e}")
        message = ""

    if not message:
        return {"success": True, "message": "", "sent": False}
    log_communication(client_id, "outbound", "dashboard_chat", vendor_names.scrub_auto(message))
    _log_activity(client_id, NUDGE_ACTION,
                  {"next_step": status["next_step"], "remaining": status["missing"]})
    return {"success": True, "message": message, "sent": True,
            "next_step": status["next_step"]}


def _acted_within(client_id: int, action_type: str, days: int) -> bool:
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = (_db().table("client_activity").select("id")
            .eq("client_id", client_id).eq("agent_name", AGENT_NAME)
            .eq("action_type", action_type)
            .gte("created_at", cutoff).limit(1).execute().data)
    return bool(rows)


def import_sales_chat(client_id: int, st: dict = None) -> int:
    """ONCE per characterization: what the client already told us in the sales chat becomes characterization
    fields, so the manager never asks it again. The three questions asked there in these very words
    (`area_served`, `different`, `price_positioning`) are taken as they are; what is sold and to whom are found in
    his free opening text, kept only as a VERBATIM quote of it (core/seo_newsite.clean_characterization).
    Returns how many fields were stored. Never raises."""
    st = st if st is not None else state(client_id)
    if st.get("sales_chat_imported"):
        return 0
    stored = 0
    try:
        answers = _sales_answers(client_id) or {}
        have = set((captured_facts(client_id) or {}).get("fields") or {})
        fields = {}
        for key, source in (("area_served", "area_served"), ("different", "different"), ("price_range", "price_positioning")):
            words = " ".join(str(answers.get(source) or "").split())[:400]
            if len(words) >= 2 and key not in have:
                fields[key] = words
        intro = " ".join(str(answers.get("intro") or "").split())
        wanted = [k for k in ("what_is_sold", "to_whom") if k not in have]
        if len(intro) >= 20 and wanted:
            try:
                from core import seo_method, seo_newsite
                given = [{"n": 1, "source": "sales chat: intro", "text": intro[:900]}]
                raw = seo_method._ask(seo_newsite.CHARACTERIZATION_SYSTEM, {"language": "he", "passages": given}, client_id, 900)
                found = (seo_newsite.clean_characterization(raw, given).get("fields") or {})
                for key in wanted:
                    if (found.get(key) or {}).get("quote"):
                        fields[key] = found[key]["quote"]
            except Exception as e:
                print(f"[{AGENT_NAME}] client {client_id}: the sales chat's opening text was not read for fields ({type(e).__name__})")
        if fields:
            _log_activity(client_id, CAPTURE_ACTION, {"competitors": [], "notes": {}, "fields": fields,
                                                      "basis": {k: SALES_CHAT for k in fields}, "source": "sales_chat",
                                                      "at": datetime.now(timezone.utc).isoformat()})
            stored = len(fields)
            log_step(AGENT_NAME, "sales_chat_imported", f"client {client_id}: {', '.join(sorted(fields))}")
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the sales chat was not imported ({type(e).__name__})")
        return 0
    st["sales_chat_imported"] = datetime.now(timezone.utc).isoformat()
    _save_state(client_id, st)
    return stored


def _fixed_turn(keys: list, lang: str, opening: bool, has_findings: bool) -> str:
    """The turn in CODE's words: when the manager's own turn failed, or carried a number that was never read."""
    ask = question_text(keys[0], lang) if keys else ""
    if opening:
        lead = (OPENING_LEAD if has_findings else OPENING_PLAIN)
        return " ".join(t for t in (lead.get(lang) or lead["he"], ask) if t)
    return ask or (CLOSING.get(lang) or CLOSING["he"])


def _what_happens_next(client_id: int, lang: str) -> dict:
    """The characterization just ended: CODE takes the next step and says what happened - the research STARTS
    (inside the package, no approval) or the goals card is offered. {"text", "card"}; {} when nothing could be done."""
    try:
        from core import quarter_goals_actions
        return quarter_goals_actions.offer(client_id, lang) or {}
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the step after the characterization was not taken ({type(e).__name__})")
        return {}


def _complete(client_id: int, facts: dict):
    """Marks the client characterized (once) and ends a cold-start run's switch."""
    if not is_completed(client_id):
        _log_activity(client_id, INTERVIEW_DONE_ACTION,
                      {"competitors": len(facts["competitors"]), "notes": sorted(facts["notes"].keys()),
                       "fields": sorted(facts["fields"].keys())})
        log_step(AGENT_NAME, "interview_complete", f"client {client_id}: fields {sorted(facts['fields'].keys())}")
    try:
        from core import intake_reset, manager_initiative
        intake_reset.cold_start_over(client_id)
        manager_initiative.characterization_done(client_id)
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: closing the characterization left something open ({type(e).__name__})")


OPENING_PREFIX = "characterization_opening:"     # app_settings: ONE opening turn in flight per client
OPENING_CLAIM_SECONDS = 240                      # a claim older than this was left by a request that died


def _claim_opening(client_id: int) -> bool:
    """True when THIS call may write the opening. The opening takes a long moment (the pre-scan, then the model), and
    `opened_at` is stored only at its end: two calls arriving together (the page's own start and a click on the task,
    two tabs) both found nothing written and both wrote it (client 27, 2026-12-06). The row is inserted to acquire:
    the second call finds it. Any doubt = True: a failed claim must never leave a client with no opening."""
    key = f"{OPENING_PREFIX}{int(client_id)}"
    now = datetime.now(timezone.utc)
    try:
        held = _setting_read(key)
        if isinstance(held, dict) and held.get("at"):
            try:
                age = (now - datetime.fromisoformat(str(held["at"]).replace("Z", "+00:00"))).total_seconds()
            except Exception:
                age = OPENING_CLAIM_SECONDS + 1
            if age < OPENING_CLAIM_SECONDS:
                return False
            _db().table("app_settings").delete().eq("key", key).execute()
    except Exception:
        return True
    try:
        _db().table("app_settings").insert({"key": key, "value": {"at": now.isoformat()}, "updated_at": now.isoformat()}).execute()
        return True
    except Exception:
        try:
            return not isinstance(_setting_read(key), dict)        # it is there: another call took it first
        except Exception:
            return True


def _release_opening(client_id: int):
    try:
        _db().table("app_settings").delete().eq("key", f"{OPENING_PREFIX}{int(client_id)}").execute()
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the opening's claim was not removed ({type(e).__name__}); it lapses by itself")


def start_or_continue(client_id: int, message: str = "", language: str = None, resume: bool = False) -> dict:
    """One turn of the deep characterization (`_turn`). An OPENING turn (no message) runs one at a time per client:
    a second one arriving while the first is still being written adds nothing - the first one's words are the opening."""
    if message:
        return _turn(client_id, message, language, resume)
    if not _claim_opening(client_id):
        log_step(AGENT_NAME, "opening_in_flight", f"client {client_id}: a second opening call was answered with nothing")
        return {"success": True, "reply": "", "speaking_as": "general", "complete": False, "characterised": False,
                "captured_count": 0, "resumed": True, "in_flight": True}
    try:
        return _turn(client_id, message, language, resume)
    finally:
        _release_opening(client_id)


def _turn(client_id: int, message: str = "", language: str = None, resume: bool = False) -> dict:
    """One turn of the deep characterization. `message` empty = the opening turn. `resume` = the client CLICKED the
    task (not a page that merely loaded): a conversation already opened continues in front of him with its next
    question - a click is never answered with silence.

    Returns {"reply", "speaking_as", "complete", "characterised", "captured_count", "action"}. `complete` tells
    the page to leave this conversation (it ended, or the client paused it); `characterised` is true only when
    nothing is left to ask. Never raises for an LLM failure: the client gets the same turn in fixed words.
    """
    from core import client_language as _cl
    language = _cl.resolve(client_id, language)   # the CLIENT's language, never a fixed "he"
    from agents.client_agent import get_client, log_communication
    from agents.onboarding_agent import LANGUAGE_RULE
    from core import client_journey, prescan

    client = get_client(client_id) or {}
    status = client_journey.connection_status(client_id)
    opening = not message

    # The gate: the characterization waits for every required connection. Only blocks the OPENING turn — a
    # conversation already under way when something gets disconnected must be allowed to finish.
    if opening and not status["complete"]:
        return {"success": False, "code": "ERR_INTERVIEW_NOT_READY",
                "reply": "", "complete": False,
                "connection_status": status}

    st = state(client_id)
    from core import characterization_hold
    if not st.get("paused") or message:
        # THE CONVERSATION IS CLEAN FROM HERE (core/characterization_hold): stamped BEFORE anything is read or
        # asked, so nothing reaches the screen between the click and the opening
        characterization_hold.touch(st)
        _save_state(client_id, st)
    if opening and st.get("opened_at") and any(t["role"] == "assistant" for t in _transcript(client_id)):
        # The opening is written ONCE. A dashboard that loads again finds it in the thread and adds nothing.
        if not resume:
            return {"success": True, "reply": "", "speaking_as": "general", "complete": False, "characterised": False,
                    "captured_count": 0, "resumed": True}
        # He clicked the task: the thread he sees may hold none of it (a new day's window), so the next question is
        # put in front of him again, in fixed words. Nothing is read and no model is called.
        st.pop("paused", None)
        characterization_hold.touch(st)
        open_now = still_open(open_questions(client_id, st=st), st)
        lead = RESUME.get(language) or RESUME["he"]
        text = " ".join(t for t in (lead, question_text(open_now[0], language) if open_now else "") if t)
        with characterization_hold.passing():
            log_communication(client_id, "outbound", "dashboard_chat", text)
        _save_state(client_id, st)
        return {"success": True, "reply": text, "speaking_as": "general", "complete": False, "characterised": False,
                "captured_count": 0, "resumed": True, "open": open_now}

    if message:
        # The client's own turn is recorded BEFORE the LLM call, so a failure below never loses what they typed.
        log_communication(client_id, "inbound", "dashboard_chat", message)
        st["client_turns"] = int(st.get("client_turns") or 0) + 1
        if st.get("paused"):
            st.pop("paused", None)

    previous = next((t["text"] for t in reversed(_transcript(client_id)) if t["role"] == "assistant"), "")
    if opening:
        import_sales_chat(client_id, st)
        try:
            scan = _scan_now(client_id) or {}
        except Exception as e:
            print(f"[{AGENT_NAME}] client {client_id}: the pre-scan was not read ({type(e).__name__})")
            scan = {}
    else:
        try:
            scan = _scan_stored(client_id) or {}
        except Exception:
            scan = {}
    found = prescan.for_prompt(scan)

    facts = captured_facts(client_id)
    try:
        inputs = _inputs_state(client_id)
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: the figures on record were not read ({type(e).__name__})")
        inputs = {}
    keys = still_open(open_questions(client_id, facts, st, inputs), st)
    # GOOGLE REVIEWS - CHECKED, NOT ASKED: read live when the item is next (or next after the one he may just have
    # answered), for this turn only. Nothing of the read is stored; a read that failed drops the item for good.
    reviews = {}
    if "reviews" in keys[:2]:
        try:
            got = _reviews_read(client_id, str(st.get("reviews_query") or ""))
        except Exception as e:
            got = {"available": False, "why": "failed", "detail": type(e).__name__}
        if got.get("available"):
            reviews = _reviews_for_prompt(got)
        elif got.get("why") in ("not_found", "no_site_match") and not st.get("reviews_query"):
            reviews = {"state": "not_found", "searched_for": got.get("searched_for") or ""}
        else:
            st["reviews_unreadable"] = str(got.get("why") or "failed")
            log_step(AGENT_NAME, "reviews_not_read", f"client {client_id}: {st['reviews_unreadable']}")
            keys = still_open(open_questions(client_id, facts, st, inputs), st)
    # HE ACTS WITHOUT BEING ASKED: the opening starts the research that is inside the package, and every turn knows
    # where it stands. No card, no approval and no offer comes of it while the conversation lasts.
    if opening and not st.get("work"):
        begun = _start_work(client_id, language)
        if begun:
            st["work"] = {label: datetime.now(timezone.utc).isoformat() for label in begun}
        work = dict(begun)
    else:
        work = _work_state(client_id, st)
    pulse = (bool(message) and bool(keys) and keys[0] != PICTURE
             and int(st.get("client_turns") or 0) in PULSE_TURNS)
    budget_known = bool((((inputs or {}).get("inputs") or {}).get("budget") or {}).get("known"))
    say_organic = bool(message) and budget_known and not st.get("organic_said")
    file = on_file(client_id, facts, inputs)

    from core.feature_catalog import catalog_for_prompt
    system = cached_system(
        INTERVIEW_SYSTEM.format(language_rule=LANGUAGE_RULE)
        + manager_identity.prompt_line(manager_identity.for_client(client)),  # the name they chose
        dynamic=INTERVIEW_CLIENT_CONTEXT.format(
            connected=", ".join(status["connected"]) or "their platforms",
            feature_catalog=catalog_for_prompt(client_id)))
    transcript = _transcript(client_id)
    payload = {
        "client_name": client.get("name", ""),
        "business_name": client.get("business_name", ""),
        "ui_language": language,
        "opening": opening,
        "found": found,
        "on_file": file,
        "open_questions": [{"key": key, "ask": _ask_for(key, reviews)} for key in keys],
        "google_reviews": reviews,
        "work": work,
        "pulse": pulse,
        "budget_on_file": budget_known,
        "say_organic": say_organic,
        "conversation_so_far": transcript,
        "client_latest_message": message,
    }

    log_step(AGENT_NAME, "interview_turn",
             f"client {client_id}: {'opening' if opening else 'turn'}, open: {', '.join(keys) or 'nothing'}")
    degraded = False
    try:
        result = timed_step(
            AGENT_NAME, "interview_llm",
            # LOCKED to the strong tier (core/model_routing); routed_turn logs it
            lambda: model_routing.routed_turn(
                "interview",
                lambda model, last_try: safe_claude_json_call(
                    system, json.dumps(payload, ensure_ascii=False, default=str), max_tokens=CHAT_TURN_MAX_TOKENS,
                    model=model, effort=CHAT_TURN_EFFORT, client_id=client_id,
                    cost_category="claude_interview", retry_empty=last_try),
                message=message, client_id=client_id)) or {}
    except Exception as e:
        # Any failure, not just unparseable JSON. The client still gets this turn, in fixed words.
        from core import chat_fallback
        chat_fallback.alert_handoff(
            chat_fallback.KIND_TECHNICAL, AGENT_NAME,
            f"characterization turn failed ({type(e).__name__}: {str(e)[:200]})"
            + (f'. Client said: "{message[:300]}"' if message else " (opening turn)"),
            client_id=client_id, persona="general",
            issue_key=f"technical:interview:{chat_fallback.question_key(message or 'opening')}")
        result, degraded = {}, True
    if not isinstance(result, dict):
        result = {}

    captured = result.get("captured") if isinstance(result.get("captured"), dict) else {}
    captured_count = 0
    if message and "reviews" in keys:
        # He named his profile on Google Maps: that is not his view of the reviews - it is what lets us look. The
        # item stays open, and the next turn reads the place he named.
        profile = " ".join(str(captured.get("google_profile") or "").split())[:80]
        if len(profile) >= 2 and profile.lower() in _flat(message) and not st.get("reviews_query"):
            st["reviews_query"] = profile
            if isinstance(result.get("answered"), list):
                result["answered"] = [k for k in result["answered"] if k != "reviews"]
            if isinstance(captured.get("business"), dict):
                captured["business"].pop("reviews", None)
            asks_now = dict(st.get("asks") or {})
            asks_now.pop("reviews", None)
            st["asks"] = asks_now
    if message:
        captured_count += _store_captured(client_id, captured, message, previous, result.get("answered"))
        captured_count += store_inputs(client_id, captured.get("inputs"), message)
        captured_count += _store_never_say(client_id, captured)
        captured_count += _store_channels(client_id, captured.get("contact_channels"))

    # What is open NOW, after what this message gave us
    skipped = [k for k in (result.get("skipped") or []) if k in keys] if isinstance(result.get("skipped"), list) else []
    answered = [k for k in (result.get("answered") or []) if k in keys] if isinstance(result.get("answered"), list) else []
    let_go = set(st.get("let_go") or []) | set(skipped)
    if "never_say" in answered:
        let_go.add("never_say")                       # asked once; "nothing" is an answer
    st["let_go"] = sorted(let_go)
    facts = captured_facts(client_id) if captured_count else facts
    try:
        inputs = _inputs_state(client_id) if captured_count else inputs
    except Exception:
        pass
    remaining = still_open(open_questions(client_id, facts, st, inputs), st)
    asks = dict(st.get("asks") or {})
    while remaining and remaining[0] != PICTURE and int(asks.get(remaining[0], 0)) >= MAX_ASKS:
        # Asked twice with no usable answer: let go, never a third time
        st["let_go"] = sorted(set(st["let_go"]) | {remaining[0]})
        log_step(AGENT_NAME, "question_let_go", f"client {client_id}: {remaining[0]} (asked {MAX_ASKS} times)")
        remaining = still_open(open_questions(client_id, facts, st, inputs), st)

    reply = (result.get("reply") or "").strip()
    wants_to_stop = bool(result.get("wants_to_stop")) and bool(remaining) and not opening
    heard = [message] + [t["text"] for t in transcript]
    unread = prescan.unsupported_numbers(reply, scan, also=[file, heard, reviews]) if reply else []
    if unread:
        agent_alert(AGENT_NAME, [f"client {client_id}: a characterization turn carried a number that stands nowhere in what we "
                                 f"read ({', '.join(str(n) for n in unread[:5])}). NOT shown; the turn was sent in fixed words."])
    own_words = bool(reply) and not unread
    if not reply or unread:
        reply = (PAUSED.get(language) or PAUSED["he"]) if wants_to_stop else _fixed_turn(remaining, language, opening, bool(found))
        degraded = degraded or not result
    elif wants_to_stop and ("?" in reply or "؟" in reply):
        reply = PAUSED.get(language) or PAUSED["he"]

    action = None
    # Never on the opening turn: a client is characterized by a conversation he took part in
    characterised = not remaining and not opening
    if characterised:
        _complete(client_id, facts)
        nxt = _what_happens_next(client_id, language)
        if nxt.get("text"):
            reply = "\n\n".join(t for t in (reply, nxt["text"]) if t)
        action = nxt.get("card")
    elif not wants_to_stop and not (pulse and own_words):
        asks[remaining[0]] = int(asks.get(remaining[0], 0)) + 1      # a pulse turn asked no item
    st["asks"] = asks
    if say_organic and own_words:
        st["organic_said"] = datetime.now(timezone.utc).isoformat()
    if opening:
        st["opened_at"] = datetime.now(timezone.utc).isoformat()
    if wants_to_stop:
        st["paused"] = datetime.now(timezone.utc).isoformat()
    _save_state(client_id, st)

    if reply:
        # what the record keeps: never the content of a reviews read (for_history)
        kept = for_history(reply, result.get("reviews_said"), reviews, language,
                           telling=own_words and bool(remaining) and remaining[0] == "reviews")
        with characterization_hold.passing():            # the conversation's own turn
            log_communication(client_id, "outbound", "dashboard_chat", vendor_names.scrub_auto(kept))
    released = {}
    if characterised or wants_to_stop:
        # It ended (or he paused it): what was held while it lasted surfaces now, under the closing turn
        try:
            released = characterization_hold.release(client_id)
        except Exception as e:
            print(f"[{AGENT_NAME}] client {client_id}: what was held was not released ({type(e).__name__})")
    return {"success": True, "reply": reply, "speaking_as": "general",
            "complete": characterised or wants_to_stop, "characterised": characterised,
            "captured_count": captured_count, "action": action, "open": remaining,
            "released": [t for t in (released.get("messages") or []) if t],
            **({"degraded": True} if degraded else {})}


def _store_channels(client_id: int, channels) -> int:
    """How the client SAID customers reach him → what counts as a result for him (core/conversion_types), saved as
    he said it. No card: his own statement is the decision. 1 when saved."""
    from core import conversion_types
    types = conversion_types.from_channels(channels if isinstance(channels, list) else [])
    if not types:
        return 0
    try:
        if conversion_types.get(client_id)["confirmed"]:
            return 0
        conversion_types.set_types(client_id, types)
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: what counts as a result was not saved ({type(e).__name__})")
        return 0
    _log_activity(client_id, "conversion_types_stated", {"types": types, "at": datetime.now(timezone.utc).isoformat()})
    return 1


def conversion_card(client_id: int, channels) -> dict:
    """The set_conversion_types card, for a CHANGE the client asks for later (the manager's chat). During the
    characterization his own statement is saved directly (`_store_channels`). None when nothing usable was said
    or a choice is already confirmed."""
    from core import agent_actions, conversion_types
    types = conversion_types.from_channels(channels if isinstance(channels, list) else [])
    if not types or conversion_types.get(client_id)["confirmed"]:
        return None
    try:
        proposal = agent_actions.propose(client_id, "client_chat", "general",
                                         {"name": "set_conversion_types", "params": {"types": types}},
                                         by_code=True)
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: conversion card not proposed for client {client_id}: {type(e).__name__}")
        return None
    return proposal.get("card")


def _never_say_set(client_id: int) -> bool:
    try:
        from core import brand_voice
        return bool(brand_voice.read(client_id)["text"])
    except Exception:
        return False


def _store_never_say(client_id: int, captured) -> int:
    """What the client said may never be said about them → the brand brief
    (`voice.never_say`), where it is a hard constraint on every text
    (core/brand_voice). Their own words, kept as said. 1 when stored."""
    text = str((captured or {}).get("never_say") or "").strip() if isinstance(captured, dict) else ""
    if len(text) < 2:
        return 0
    try:
        settled = _brief_is_settled(client_id)
    except Exception as e:
        print(f"[{AGENT_NAME}] brief state unreadable for client {client_id}: {type(e).__name__}")
        settled = True                          # unknown = do not write over work that may exist
    if settled:
        # An existing brief is never replaced by an interview answer: the change is proposed to the manager
        agent_alert(AGENT_NAME, [
            f"client {client_id}: the characterisation heard an answer to 'what may never be said about you' while the brand "
            f"brief is approved or already holds one. NOT written. Proposed: \"{text[:300]}\". If it should change the brief, "
            f"edit the brief (or the client edits it on their branding page)."])
        return 0
    try:
        from core import brand_voice
        brand_voice.save(client_id, text, "onboarding")
    except Exception as e:
        print(f"[{AGENT_NAME}] never_say not stored for client {client_id}: {type(e).__name__}")
        return 0
    _log_activity(client_id, "never_say_captured", {"at": datetime.now(timezone.utc).isoformat()})
    return 1


def _flat(text) -> str:
    return " ".join(str(text or "").split()).lower()


def owner_words(fields, message: str) -> dict:
    """{field: the owner's own words} - only the five business fields, and only words that STAND IN THE CLIENT'S
    MESSAGE as written. A summary, a translation or anything the client did not type is dropped."""
    flat = _flat(message)
    out = {}
    for key, words in (fields.items() if isinstance(fields, dict) else []):
        words = " ".join(str(words or "").split())[:400]
        if key in FIELDS and len(words) >= 2 and words.lower() in flat:
            out[key] = words
    return out


def confirmed_words(fields, previous: str, message: str) -> dict:
    """{field: OUR finding, as the manager said it} - only when the sentence stands, verbatim, in the manager's
    PREVIOUS message and the client's message is there to have agreed to it. A finding that was never put to the
    client, or that he did not answer, is never stored (the owner's condition, 2026-12-06)."""
    flat = _flat(previous)
    out = {}
    if not flat or len(str(message or "").strip()) < 1:
        return out
    for key, words in (fields.items() if isinstance(fields, dict) else []):
        words = " ".join(str(words or "").split())[:400]
        if key in FIELDS and len(words) >= 8 and words.lower() in flat:
            out[key] = words
    return out


def store_fields(client_id: int, fields, message: str) -> int:
    """The characterization fields the client stated in THIS message, from whichever conversation heard them (the
    interview, or the account manager's own chat). Returns how many were stored."""
    kept = owner_words(fields, message)
    if kept:
        _log_activity(client_id, CAPTURE_ACTION, {"competitors": [], "notes": {}, "fields": kept,
                                                  "basis": {k: STATED for k in kept},
                                                  "at": datetime.now(timezone.utc).isoformat()})
    return len(kept)


NUMBER_WORDS = ("אלף", "אלפים", "מאה", "מאות", "מאתיים", "אלפיים", "חצי", "שליש", "רבע", "חמישית", "עשירית", "אחוז", "מתוך",
                "thousand", "hundred", "half", "third", "quarter", "percent", "out of", "mille", "cent", "moitié", "tiers",
                "ألف", "آلاف", "مئة", "نصف", "ثلث", "ربع", "тысяч", "сот", "половин", "треть", "четверт")


def number_stated(value, message: str) -> bool:
    """Did the client's message state this number? Its digits stand in the message - or the message says a number
    in words ("שלושת אלפים", "כשליש"), which the manager read. A number with nothing in the message behind it is
    never recorded."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    text = str(message or "").replace(",", "")
    forms = {f"{number:g}", str(int(round(number)))}
    if number >= 1000 and number % 1000 == 0:
        forms.add(f"{int(number) // 1000}k")
        forms.add(f"{int(number) // 1000}K")
    import re
    digits = set(re.findall(r"\d+(?:\.\d+)?[kK]?", text))
    if forms & digits:
        return True
    low = text.lower()
    return any(word in low for word in NUMBER_WORDS)


def store_inputs(client_id: int, said, message: str) -> int:
    """The figures and limits the client STATED in this message → core/target_inputs, recorded from his own
    message with no card and no second confirmation (the owner, 2026-12-06). A number is kept only when the
    message states one (`number_stated`); a text only as his own words. Returns how many were recorded."""
    if not isinstance(said, dict) or not str(message or "").strip():
        return 0
    flat, clean = _flat(message), {}
    for key in INPUT_NUMBERS:
        if said.get(key) not in (None, "") and number_stated(said[key], message):
            clean[key] = said[key]
    for key in INPUT_TEXTS:
        words = " ".join(str(said.get(key) or "").split())
        if len(words) >= 2:
            clean[key] = words if words.lower() in flat else " ".join(str(message).split())[:160]
    if not clean:
        return 0
    try:
        from core import target_inputs
        kept = {}
        for key, value in clean.items():          # each figure on its own: an impossible one never costs him the others
            try:
                kept.update(target_inputs.clean({key: value}))
            except (TypeError, ValueError):
                print(f"[{AGENT_NAME}] client {client_id}: a stated {key} was not recordable and was left out")
        if not kept:
            return 0
        target_inputs.record(client_id, kept, by="client_stated")
    except Exception as e:
        print(f"[{AGENT_NAME}] client {client_id}: stated figures not recorded ({type(e).__name__}: {str(e)[:120]})")
        return 0
    if kept.get("budget_ils"):
        try:
            import threading
            from core import quarter_goals_actions
            # the budget is what the internal advertising goal waited for (as the old card's click did)
            threading.Thread(target=quarter_goals_actions.set_ads_goal, args=(client_id,), name="ads-goal", daemon=True).start()
        except Exception:
            pass
    return len(kept)


def _store_captured(client_id: int, captured: dict, message: str = "", previous: str = "", answered=None) -> int:
    """Persist this turn's facts. Stored as an activity row so
    competitor_research reads them through the path every agent already uses
    (see the module docstring) — deliberately NOT a new table."""
    competitors = []
    for item in (captured.get("competitors") or [])[:10]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:120]
        url = str(item.get("url") or "").strip()[:300]
        if name or url:
            competitors.append({"name": name, "url": url})
    raw_notes = captured.get("notes")
    notes = ({str(k)[:60]: str(v)[:400] for k, v in raw_notes.items() if v}
             if isinstance(raw_notes, dict) else {})

    fields = owner_words(captured.get("business"), message)
    basis = {k: STATED for k in fields}
    for key, words in confirmed_words(captured.get("confirmed"), previous, message).items():
        if key not in fields:                       # what he said himself wins over what he only confirmed
            fields[key], basis[key] = words, CONFIRMED
    # He answered the question, but the words the model copied do not stand in his message: his WHOLE message is
    # his own words, and it is kept - so the same thing is never asked twice.
    whole = " ".join(str(message or "").split())[:400]
    confirmed_raw = captured.get("confirmed") if isinstance(captured.get("confirmed"), dict) else {}
    for key in (answered if isinstance(answered, list) else []):
        if key in FIELDS and key not in fields and len(whole) >= 2 and not confirmed_raw.get(key):
            fields[key], basis[key] = whole, STATED

    if not competitors and not notes and not fields:
        return 0
    _log_activity(client_id, CAPTURE_ACTION,
                  {"competitors": competitors, "notes": notes, "fields": fields, "basis": basis,
                   "at": datetime.now(timezone.utc).isoformat()})
    return len(competitors) + len(notes) + len(fields)
