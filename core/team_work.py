"""What the team did for you (2026-12-08, the owner): the CLIENT's view of his staff at work.

The owner's words: "he should feel he employs a team, not that he operates software". So this is NOT the admin
timeline (core/client_timeline) with things hidden - it is a different, closed list. ONLY finished work of the five
people the client knows (the manager, Yoav, Maya, Uri, Lior), each line one fixed human sentence from `WORK`, in the
client's language. What it never carries, by construction - a source is read only through a WHITELIST of what counts
as work done, so nothing else can leak in:
  - no faults, alerts, escalations, technical requests, the operator (he does not exist for a client);
  - no approvals machinery (cards waiting, expired, declined), no codes, no function or action names;
  - no vendor names (titles pass `vendor_names.scrub`), no money, no credits;
  - no claim the record does not prove: a campaign we created is "set up, ready to switch on" (every campaign is
    created paused - state_claims), a TikTok video is "sent to your account, ready to publish" (it goes to the inbox).
A new kind of finished work = one entry in `WORK` (5 languages) and its source line; never a generic fallback.
Read-only; no model, no write. tests/test_team_work.py.
"""
import re
from datetime import datetime, timedelta, timezone

SERVICE_NAME = "team_work"
DAYS_DEFAULT = 30
DAYS_MAX = 180
ITEMS_MAX = 200
TITLE_MAX = 80
SUBJECTS = ("organic", "paid", "social", "media", "website", "landing")
PERSONAS = ("general", "google", "meta", "website", "media")
GENDER = {"google": "m", "meta": "f", "website": "m", "media": "m"}     # the manager's is the client's chosen manager
LANGS = ("he", "en", "fr", "ar", "ru")

# Names written inside a sentence ("for Uri's article"); the page draws the doer's own name from its own table.
NAMES = {
    "google": {"he": "יואב", "en": "Yoav", "fr": "Yoav", "ar": "يوآف", "ru": "Йоав"},
    "meta": {"he": "מאיה", "en": "Maya", "fr": "Maya", "ar": "مايا", "ru": "Майя"},
    "website": {"he": "אורי", "en": "Uri", "fr": "Uri", "ar": "أوري", "ru": "Ури"},
    "media": {"he": "ליאור", "en": "Lior", "fr": "Lior", "ar": "ليئور", "ru": "Лиор"},
}


def _w(persona, subject, one, many):
    return {"persona": persona, "subject": subject, "one": one, "many": many}


# key -> who does it, its subject, the sentence for one and for {n}. A value is a string, or (male, female) where
# the language marks the doer's gender. The doer's NAME is not in the sentence: the page draws it with the face.
WORK = {
    "article": _w("website", "organic",
                  {"he": ("כתב מאמר לאתר", "כתבה מאמר לאתר"), "en": "wrote an article for your site",
                   "fr": ("a écrit un article pour votre site", "a écrit un article pour votre site"),
                   "ar": ("كتب مقالًا لموقعك", "كتبت مقالًا لموقعك"), "ru": ("написал статью для сайта", "написала статью для сайта")},
                  {"he": ("כתב {n} מאמרים לאתר", "כתבה {n} מאמרים לאתר"), "en": "wrote {n} articles for your site",
                   "fr": ("a écrit {n} articles pour votre site", "a écrit {n} articles pour votre site"),
                   "ar": ("كتب مقالات لموقعك: {n}", "كتبت مقالات لموقعك: {n}"),
                   "ru": ("написал статьи для сайта: {n}", "написала статьи для сайта: {n}")}),
    "article_revised": _w("website", "organic",
                          {"he": ("שיפר טיוטת מאמר", "שיפרה טיוטת מאמר"), "en": "improved an article draft",
                           "fr": "a amélioré un brouillon d'article", "ar": ("حسّن مسودة مقال", "حسّنت مسودة مقال"),
                           "ru": ("доработал черновик статьи", "доработала черновик статьи")},
                          {"he": ("שיפר {n} טיוטות מאמרים", "שיפרה {n} טיוטות מאמרים"), "en": "improved {n} article drafts",
                           "fr": "a amélioré {n} brouillons d'articles", "ar": ("حسّن مسودات مقالات: {n}", "حسّنت مسودات مقالات: {n}"),
                           "ru": ("доработал черновики статей: {n}", "доработала черновики статей: {n}")}),
    "search_research": _w("website", "organic",
                          {"he": ("סיים לחקור מה אנשים מחפשים בתחום שלך", "סיימה לחקור מה אנשים מחפשים בתחום שלך"),
                           "en": "finished researching what people search for in your field",
                           "fr": "a terminé l'étude de ce que l'on recherche dans votre domaine",
                           "ar": ("أنهى دراسة ما يبحث عنه الناس في مجالك", "أنهت دراسة ما يبحث عنه الناس في مجالك"),
                           "ru": ("изучил, что ищут люди в вашей сфере", "изучила, что ищут люди в вашей сфере")},
                          {"he": ("סיים {n} מחקרי חיפוש בתחום שלך", "סיימה {n} מחקרי חיפוש בתחום שלך"),
                           "en": "finished {n} search studies for your field", "fr": "a terminé {n} études de recherche",
                           "ar": ("أنهى دراسات بحث: {n}", "أنهت دراسات بحث: {n}"),
                           "ru": ("провёл исследования поиска: {n}", "провела исследования поиска: {n}")}),
    "seo_report": _w("website", "organic",
                     {"he": ("הכין לך דוח על הקידום האורגני", "הכינה לך דוח על הקידום האורגני"),
                      "en": "prepared a report on your organic search", "fr": "a préparé un rapport sur votre référencement naturel",
                      "ar": ("أعدّ لك تقريرًا عن الظهور في البحث", "أعدّت لك تقريرًا عن الظهور في البحث"),
                      "ru": ("подготовил отчёт о продвижении в поиске", "подготовила отчёт о продвижении в поиске")},
                     {"he": ("הכין {n} דוחות על הקידום האורגני", "הכינה {n} דוחות על הקידום האורגני"),
                      "en": "prepared {n} reports on your organic search", "fr": "a préparé {n} rapports de référencement",
                      "ar": ("أعدّ تقارير عن البحث: {n}", "أعدّت تقارير عن البحث: {n}"),
                      "ru": ("подготовил отчёты о продвижении: {n}", "подготовила отчёты о продвижении: {n}")}),
    "site_research": _w("website", "website",
                        {"he": ("בדק אתרים של עסקים בתחום שלך", "בדקה אתרים של עסקים בתחום שלך"),
                         "en": "looked at the websites of businesses in your field",
                         "fr": "a étudié les sites des entreprises de votre domaine",
                         "ar": ("اطّلع على مواقع أعمال في مجالك", "اطّلعت على مواقع أعمال في مجالك"),
                         "ru": ("изучил сайты компаний вашей сферы", "изучила сайты компаний вашей сферы")},
                        {"he": ("בדק אתרים בתחום שלך ({n} פעמים)", "בדקה אתרים בתחום שלך ({n} פעמים)"),
                         "en": "looked at websites in your field ({n} times)", "fr": "a étudié des sites de votre domaine ({n} fois)",
                         "ar": ("اطّلع على مواقع في مجالك: {n}", "اطّلعت على مواقع في مجالك: {n}"),
                         "ru": ("изучал сайты вашей сферы: {n}", "изучала сайты вашей сферы: {n}")}),
    "site_built": _w("website", "website",
                     {"he": ("הקים לך אתר", "הקימה לך אתר"), "en": "built your website", "fr": "a créé votre site",
                      "ar": ("أنشأ موقعك", "أنشأت موقعك"), "ru": ("создал ваш сайт", "создала ваш сайт")},
                     {"he": ("הקים {n} אתרים", "הקימה {n} אתרים"), "en": "built {n} websites", "fr": "a créé {n} sites",
                      "ar": ("أنشأ مواقع: {n}", "أنشأت مواقع: {n}"), "ru": ("создал сайты: {n}", "создала сайты: {n}")}),
    "lead_form": _w("website", "website",
                    {"he": ("הוסיף לאתר טופס פניות", "הוסיפה לאתר טופס פניות"), "en": "added an enquiry form to your site",
                     "fr": "a ajouté un formulaire de contact à votre site",
                     "ar": ("أضاف نموذج تواصل إلى موقعك", "أضافت نموذج تواصل إلى موقعك"),
                     "ru": ("добавил на сайт форму заявки", "добавила на сайт форму заявки")},
                    {"he": ("הוסיף {n} טופסי פניות לאתר", "הוסיפה {n} טופסי פניות לאתר"), "en": "added {n} enquiry forms to your site",
                     "fr": "a ajouté {n} formulaires de contact", "ar": ("أضاف نماذج تواصل: {n}", "أضافت نماذج تواصل: {n}"),
                     "ru": ("добавил формы заявки: {n}", "добавила формы заявки: {n}")}),
    "site_updated": _w("website", "website",
                       {"he": ("עדכן רכיב באתר שלך", "עדכנה רכיב באתר שלך"), "en": "updated a part of your site",
                        "fr": "a mis à jour un élément de votre site", "ar": ("حدّث جزءًا من موقعك", "حدّثت جزءًا من موقعك"),
                        "ru": ("обновил часть вашего сайта", "обновила часть вашего сайта")},
                       {"he": ("עדכן {n} רכיבים באתר שלך", "עדכנה {n} רכיבים באתר שלך"), "en": "updated {n} parts of your site",
                        "fr": "a mis à jour {n} éléments de votre site", "ar": ("حدّث أجزاء من موقعك: {n}", "حدّثت أجزاء من موقعك: {n}"),
                        "ru": ("обновил части сайта: {n}", "обновила части сайта: {n}")}),
    "lead_tracking": _w("website", "website",
                        {"he": ("הגדיר מעקב אחרי הפניות מהאתר", "הגדירה מעקב אחרי הפניות מהאתר"),
                         "en": "set up tracking of the enquiries from your site", "fr": "a mis en place le suivi des demandes de votre site",
                         "ar": ("أعدّ تتبّع الطلبات من موقعك", "أعدّت تتبّع الطلبات من موقعك"),
                         "ru": ("настроил учёт заявок с сайта", "настроила учёт заявок с сайта")},
                        {"he": ("עדכן את המעקב אחרי הפניות ({n} פעמים)", "עדכנה את המעקב אחרי הפניות ({n} פעמים)"),
                         "en": "updated the enquiry tracking ({n} times)", "fr": "a mis à jour le suivi des demandes ({n} fois)",
                         "ar": ("حدّث تتبّع الطلبات: {n}", "حدّثت تتبّع الطلبات: {n}"),
                         "ru": ("обновлял учёт заявок: {n}", "обновляла учёт заявок: {n}")}),
    "landing_page": _w("website", "landing",
                       {"he": ("עיצב דף נחיתה", "עיצבה דף נחיתה"), "en": "designed a landing page", "fr": "a conçu une page d'atterrissage",
                        "ar": ("صمّم صفحة هبوط", "صمّمت صفحة هبوط"), "ru": ("оформил посадочную страницу", "оформила посадочную страницу")},
                       {"he": ("עיצב {n} דפי נחיתה", "עיצבה {n} דפי נחיתה"), "en": "designed {n} landing pages",
                        "fr": "a conçu {n} pages d'atterrissage", "ar": ("صمّم صفحات هبوط: {n}", "صمّمت صفحات هبوط: {n}"),
                        "ru": ("оформил посадочные страницы: {n}", "оформила посадочные страницы: {n}")}),
    "image": _w("media", "media",
                {"he": ("הכין תמונה", "הכינה תמונה"), "en": "made an image", "fr": "a créé une image",
                 "ar": ("صنع صورة", "صنعت صورة"), "ru": ("сделал изображение", "сделала изображение")},
                {"he": ("הכין {n} תמונות", "הכינה {n} תמונות"), "en": "made {n} images", "fr": "a créé {n} images",
                 "ar": ("صنع صورًا: {n}", "صنعت صورًا: {n}"), "ru": ("сделал изображения: {n}", "сделала изображения: {n}")}),
    "presenter_video": _w("media", "media",
                          {"he": ("הכין סרטון עם מגיש", "הכינה סרטון עם מגיש"), "en": "made a video with a presenter",
                           "fr": "a créé une vidéo avec un présentateur", "ar": ("صنع فيديو بمقدّم", "صنعت فيديو بمقدّم"),
                           "ru": ("сделал видео с ведущим", "сделала видео с ведущим")},
                          {"he": ("הכין {n} סרטונים עם מגיש", "הכינה {n} סרטונים עם מגיש"), "en": "made {n} videos with a presenter",
                           "fr": "a créé {n} vidéos avec un présentateur", "ar": ("صنع فيديوهات بمقدّم: {n}", "صنعت فيديوهات بمقدّم: {n}"),
                           "ru": ("сделал видео с ведущим: {n}", "сделала видео с ведущим: {n}")}),
    "character": _w("media", "media",
                    {"he": ("יצר דמות לעסק שלך", "יצרה דמות לעסק שלך"), "en": "created a character for your business",
                     "fr": "a créé un personnage pour votre entreprise", "ar": ("ابتكر شخصية لعملك", "ابتكرت شخصية لعملك"),
                     "ru": ("создал персонажа для вашего бизнеса", "создала персонажа для вашего бизнеса")},
                    {"he": ("יצר {n} דמויות לעסק שלך", "יצרה {n} דמויות לעסק שלך"), "en": "created {n} characters for your business",
                     "fr": "a créé {n} personnages", "ar": ("ابتكر شخصيات: {n}", "ابتكرت شخصيات: {n}"),
                     "ru": ("создал персонажей: {n}", "создала персонажей: {n}")}),
    "examples": _w("media", "media",
                   {"he": ("שלח לך דוגמאות למה שעובד בתחום שלך", "שלחה לך דוגמאות למה שעובד בתחום שלך"),
                    "en": "sent you examples of what works in your field", "fr": "vous a envoyé des exemples de ce qui marche dans votre domaine",
                    "ar": ("أرسل لك أمثلة لما ينجح في مجالك", "أرسلت لك أمثلة لما ينجح في مجالك"),
                    "ru": ("прислал примеры того, что работает в вашей сфере", "прислала примеры того, что работает в вашей сфере")},
                   {"he": ("שלח לך דוגמאות מהתחום ({n} פעמים)", "שלחה לך דוגמאות מהתחום ({n} פעמים)"),
                    "en": "sent you examples from your field ({n} times)", "fr": "vous a envoyé des exemples ({n} fois)",
                    "ar": ("أرسل لك أمثلة: {n}", "أرسلت لك أمثلة: {n}"), "ru": ("присылал примеры: {n}", "присылала примеры: {n}")}),
    "media_plan": _w("media", "media",
                     {"he": ("הכין תוכנית מדיה", "הכינה תוכנית מדיה"), "en": "prepared a media plan", "fr": "a préparé un plan média",
                      "ar": ("أعدّ خطة وسائط", "أعدّت خطة وسائط"), "ru": ("подготовил медиаплан", "подготовила медиаплан")},
                     {"he": ("הכין {n} תוכניות מדיה", "הכינה {n} תוכניות מדיה"), "en": "prepared {n} media plans",
                      "fr": "a préparé {n} plans média", "ar": ("أعدّ خطط وسائط: {n}", "أعدّت خطط وسائط: {n}"),
                      "ru": ("подготовил медиапланы: {n}", "подготовила медиапланы: {n}")}),
    "post_prepared": _w("meta", "social",
                        {"he": ("הכין פוסט", "הכינה פוסט"), "en": "prepared a post", "fr": "a préparé une publication",
                         "ar": ("جهّز منشورًا", "جهّزت منشورًا"), "ru": ("подготовил публикацию", "подготовила публикацию")},
                        {"he": ("הכין {n} פוסטים", "הכינה {n} פוסטים"), "en": "prepared {n} posts", "fr": "a préparé {n} publications",
                         "ar": ("جهّز منشورات: {n}", "جهّزت منشورات: {n}"), "ru": ("подготовил публикации: {n}", "подготовила публикации: {n}")}),
    "post_published": _w("meta", "social",
                         {"he": ("פרסם פוסט", "פרסמה פוסט"), "en": "published a post", "fr": "a publié une publication",
                          "ar": ("نشر منشورًا", "نشرت منشورًا"), "ru": ("опубликовал пост", "опубликовала пост")},
                         {"he": ("פרסם {n} פוסטים", "פרסמה {n} פוסטים"), "en": "published {n} posts", "fr": "a publié {n} publications",
                          "ar": ("نشر منشورات: {n}", "نشرت منشورات: {n}"), "ru": ("опубликовал посты: {n}", "опубликовала посты: {n}")}),
    "video_uploaded": _w("meta", "social",
                         {"he": ("העלה סרטון לערוץ שלך", "העלתה סרטון לערוץ שלך"), "en": "uploaded a video to your channel",
                          "fr": "a mis en ligne une vidéo sur votre chaîne", "ar": ("رفع فيديو إلى قناتك", "رفعت فيديو إلى قناتك"),
                          "ru": ("загрузил видео на ваш канал", "загрузила видео на ваш канал")},
                         {"he": ("העלה {n} סרטונים לערוץ שלך", "העלתה {n} סרטונים לערוץ שלך"), "en": "uploaded {n} videos to your channel",
                          "fr": "a mis en ligne {n} vidéos", "ar": ("رفع فيديوهات: {n}", "رفعت فيديوهات: {n}"),
                          "ru": ("загрузил видео: {n}", "загрузила видео: {n}")}),
    "video_sent": _w("meta", "social",
                     {"he": ("שלח סרטון לחשבון שלך, מוכן לפרסום", "שלחה סרטון לחשבון שלך, מוכן לפרסום"),
                      "en": "sent a video to your account, ready to publish", "fr": "a envoyé une vidéo sur votre compte, prête à publier",
                      "ar": ("أرسل فيديو إلى حسابك جاهزًا للنشر", "أرسلت فيديو إلى حسابك جاهزًا للنشر"),
                      "ru": ("отправил видео в ваш аккаунт, готово к публикации", "отправила видео в ваш аккаунт, готово к публикации")},
                     {"he": ("שלח {n} סרטונים לחשבון שלך, מוכנים לפרסום", "שלחה {n} סרטונים לחשבון שלך, מוכנים לפרסום"),
                      "en": "sent {n} videos to your account, ready to publish", "fr": "a envoyé {n} vidéos sur votre compte",
                      "ar": ("أرسل فيديوهات إلى حسابك: {n}", "أرسلت فيديوهات إلى حسابك: {n}"),
                      "ru": ("отправил видео в аккаунт: {n}", "отправила видео в аккаунт: {n}")}),
    "comments": _w("meta", "social",
                   {"he": ("ענה לתגובה ברשת", "ענתה לתגובה ברשת"), "en": "answered a comment on your page",
                    "fr": "a répondu à un commentaire", "ar": ("ردّ على تعليق", "ردّت على تعليق"),
                    "ru": ("ответил на комментарий", "ответила на комментарий")},
                   {"he": ("ענה ל-{n} תגובות ברשת", "ענתה ל-{n} תגובות ברשת"), "en": "answered {n} comments on your page",
                    "fr": "a répondu à {n} commentaires", "ar": ("ردّ على تعليقات: {n}", "ردّت على تعليقات: {n}"),
                    "ru": ("ответил на комментарии: {n}", "ответила на комментарии: {n}")}),
    "guide": _w("meta", "social",
                {"he": ("הכין לך מדריך לעמוד", "הכינה לך מדריך לעמוד"), "en": "prepared a guide for your page",
                 "fr": "a préparé un guide pour votre page", "ar": ("أعدّ لك دليلًا لصفحتك", "أعدّت لك دليلًا لصفحتك"),
                 "ru": ("подготовил руководство для страницы", "подготовила руководство для страницы")},
                {"he": ("הכין לך {n} מדריכים", "הכינה לך {n} מדריכים"), "en": "prepared {n} guides for you",
                 "fr": "a préparé {n} guides", "ar": ("أعدّ لك أدلة: {n}", "أعدّت لك أدلة: {n}"),
                 "ru": ("подготовил руководства: {n}", "подготовила руководства: {n}")}),
    "campaign_draft": _w("google", "paid",
                         {"he": ("הכין טיוטה של קמפיין", "הכינה טיוטה של קמפיין"), "en": "drafted a campaign",
                          "fr": "a préparé un brouillon de campagne", "ar": ("أعدّ مسودة حملة", "أعدّت مسودة حملة"),
                          "ru": ("подготовил черновик кампании", "подготовила черновик кампании")},
                         {"he": ("הכין {n} טיוטות של קמפיינים", "הכינה {n} טיוטות של קמפיינים"), "en": "drafted {n} campaigns",
                          "fr": "a préparé {n} brouillons de campagnes", "ar": ("أعدّ مسودات حملات: {n}", "أعدّت مسودات حملات: {n}"),
                          "ru": ("подготовил черновики кампаний: {n}", "подготовила черновики кампаний: {n}")}),
    "campaign_set_up": _w("google", "paid",
                          {"he": ("הקים קמפיין, מוכן להפעלה", "הקימה קמפיין, מוכן להפעלה"),
                           "en": "set up a campaign, ready to switch on", "fr": "a monté une campagne, prête à être lancée",
                           "ar": ("أعدّ حملة جاهزة للتشغيل", "أعدّت حملة جاهزة للتشغيل"),
                           "ru": ("настроил кампанию, готова к запуску", "настроила кампанию, готова к запуску")},
                          {"he": ("הקים {n} קמפיינים, מוכנים להפעלה", "הקימה {n} קמפיינים, מוכנים להפעלה"),
                           "en": "set up {n} campaigns, ready to switch on", "fr": "a monté {n} campagnes, prêtes à être lancées",
                           "ar": ("أعدّ حملات جاهزة للتشغيل: {n}", "أعدّت حملات جاهزة للتشغيل: {n}"),
                           "ru": ("настроил кампании к запуску: {n}", "настроила кампании к запуску: {n}")}),
    "campaign_improved": _w("google", "paid",
                            {"he": ("שיפר את הקמפיין", "שיפרה את הקמפיין"), "en": "improved your campaign",
                             "fr": "a amélioré votre campagne", "ar": ("حسّن حملتك", "حسّنت حملتك"),
                             "ru": ("улучшил кампанию", "улучшила кампанию")},
                            {"he": ("שיפר את הקמפיינים ({n} שינויים)", "שיפרה את הקמפיינים ({n} שינויים)"),
                             "en": "improved your campaigns ({n} changes)", "fr": "a amélioré vos campagnes ({n} changements)",
                             "ar": ("حسّن حملاتك، تغييرات: {n}", "حسّنت حملاتك، تغييرات: {n}"),
                             "ru": ("улучшил кампании, изменений: {n}", "улучшила кампании, изменений: {n}")}),
    "campaign_reviewed": _w("google", "paid",
                            {"he": ("בדק איך הקמפיין מתקדם מול היעד", "בדקה איך הקמפיין מתקדם מול היעד"),
                             "en": "reviewed how the campaign is doing against the goal",
                             "fr": "a vérifié l'avancée de la campagne par rapport à l'objectif",
                             "ar": ("راجع تقدّم الحملة مقابل الهدف", "راجعت تقدّم الحملة مقابل الهدف"),
                             "ru": ("проверил ход кампании относительно цели", "проверила ход кампании относительно цели")},
                            {"he": ("בדק את הקמפיינים מול היעד ({n} פעמים)", "בדקה את הקמפיינים מול היעד ({n} פעמים)"),
                             "en": "reviewed the campaigns against the goal ({n} times)",
                             "fr": "a vérifié les campagnes par rapport à l'objectif ({n} fois)",
                             "ar": ("راجع الحملات مقابل الهدف: {n}", "راجعت الحملات مقابل الهدف: {n}"),
                             "ru": ("проверял кампании относительно цели: {n}", "проверяла кампании относительно цели: {n}")}),
    "ads_strategy": _w("google", "paid",
                       {"he": ("כתב אסטרטגיה לפרסום בגוגל", "כתבה אסטרטגיה לפרסום בגוגל"),
                        "en": "wrote a strategy for your Google advertising", "fr": "a rédigé une stratégie pour votre publicité Google",
                        "ar": ("كتب استراتيجية لإعلاناتك على Google", "كتبت استراتيجية لإعلاناتك على Google"),
                        "ru": ("написал стратегию рекламы в Google", "написала стратегию рекламы в Google")},
                       {"he": ("עדכן את האסטרטגיה לפרסום בגוגל ({n} פעמים)", "עדכנה את האסטרטגיה לפרסום בגוגל ({n} פעמים)"),
                        "en": "updated the Google advertising strategy ({n} times)", "fr": "a mis à jour la stratégie Google ({n} fois)",
                        "ar": ("حدّث استراتيجية الإعلان: {n}", "حدّثت استراتيجية الإعلان: {n}"),
                        "ru": ("обновлял стратегию рекламы: {n}", "обновляла стратегию рекламы: {n}")}),
    "ads_report": _w("google", "paid",
                     {"he": ("הכין לך דוח על הקמפיינים", "הכינה לך דוח על הקמפיינים"), "en": "prepared a report on your campaigns",
                      "fr": "a préparé un rapport sur vos campagnes", "ar": ("أعدّ لك تقريرًا عن حملاتك", "أعدّت لك تقريرًا عن حملاتك"),
                      "ru": ("подготовил отчёт о кампаниях", "подготовила отчёт о кампаниях")},
                     {"he": ("הכין לך {n} דוחות על הקמפיינים", "הכינה לך {n} דוחות על הקמפיינים"), "en": "prepared {n} campaign reports",
                      "fr": "a préparé {n} rapports de campagnes", "ar": ("أعدّ تقارير حملات: {n}", "أعدّت تقارير حملات: {n}"),
                      "ru": ("подготовил отчёты о кампаниях: {n}", "подготовила отчёты о кампаниях: {n}")}),
    "competitors": _w("general", "",
                      {"he": ("בדק מה המתחרים שלך עושים", "בדקה מה המתחרים שלך עושים"), "en": "looked at what your competitors are doing",
                       "fr": "a regardé ce que font vos concurrents", "ar": ("اطّلع على ما يفعله منافسوك", "اطّلعت على ما يفعله منافسوك"),
                       "ru": ("посмотрел, что делают конкуренты", "посмотрела, что делают конкуренты")},
                      {"he": ("בדק את המתחרים שלך ({n} פעמים)", "בדקה את המתחרים שלך ({n} פעמים)"),
                       "en": "looked at your competitors ({n} times)", "fr": "a regardé vos concurrents ({n} fois)",
                       "ar": ("اطّلع على منافسيك: {n}", "اطّلعت على منافسيك: {n}"),
                       "ru": ("изучал конкурентов: {n}", "изучала конкурентов: {n}")}),
    "competitor_summary": _w("general", "",
                             {"he": ("הכין לך סיכום על המתחרים", "הכינה לך סיכום על המתחרים"), "en": "prepared a summary of your competitors",
                              "fr": "a préparé un résumé sur vos concurrents", "ar": ("أعدّ لك ملخصًا عن منافسيك", "أعدّت لك ملخصًا عن منافسيك"),
                              "ru": ("подготовил сводку о конкурентах", "подготовила сводку о конкурентах")},
                             {"he": ("הכין לך {n} סיכומים על המתחרים", "הכינה לך {n} סיכומים על המתחרים"),
                              "en": "prepared {n} competitor summaries", "fr": "a préparé {n} résumés sur vos concurrents",
                              "ar": ("أعدّ ملخصات عن المنافسين: {n}", "أعدّت ملخصات عن المنافسين: {n}"),
                              "ru": ("подготовил сводки о конкурентах: {n}", "подготовила сводки о конкурентах: {n}")}),
    "ideas": _w("general", "",
                {"he": ("הביא לך רעיונות חדשים", "הביאה לך רעיונות חדשים"), "en": "brought you new ideas",
                 "fr": "vous a apporté de nouvelles idées", "ar": ("قدّم لك أفكارًا جديدة", "قدّمت لك أفكارًا جديدة"),
                 "ru": ("предложил новые идеи", "предложила новые идеи")},
                {"he": ("הביא לך רעיונות חדשים ({n} פעמים)", "הביאה לך רעיונות חדשים ({n} פעמים)"),
                 "en": "brought you new ideas ({n} times)", "fr": "vous a apporté de nouvelles idées ({n} fois)",
                 "ar": ("قدّم لك أفكارًا: {n}", "قدّمت لك أفكارًا: {n}"), "ru": ("предлагал идеи: {n}", "предлагала идеи: {n}")}),
    # one teammate's work for another's: "Lior made an image for Uri's work" ({other} = the other's name)
    "helped": _w("media", "media",
                 {"he": ("הכין {thing} בשביל {other}", "הכינה {thing} בשביל {other}"), "en": "made {thing} for {other}",
                  "fr": "a préparé {thing} pour {other}", "ar": ("أعدّ {thing} من أجل {other}", "أعدّت {thing} من أجل {other}"),
                  "ru": ("подготовил {thing} для {other}", "подготовила {thing} для {other}")},
                 {"he": ("הכין {n} פריטים בשביל {other}", "הכינה {n} פריטים בשביל {other}"), "en": "made {n} pieces for {other}",
                  "fr": "a préparé {n} éléments pour {other}", "ar": ("أعدّ عناصر من أجل {other}: {n}", "أعدّت عناصر من أجل {other}: {n}"),
                  "ru": ("подготовил материалы для {other}: {n}", "подготовила материалы для {other}: {n}")}),
}

# what one teammate made for another (work_requests kinds; only finished pieces of work)
THINGS = {
    "image": {"he": "תמונה", "en": "an image", "fr": "une image", "ar": "صورة", "ru": "изображение"},
    "video": {"he": "סרטון", "en": "a video", "fr": "une vidéo", "ar": "فيديو", "ru": "видео"},
    "music": {"he": "מוזיקה", "en": "music", "fr": "une musique", "ar": "موسيقى", "ru": "музыку"},
    "voice": {"he": "קריינות", "en": "a voice-over", "fr": "une voix off", "ar": "تعليقًا صوتيًا", "ru": "озвучку"},
    "sound": {"he": "אפקט קול", "en": "a sound effect", "fr": "un effet sonore", "ar": "مؤثرًا صوتيًا", "ru": "звуковой эффект"},
    "avatar": {"he": "סרטון עם מגיש", "en": "a presenter video", "fr": "une vidéo avec présentateur", "ar": "فيديو بمقدّم",
               "ru": "видео с ведущим"},
    "search_volume": {"he": "בדיקת נפחי חיפוש", "en": "a search-volume check", "fr": "une vérification des volumes de recherche",
                      "ar": "فحص حجم البحث", "ru": "проверку объёмов поиска"},
    "content_plan": {"he": "תוכנית תוכן", "en": "a content plan", "fr": "un plan de contenu", "ar": "خطة محتوى",
                     "ru": "контент-план"},
}

# client_activity.action_type -> a WORK key. Nothing else in the activity log reaches the client.
ACTIVITY = {
    "seo_article_generated": "article", "article_draft_from_chat": "article", "article_draft_revised": "article_revised",
    "seo_research_completed": "search_research", "website_landscape_researched": "site_research",
    "website_provisioned": "site_built", "website_lead_form_installed": "lead_form", "site_update": "site_updated",
    "landing_generation": "landing_page", "media_image_created": "image", "avatar_video_created": "presenter_video",
    "avatar_created": "character", "media_trend_examples_sent": "examples", "media_plan_proposed": "media_plan",
    "comment_replied": "comments", "channel_guide_sent": "guide", "page_guide_sent": "guide",
    "google_ads_campaign_drafted": "campaign_draft", "meta_ads_campaign_drafted": "campaign_draft",
    "campaign_created": "campaign_set_up", "ads_optimization": "campaign_improved",
    "ads_goal_checkpoint": "campaign_reviewed", "competitor_research_completed": "competitors",
    "suggestions_added": "ideas", "content_published": "post_published",
}
# finished cards (agent_actions, status done) -> a WORK key: deliverables only, never a decision or a setting
ACTIONS = {
    "build_seo_report": "seo_report", "competitor_digest": "competitor_summary", "write_google_strategy": "ads_strategy",
    "build_google_report": "ads_report", "configure_conversion": "lead_tracking",
}
_MEDIA_REQUESTS = ("image", "video", "music", "voice", "sound", "avatar")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts):
    try:
        out = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return out if out.tzinfo else out.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _day(ts) -> str:
    """The Israel-time date a thing happened (lines of one person, one kind, one day are one line)."""
    at = _parse(ts)
    if not at:
        return ""
    try:
        from zoneinfo import ZoneInfo
        return at.astimezone(ZoneInfo("Asia/Jerusalem")).date().isoformat()
    except Exception:
        return (at + timedelta(hours=2)).date().isoformat()


def _title(details, lang) -> str:
    """The piece's own title (an article, a page), never a vendor name; "" when the record has none."""
    if not isinstance(details, dict):
        return ""
    text = details.get("title") or details.get("topic") or ""
    if not isinstance(text, str) or not text.strip():
        return ""
    text = re.sub(r"\s+", " ", text).strip()
    try:
        from core import vendor_names
        text = vendor_names.scrub(text, lang)
    except Exception:
        return ""
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1] + "…"


def _form(value, gender: str) -> str:
    if isinstance(value, tuple):
        return value[1] if gender == "f" else value[0]
    return value


def sentence(key: str, lang: str, gender: str, n: int = 1, **fill) -> str:
    entry = WORK[key]["many" if n > 1 else "one"]
    text = _form(entry.get(lang) or entry["en"], gender)
    return text.replace("{n}", str(n)).format_map(_Keep(fill))


class _Keep(dict):
    def __missing__(self, key):
        return "{" + key + "}"


# ─── The sources: each reads ONLY what counts as work done ────────────────────

def _persona_of(agent_name: str, default: str) -> str:
    name = str(agent_name or "").lower()
    if "meta" in name or "tiktok" in name or "youtube" in name:
        return "meta"
    if "google" in name:
        return "google"
    return default


def _activity(client_id: int, since: str) -> list:
    from agents.client_agent import get_activity
    out = []
    for a in get_activity(client_id, limit=500):
        at, kind_type = str(a.get("created_at") or ""), str(a.get("action_type") or "")
        if at < since or kind_type not in ACTIVITY:
            continue
        result = a.get("result") if isinstance(a.get("result"), dict) else {}
        if result.get("success") is False or result.get("ok") is False or result.get("error"):
            continue                                              # only work that was DONE
        key = ACTIVITY[kind_type]
        details = a.get("details") if isinstance(a.get("details"), dict) else {}
        agent = str(a.get("agent_name") or "")
        if kind_type == "content_published":
            low = agent.lower()
            key = "video_uploaded" if "youtube" in low else "video_sent" if "tiktok" in low else "post_published"
        persona = WORK[key]["persona"]
        if key in ("campaign_draft", "campaign_set_up", "campaign_improved", "campaign_reviewed"):
            persona = _persona_of(agent, "google")
        out.append({"at": at, "key": key, "persona": persona, "details": details})
    return out


def _cards(client_id: int, since: str) -> list:
    from core import agent_actions
    rows = (agent_actions._db().table(agent_actions.TABLE)
            .select("action,status,created_at,finished_at,decided_at")
            .eq("client_id", int(client_id)).eq("status", "done").in_("action", sorted(ACTIONS))
            .gte("created_at", since).limit(300).execute().data or [])
    return [{"at": r.get("finished_at") or r.get("decided_at") or r.get("created_at"), "key": ACTIONS[r["action"]],
             "persona": WORK[ACTIONS[r["action"]]]["persona"], "details": {}}
            for r in rows if r.get("action") in ACTIONS]


def _social(client_id: int, since: str) -> list:
    from core import social_queue
    out = []
    for item in social_queue.items(client_id):
        for h in item.get("history") or []:
            if h.get("do") == "added" and str(h.get("at") or "") >= since:
                out.append({"at": h.get("at"), "key": "post_prepared",
                            "persona": "media" if item.get("producer") == "media" else "meta", "details": {}})
    return out


def _helped(client_id: int, since: str) -> list:
    from core import work_requests
    out = []
    for r in work_requests.listing(client_id, 500):
        if r.get("status") != "done" or str(r.get("at") or "") < since:
            continue
        doer = _persona_of_agent(r.get("receiver"))
        other = _persona_of_agent(r.get("requester"))
        kind = r.get("kind")
        if not doer or not other or doer == other or kind not in THINGS:
            continue
        out.append({"at": r.get("closed_at") or r.get("at"), "key": "helped", "persona": doer,
                    "details": {"thing": kind, "other": other},
                    "subject": "media" if kind in _MEDIA_REQUESTS else "organic" if kind == "search_volume" else "social"})
    return out


_AGENT_PERSONA = {"johnny": "general", "yoav": "google", "maya": "meta", "uri": "website", "lior": "media",
                  "general": "general", "google": "google", "meta": "meta", "website": "website", "media": "media"}


def _persona_of_agent(agent) -> str:
    """The team member a work request names; "" for anyone a client does not know (the operator, the system)."""
    return _AGENT_PERSONA.get(str(agent or "").lower(), "")


SOURCES = (_activity, _cards, _social, _helped)


def _manager_gender(client_id: int) -> str:
    try:
        from core import manager_identity
        return "f" if manager_identity.for_client_id(client_id).get("gender") == "female" else "m"
    except Exception:
        return "m"


def build(client_id: int, lang: str = "he", days: int = DAYS_DEFAULT, subject: str = "") -> dict:
    """{"items": [{at, day, persona, subject, text, count, titles}], "days"} - newest first. A source that cannot be
    read is simply left out: a client is never told about our failures (the admin timeline lists them)."""
    from core import client_language
    lang = client_language.resolve(client_id, lang)
    days = max(1, min(int(days or DAYS_DEFAULT), DAYS_MAX))
    since = (_now() - timedelta(days=days)).isoformat()
    raw = []
    for source in SOURCES:
        try:
            raw.extend(source(client_id, since))
        except Exception as e:
            print(f"[{SERVICE_NAME}] a source was not read ({source.__name__}: {type(e).__name__})")
    genders = dict(GENDER, general=_manager_gender(client_id))
    groups = {}
    for r in raw:
        day = _day(r["at"])
        if not day:
            continue
        details = r.get("details") or {}
        extra = f"{details.get('thing')}:{details.get('other')}" if r["key"] == "helped" else ""
        g = groups.setdefault((day, r["persona"], r["key"], extra), {
            "at": r["at"], "day": day, "persona": r["persona"], "key": r["key"],
            "subject": r.get("subject") or WORK[r["key"]]["subject"], "count": 0, "titles": [], "details": details})
        g["count"] += 1
        g["at"] = max(str(g["at"]), str(r["at"]))
        title = _title(details, lang)
        if title and title not in g["titles"] and len(g["titles"]) < 3:
            g["titles"].append(title)
    items = []
    for g in groups.values():
        if subject and g["subject"] != subject:
            continue
        details = g.pop("details")
        fill = {}
        if g["key"] == "helped":
            fill = {"thing": (THINGS.get(details.get("thing")) or {}).get(lang) or THINGS[details.get("thing")]["en"],
                    "other": (NAMES.get(details.get("other")) or {}).get(lang, "")}
        g["text"] = sentence(g.pop("key"), lang, genders.get(g["persona"], "m"), g["count"], **fill)
        items.append(g)
    items.sort(key=lambda i: str(i["at"]), reverse=True)
    return {"items": items[:ITEMS_MAX], "days": days, "lang": lang}
