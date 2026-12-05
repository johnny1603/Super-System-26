"""The client's organic report AS A PAGE, in the approved design (docs/design/organic-report-design.html).

core/organic_report builds the DATA (and enforces what may be shown); this module only draws it.
- The drawings (the scroll-driven vine, the vines wrapping the three track cards, the four stage icons, the flowers)
  are taken FROM THE DESIGN FILE itself, never redrawn here: the design stays the one visual source.
- The words are the design's approved Hebrew copy, in a five-language table (`T`). fr / ar / ru are our own
  translations, not yet read by a native speaker. A [data slot] of the design is never copied: it is filled from the
  data or its row is not drawn. A page that still holds one is not served (`organic_report.assert_no_slots`).
- No script. Motion is CSS only; under prefers-reduced-motion the page is static; the side vine is hidden below
  1100 px (both from the design's own stylesheet). Logical CSS properties, so Hebrew / Arabic are right-to-left and
  the other languages left-to-right from the same markup.
"""
import base64
import html
import os
import re
from functools import lru_cache

from core import organic_report

LANGS = ("he", "en", "fr", "ar", "ru")
RTL = ("he", "ar")
UNREVIEWED_LANGS = ("fr", "ar", "ru")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "docs", "design", "organic-report-design.html")
PORTRAIT = os.path.join(ROOT, "dashboard", "assets", "agents", "uri-portrait.webp")
ASK_URI = "/dashboard/?ask=website"            # opens the chat with Uri (the dashboard reads `ask`)
PROSPECTS_SHOWN = 10
ACCENT, MUTED, SOFT, DIM = "#E8502A", "#8C8780", "#C9C4BD", "#6E6A64"


def _five(he, en, fr, ar, ru):
    return {"he": he, "en": en, "fr": fr, "ar": ar, "ru": ru}


T = {
    "title": _five("דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל", "Status report and action plan — your presence on Google", "État des lieux et plan d'action — votre présence sur Google", "تقرير الوضع وخطة العمل — حضوركم في Google", "Отчёт о состоянии и план действий — ваше присутствие в Google"),
    "measured_at": _five("נמדד ב־{at} · שעון ישראל", "Measured on {at} · Israel time", "Mesuré le {at} · heure d'Israël", "تم القياس في {at} · توقيت إسرائيل", "Измерено {at} · время Израиля"),
    "uri": _five("אורי", "Uri", "Uri", "أوري", "Ури"),
    "uri_role": _five("מומחה הקידום האורגני שלכם", "Your organic search specialist", "Votre spécialiste du référencement naturel", "خبير الظهور العضوي لديكم", "Ваш специалист по органическому продвижению"),
    "open_win": _five("האתר שלכם כבר מנצח בדיוק במה שאתם הכי טובים בו — <strong>מקום {n} בגוגל על {topic}</strong>.",
                      "Your site already wins exactly where you are strongest — <strong>position {n} on Google for {topic}</strong>.",
                      "Votre site gagne déjà là où vous êtes les meilleurs — <strong>position {n} sur Google pour {topic}</strong>.",
                      "موقعكم يتصدر بالفعل في ما تتقنونه — <strong>المركز {n} في جوجل عن {topic}</strong>.",
                      "Ваш сайт уже выигрывает там, где вы сильнее всего — <strong>{n}-е место в Google по запросу {topic}</strong>."),
    "open_found": _five("האתר שלכם כבר מופיע בגוגל — <strong>מקום {n} על {topic}</strong>.",
                        "Your site already appears on Google — <strong>position {n} for {topic}</strong>.",
                        "Votre site apparaît déjà sur Google — <strong>position {n} pour {topic}</strong>.",
                        "موقعكم يظهر بالفعل في جوجل — <strong>المركز {n} عن {topic}</strong>.",
                        "Ваш сайт уже есть в Google — <strong>{n}-е место по запросу {topic}</strong>."),
    "open_more": _five("עוד {k} ביטויים שלכם כבר בעמוד הראשון, אבל לא בראשו.", "{k} more of your phrases are already on the first page, but not at its top.",
                       "{k} autres de vos expressions sont déjà en première page, mais pas en tête.", "{k} عبارات أخرى لكم في الصفحة الأولى بالفعل، لكن ليست في أعلاها.",
                       "Ещё {k} ваших запросов уже на первой странице, но не вверху."),
    "open_more_one": _five("עוד ביטוי אחד שלכם כבר בעמוד הראשון, אבל לא בראשו.", "One more of your phrases is already on the first page, but not at its top.",
                           "Une autre de vos expressions est déjà en première page, mais pas en tête.", "عبارة أخرى لكم في الصفحة الأولى بالفعل، لكن ليست في أعلاها.",
                           "Ещё один ваш запрос уже на первой странице, но не вверху."),
    "open_gap": _five("הפער הגדול ביותר: {topic} — {n} חיפושים בחודש, ואתם עדיין לא בעמוד הראשון שלו.",
                      "The biggest gap: {topic} — {n} searches a month, and you are not on its first page yet.",
                      "Le plus grand écart : {topic} — {n} recherches par mois, et vous n'êtes pas encore sur sa première page.",
                      "أكبر فجوة: {topic} — {n} عملية بحث شهريًا، ولستم بعد في صفحته الأولى.",
                      "Самый большой разрыв: {topic} — {n} запросов в месяц, а вас пока нет на первой странице."),
    "open_end": _five("הדוח הזה מראה איפה אתם עומדים היום, ומה צריך כדי לעלות.", "This report shows where you stand today, and what it takes to climb.",
                      "Ce rapport montre où vous en êtes aujourd'hui, et ce qu'il faut pour monter.", "هذا التقرير يبيّن أين تقفون اليوم، وما المطلوب للصعود.",
                      "Этот отчёт показывает, где вы сегодня и что нужно, чтобы подняться."),
    "h_best": _five("המקום שלכם<br>ב{topic}", "Your position<br>for {topic}", "Votre position<br>pour {topic}", "مركزكم<br>في {topic}", "Ваше место<br>по запросу {topic}"),
    "h_first": _five("ביטויים שבהם אתם<br>בעמוד הראשון", "Phrases where you are<br>on the first page", "Expressions où vous êtes<br>en première page", "عبارات تظهرون فيها<br>في الصفحة الأولى", "Запросы, где вы<br>на первой странице"),
    "h_score": _five("ציון בריאות האתר<br>מתוך 10", "Site health score<br>out of 10", "Score de santé du site<br>sur 10", "درجة صحة الموقع<br>من 10", "Оценка здоровья сайта<br>из 10"),
    "h_links": _five("אתרים<br>שמקשרים אליכם", "Sites<br>linking to you", "Sites<br>qui pointent vers vous", "مواقع<br>تربط إليكم", "Сайтов<br>ссылаются на вас"),
    "part_a": _five("חלק א׳", "Part A", "Partie A", "الجزء أ", "Часть А"),
    "part_a_title": _five("המצב היום", "Where things stand", "La situation aujourd'hui", "الوضع اليوم", "Положение сегодня"),
    "part_a_sub": _five("רק מה שנמדד. בלי הערכות ובלי הצעות.", "Only what was measured. No estimates and no proposals.", "Uniquement ce qui a été mesuré. Ni estimations ni propositions.",
                        "ما تم قياسه فقط. بلا تقديرات وبلا اقتراحات.", "Только измеренное. Без оценок и предложений."),
    "stand_title": _five("איפה אתם עומדים היום", "Where you stand today", "Où vous en êtes aujourd'hui", "أين تقفون اليوم", "Где вы сегодня"),
    "stand_sub": _five("כל ביטוי שנמדד בגוגל ישראל, והעבודה שהוא דורש.", "Every phrase measured on Google Israel, and the work it needs.",
                       "Chaque expression mesurée sur Google Israël, et le travail qu'elle demande.", "كل عبارة تم قياسها في جوجل إسرائيل، والعمل الذي تتطلبه.",
                       "Каждый запрос, измеренный в Google Израиль, и работа, которой он требует."),
    "c_phrase": _five("הביטוי", "Phrase", "Expression", "العبارة", "Запрос"),
    "c_searches": _five("חיפושים בחודש", "Searches a month", "Recherches par mois", "عمليات البحث شهريًا", "Запросов в месяц"),
    "c_place": _five("המקום", "Position", "Position", "المركز", "Место"),
    "c_work": _five("העבודה", "The work", "Le travail", "العمل", "Работа"),
    "also": _five("כולל גם: {list}", "Also includes: {list}", "Comprend aussi : {list}", "يشمل أيضًا: {list}", "Также включает: {list}"),
    "w_keep": _five("לשמור עליו", "Keep it", "Le conserver", "الحفاظ عليه", "Удержать"),
    "w_raise": _five("להעלות אותו", "Raise it", "Le faire monter", "رفعه", "Поднять"),
    "w_enter": _five("להיכנס אליו", "Get onto it", "Y entrer", "الدخول إليه", "Войти"),
    "p_next": _five("יימדד בדוח הבא", "Measured in the next report", "Mesuré dans le prochain rapport", "يُقاس في التقرير القادم", "Будет измерено в следующем отчёте"),
    "p_approx": _five("בערך {n}", "about {n}", "environ {n}", "حوالي {n}", "около {n}"),
    "p_approx_note": _five("מדידה אחת, לא מקום סופי", "one measurement, not a settled position", "une seule mesure, pas une position établie", "قياس واحد، ليس مركزًا نهائيًا", "одно измерение, не итоговое место"),
    "p_not_found": _five("לא בעשרת הראשונים", "Not in the first ten", "Pas dans les dix premiers", "ليس ضمن العشرة الأوائل", "Не в первой десятке"),
    "n_ai_overview": _five("אתם מופיעים בתשובת ה־AI של גוגל", "You appear in Google's AI answer", "Vous apparaissez dans la réponse IA de Google", "تظهرون في إجابة الذكاء الاصطناعي من جوجل", "Вы есть в ИИ-ответе Google"),
    "n_images": _five("אתם מופיעים בתמונות", "You appear in the images", "Vous apparaissez dans les images", "تظهرون في الصور", "Вы есть в блоке картинок"),
    "n_video": _five("אתם מופיעים בסרטונים", "You appear in the videos", "Vous apparaissez dans les vidéos", "تظهرون في الفيديوهات", "Вы есть в блоке видео"),
    "src_positions": _five("מקור: בדיקה חיה של תוצאות החיפוש בגוגל ישראל · {at}", "Source: a live check of Google Israel's search results · {at}",
                           "Source : vérification en direct des résultats de Google Israël · {at}", "المصدر: فحص مباشر لنتائج البحث في جوجل إسرائيل · {at}",
                           "Источник: живая проверка результатов поиска Google Израиль · {at}"),
    "above_title": _five("מי מדורג לפניכם", "Who ranks above you", "Qui est classé devant vous", "من يسبقكم في الترتيب", "Кто выше вас"),
    "above_sub": _five("האתרים שגוגל מציג מעליכם בביטויים של העסק שלכם, ומה יש להם שאין לכם.", "The sites Google shows above you for your business's phrases, and what they have that you do not.",
                       "Les sites que Google affiche au-dessus de vous pour vos expressions, et ce qu'ils ont de plus.", "المواقع التي يعرضها جوجل فوقكم في عبارات عملكم، وما لديها وليس لديكم.",
                       "Сайты, которые Google показывает выше вас по вашим запросам, и чем они отличаются."),
    "c_site": _five("האתר", "Site", "Site", "الموقع", "Сайт"),
    "c_before": _five("מופיע לפניכם ב־", "Appears above you in", "Apparaît devant vous dans", "يظهر قبلكم في", "Выше вас в"),
    "c_links_in": _five("קישורים נכנסים", "Incoming links", "Liens entrants", "روابط واردة", "Входящие ссылки"),
    "c_linking": _five("אתרים מקשרים", "Linking sites", "Sites référents", "مواقع رابطة", "Ссылающиеся сайты"),
    "you": _five("אתם", "You", "Vous", "أنتم", "Вы"),
    "n_phrases": _five("{n} ביטויים", "{n} phrases", "{n} expressions", "{n} عبارات", "{n} запросов"),
    "platforms": _five("פלטפורמות וזירות מסחר שמופיעות באותם ביטויים — לא מתחרים שלכם: {list}", "Platforms and marketplaces that appear for the same phrases — not your competitors: {list}",
                       "Plateformes et places de marché présentes sur les mêmes expressions — pas vos concurrents : {list}", "منصات وأسواق تظهر في العبارات نفسها — ليست منافسين لكم: {list}",
                       "Платформы и маркетплейсы по тем же запросам — не ваши конкуренты: {list}"),
    "src_above": _five("מקור: תוצאות החיפוש ובדיקת הקישורים של האתרים שלפניכם · {at}", "Source: the search results and a link check of the sites above you · {at}",
                       "Source : résultats de recherche et vérification des liens des sites devant vous · {at}", "المصدر: نتائج البحث وفحص روابط المواقع التي تسبقكم · {at}",
                       "Источник: результаты поиска и проверка ссылок сайтов выше вас · {at}"),
    "site_title": _five("מצב האתר עצמו", "The site itself", "Le site lui-même", "حالة الموقع نفسه", "Сам сайт"),
    "stars": _five("{n} כוכבים מתוך חמישה", "{n} stars out of five", "{n} étoiles sur cinq", "{n} نجوم من خمس", "{n} звёзд из пяти"),
    "base_0": _five("בסיס טוב.", "A good base.", "Une bonne base.", "أساس جيد.", "Хорошая основа."),
    "base_1": _five("בסיס טוב, עם תיקון ברור אחד שמעכב אותו.", "A good base, with one clear fix holding it back.", "Une bonne base, avec une correction claire qui la freine.",
                    "أساس جيد، مع إصلاح واضح واحد يعيقه.", "Хорошая основа, но одно явное исправление её сдерживает."),
    "base_n": _five("בסיס טוב, עם {n} תיקונים ברורים שמעכבים אותו.", "A good base, with {n} clear fixes holding it back.", "Une bonne base, avec {n} corrections claires qui la freinent.",
                    "أساس جيد، مع {n} إصلاحات واضحة تعيقه.", "Хорошая основа, но {n} явных исправления её сдерживают."),
    "score_note": _five("הציון הוא ציון הסריקה של עמוד הבית, {n} מתוך 100 · נמדד ב־{at}", "The score is the home page's crawl score, {n} out of 100 · measured on {at}",
                        "Le score est celui de l'analyse de la page d'accueil, {n} sur 100 · mesuré le {at}", "الدرجة هي درجة فحص الصفحة الرئيسية، {n} من 100 · تم القياس في {at}",
                        "Оценка — результат проверки главной страницы, {n} из 100 · измерено {at}"),
    "pages_scope": _five("נסרקו {n} דפים, לא כל האתר.", "{n} pages were checked, not the whole site.", "{n} pages ont été analysées, pas tout le site.", "تم فحص {n} صفحات، وليس الموقع كله.",
                         "Проверено страниц: {n}, не весь сайт."),
    "pages_scope_one": _five("נסרק דף אחד, לא כל האתר.", "One page was checked, not the whole site.", "Une page a été analysée, pas tout le site.", "تم فحص صفحة واحدة، وليس الموقع كله.",
                             "Проверена одна страница, не весь сайт."),
    "n_phrases_one": _five("ביטוי אחד", "one phrase", "une expression", "عبارة واحدة", "один запрос"),
    "r_two_hosts": _five("האתר שלכם עונה גם בכתובת נוספת ({hosts}), וגוגל רואה שני אתרים במקום אחד", "Your site also answers at another address ({hosts}), so Google sees two sites instead of one",
                         "Votre site répond aussi à une autre adresse ({hosts}) : Google voit deux sites au lieu d'un", "موقعكم يعمل أيضًا على عنوان آخر ({hosts})، فيرى جوجل موقعين بدل موقع واحد",
                         "Ваш сайт открывается и по другому адресу ({hosts}) — Google видит два сайта вместо одного"),
    "v_fix_first": _five("התיקון הראשון", "The first fix", "La première correction", "الإصلاح الأول", "Первое исправление"),
    "r_clean_site": _five("האתר נקי: מאובטח, בלי שגיאות ובלי קישורים שבורים", "The site is clean: secure, no errors and no broken links", "Le site est propre : sécurisé, sans erreurs ni liens cassés",
                          "الموقع نظيف: آمن، بلا أخطاء وبلا روابط معطلة", "Сайт чист: защищён, без ошибок и битых ссылок"),
    "r_structured_data": _five("הסימון שמסביר לגוגל מה יש בדף — מוצר, מחיר, עסק", "The markup that tells Google what is on a page — product, price, business",
                               "Le balisage qui explique à Google le contenu d'une page — produit, prix, entreprise", "الترميز الذي يشرح لجوجل ما في الصفحة — منتج، سعر، نشاط",
                               "Разметка, объясняющая Google, что на странице — товар, цена, компания"),
    "r_sitemap": _five("דפים שלא מופיעים במפת האתר", "Pages missing from the sitemap", "Pages absentes du plan du site", "صفحات غير موجودة في خريطة الموقع", "Страницы, которых нет в карте сайта"),
    "r_internal_links": _five("קישורים פנימיים: דפים שאף דף אחר באתר לא מוביל אליהם", "Internal links: pages no other page of the site leads to", "Liens internes : pages vers lesquelles aucune autre page ne mène",
                              "روابط داخلية: صفحات لا تقود إليها أي صفحة أخرى في الموقع", "Внутренние ссылки: страницы, на которые не ведёт ни одна другая"),
    "r_mobile_speed": _five("מהירות בטלפון נייד", "Speed on a mobile phone", "Vitesse sur mobile", "السرعة على الهاتف المحمول", "Скорость на телефоне"),
    "r_incoming_links": _five("קישורים שמגיעים אליכם מאתרים אחרים", "Links reaching you from other sites", "Liens qui vous arrivent d'autres sites", "روابط تصلكم من مواقع أخرى", "Ссылки на вас с других сайтов"),
    "v_ok": _five("תקין", "In order", "En ordre", "سليم", "В порядке"),
    "v_pages_issue": _five("נמצא ב־{n} מתוך {t} דפים", "Found on {n} of {t} pages", "Trouvé sur {n} pages sur {t}", "وُجد في {n} من {t} صفحات", "Найдено на {n} из {t} страниц"),
    "v_missing_all": _five("חסר בכל הדפים", "Missing on every page", "Absent de toutes les pages", "مفقود في كل الصفحات", "Нет ни на одной странице"),
    "v_missing_some": _five("חסר ב־{n} מתוך {t} דפים", "Missing on {n} of {t} pages", "Absent de {n} pages sur {t}", "مفقود في {n} من {t} صفحات", "Нет на {n} из {t} страниц"),
    "v_no_sitemap": _five("אין מפת אתר", "No sitemap", "Pas de plan du site", "لا توجد خريطة موقع", "Карты сайта нет"),
    "v_pages": _five("{n} מתוך {t} דפים", "{n} of {t} pages", "{n} pages sur {t}", "{n} من {t} صفحات", "{n} из {t} страниц"),
    "v_speed": _five("{n} מתוך 100", "{n} out of 100", "{n} sur 100", "{n} من 100", "{n} из 100"),
    "v_links": _five("{l} קישורים, {s} אתרים", "{l} links, {s} sites", "{l} liens, {s} sites", "{l} روابط، {s} مواقع", "{l} ссылок, {s} сайтов"),
    "src_site": _five("מקור: סריקה של דפי האתר ובדיקת הקישורים אליו · {at}", "Source: a crawl of the site's pages and a check of the links to it · {at}",
                      "Source : analyse des pages du site et vérification des liens vers lui · {at}", "المصدر: فحص صفحات الموقع والروابط المؤدية إليه · {at}",
                      "Источник: проверка страниц сайта и ссылок на него · {at}"),
    "part_b": _five("חלק ב׳", "Part B", "Partie B", "الجزء ب", "Часть Б"),
    "part_b_title": _five("ההצעה", "The proposal", "La proposition", "الاقتراح", "Предложение"),
    "part_b_sub": _five("מה אפשר לעשות עם המצב הזה, מה זה דורש, ולאן זה יכול להגיע.", "What can be done with this situation, what it takes, and where it can reach.",
                        "Ce qu'on peut faire de cette situation, ce que cela demande, et jusqu'où cela peut aller.", "ما يمكن فعله بهذا الوضع، وما يتطلبه، وإلى أين يمكن أن يصل.",
                        "Что можно сделать, чего это требует и к чему может привести."),
    "aud_title": _five("מי קונה אצלכם ומה הם מחפשים", "Who buys from you and what they search for", "Qui achète chez vous et ce qu'ils recherchent", "من يشتري منكم وعمّا يبحثون", "Кто у вас покупает и что они ищут"),
    "aud_stated": _five("כפי שאמרתם לנו", "As you told us", "Comme vous nous l'avez dit", "كما أخبرتمونا", "Как вы нам сказали"),
    "aud_confirmed": _five("אישרתם", "You confirmed", "Vous avez confirmé", "أكدتم", "Вы подтвердили"),
    "aud_searches": _five("חיפושים בחודש", "searches a month", "recherches par mois", "عملية بحث شهريًا", "запросов в месяц"),
    "aud_phrases": _five("הביטויים המובילים", "Leading phrases", "Expressions principales", "العبارات الرائدة", "Главные запросы"),
    "aud_peak": _five("חודשי השיא", "Peak months", "Mois de pointe", "أشهر الذروة", "Пиковые месяцы"),
    "market_title": _five("השוק שלכם, במספרים", "Your market, in numbers", "Votre marché, en chiffres", "سوقكم بالأرقام", "Ваш рынок в цифрах"),
    "market_total": _five("חיפושים בחודש בישראל, בביטויים של העסק שלכם", "searches a month in Israel, for your business's phrases", "recherches par mois en Israël, sur vos expressions",
                          "عملية بحث شهريًا في إسرائيل، في عبارات عملكم", "запросов в месяц в Израиле по вашим запросам"),
    "market_sub": _five("אלה אנשים שמקלידים את זה בגוגל כל חודש. השאלה היחידה היא אצל מי הם נוחתים.", "These are people typing this into Google every month. The only question is where they land.",
                        "Ce sont des gens qui tapent cela dans Google chaque mois. La seule question est chez qui ils arrivent.", "هؤلاء أشخاص يكتبون ذلك في جوجل كل شهر. السؤال الوحيد: عند من يصلون.",
                        "Это люди, которые каждый месяц вводят это в Google. Вопрос лишь в том, к кому они попадают."),
    "src_market": _five("מקור: נתוני החיפוש של גוגל, ממוצע חודשי, ישראל ועברית · {at}", "Source: Google's search data, monthly average, Israel and Hebrew · {at}",
                        "Source : données de recherche de Google, moyenne mensuelle, Israël et hébreu · {at}", "المصدر: بيانات البحث من جوجل، متوسط شهري، إسرائيل والعبرية · {at}",
                        "Источник: данные поиска Google, среднее за месяц, Израиль и иврит · {at}"),
    "months_line": _five("שלושת החודשים האחרונים, חודש־חודש, כדי לראות לאן הביקוש הולך ואיפה החגים מזיזים אותו.", "The last three months, month by month, to see where demand is going and where the holidays move it.",
                         "Les trois derniers mois, mois par mois, pour voir où va la demande et où les fêtes la déplacent.", "الأشهر الثلاثة الأخيرة، شهرًا بشهر، لنرى إلى أين يتجه الطلب وأين تحركه الأعياد.",
                         "Последние три месяца, по месяцам: куда движется спрос и где его сдвигают праздники."),
    "season": _five("חודשי השיא בביטויים שלכם: {months}.", "The peak months for your phrases: {months}.", "Les mois de pointe pour vos expressions : {months}.", "أشهر الذروة في عباراتكم: {months}.",
                    "Пиковые месяцы по вашим запросам: {months}."),
    "paid": _five("קליק ממומן בביטויים שלכם עולה היום <strong>{low} עד {high}</strong>. מבקר שמגיע מתוצאה אורגנית לא עולה לכם על כל כניסה. <strong class=\"ac\">זה ההבדל בין לשכור תנועה לבין להחזיק בה.</strong>",
                  "A paid click on your phrases costs <strong>{low} to {high}</strong> today. A visitor who arrives from an organic result does not cost you per visit. <strong class=\"ac\">That is the difference between renting traffic and owning it.</strong>",
                  "Un clic payant sur vos expressions coûte aujourd'hui <strong>{low} à {high}</strong>. Un visiteur venu d'un résultat naturel ne vous coûte rien à chaque visite. <strong class=\"ac\">C'est la différence entre louer du trafic et le posséder.</strong>",
                  "النقرة المدفوعة في عباراتكم تكلّف اليوم <strong>{low} إلى {high}</strong>. الزائر القادم من نتيجة عضوية لا يكلّفكم عن كل زيارة. <strong class=\"ac\">هذا هو الفرق بين استئجار الزيارات وامتلاكها.</strong>",
                  "Платный клик по вашим запросам стоит сегодня <strong>{low} – {high}</strong>. Посетитель из органической выдачи не стоит вам денег за каждый визит. <strong class=\"ac\">В этом разница между арендой трафика и владением им.</strong>"),
    "pros_title": _five("אתרים שיכולים לקשר אליכם", "Sites that can link to you", "Des sites qui peuvent pointer vers vous", "مواقع يمكن أن تربط إليكم", "Сайты, которые могут на вас сослаться"),
    "pros_sub": _five("אתרים שכבר מקשרים למי שמדורג לפניכם, ולא אליכם. לכל אחד מהם פונים פעם אחת, באישור שלכם. אנחנו לא קונים קישורים.",
                      "Sites that already link to those ranked above you, and not to you. Each is approached once, with your approval. We do not buy links.",
                      "Des sites qui pointent déjà vers ceux classés devant vous, et pas vers vous. Chacun est contacté une fois, avec votre accord. Nous n'achetons pas de liens.",
                      "مواقع تربط بالفعل بمن يسبقكم، وليس بكم. يُتواصل مع كل منها مرة واحدة، بموافقتكم. نحن لا نشتري روابط.",
                      "Сайты, которые уже ссылаются на тех, кто выше вас, но не на вас. К каждому обращаемся один раз, с вашего согласия. Ссылки мы не покупаем."),
    "c_links_to": _five("מקשר היום ל־", "Links today to", "Pointe aujourd'hui vers", "يربط اليوم إلى", "Сейчас ссылается на"),
    "pros_note": _five("הרשימה המלאה: {n} אתרים. מקור: השוואת הקישורים שלכם מול האתרים שלפניכם · {at}", "The full list: {n} sites. Source: your links compared with the sites above you · {at}",
                       "La liste complète : {n} sites. Source : comparaison de vos liens avec ceux des sites devant vous · {at}", "القائمة الكاملة: {n} مواقع. المصدر: مقارنة روابطكم بروابط المواقع التي تسبقكم · {at}",
                       "Полный список: {n} сайтов. Источник: сравнение ваших ссылок со ссылками сайтов выше вас · {at}"),
    "plan_title": _five("מה אנחנו עושים, ובאיזה סדר", "What we do, and in what order", "Ce que nous faisons, et dans quel ordre", "ما نفعله، وبأي ترتيب", "Что мы делаем и в каком порядке"),
    "plan_sub": _five("בצמח לא מדלגים על שלבים. כל המשימות כאן עלינו. איפה שצריך אתכם, זה מסומן.", "A plant does not skip stages. Every task here is ours. Where we need you, it is marked.",
                      "Une plante ne saute pas d'étapes. Toutes les tâches ici sont pour nous. Là où nous avons besoin de vous, c'est indiqué.", "النبتة لا تتخطى المراحل. كل المهام هنا علينا. وحيث نحتاجكم، ذلك مُشار إليه.",
                      "Растение не пропускает стадий. Все задачи здесь — наши. Где нужны вы, это отмечено."),
    "st1_when": _five("חודש ראשון", "First month", "Premier mois", "الشهر الأول", "Первый месяц"),
    "st2_when": _five("חודשים 1–2", "Months 1–2", "Mois 1–2", "الشهران 1–2", "Месяцы 1–2"),
    "st3_when": _five("חודשים 2–4", "Months 2–4", "Mois 2–4", "الأشهر 2–4", "Месяцы 2–4"),
    "st4_when": _five("מחודש 4 והלאה", "From month 4 on", "À partir du mois 4", "من الشهر الرابع فصاعدًا", "С 4-го месяца"),
    "i_redirect_host": _five("איחוד שתי הכתובות של האתר לכתובת אחת", "Joining the site's two addresses into one", "Réunir les deux adresses du site en une seule",
                             "توحيد عنواني الموقع في عنوان واحد", "Объединение двух адресов сайта в один"),
    "i_add_schema": _five("הוספת הסימון שמסביר לגוגל מה יש בכל דף", "Adding the markup that tells Google what is on each page", "Ajouter le balisage qui explique à Google le contenu de chaque page",
                          "إضافة الترميز الذي يشرح لجوجل ما في كل صفحة", "Добавление разметки, объясняющей Google содержимое каждой страницы"),
    "i_fix_cannibalisation": _five("הפרדה בין דפים שמתחרים זה בזה על אותו ביטוי", "Separating pages that compete with each other for the same phrase",
                                   "Séparer les pages qui se concurrencent sur la même expression", "الفصل بين صفحات تتنافس على العبارة نفسها",
                                   "Разведение страниц, конкурирующих между собой за один запрос"),
    "i_connect": _five("חיבור נתוני גוגל על האתר", "Connecting Google's data about the site", "Connexion des données de Google sur le site", "ربط بيانات جوجل عن الموقع", "Подключение данных Google о сайте"),
    "m_one_click": _five("· לחיצה אחת שלכם", "· one click from you", "· un clic de votre part", "· نقرة واحدة منكم", "· один ваш клик"),
    "i_new_page": _five("דף ייעודי לביטוי «{lead}»", "A dedicated page for “{lead}”", "Une page dédiée à « {lead} »", "صفحة مخصصة لعبارة «{lead}»", "Отдельная страница под запрос «{lead}»"),
    "i_strengthen": _five("חיזוק הדף שעונה על «{lead}»: כותרות, תיאורים ותוכן", "Strengthening the page that answers “{lead}”: titles, descriptions and content",
                          "Renforcer la page qui répond à « {lead} » : titres, descriptions et contenu", "تقوية الصفحة التي تجيب عن «{lead}»: عناوين وأوصاف ومحتوى",
                          "Усиление страницы под запрос «{lead}»: заголовки, описания и текст"),
    "m_before_live": _five("· אישור שלכם לפני שעולה", "· your approval before it goes live", "· votre accord avant la mise en ligne", "· موافقتكم قبل النشر", "· ваше согласие до публикации"),
    "i_articles": _five("מאמרים לאתר — היקף התוכן החודשי תלוי בשימוש בקרדיטים", "Articles for the site — the monthly content volume depends on credit use",
                        "Articles pour le site — le volume mensuel de contenu dépend de l'utilisation des crédits", "مقالات للموقع — حجم المحتوى الشهري يعتمد على استخدام الأرصدة",
                        "Статьи для сайта — месячный объём контента зависит от расхода кредитов"),
    "m_each_draft": _five("· אישור שלכם לכל טיוטה", "· your approval for every draft", "· votre accord pour chaque brouillon", "· موافقتكم على كل مسودة", "· ваше согласие на каждый черновик"),
    "i_internal": _five("קישורים פנימיים בין דפי המוצר והמאמרים", "Internal links between the product pages and the articles", "Liens internes entre les pages produit et les articles",
                        "روابط داخلية بين صفحات المنتجات والمقالات", "Внутренние ссылки между страницами товаров и статьями"),
    "i_outreach": _five("פנייה אחת לכל אתר שמקשר למי שלפניכם ולא אליכם", "One approach to each site that links to those above you and not to you", "Une prise de contact avec chaque site qui pointe vers ceux devant vous et pas vers vous",
                        "تواصل واحد مع كل موقع يربط بمن يسبقكم وليس بكم", "Одно обращение к каждому сайту, который ссылается на тех, кто выше, но не на вас"),
    "m_each_approach": _five("· אישור שלכם לכל פנייה", "· your approval for every approach", "· votre accord pour chaque prise de contact", "· موافقتكم على كل تواصل", "· ваше согласие на каждое обращение"),
    "i_remeasure": _five("מדידה חוזרת כל חודש, ודוח שמראה מה זז", "A new measurement every month, and a report showing what moved", "Une nouvelle mesure chaque mois, et un rapport qui montre ce qui a bougé",
                         "قياس جديد كل شهر، وتقرير يبيّن ما تحرك", "Новое измерение каждый месяц и отчёт о том, что сдвинулось"),
    "i_update": _five("עדכון דפים לפי מה שהמדידה מראה", "Updating pages by what the measurement shows", "Mise à jour des pages selon ce que montre la mesure", "تحديث الصفحات وفق ما يُظهره القياس",
                      "Обновление страниц по результатам измерений"),
    "i_expand": _five("הרחבה לביטויים חדשים שהמדידה חושפת", "Expanding to new phrases the measurement reveals", "Extension aux nouvelles expressions que la mesure révèle", "التوسع إلى عبارات جديدة يكشفها القياس",
                      "Расширение на новые запросы, которые выявляет измерение"),
    "need_title": _five("מה אנחנו צריכים מכם", "What we need from you", "Ce dont nous avons besoin de vous", "ما نحتاجه منكم", "Что нам нужно от вас"),
    "need_1": _five("לאשר טיוטות של דפים ומאמרים לפני שהם עולים לאתר.", "Approve drafts of pages and articles before they go on the site.", "Approuver les brouillons de pages et d'articles avant leur mise en ligne.",
                    "الموافقة على مسودات الصفحات والمقالات قبل نشرها في الموقع.", "Утверждать черновики страниц и статей до публикации."),
    "need_2": _five("לחיצה אחת לחיבור נתוני גוגל על האתר.", "One click to connect Google's data about the site.", "Un clic pour connecter les données de Google sur le site.", "نقرة واحدة لربط بيانات جوجل عن الموقع.",
                    "Один клик, чтобы подключить данные Google о сайте."),
    "need_3": _five("לאשר כל פנייה לאתר אחר לפני שהיא נשלחת.", "Approve every approach to another site before it is sent.", "Approuver chaque prise de contact avec un autre site avant son envoi.",
                    "الموافقة على كل تواصل مع موقع آخر قبل إرساله.", "Утверждать каждое обращение к другому сайту до отправки."),
    "need_end": _five("זה הכול. כל השאר נעשה בלי שתצטרכו לגעת בו.", "That is all. Everything else is done without you having to touch it.", "C'est tout. Le reste se fait sans que vous ayez à y toucher.",
                      "هذا كل شيء. الباقي يُنجز دون أن تحتاجوا إلى لمسه.", "Это всё. Остальное делается без вашего участия."),
    "stop_title": _five("מתי נעצור ונשנה כיוון", "When we stop and change direction", "Quand nous arrêtons et changeons de cap", "متى نتوقف ونغيّر الاتجاه", "Когда мы остановимся и сменим направление"),
    "stop_dated": _five("אם עד <strong>{date}</strong> אף אחד משלושת הביטויים המובילים לא זז אפילו מקום אחד, אנחנו עוצרים את הכיוון הזה ובונים אחר. זה כתוב כאן מראש כדי שתדעו שאנחנו מודדים את עצמנו.",
                        "If by <strong>{date}</strong> none of the three leading phrases has moved even one place, we stop this direction and build another. It is written here in advance so you know we measure ourselves.",
                        "Si d'ici le <strong>{date}</strong> aucune des trois expressions principales n'a bougé d'une seule place, nous arrêtons cette direction et en construisons une autre. C'est écrit ici à l'avance pour que vous sachiez que nous nous mesurons nous-mêmes.",
                        "إذا لم تتحرك أيٌّ من العبارات الثلاث الرائدة ولو مركزًا واحدًا حتى <strong>{date}</strong>، نوقف هذا الاتجاه ونبني غيره. كُتب هذا هنا مسبقًا لتعلموا أننا نقيس أنفسنا.",
                        "Если к <strong>{date}</strong> ни один из трёх главных запросов не сдвинется хотя бы на одно место, мы останавливаем это направление и строим другое. Это написано заранее, чтобы вы знали: мы измеряем себя сами."),
    "stop_rule": _five("אם שלושה חודשים אחרי שנסכם יחד את היעדים אף אחד משלושת הביטויים המובילים לא זז אפילו מקום אחד, אנחנו עוצרים את הכיוון הזה ובונים אחר. התאריך ייכתב כאן ביום שהיעדים יסוכמו.",
                       "If three months after we agree the goals together none of the three leading phrases has moved even one place, we stop this direction and build another. The date is written here on the day the goals are agreed.",
                       "Si trois mois après avoir convenu ensemble des objectifs aucune des trois expressions principales n'a bougé d'une seule place, nous arrêtons cette direction et en construisons une autre. La date sera inscrite ici le jour où les objectifs seront convenus.",
                       "إذا لم تتحرك أيٌّ من العبارات الثلاث الرائدة ولو مركزًا واحدًا بعد ثلاثة أشهر من اتفاقنا معًا على الأهداف، نوقف هذا الاتجاه ونبني غيره. يُكتب التاريخ هنا يوم الاتفاق على الأهداف.",
                       "Если через три месяца после того, как мы вместе согласуем цели, ни один из трёх главных запросов не сдвинется хотя бы на одно место, мы останавливаем это направление и строим другое. Дата появится здесь в день согласования целей."),
    "no_promise": _five("אף אחד לא יכול להבטיח מיקום בגוגל, ומי שמבטיח לכם מוכר לכם משהו אחר.", "Nobody can promise a position on Google, and whoever promises you one is selling you something else.",
                        "Personne ne peut promettre une position sur Google, et celui qui vous en promet une vous vend autre chose.", "لا أحد يستطيع أن يعد بمركز في جوجل، ومن يعدكم بذلك يبيعكم شيئًا آخر.",
                        "Никто не может обещать место в Google, а тот, кто обещает, продаёт вам что-то другое."),
    "tracks_title": _five("אם נערכים נכון: שלושה מסלולים", "If we prepare right: three tracks", "Si l'on se prépare bien : trois parcours", "إذا استعددنا جيدًا: ثلاثة مسارات", "Если подготовиться правильно: три пути"),
    "tracks_sub": _five("לא תחזית. באורגני אף אחד לא יודע מראש מקום ותאריך. זה מה שכל רמת השקעה דורשת ומה היא פותחת.", "Not a forecast. In organic search nobody knows a position and a date in advance. This is what each level of investment takes and what it opens.",
                        "Pas une prévision. En référencement naturel, personne ne connaît à l'avance une position et une date. Voici ce que chaque niveau d'investissement demande et ce qu'il ouvre.",
                        "ليست توقعًا. في البحث العضوي لا أحد يعرف مسبقًا مركزًا وتاريخًا. هذا ما يتطلبه كل مستوى استثمار وما يفتحه.",
                        "Не прогноз. В органике никто заранее не знает место и дату. Вот чего требует каждый уровень вложений и что он открывает."),
    "needs": _five("מה זה דורש", "What it takes", "Ce que cela demande", "ما يتطلبه", "Чего это требует"),
    "opens": _five("מה זה פותח", "What it opens", "Ce que cela ouvre", "ما يفتحه", "Что это открывает"),
    "t1": _five("יסודות", "Foundations", "Fondations", "الأساسات", "Основа"),
    "t1_needs": _five("התיקונים הטכניים בלבד: סימון בדפי המוצר ומפת אתר מלאה.", "The technical fixes only: markup on the product pages and a full sitemap.", "Uniquement les corrections techniques : balisage des pages produit et plan du site complet.",
                      "الإصلاحات التقنية فقط: ترميز صفحات المنتجات وخريطة موقع كاملة.", "Только технические исправления: разметка на страницах товаров и полная карта сайта."),
    "t1_opens": _five("גוגל מבין את הדפים שכבר יש לכם. שומר על המקומות שכבר השגתם.", "Google understands the pages you already have. Keeps the positions you already reached.",
                      "Google comprend les pages que vous avez déjà. Conserve les positions déjà obtenues.", "جوجل يفهم الصفحات التي لديكم بالفعل. يحافظ على المراكز التي حققتموها.",
                      "Google понимает уже имеющиеся страницы. Удерживает достигнутые места."),
    "t2": _five("יסודות ותוכן", "Foundations and content", "Fondations et contenu", "الأساسات والمحتوى", "Основа и контент"),
    "t2_needs": _five("ועוד דפים ייעודיים לביטויים שאין להם היום דף, ומאמרים לאישורכם.", "Plus dedicated pages for the phrases that have no page today, and articles for your approval.",
                      "Plus des pages dédiées aux expressions qui n'ont pas de page aujourd'hui, et des articles soumis à votre accord.", "إضافةً إلى صفحات مخصصة للعبارات التي لا صفحة لها اليوم، ومقالات لموافقتكم.",
                      "Плюс отдельные страницы под запросы, у которых их сейчас нет, и статьи на ваше утверждение."),
    "t2_opens": _five("כניסה לביטויים שאתם לא מופיעים בהם היום.", "Entry into phrases you do not appear for today.", "L'entrée sur des expressions où vous n'apparaissez pas aujourd'hui.", "الدخول إلى عبارات لا تظهرون فيها اليوم.",
                      "Выход на запросы, по которым вас сейчас нет."),
    "t3": _five("המסלול המלא", "The full track", "Le parcours complet", "المسار الكامل", "Полный путь"),
    "t3_needs": _five("ועוד פנייה לאתרים שמקשרים למי שלפניכם ולא אליכם.", "Plus approaching the sites that link to those above you and not to you.", "Plus la prise de contact avec les sites qui pointent vers ceux devant vous et pas vers vous.",
                      "إضافةً إلى التواصل مع المواقع التي تربط بمن يسبقكم وليس بكم.", "Плюс обращение к сайтам, которые ссылаются на тех, кто выше, но не на вас."),
    "t3_opens": _five("תחרות על הביטויים הגדולים בתחום שלכם.", "Competing for the big phrases in your field.", "La concurrence sur les grandes expressions de votre domaine.", "المنافسة على العبارات الكبرى في مجالكم.",
                      "Борьба за крупные запросы в вашей сфере."),
    "fc_title": _five("לאן זה יכול להגיע, עם עבודה רציפה", "Where this can reach, with continuous work", "Jusqu'où cela peut aller, avec un travail continu", "إلى أين يمكن أن يصل، مع عمل متواصل", "К чему это может прийти при постоянной работе"),
    "fc_sub": _five("הערכה, לא הבטחה. כל טווח מתחיל בתרחיש שמרני ונגמר באופטימי, וככל שמסתכלים רחוק יותר הטווח רחב יותר.", "An estimate, not a promise. Each range starts at a conservative scenario and ends at an optimistic one, and the further out we look the wider it is.",
                    "Une estimation, pas une promesse. Chaque fourchette part d'un scénario prudent et finit à un scénario optimiste ; plus on regarde loin, plus elle est large.",
                    "تقدير لا وعد. كل نطاق يبدأ بسيناريو متحفظ وينتهي بمتفائل، وكلما نظرنا أبعد اتسع النطاق.",
                    "Оценка, не обещание. Каждый диапазон начинается с осторожного сценария и заканчивается оптимистичным; чем дальше горизонт, тем он шире."),
    "fc_six_months": _five("חצי שנה", "Six months", "Six mois", "نصف سنة", "Полгода"),
    "fc_year": _five("שנה", "A year", "Un an", "سنة", "Год"),
    "fc_two_years": _five("שנתיים", "Two years", "Deux ans", "سنتان", "Два года"),
    "fc_six_months_sub": _five("היסודות והדפים באוויר", "The foundations and the pages are live", "Les fondations et les pages sont en ligne", "الأساسات والصفحات منشورة", "Основа и страницы запущены"),
    "fc_year_sub": _five("תוכן וקישורים", "Content and links", "Contenu et liens", "المحتوى والروابط", "Контент и ссылки"),
    "fc_two_years_sub": _five("נוכחות מבוססת בתחום", "An established presence in the field", "Une présence établie dans le domaine", "حضور راسخ في المجال", "Устойчивое присутствие в сфере"),
    "fc_range": _five("{low} עד {high}", "{low} to {high}", "{low} à {high}", "{low} إلى {high}", "{low} – {high}"),
    "fc_unit": _five("כניסות בחודש מגוגל", "visits a month from Google", "visites par mois depuis Google", "زيارة شهريًا من جوجل", "визитов в месяц из Google"),
    "fc_how": _five("איך זה מחושב: נפח החיפוש שנמדד בכל ביטוי, כפול שיעור ההקלקה החציוני לפי מקום בתוצאות ({source}, {period}; המדגם אינו ישראלי), בשלוש הנחות על המקום שנגיע אליו — מקום 3, מקום 2 ומקום 1.",
                    "How it is computed: the measured search volume of each phrase, times the median click-through rate by position in the results ({source}, {period}; the sample is not Israeli), under three assumptions about the position reached — position 3, position 2 and position 1.",
                    "Mode de calcul : le volume de recherche mesuré de chaque expression, multiplié par le taux de clic médian selon la position ({source}, {period} ; l'échantillon n'est pas israélien), selon trois hypothèses de position atteinte — position 3, position 2 et position 1.",
                    "طريقة الحساب: حجم البحث المقاس لكل عبارة، مضروبًا في معدل النقر الوسيط حسب المركز في النتائج ({source}، {period}؛ العينة ليست إسرائيلية)، بثلاثة افتراضات للمركز الذي نبلغه — المركز 3 والمركز 2 والمركز 1.",
                    "Как считается: измеренный объём поиска по каждому запросу, умноженный на медианную кликабельность по позиции ({source}, {period}; выборка не израильская), при трёх допущениях о достигнутом месте — 3-е, 2-е и 1-е."),
    "fc_period": _five("חציונים למאי–אוגוסט 2026", "medians for May–August 2026", "médianes de mai à août 2026", "وسيطات مايو–أغسطس 2026", "медианы за май–август 2026"),
    "fc_not_goal": _five("זו לא התחייבות ולא היעד שלכם. היעדים לשלושת החודשים הראשונים נקבעים איתכם בנפרד, ורק עליהם אנחנו מתחייבים.", "This is not a commitment and not your goal. The goals for the first three months are set with you separately, and only to them do we commit.",
                         "Ce n'est ni un engagement ni votre objectif. Les objectifs des trois premiers mois sont fixés avec vous séparément, et c'est sur eux seuls que nous nous engageons.",
                         "هذا ليس التزامًا وليس هدفكم. أهداف الأشهر الثلاثة الأولى تُحدَّد معكم على حدة، ونلتزم بها وحدها.",
                         "Это не обязательство и не ваша цель. Цели на первые три месяца согласуются с вами отдельно, и только за них мы отвечаем."),
    "nc_title": _five("מה עוד לא מחובר", "What is not connected yet", "Ce qui n'est pas encore connecté", "ما لم يُربط بعد", "Что ещё не подключено"),
    "nc_1": _five("כמה אנשים ראו אתכם בגוגל, כמה לחצו, ומה הם חיפשו רגע לפני שהגיעו — את זה רק הנתונים של גוגל על האתר שלכם יכולים לומר, <strong>ואנחנו לא מעריכים במקומם</strong>.",
                  "How many people saw you on Google, how many clicked, and what they searched just before arriving — only Google's own data about your site can say, <strong>and we do not estimate in its place</strong>.",
                  "Combien de personnes vous ont vu sur Google, combien ont cliqué, et ce qu'elles cherchaient juste avant d'arriver — seules les données de Google sur votre site peuvent le dire, <strong>et nous n'estimons pas à leur place</strong>.",
                  "كم شخصًا رآكم في جوجل، وكم نقر، وعمّ بحثوا قبل وصولهم — هذا لا تقوله إلا بيانات جوجل عن موقعكم، <strong>ونحن لا نقدّر بدلًا منها</strong>.",
                  "Сколько людей увидели вас в Google, сколько кликнули и что они искали перед этим — это могут сказать только данные Google о вашем сайте, <strong>и мы не оцениваем вместо них</strong>."),
    "nc_2": _five("ברגע שזה מחובר, הדוח הבא יראה לא רק איפה אתם מופיעים אלא גם מי באמת נכנס ועל מה. אנחנו נדאג לחיבור, זה לא דורש מכם כלום מעבר לאישור.",
                  "Once it is connected, the next report shows not only where you appear but also who really came in and for what. We take care of the connection; it needs nothing from you beyond an approval.",
                  "Une fois la connexion faite, le prochain rapport montrera non seulement où vous apparaissez mais aussi qui est réellement venu et pour quoi. Nous nous occupons de la connexion ; elle ne vous demande rien d'autre qu'un accord.",
                  "عند الربط، سيُظهر التقرير القادم ليس فقط أين تظهرون بل أيضًا من دخل فعلًا ولماذا. نحن نتولى الربط؛ لا يتطلب منكم سوى الموافقة.",
                  "Когда данные будут подключены, следующий отчёт покажет не только где вы видны, но и кто действительно пришёл и по какому запросу. Подключением займёмся мы; от вас нужно только согласие."),
    "close": _five("הדוח הזה שלכם, ואין בו שורה שאי אפשר לשאול עליה. אם משהו לא ברור או שאתם רוצים להבין למה בחרתי דווקא בביטויים האלה — תכתבו לי.",
                   "This report is yours, and there is no line in it you cannot ask about. If something is unclear, or you want to understand why I chose these phrases — write to me.",
                   "Ce rapport est le vôtre, et il n'y a pas une ligne sur laquelle vous ne puissiez poser de question. Si quelque chose n'est pas clair, ou si vous voulez comprendre pourquoi j'ai choisi ces expressions — écrivez-moi.",
                   "هذا التقرير لكم، وليس فيه سطر لا يمكن السؤال عنه. إن كان شيء غير واضح أو أردتم أن تفهموا لماذا اخترت هذه العبارات تحديدًا — اكتبوا لي.",
                   "Этот отчёт ваш, и в нём нет строки, о которой нельзя спросить. Если что-то неясно или вы хотите понять, почему я выбрал именно эти запросы — напишите мне."),
    "ask": _five("לשאול את אורי", "Ask Uri", "Demander à Uri", "اسألوا أوري", "Спросить Ури"),
    "foot_by": _five("נכתב על ידי אורי, מומחה הקידום האורגני · uallak", "Written by Uri, organic search specialist · uallak", "Rédigé par Uri, spécialiste du référencement naturel · uallak",
                     "كتبه أوري، خبير الظهور العضوي · uallak", "Автор: Ури, специалист по органическому продвижению · uallak"),
    "foot_at": _five("כל הנתונים נמדדו ב־{at} שעון ישראל", "All data measured on {at}, Israel time", "Toutes les données ont été mesurées le {at}, heure d'Israël", "كل البيانات قيست في {at} بتوقيت إسرائيل",
                     "Все данные измерены {at}, время Израиля"),
}
MONTHS = {
    "he": ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"],
    "ar": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
    "ru": ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"],
}


def t(key: str, lang: str, **values) -> str:
    text = T[key].get(lang) or T[key]["en"]
    return text.format(**values) if values else text


def _e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _n(value) -> str:
    return f"{int(value):,}" if isinstance(value, (int, float)) and float(value) == int(value) else str(value)


def _when(node: dict) -> str:
    """dd/mm/yyyy, HH:MM in Israel time, from a figure's own stamp. "" when this machine cannot say Israel time."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})", str((node or {}).get("at_israel") or ""))
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}, {m.group(4)}:{m.group(5)}" if m else ""


def _line(key: str, lang: str, at: str, **values) -> str:
    """A source line ending in its measurement time. Where this machine cannot say Israel time, the line ends before it."""
    text = t(key, lang, at=at, **values)
    return text if at else text.rsplit(" · ", 1)[0]


def _day(iso: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(iso or ""))
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else ""


# ─── The drawings, taken from the design file ────────────────────────────────

@lru_cache(maxsize=1)
def design() -> dict:
    """The design's own stylesheet and drawings. Read once; the design file is the one visual source."""
    with open(DESIGN, encoding="utf-8") as f:
        text = f.read()
    css = text.split("<style>", 1)[1].split("</style>", 1)[0]
    defs = re.search(r'<svg aria-hidden="true" width="0" height="0".*?</defs></svg>', text, re.S).group(0)
    vines = re.search(r'<div class="vines".*?</svg>\s*</div>', text, re.S).group(0)
    # the vine stands on the far side of the text in either direction
    vines = vines.replace('style="left: -140px"', 'style="inset-inline-end:-140px"', 1)
    stages = re.findall(r'<svg aria-hidden="true" viewBox="0 0 96 96".*?</svg>', text, re.S)
    # the vine wraps each track card by its level: one side, two sides, all four (1 + 2 + 4 drawings, as designed)
    drawn = re.findall(r'<svg class="cv".*?</svg>', text, re.S)
    cards = ["".join(drawn[0:1]), "".join(drawn[1:3]), "".join(drawn[3:7])]
    flowers = re.findall(r'<svg aria-hidden="true" viewBox="0 0 110 36".*?</svg>', text, re.S)
    if len(stages) != 4 or len(drawn) != 7 or len(flowers) != 3 or vines.count('class="seg"') < 10:
        raise ValueError("the design file does not hold the drawings this page is built from")
    return {"css": css, "defs": defs, "vines": vines, "stages": stages, "cards": cards, "flowers": flowers}


@lru_cache(maxsize=1)
def _portrait() -> str:
    """Uri's real portrait as a data address (the page is served under a policy that loads no file of ours)."""
    try:
        with open(PORTRAIT, "rb") as f:
            return "data:image/webp;base64," + base64.b64encode(f.read()).decode("ascii")
    except Exception:
        return ""


CSS_MORE = """
th,td{text-align:start}
.bar{transform-origin:inline-start}
[dir=rtl] .bar{transform-origin:right}[dir=ltr] .bar{transform-origin:left}
.h2{font-family:Rubik,sans-serif;font-weight:500;font-size:28px;margin:0 0 8px}
.sub{margin:0 0 20px;color:#8C8780;font-size:16px}
.src{margin:14px 0 64px;font-size:13px;color:#6E6A64}
.box{background:#1C1A18;padding:22px 26px}
.uri{display:flex;gap:20px;align-items:flex-start;background:#1C1A18;border-inline-start:3px solid #E8502A;padding:26px 28px}
.face{flex:0 0 auto;width:56px;height:56px;border-radius:50%;background:#2E2A26;display:flex;align-items:center;justify-content:center;font-family:Rubik,sans-serif;font-weight:500;font-size:22px;color:#E8502A;object-fit:cover}
.num{font-family:Rubik,sans-serif;font-weight:500}
.ac{color:#E8502A}
.approx{font-family:Assistant,system-ui,sans-serif;font-weight:400;font-size:17px;font-style:italic;color:#8C8780;border-bottom:1px dashed #6E6A64}
.note{display:block;font-size:13px;color:#E8502A;margin-top:4px}
.small{display:block;font-size:13px;color:#8C8780;margin-top:4px}
.mark{font-size:13px;color:#E8502A;white-space:nowrap}
.part{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:baseline;border-top:2px solid #E8502A;padding-top:18px;margin:0 0 40px}
.stage{display:flex;flex-wrap:wrap;gap:22px;align-items:flex-start;padding:26px 0;border-top:1px solid #2A2724}
.stage ul{margin:8px 0 0;padding:0;padding-inline-start:18px}.stage li{padding:7px 0;font-size:17px;color:#C9C4BD}
.end{text-align:end}
@media (max-width:640px){.wrap{padding:0 18px!important}h1{font-size:34px!important}.nums{grid-template-columns:repeat(2,minmax(0,1fr))!important}
.mrow{grid-template-columns:120px minmax(0,1fr) 64px!important}table{font-size:15px}.tracks{gap:40px 24px!important}}
"""


def page_headers() -> dict:
    """The report's own policy: no script, no access to the dashboard's session (sandbox without same-origin). The
    one thing a click may do is take the whole tab to the dashboard ("ask Uri")."""
    csp = "; ".join(["sandbox allow-top-navigation-by-user-activation", "default-src 'none'", "style-src 'unsafe-inline' https://fonts.googleapis.com",
                     "font-src https://fonts.gstatic.com", "img-src data:", "base-uri 'none'", "form-action 'none'", "object-src 'none'",
                     "frame-ancestors 'self'"])
    return {"Cache-Control": "no-store", "Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex",
            "Referrer-Policy": "no-referrer"}


# ─── The sections ────────────────────────────────────────────────────────────

def _opening(page: dict, lang: str) -> str:
    facts, lines = page.get("opening") or {}, []
    best = facts.get("strongest")
    if best:
        lines.append(t("open_win" if best["position"] <= 3 else "open_found", lang, n=best["position"], topic=_e(best["topic"])))
        more = facts.get("more_on_first_page") or 0
        if more:
            lines.append(t("open_more_one", lang) if more == 1 else t("open_more", lang, k=more))
    gap = facts.get("biggest_gap")
    if gap:
        lines.append(t("open_gap", lang, topic=_e(gap["topic"]), n=_n(gap["monthly_searches"])))
    lines.append(t("open_end", lang))
    return " ".join(lines)


def _face(lang: str) -> str:
    src = _portrait()
    if src:
        return f'<img class="face" alt="{_e(t("uri", lang))}" src="{src}">'
    return f'<div class="face">{_e(t("uri", lang)[:1])}</div>'


def _headline(page: dict, lang: str) -> str:
    cells = []
    labels = {"best_position": "h_best", "first_page": "h_first", "site_score": "h_score", "linking_sites": "h_links"}
    for i, item in enumerate(page.get("headline") or []):
        label = t(labels[item["key"]], lang, topic=_e(item.get("topic") or "")) if item["key"] == "best_position" else t(labels[item["key"]], lang)
        cells.append(f'<div style="background:#141414;padding:22px 4px 20px"><div style="font-family:Rubik,sans-serif;font-weight:700;font-size:40px;'
                     f'{"color:#E8502A;" if i == 0 else ""}line-height:1">{_e(_n(item["value"]))}</div>'
                     f'<div style="font-size:13px;color:#8C8780;margin-top:6px">{label}</div></div>')
    if not cells:
        return ""
    return (f'<div class="nums" style="display:grid;grid-template-columns:repeat({len(cells)},minmax(0,1fr));gap:1px;background:#2A2724;margin-bottom:64px">'
            + "".join(cells) + "</div>")


def _place(position: dict, lang: str) -> tuple:
    """(the position cell, the work cell) of one row."""
    kind = position["kind"]
    notes = "".join(f'<span class="note">{_e(t("n_" + n, lang))}</span>' for n in position.get("notes") or [])
    if kind == organic_report.DECIDED:
        n = position["position"]
        colour = "color:#E8502A" if n <= 3 else ""
        work = t("w_keep" if n <= 3 else "w_raise" if n <= 20 else "w_enter", lang)
        return f'<td class="num" style="font-size:20px;{colour}">{n}{notes}</td>', f'<td style="color:#C9C4BD">{_e(work)}</td>'
    if kind == organic_report.APPROXIMATE:
        return (f'<td><span class="approx">{_e(t("p_approx", lang, n=position["position"]))}</span>'
                f'<span class="small">{_e(t("p_approx_note", lang))}</span>{notes}</td>', f'<td style="color:#C9C4BD">{_e(t("w_enter", lang))}</td>')
    if kind == organic_report.NOT_FOUND:
        return f'<td style="color:#C9C4BD">{_e(t("p_not_found", lang))}{notes}</td>', f'<td style="color:#C9C4BD">{_e(t("w_enter", lang))}</td>'
    return f'<td style="color:#8C8780">{_e(t("p_next", lang))}</td>', '<td style="color:#8C8780">—</td>'


def _standing(page: dict, lang: str) -> str:
    rows = (page.get("standing") or {}).get("rows") or []
    if not rows:
        return ""
    body, measured = [], ""
    for r in rows:
        place, work = _place(r["position"], lang)
        measured = measured or _when(r["position"])
        also = f'<span class="small">{_e(t("also", lang, list=", ".join(r["variants"])))}</span>' if r.get("variants") else ""
        body.append(f'<tr><td style="font-size:17px">{_e(r["lead"])}{also}</td><td class="num" style="color:#C9C4BD">{_e(_n(r["monthly_searches"]))}</td>{place}{work}</tr>')
    source = f'<p class="src">{_e(t("src_positions", lang, at=measured))}</p>' if measured else '<div style="height:64px"></div>'
    return (f'<h2 class="h2">{_e(t("stand_title", lang))}</h2><p class="sub">{_e(t("stand_sub", lang))}</p>'
            f'<table><thead><tr><th style="width:34%">{_e(t("c_phrase", lang))}</th><th>{_e(t("c_searches", lang))}</th><th>{_e(t("c_place", lang))}</th>'
            f'<th>{_e(t("c_work", lang))}</th></tr></thead><tbody>{"".join(body)}</tbody></table>{source}')


def _above(page: dict, lang: str) -> str:
    above = page.get("above") or {}
    if not above:
        return ""
    own = next((r for r in (page.get("site") or {}).get("rows") or [] if r["key"] == "incoming_links"), None)
    body = []
    if own and above.get("rows"):
        body.append(f'<tr><td style="font-size:16px;font-weight:700">{_e(t("you", lang))}</td><td style="color:#C9C4BD">—</td>'
                    f'<td class="num ac">{_e(_n(own["links"]))}</td><td class="num ac">{_e(_n(own["linking_sites"]))}</td></tr>')
    for r in above.get("rows") or []:
        cell = lambda key: f'<td class="num" style="color:#C9C4BD">{_e(_n(r[key]))}</td>' if key in r else '<td style="color:#8C8780">—</td>'   # noqa: E731
        body.append(f'<tr><td style="font-size:16px">{_e(r["domain"])}</td><td style="color:#C9C4BD">{_e(t("n_phrases_one", lang) if r.get("phrases") == 1 else t("n_phrases", lang, n=r.get("phrases") or 0))}</td>'
                    f'{cell("links")}{cell("linking_sites")}</tr>')
    table = (f'<table><thead><tr><th style="width:34%">{_e(t("c_site", lang))}</th><th>{_e(t("c_before", lang))}</th><th>{_e(t("c_links_in", lang))}</th>'
             f'<th>{_e(t("c_linking", lang))}</th></tr></thead><tbody>{"".join(body)}</tbody></table>') if above.get("rows") else ""
    platforms = (f'<p style="margin:14px 0 0;font-size:15px;color:#8C8780">{_e(t("platforms", lang, list=", ".join(above["platforms"])))}</p>'
                 if above.get("platforms") else "")
    when = _when(above)
    source = f'<p class="src">{_e(t("src_above", lang, at=when))}</p>' if when else '<div style="height:64px"></div>'
    return f'<h2 class="h2">{_e(t("above_title", lang))}</h2><p class="sub">{_e(t("above_sub", lang))}</p>{table}{platforms}{source}'


def _site_value(row: dict, lang: str) -> tuple:
    key = row["key"]
    if key == "mobile_speed":
        return t("v_speed", lang, n=_n(row["score"])), SOFT
    if key == "incoming_links":
        return t("v_links", lang, l=_n(row["links"]), s=_n(row["linking_sites"])), SOFT
    if key == "sitemap" and not row.get("present"):
        return t("v_no_sitemap", lang), ACCENT
    if row.get("ok"):
        return t("v_ok", lang), SOFT
    if key == "structured_data":
        return (t("v_missing_all", lang) if row.get("pages") == row.get("of") else t("v_missing_some", lang, n=row.get("pages"), t=row.get("of"))), ACCENT
    if key == "clean_site":
        return t("v_pages_issue", lang, n=row.get("pages"), t=row.get("of")), ACCENT
    return t("v_pages", lang, n=row.get("pages"), t=row.get("of")), ACCENT


def _site(page: dict, lang: str) -> str:
    site = page.get("site") or {}
    if not site:
        return ""
    out = [f'<h2 class="h2">{_e(t("site_title", lang))}</h2>']
    issues = sum(1 for r in site.get("rows") or [] if r.get("ok") is False) + (1 if site.get("two_hosts") else 0)
    score = site.get("score")
    if score:
        stars = "★" * score["stars"] + (f'<span style="color:#3A3631">{"★" * (5 - score["stars"])}</span>' if score["stars"] < 5 else "")
        base = ""
        if score["out_of_10"] >= 7:
            base = t("base_0", lang) if not issues else t("base_1", lang) if issues == 1 else t("base_n", lang, n=issues)
        out.append(f'<div style="display:flex;flex-wrap:wrap;gap:10px 28px;align-items:center;background:#1C1A18;padding:22px 26px;margin-bottom:10px">'
                   f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:56px;line-height:1;color:#E8502A">{_e(score["out_of_10"])}'
                   f'<span style="font-size:24px;color:#8C8780"> / 10</span></div><div><div role="img" aria-label="{_e(t("stars", lang, n=score["stars"]))}" '
                   f'style="font-size:26px;letter-spacing:4px;color:#E8502A">{stars}</div>'
                   + (f'<div style="font-size:17px;color:#C9C4BD">{_e(base)}</div>' if base else "") + "</div></div>")
        out.append(f'<p style="margin:0 0 18px;font-size:13px;color:#6E6A64">{_e(_line("score_note", lang, _when(score), n=_n(score["of_100"]) if float(score["of_100"]) == int(score["of_100"]) else score["of_100"]))}</p>')
    if site.get("pages_checked"):
        out.append(f'<p style="margin:0 0 12px;color:#8C8780;font-size:16px">{_e(t("pages_scope_one", lang) if site["pages_checked"] == 1 else t("pages_scope", lang, n=site["pages_checked"]))}</p>')
    body, when = [], ""
    if site.get("two_hosts"):
        # the FIRST technical issue, in a business owner's words
        body.append(f'<tr><td style="font-size:17px">{_e(t("r_two_hosts", lang, hosts=", ".join(site["two_hosts"]["other_hosts"])))}</td>'
                    f'<td class="end" style="width:34%;color:#E8502A;font-weight:700">{_e(t("v_fix_first", lang))}</td></tr>')
        when = _when(site["two_hosts"])
    for row in site.get("rows") or []:
        value, colour = _site_value(row, lang)
        when = when or _when(row)
        body.append(f'<tr><td style="font-size:17px">{_e(t("r_" + row["key"], lang))}</td><td class="end" style="width:34%;color:{colour}">{_e(value)}</td></tr>')
    if body:
        out.append(f'<table><tbody>{"".join(body)}</tbody></table>')
    out.append(f'<p class="src">{_e(t("src_site", lang, at=when))}</p>' if when else '<div style="height:64px"></div>')
    return "".join(out)


def _audiences(page: dict, lang: str) -> str:
    cards = (page.get("audiences") or {}).get("cards") or []
    if not cards:
        return ""
    out = []
    for i, c in enumerate(cards):
        peak = ""
        if c.get("peak_months"):
            peak = (f'<div style="font-size:15px;color:#8C8780;margin-top:14px">{_e(t("aud_peak", lang))}</div>'
                    f'<div style="font-size:18px;color:#C9C4BD">{_e(", ".join(MONTHS[lang][m - 1] for m in c["peak_months"]))}</div>')
        out.append(f'<div style="background:#1C1A18;padding:30px 28px;border-top:3px solid {ACCENT if i == 0 else "#3A3631"}">'
                   f'<div style="font-size:13px;color:#E8502A;margin-bottom:6px">{_e(t("aud_stated" if c["status"] == "stated_by_owner" else "aud_confirmed", lang))}</div>'
                   f'<div style="font-weight:700;font-size:21px;margin-bottom:12px">{_e(c["who"])}</div>'
                   f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:34px;line-height:1;color:#E8502A">{_e(_n(c["monthly_searches"]))}</div>'
                   f'<div style="font-size:15px;color:#8C8780;margin-bottom:14px">{_e(t("aud_searches", lang))}</div>'
                   f'<div style="font-size:15px;color:#8C8780">{_e(t("aud_phrases", lang))}</div>'
                   f'<div style="font-size:18px;color:#C9C4BD">{_e(" · ".join(c["leading_phrases"]))}</div>{peak}</div>')
    return (f'<h2 class="h2">{_e(t("aud_title", lang))}</h2><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:22px 0 64px">'
            + "".join(out) + "</div>")


def _money(value, currency: str) -> str:
    sign = {"ILS": "₪", "USD": "$", "EUR": "€"}.get(str(currency or "").upper(), "")
    return f"{sign}{value:g}" if sign else f"{value:g} {currency}".strip()


def _market(page: dict, lang: str) -> str:
    market = page.get("market") or {}
    if not market:
        return ""
    top = max(b["monthly_searches"] for b in market["bars"])
    out = [f'<h2 class="h2">{_e(t("market_title", lang))}</h2><div style="display:flex;flex-wrap:wrap;gap:8px 20px;align-items:baseline;margin:14px 0 6px">'
           f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:64px;line-height:1;color:#E8502A">{_e(_n(market["total_monthly_searches"]))}</div>'
           f'<div style="font-size:19px;color:#C9C4BD">{_e(t("market_total", lang))}</div></div><p style="margin:0 0 22px;color:#8C8780;font-size:16px">{_e(t("market_sub", lang))}</p>']
    for i, bar in enumerate(market["bars"]):
        width = max(2, round(100 * bar["monthly_searches"] / top))                      # real proportions: the widest bar is the biggest topic
        out.append(f'<div class="mrow" style="display:grid;grid-template-columns:200px minmax(0,1fr) 84px;gap:14px;align-items:center;padding:9px 0">'
                   f'<div style="font-size:16px">{_e(bar["topic"])}</div><div style="height:14px;background:#211F1C"><div class="bar" style="height:14px;width:{width}%;'
                   f'background:{ACCENT if i == 0 else "#3A3631"}"></div></div><div class="num end" style="font-size:15px;color:#C9C4BD">{_e(_n(bar["monthly_searches"]))}</div></div>')
    out.append(f'<p style="margin:14px 0 28px;font-size:13px;color:#6E6A64">{_e(_line("src_market", lang, _when(market)))}</p>')
    if market.get("last_three_months"):
        out.append('<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:14px">' + "".join(
            f'<div style="background:#1C1A18;padding:18px 20px"><div style="font-size:14px;color:#8C8780">{_e(MONTHS[lang][m["month"] - 1])}</div>'
            f'<div class="num" style="font-size:22px">{_e(_n(m["searches"]))}</div></div>' for m in market["last_three_months"]) + "</div>")
        season = ""
        if (market.get("seasonality") or {}).get("peak_months"):
            season = " " + _e(t("season", lang, months=", ".join(MONTHS[lang][m - 1] for m in market["seasonality"]["peak_months"])))
        out.append(f'<p style="margin:0 0 28px;color:#C9C4BD;font-size:16px">{_e(t("months_line", lang))}{season}</p>')
    if (market.get("paid_click") or {}).get("currency"):          # a price with no stored currency is not a figure: not drawn
        paid = market["paid_click"]
        out.append(f'<div class="box" style="margin-bottom:64px"><p style="margin:0;font-size:18px;line-height:1.55">'
                   f'{t("paid", lang, low=_e(_money(paid["low"], paid.get("currency"))), high=_e(_money(paid["high"], paid.get("currency"))))}</p></div>')
    else:
        out.append('<div style="height:36px"></div>')
    return "".join(out)


def _prospects(page: dict, lang: str) -> str:
    rows = (page.get("prospects") or {}).get("rows") or []
    if not rows:
        return ""
    body = "".join(f'<tr><td style="font-size:16px">{_e(r["domain"])}</td><td style="color:#C9C4BD">{_e(", ".join(r["links_to"]))}</td></tr>' for r in rows[:PROSPECTS_SHOWN])
    return (f'<h2 class="h2">{_e(t("pros_title", lang))}</h2><p class="sub">{_e(t("pros_sub", lang))}</p><table><thead><tr><th style="width:34%">{_e(t("c_site", lang))}</th>'
            f'<th>{_e(t("c_links_to", lang))}</th></tr></thead><tbody>{body}</tbody></table>'
            f'<p class="src">{_e(_line("pros_note", lang, _when(page["prospects"]), n=len(rows)))}</p>')


def stage_items(page: dict, lang: str) -> list:
    """The four stages as lists of (text, mark). Only what the system can execute on this site is in them: the data
    layer already left the rest out. A stage with nothing in it is not drawn."""
    steps = (page.get("stages") or {}).get("steps") or []
    connect = bool((page.get("not_connected") or {}).get("connect_offered"))
    # a technical step is said in the table's words, never in the plan's own (internal, English) description
    one = [(t("i_" + s["action"], lang), "m_before_live") for s in steps if s.get("section") == "technical" and ("i_" + str(s.get("action"))) in T]
    if connect:
        one.append((t("i_connect", lang), "m_one_click"))
    two = [(t("i_new_page" if s["action"] == "new_page" else "i_strengthen", lang, lead=s.get("lead") or s.get("topic") or ""), "m_before_live")
           for s in steps if s.get("action") in ("new_page", "strengthen_page")][:organic_report.STAGE_ITEMS]
    three = []
    if two:
        three += [(t("i_articles", lang), "m_each_draft"), (t("i_internal", lang), "")]
    if (page.get("prospects") or {}).get("rows"):
        three.append((t("i_outreach", lang), "m_each_approach"))
    four = [(t("i_remeasure", lang), ""), (t("i_update", lang), ""), (t("i_expand", lang), "")]
    return [one, two, three, four]


def _plan(page: dict, lang: str) -> str:
    stages = stage_items(page, lang)
    icons = design()["stages"]
    out = [f'<h2 class="h2">{_e(t("plan_title", lang))}</h2><p style="margin:0 0 24px;color:#8C8780;font-size:16px">{_e(t("plan_sub", lang))}</p>']
    for i, items in enumerate(stages):
        if not items:
            continue
        lis = "".join(f'<li>{_e(text)}' + (f' <span class="mark">{_e(t(mark, lang))}</span>' if mark else "") + "</li>" for text, mark in items)
        # a stage is its icon and its time: NO stage name (the owner's instruction; the design file shows names)
        out.append(f'<div class="stage">{icons[i]}<div style="flex:1 1 420px;min-width:0">'
                   f'<div style="font-size:14px;color:#8C8780">{_e(t(f"st{i + 1}_when", lang))}</div><ul>{lis}</ul></div></div>')
    needs = [t("need_1", lang)] if stages[1] else []
    if (page.get("not_connected") or {}).get("connect_offered"):
        needs.append(t("need_2", lang))
    if (page.get("prospects") or {}).get("rows"):
        needs.append(t("need_3", lang))
    if needs:
        out.append(f'<div style="background:#1C1A18;border-inline-start:3px solid #E8502A;padding:24px 26px;margin-top:8px"><div style="font-weight:700;font-size:19px;margin-bottom:10px">'
                   f'{_e(t("need_title", lang))}</div><ol style="margin:0;padding:0;padding-inline-start:20px;font-size:17px;color:#C9C4BD">'
                   + "".join(f'<li style="padding:4px 0">{_e(n)}</li>' for n in needs)
                   + f'</ol><p style="margin:12px 0 0;font-size:16px;color:#8C8780">{_e(t("need_end", lang))}</p></div>')
    stop = page.get("stop_rule") or {}
    rule = t("stop_dated", lang, date=_e(_day(stop.get("by")))) if stop.get("dated") else t("stop_rule", lang)
    out.append(f'<div class="box" style="padding:24px 26px;margin:28px 0 64px"><div style="font-weight:700;font-size:16px;margin-bottom:10px">{_e(t("stop_title", lang))}</div>'
               f'<p style="margin:0 0 10px;color:#C9C4BD;font-size:16px">{rule}</p><p style="margin:0;color:#8C8780;font-size:15px">{_e(t("no_promise", lang))}</p></div>')
    return "".join(out)


def _tracks(lang: str) -> str:
    vines = design()["cards"]
    cards = "".join(
        f'<div class="sc" style="background:#1C1A18;padding:30px 28px 30px;border-top:3px solid {ACCENT if i == 2 else "#3A3631"}">'
        f'<div style="font-weight:700;font-size:21px;margin-bottom:12px">{_e(t(f"t{i + 1}", lang))}</div>'
        f'<div style="font-size:15px;color:#8C8780">{_e(t("needs", lang))}</div><div style="font-size:18px;color:#C9C4BD;margin-bottom:14px">{_e(t(f"t{i + 1}_needs", lang))}</div>'
        f'<div style="font-size:15px;color:#8C8780">{_e(t("opens", lang))}</div><div style="font-size:18px;color:#C9C4BD">{_e(t(f"t{i + 1}_opens", lang))}</div>{vines[i]}</div>'
        for i in range(3))
    return (f'<h2 class="h2">{_e(t("tracks_title", lang))}</h2><p style="margin:0 0 22px;color:#8C8780;font-size:16px">{_e(t("tracks_sub", lang))}</p>'
            f'<div class="tracks" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:64px 48px;margin:52px 0 58px">{cards}</div>')


def _forecast(page: dict, lang: str) -> str:
    """Drawn ONLY when the data layer put the forecast in the page (the owner turned it on for this client)."""
    estimate = page.get("forecast") or {}
    if not estimate:
        return ""
    flowers = dict(zip(("six_months", "year", "two_years"), design()["flowers"]))
    cards = "".join(
        f'<div style="background:#1C1A18;padding:22px 22px 24px;border-top:3px solid {ACCENT if h["horizon"] == "two_years" else "#3A3631"}">'
        + flowers[h["horizon"]].replace('style="display:block;', 'style="display:block;') +
        f'<div style="font-size:15px;color:#8C8780">{_e(t("fc_" + h["horizon"] + "_sub", lang))}</div>'
        f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:24px;margin:2px 0 12px">{_e(t("fc_" + h["horizon"], lang))}</div>'
        f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:26px;color:#E8502A;line-height:1.2">'
        f'{_e(t("fc_range", lang, low=_n(h["conservative"]), high=_n(h["optimistic"])))}</div><div style="font-size:15px;color:#C9C4BD">{_e(t("fc_unit", lang))}</div></div>'
        for h in estimate["horizons"])
    how = t("fc_how", lang, source=_e(estimate["source"]["name"]), period=_e(t("fc_period", lang)))
    return (f'<h2 class="h2">{_e(t("fc_title", lang))}</h2><p style="margin:0 0 22px;color:#8C8780;font-size:16px">{_e(t("fc_sub", lang))}</p>'
            f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin-bottom:16px">{cards}</div>'
            f'<div class="box" style="margin-bottom:64px"><p style="margin:0 0 10px;font-size:16px;color:#C9C4BD">{how}</p>'
            f'<p style="margin:0;font-size:15px;color:#8C8780">{_e(t("fc_not_goal", lang))}</p></div>')


def _not_connected(page: dict, lang: str) -> str:
    missing = page.get("not_connected") or {}
    if not missing:
        return ""
    second = (f'<p style="margin:0 0 64px;color:#8C8780;font-size:16px">{_e(t("nc_2", lang))}</p>' if missing.get("connect_offered") else '<div style="height:46px"></div>')
    return (f'<h2 class="h2">{_e(t("nc_title", lang))}</h2><p style="margin:0 0 18px;color:#C9C4BD;font-size:17px">{t("nc_1", lang)}</p>{second}')


def page_html(report: dict, lang: str = "he", banner: str = "") -> str:
    """The whole page from `organic_report.view()`. Raises when there is nothing to show (a held audit, no audit)
    or when a data slot of the design would reach the reader."""
    if not (report or {}).get("available"):
        raise ValueError("nothing to show")
    lang = lang if lang in LANGS else "en"
    page, art = report["page"], design()
    head = page.get("header") or {}
    when = _when(head)
    parts = [
        '<div style="display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;align-items:baseline;padding:56px 0 28px;border-bottom:2px solid #E8502A">'
        '<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:22px;letter-spacing:-.01em;color:#F2F0ED">uallak</div>'
        + (f'<div style="font-size:14px;color:#8C8780">{_e(t("measured_at", lang, at=when))}</div>' if when else "") + "</div>",
        f'<h1 style="margin:40px 0 6px;font-family:Rubik,sans-serif;font-weight:700;font-size:46px;line-height:1.15;letter-spacing:-.02em">{_e(t("title", lang))}</h1>',
        f'<div style="font-size:21px;color:#8C8780;margin-bottom:44px">{_e(" · ".join(x for x in (head.get("client_name"), head.get("domain")) if x))}</div>',
        f'<div class="uri" style="margin-bottom:52px">{_face(lang)}<div style="min-width:0"><div style="font-weight:700;font-size:17px">{_e(t("uri", lang))}</div>'
        f'<div style="font-size:14px;color:#8C8780;margin-bottom:14px">{_e(t("uri_role", lang))}</div><p style="margin:0;font-size:19px;line-height:1.6">{_opening(page, lang)}</p></div></div>',
        _headline(page, lang),
        f'<div class="part"><div style="font-family:Rubik,sans-serif;font-weight:700;font-size:15px;letter-spacing:.08em;color:#E8502A">{_e(t("part_a", lang))}</div>'
        f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:34px;line-height:1.15">{_e(t("part_a_title", lang))}</div>'
        f'<div style="flex:1 1 100%;font-size:17px;color:#8C8780">{_e(t("part_a_sub", lang))}</div></div>',
        _standing(page, lang), _above(page, lang), _site(page, lang),
        f'<div class="part"><div style="font-family:Rubik,sans-serif;font-weight:700;font-size:15px;letter-spacing:.08em;color:#E8502A">{_e(t("part_b", lang))}</div>'
        f'<div style="font-family:Rubik,sans-serif;font-weight:700;font-size:34px;line-height:1.15">{_e(t("part_b_title", lang))}</div>'
        f'<div style="flex:1 1 100%;font-size:17px;color:#8C8780">{_e(t("part_b_sub", lang))}</div></div>',
        _audiences(page, lang), _market(page, lang), _prospects(page, lang), _plan(page, lang), _tracks(lang), _forecast(page, lang),
        _not_connected(page, lang),
        f'<div class="uri">{_face(lang)}<div style="min-width:0"><p style="margin:0 0 16px;font-size:18px;line-height:1.6">{_e(t("close", lang))}</p>'
        f'<a href="{ASK_URI}" target="_top" rel="noopener" style="display:inline-block;background:#E8502A;color:#141414;font-weight:700;font-size:16px;text-decoration:none;padding:13px 26px">'
        f'{_e(t("ask", lang))}</a></div></div>',
        '<div style="margin-top:56px;padding-top:22px;border-top:1px solid #2A2724;display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;font-size:13px;color:#6E6A64">'
        f'<div>{_e(t("foot_by", lang))}</div>' + (f'<div>{_e(t("foot_at", lang, at=when))}</div>' if when else "") + "</div>",
    ]
    body = "".join(parts)
    text_only = re.sub(r"<(svg|style)\b.*?</\1>", "", body, flags=re.S)
    if organic_report.SLOT.search(re.sub(r"<[^>]+>", " ", text_only)):
        raise ValueError("an unfilled data slot would reach the reader")
    direction = "rtl" if lang in RTL else "ltr"
    return (f'<!doctype html>\n<html lang="{lang}" dir="{direction}">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<title>{_e(t("title", lang))} — {_e(head.get("domain") or "")}</title>\n'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Assistant:wght@300;400;600;700&family=Rubik:wght@500;700&display=swap">\n'
            f'<style>{art["css"]}{CSS_MORE}</style>\n</head>\n<body>\n'
            '<div style="background:#141414;color:#F2F0ED;font-family:Assistant,system-ui,sans-serif;font-weight:400;line-height:1.65;padding:0 0 96px;position:relative;overflow:clip">\n'
            + (f'<div style="background:#E8502A;color:#141414;font:700 14px system-ui,sans-serif;padding:10px 16px" dir="ltr">{_e(banner)}</div>\n' if banner else "") +
            f'<div class="wrap" style="max-width:880px;margin:0 auto;padding:0 32px;position:relative">\n{art["defs"]}\n{art["vines"]}\n{body}\n</div>\n</div>\n</body>\n</html>')
