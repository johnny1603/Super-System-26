"""THE list of what uallak offers a client today — one entry per capability.

## Why this exists

Two places needed the same knowledge and neither had it:

1. `agents/interview_agent.py` tells the LLM to "answer whatever they ask about
   the platform" while handing it **no facts about the platform**. It could only
   answer from generic knowledge or invent. Now it renders this catalogue.
2. `agents/engagement_agent.run_feature_announcement` has to decide WHICH
   clients a new feature is relevant to. That is the same question this
   catalogue already answers per entry.

A second copy of "what the product does" would drift from the first within a
release, which is exactly how the interview went stale. So: one list, two
readers.

## Adding a feature — this is the whole job

Append one dict to `FEATURES`. Nothing else changes: the interview starts
explaining it, announcements can target it, and the admin announcement form
lists it in its dropdown. If you ship something client-facing and do NOT add it
here, the interview will keep describing a product that no longer matches.

## Fields

- `key`          stable slug. Announcements reference it; never rename one in use.
- `name_he`      what the client would call it.
- `what_he`      one sentence, client-facing, in the client's terms.
- `where_he`     where they find it. "" for things with no screen of their own.
- `access`       how the client gets it:
                 `self_serve` — they can do it themselves right now
                 `manual`     — they have to talk to a human first (ManyChat)
                 `automatic`  — we do it, nothing for them to press
- `persona`      which specialist owns the conversation about it. Must be a key
                 in `support_agent.PERSONAS`, or "general" for the concierge.
                 Announcements are delivered in this persona's voice and land in
                 that persona's chat thread.
- `relevance`    who it applies to. Exactly one of:
                 `{"always": True}`               — everyone
                 `{"services": [...]}`            — clients whose PURCHASED package
                                                    lists one of these in
                                                    `recommended_services`
                 `{"connections": [...]}`         — clients with one of these
                                                    platforms actually connected
                 `services` and `connections` may be combined (OR).
"""
from core.agent_base import log_step

SERVICE_NAME = "feature_catalog"

FEATURES = [
    # ── Always relevant: the dashboard every client gets ──────────────────────
    {
        "key": "dashboard_home",
        "name_he": "מסך הבית",
        "what_he": "החבילה שלכם, דמי הניהול, מועד החיוב הבא, וכל מה שהמערכת עשתה עבורכם בזמן אמת.",
        "where_he": "לשונית ׳בית׳",
        "access": "automatic",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "approvals",
        "name_he": "ממתין לאישור שלך",
        "what_he": "כל חומר שהמערכת מכינה — פוסט, תמונה, סרטון, רעיון לקמפיין — מחכה לאישור שלכם לפני שהוא יוצא לאוויר. שום דבר לא מתפרסם בלי שאישרתם.",
        "where_he": "מסך הבית, מעל החיבורים",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "connections",
        "name_he": "חיבורי חשבונות",
        "what_he": "חיבור החשבונות שהחבילה שלכם כוללת (גוגל, מטא, טיקטוק, יוטיוב, האתר) — לחיצה אחת לכל כרטיס. אנחנו לא יכולים להתחיל לעבוד לפני שהם מחוברים.",
        "where_he": "מסך הבית, אזור ׳חיבורים׳",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "performance_page",
        "name_he": "ביצועים",
        "what_he": "מצב כל ערוץ במקום אחד — מה פעיל, מה מחובר ומה עוד לא — והמספרים האמיתיים של 7, 30 ו-90 הימים האחרונים מול התקופה הקודמת, בלי הערכות.",
        "where_he": "לשונית ׳ביצועים׳",
        "access": "automatic",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "connection_help",
        "name_he": "עזרה בחיבור",
        "what_he": "כפתור ׳עזרה׳ ליד כל חיבור פותח את הצ׳אט עם ההסבר המדויק לשלבים ולקישורים של החיבור הזה. נתקעתם? לוחצים ׳נעשה את זה יחד׳ בכרטיס, או אומרים בצ׳אט שנתקעתם ומאשרים את הכרטיס — ומישהו מהצוות חוזר אליכם ומחבר את זה יחד איתכם.",
        "where_he": "מסך הבית, אזור ׳חיבורים׳",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "team_chat",
        "name_he": "הצוות בצ׳אט",
        "what_he": "אפשר לדבר עם כל מומחה בנפרד — יואב על גוגל, מאיה על מטא, אורי על האתר והקידום האורגני, ליאור על תוכן ומדיה (כולל טיקטוק, הקלטות הקול והדמות שבסרטונים) — וכל שיחה נשמרת בחלון משלה.",
        "where_he": "כפתור הצ׳אט הכתום בפינה",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "chat_actions",
        "name_he": "אישור בלחיצה מהצ׳אט",
        "what_he": "הצוות בצ׳אט רואה את מצב החשבון כולו — חיבורים, מדידה באתר, קמפיינים, לידים ומה ממתין לאישור — ועונה עליו ישירות. כשצריך לתקן או להפעיל משהו, מופיע כרטיס עם הסבר מה יקרה וכפתור ׳אישור׳. פעולה בחשבונות שלכם שהכרטיס מפרט במדויק (חיבור מחדש, העלאה פרטית, הפעלת מדידת לידים) מאשרים בעצמכם; שינוי שעולה כסף מאושר על ידי הצוות.",
        "where_he": "בתוך הצ׳אט, מתחת לתשובה",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "weekly_content_plan",
        "name_he": "תוכנית התוכן השבועית",
        "what_he": "מאיה וליאור עובדים כצוות אחד: מאיה מתכננת את השבוע (מה, באיזה ערוץ, באיזה יום, ועם כיתוב מוכן), ליאור מפיק את החומרים בצבעים ובסגנון של המותג שלכם, ואתם מאשרים את כל התוכנית בכרטיס אחד. כל חומר מוכן לרשתות — מהתוכנית, מבקשה בצ'אט או סרטון מהמדיה — מחכה לאישור הסופי שלכם בלשונית ׳סושיאל׳: שם מאשרים (גם כמה יחד), עורכים כיתוב, משנים ערוץ או תאריך, מחזירים לתיקון עם הסבר ומורידים את הקובץ, ושום דבר לא עולה לאף ערוץ בלי האישור הזה. אישור = מאושר, לא 'לפרסם עכשיו': האישורים של הרשתות לפרסום אוטומטי בשמכם עוד בתהליך, ולכן כל פריט מאושר מחכה לכם מוכן לפרסום בלחיצה.",
        "where_he": "לשונית ׳סושיאל׳ (האישור הסופי) ולשונית ׳מדיה׳, או בצ׳אט עם מאיה או עם ליאור",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["media", "meta", "tiktok", "social"]},
    },
    {
        "key": "avatars",
        "name_he": "אווטרים — הדמויות בפוסטים שלכם",
        "what_he": "עמוד אחד לדמויות שמופיעות בפוסטים: לכל אחד מחברי הצוות של וואלק יש תנוחות מוכנות, ואתם מאשרים אילו מהן מתאימות לעסק — אחת, כמה או את כולן — ואפשר גם לבקש תנוחות חדשות. פוסט משתמש רק בתנוחה שאישרתם; אם עוד לא אישרתם אף אחת, הפוסט יופק בלי הדמות ונגיד לכם את זה על הכרטיס. אפשר גם ליצור דמות משלכם, למשל הלקוח הטיפוסי של העסק: נותנים שם, אופי ומראה, והפנים שלה נשמרות לכל תנוחה שתבקשו אחר כך. יצירת דמות משלכם נעשית מהחשבון ליצירת חומרי מדיה שחיברתם, ועדיין אי אפשר לשלב אותה בפוסט באופן אוטומטי.",
        "where_he": "לשונית ׳אווטרים׳",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["media", "meta", "tiktok", "social"]},
    },
    {
        "key": "music_on_request",
        "name_he": "מוזיקה לפי בקשה",
        "what_he": "מבקשים מליאור מוזיקה - ג׳ינגל, נעימת פתיחה, מוזיקת רקע או שיר עם שירה - ומקבלים קובץ מוכן. לפני שיוצרים חדש, ליאור בודק אם כבר יש אצלכם יצירה מתאימה. הקובץ נשמר בספריית המדיה שלכם ושום דבר לא מתפרסם. אם יצירה תהפוך לצליל הקבוע של המותג - זו החלטה שלכם, מול מנהל הלקוח.",
        "where_he": "בצ׳אט עם ליאור",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["media", "meta", "tiktok", "social"]},
    },
    {
        "key": "organic_seo_report",
        "name_he": "דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל",
        "what_he": "דוח מקצועי על הקידום האורגני: איפה האתר עומד היום, הזדמנויות במילות מפתח, ורשימת הזדמנויות לקישורים נכנסים שמתאימות לתחום שלכם, עם ציון איכות, מה לעשות וטיוטת פנייה מוכנה לכל אחת. הדוח הוא חלק משירות הקידום האורגני ואינו כרוך בתשלום. שום פנייה לא נשלחת בלי אישור שלכם, ואיננו מבטיחים מיקום בגוגל.",
        "where_he": "לשונית ׳ביצועים׳, או בצ׳אט עם אורי",
        "access": "self_serve",
        "persona": "website",
        "relevance": {"services": ["seo", "organic"]},
    },
    {
        "key": "branding_mockups",
        "name_he": "הדמיית מיתוג לעסק",
        "what_he": "רואים איך העסק ייראה תחת המיתוג הכי טוב שלו: ליאור מציע כיוון, ואתם מקבלים הדמיות של לוגו, כרטיס ביקור, שילוט, פלייר, פוסטר ואיך אתר יכול להיראות. חמישה ניסיונות בחינם, והדמיות בלבד עד שתאשרו. הכיוון שאישרתם נשמר כערכת המותג שלכם, וייצור אמיתי מקבל הצעת מחיר שתאשרו מראש. המיתוג לא כולל בניית אתר.",
        "where_he": "לשונית ׳המדיה שלי׳, או בצ׳אט עם ליאור",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"always": True},
    },
    {
        "key": "youtube_upload_from_media",
        "name_he": "העלאת סרטון ליוטיוב מהצ׳אט",
        "what_he": "מבקשים בצ׳אט להעלות סרטון מתיקיית המדיה, והסוכן כותב לו כותרת, תיאור עם קישורים לעמודים שלכם, האשטגים ותגיות — הכל מופיע בכרטיס, ואפשר לבקש שינויים בצ׳אט. מאשרים בלחיצה אחת, והסרטון עולה לערוץ היוטיוב שלכם כפרטי. אף אחד לא רואה אותו עד שתפרסמו אותו בעצמכם ב-YouTube Studio. עד 3 העלאות ביום.",
        "where_he": "בצ׳אט, בכרטיס האישור מתחת לתשובה",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"connections": ["youtube"]},
    },
    {
        "key": "tiktok_inbox_from_media",
        "name_he": "שליחת סרטון לטיוטות בטיקטוק מהצ׳אט",
        "what_he": "מבקשים בצ׳אט לשלוח סרטון מתיקיית המדיה לטיקטוק, ומאשרים בכרטיס בלחיצה אחת. הסרטון מגיע לתיבת הנכנסים בחשבון הטיקטוק שלכם כטיוטה — אתם מוסיפים כיתוב ומפרסמים בעצמכם באפליקציה. אנחנו לא מפרסמים בשמכם. אם החיבור לטיקטוק צריך חידוש, הכרטיס מציע לחבר מחדש.",
        "where_he": "בצ׳אט, בכרטיס האישור מתחת לתשובה",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["tiktok"], "connections": ["tiktok"]},
    },
    {
        "key": "lead_tracking_from_chat",
        "name_he": "הפעלת מדידת לידים באתר מהצ׳אט",
        "what_he": "מבקשים בצ׳אט למדוד את הלידים מהאתר, ומאשרים בכרטיס בלחיצה אחת. נוסיף ל-Tag Manager שלכם מדידה של שליחת טופס (אירוע generate_lead ב-Google Analytics) ונפרסם אותה — תגים קיימים לא משתנים. אם משהו חוסם (חיבור שצריך חידוש, קונטיינר אחר באתר, חוסר הרשאה), הצ׳אט מסביר מה לעשות.",
        "where_he": "בצ׳אט, בכרטיס האישור מתחת לתשובה",
        "access": "self_serve",
        "persona": "website",
        "relevance": {"connections": ["google_tagmanager"]},
    },
    {
        "key": "human_support",
        "name_he": "תמיכה אנושית בוואטסאפ",
        "what_he": "מעבר לצ׳אט — לחיצה אחת פותחת שיחת וואטסאפ עם בנאדם מהצוות.",
        "where_he": "לשונית ׳תמיכה׳",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "leads",
        "name_he": "לידים",
        "what_he": "כל מי שהשאיר פרטים אצלכם מגיע לכאן — שם, טלפון, מאיפה הגיע — ואפשר לסמן מה קרה עם כל אחד. אנחנו גם מתקינים טופס באתר שלכם שמזרים לכאן פניות אוטומטית.",
        "where_he": "לשונית ׳לידים׳",
        "access": "automatic",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "landing_pages",
        "name_he": "דפי נחיתה",
        "what_he": "דפים קצרים וממוקדים להשארת פרטים, נפרדים מהאתר הראשי. שלושה כלולים בחבילה, ואפשר לחבר אותם לדומיין שלכם.",
        "where_he": "לשונית ׳דפי נחיתה׳",
        "access": "self_serve",
        "persona": "website",
        "relevance": {"always": True},
    },
    {
        "key": "media_hub",
        "name_he": "מרכז המדיה",
        "what_he": ("כל התמונות והסרטונים שהופקו עבורכם וכל מה שבתיקייה שלכם ב-Drive, במקום אחד: "
                    "תצוגה מוגדלת של תמונות והורדה ישירה של תמונות ומסמכים (מסמכי Google יורדים כ-PDF). "
                    "סרטונים וקבצים גדולים נפתחים לצפייה והורדה ב-Drive."),
        "where_he": "לשונית ׳מדיה׳",
        "access": "automatic",
        "persona": "media",
        "relevance": {"always": True},
    },
    {
        "key": "personal_area",
        "name_he": "האזור האישי",
        "what_he": "תמונת פרופיל, פרטי החיוב, דוח שקיפות של ההוצאות החיצוניות שלכם (תקציבי פרסום וכלים), וניהול החשבון.",
        "where_he": "לשונית ׳אזור אישי׳",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "exports",
        "name_he": "ייצוא נתונים",
        "what_he": "כל טבלה בדשבורד — לידים, פעילות, חיובים, מדיה — ניתנת להורדה כ-PDF, אקסל או מסמך גוגל.",
        "where_he": "כפתורי הייצוא מתחת לכל טבלה",
        "access": "self_serve",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "journey",
        "name_he": "המסע שלך",
        "what_he": "ציר התקדמות שמראה איפה אתם עומדים — מהרשמה, דרך החיבורים, ועד הליד והמכירה הראשונים.",
        "where_he": "מסך הבית",
        "access": "automatic",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "weekly_suggestions",
        "name_he": "הצעות שבועיות ושיעורי בית",
        "what_he": "כל שבוע המערכת מציעה רעיונות שמתאימים לעונה ולתחום שלכם, ולפעמים מבקשת מכם משהו שרק אתם יכולים לתת — תמונה, פרט, אישור.",
        "where_he": "מסך הבית, ׳ממתין לאישור שלך׳",
        "access": "automatic",
        "persona": "general",
        "relevance": {"always": True},
    },
    {
        "key": "content_docs",
        "name_he": "מסמכי תוכן",
        "what_he": "תסריטים מלאים והנחיות ארוכות מגיעים כמסמך גוגל אמיתי בדרייב שלכם, לא כהודעה בצ׳אט.",
        "where_he": "נשלח בצ׳אט עם קישור למסמך",
        "access": "automatic",
        "persona": "media",
        "relevance": {"always": True},
    },
    {
        "key": "external_crm",
        "name_he": "חיבור ל-CRM חיצוני",
        "what_he": "אם כבר יש לכם מערכת CRM (HubSpot, Pipedrive), אפשר לחבר אותה וכל ליד חדש יישלח גם לשם. תוספת, לא החלפה — הלידים ימשיכו להופיע גם אצלנו.",
        "where_he": "לשונית ׳לידים׳, בתחתית",
        "access": "self_serve",
        "persona": "website",
        "relevance": {"always": True},
    },
    {
        "key": "marketing_automation",
        "name_he": "אוטומציית שיחות",
        "what_he": "מענה מיידי לכל פנייה בערוצי ההודעות של העסק, בכל שעה: ליד לא מחכה, הפונים מסוננים (מי רציני, מה צריך, תקציב) לפני שמישהו מדבר איתם. לא מחברים אותו לבד: איש צוות בונה איתכם את האוטומציות ואת מסלולי השיחה. הצעד היחיד הוא כרטיס אחד לקביעת שיחה עם נציג; המחיר (דמי הקמה חד-פעמיים ומנוי שוטף לתוכנה לפי הצורך) ניתן רק אחרי השיחה.",
        "where_he": "מסך הבית, כרטיס ׳אוטומציית שיחות׳ באזור החיבורים",
        "access": "manual",
        "persona": "general",
        "relevance": {"always": True},
    },

    # ── Package-gated: only for clients who actually bought/connected it ──────
    {
        "key": "google_ads",
        "name_he": "ניהול קמפיינים בגוגל",
        "what_he": "בניית הקמפיינים, אופטימיזציה שוטפת של תקציבים, מילות מפתח ומודעות, ודיווח על מה שעובד.",
        "where_he": "צ׳אט עם יואב",
        "access": "automatic",
        "persona": "google",
        "relevance": {"services": ["google"], "connections": ["google_ads"]},
    },
    {
        "key": "meta_ads",
        "name_he": "ניהול פייסבוק ואינסטגרם",
        "what_he": "קמפיינים ממומנים ותוכן אורגני בפייסבוק ובאינסטגרם, כולל בדיקות קהלים ויצירות.",
        "where_he": "צ׳אט עם מאיה",
        "access": "automatic",
        "persona": "meta",
        "relevance": {"services": ["meta", "facebook", "instagram"],
                      "connections": ["meta_ads", "meta_page", "meta_instagram"]},
    },
    {
        "key": "tiktok",
        "name_he": "טיקטוק",
        "what_he": ("הפקת סרטונים קצרים ושליחתם כטיוטה לתיבת הנכנסים בטיקטוק שלכם, באישור שלכם בצ׳אט — אתם "
                    "מוסיפים כיתוב ומפרסמים באפליקציה, אנחנו לא מפרסמים בשמכם. ליאור רואה אם החיבור תקין ומה "
                    "כבר נשלח. מספרי צפיות ולייקים עוד לא נקראים מטיקטוק."),
        "where_he": "צ׳אט עם ליאור, וכרטיס TikTok במסך הבית",
        # Producing is ours; sending is the client's click and publishing is
        # theirs in the app — so it is self-serve, not "nothing to press"
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["tiktok"], "connections": ["tiktok"]},
    },
    {
        "key": "youtube",
        "name_he": "ניהול יוטיוב",
        "what_he": "העלאת סרטונים לערוץ שלכם, ניהול הפרסום ומעקב אחרי הצפיות והתגובות.",
        "where_he": "צ׳אט עם ליאור",
        "access": "automatic",
        "persona": "media",
        "relevance": {"services": ["youtube"], "connections": ["youtube"]},
    },
    {
        "key": "organic_seo",
        "name_he": "קידום אורגני",
        "what_he": "מחקר מילות מפתח, כתיבת מאמרים לאתר ושיפורים טכניים — עבודה שמצטברת לאורך חודשים, לא ימים.",
        "where_he": "צ׳אט עם אורי",
        "access": "automatic",
        "persona": "website",
        "relevance": {"services": ["seo", "אורגני", "seoptimer", "semrush", "ahrefs"],
                      "connections": ["seo_tool"]},
    },
    {
        "key": "website",
        "name_he": "האתר שלכם",
        "what_he": "עריכה ופרסום באתר הוורדפרס שלכם, או הקמת אתר חדש אם אין לכם. מאמרים חדשים נכתבים כטיוטות לבדיקה לפני פרסום.",
        "where_he": "מסך הבית, כרטיס ׳האתר שלך׳",
        "access": "self_serve",
        "persona": "website",
        "relevance": {"services": ["website", "אתר"], "connections": ["wordpress"]},
    },
    {
        "key": "article_drafts_chat",
        "name_he": "מאמר לאתר מהצ׳אט",
        "what_he": ("מבקשים מאורי בצ׳אט מאמר על נושא מסוים, והוא נשמר באתר שלכם כטיוטה בלבד — עם קישור "
                    "לבדיקה ולעריכה. שום דבר לא עולה לאוויר עד שאתם לוחצים ׳פרסם׳. עד שני מאמרים חדשים בשבוע."),
        "where_he": "צ׳אט עם אורי",
        "access": "self_serve",
        "persona": "website",
        "relevance": {"connections": ["wordpress"]},
    },
    {
        "key": "media_generation",
        "name_he": "הפקת תמונות וסרטונים",
        "what_he": "יצירת חומרים ויזואליים לעסק שלכם. הכלי עצמו נפתח בחשבון שלכם ומשולם על ידכם ישירות — אנחנו מפעילים אותו בשבילכם.",
        "where_he": "מסך הבית, כרטיס ׳הדמות שבסרטונים — דמות AI׳",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["media", "content", "video", "תוכן"],
                      "connections": ["higgsfield"]},
    },
    {
        "key": "avatar",
        "name_he": "הדמות שבסרטונים (אווטאר)",
        "what_he": ("דמות שלכם שמגישה סרטונים קצרים בלי שתצטרכו לצלם כל פעם מחדש — כל סרטון הוא קליפ של עד 15 "
                    "שניות, וטקסט ארוך יותר מתחלק לכמה סרטונים. תוספת בתשלום נפרד, עם אישור מפורש שלכם. הדמות "
                    "נוצרת מתמונה אחת שלכם (או מדמות AI שיצרנו לכם), והקול הוא הקלטה שלכם או הקול המשובט. "
                    "פועל באותו כלי יצירה שכבר מחובר לתמונות — בלי הרשמה נוספת. ליאור אומר בצ׳אט אם זה כבר "
                    "פתוח אצלכם."),
        "where_he": "מסך הבית, כרטיסי ׳יצירת חומרי מדיה ו-AI׳ ו׳הקול שלך׳",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["avatar", "אווטאר"], "connections": ["higgsfield"]},
    },
    {
        "key": "presenter_from_photos",
        "name_he": "דמות מגישה מתמונה שלכם",
        "what_he": ("שולחים תמונה ברורה שלכם בצ׳אט (כפתור ה-+), ומיד מופיע כרטיס שהופך אותה לדמות המגישה — באישור "
                    "שלכם בלחיצה. אם חסר משהו (חיבור הכלי או האישור לשימוש בדמות), הכרטיס שמתקן בדיוק את זה "
                    "מופיע במקום."),
        "where_he": "כל חלון צ׳אט, כפתור ה-+ לצירוף קבצים",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["avatar", "אווטאר"], "connections": ["higgsfield"]},
    },
    {
        "key": "voice_recordings",
        "name_he": "הקלטות קול",
        "what_he": ("מעלים הקלטה של הקול שלכם (או מקליטים בדפדפן) — וזה כל מה שצריך. אנחנו משתמשים בה כפסקול "
                    "לסרטונים, ומשבטים את הקול רק אם אישרתם זאת בכרטיס ׳הקול שלך׳. אפשר למחוק הכל בכל רגע."),
        "where_he": "מסך הבית, כרטיס ׳הקלטות קול׳",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["avatar", "אווטאר"], "connections": ["higgsfield", "elevenlabs"]},
    },
    {
        "key": "connected_drive_folders",
        "name_he": "תיקיות דרייב מחוברות",
        "what_he": ("משתפים איתנו תיקיות קיימות מה-Google Drive שלכם (תמונות מוצר, ביקורות, לוגו) ומדביקים קישור. "
                    "אנחנו מזהים לבד מה יש בכל תיקייה, והסוכנים בוחרים מהן תמונות אמיתיות לפוסטים לפני שמייצרים "
                    "משהו במחשב."),
        "where_he": "האזור האישי, ׳תיקיות דרייב מחוברות׳",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["media", "social", "סושיאל", "מדיה"], "connections": []},
    },
    {
        "key": "media_library",
        "name_he": "מאגר המדיה",
        "what_he": ("כל המדיה שהמערכת מכירה במקום אחד: מה נוצר, מאיפה, כמה מקום זה תופס ואיפה זה בשימוש. "
                    "אפשר להסיר מהמאגר (הקובץ נשאר) או למחוק את הקובץ עצמו, אחד אחד או הרבה ביחד."),
        "where_he": "לשונית ׳מדיה׳, האזור ׳כל המדיה — סינון, בחירה ומחיקה׳",
        "access": "self_serve",
        "persona": "media",
        "relevance": {"services": ["media", "social", "סושיאל", "מדיה"], "connections": []},
    },
]

_BY_KEY = {f["key"]: f for f in FEATURES}

ACCESS_NOTE_HE = {
    "self_serve": "אפשר להפעיל לבד מהדשבורד",
    "manual": "לא מפעילים לבד — מדברים איתנו קודם",
    "automatic": "רץ אוטומטית, אין מה ללחוץ",
}


def feature(key: str) -> dict:
    return _BY_KEY.get((key or "").strip()) or {}


def feature_keys() -> list:
    return [f["key"] for f in FEATURES]


def _client_signals(client_id: int) -> dict:
    """The two things relevance is judged on: what the client BOUGHT and what
    they actually CONNECTED. Both are reads that already exist elsewhere —
    `required_connections` for the package (it already resolves which package
    was checked out) and `client_accounts` for live connections."""
    services, connections = [], []
    try:
        from core.client_journey import required_connections
        services = required_connections(client_id).get("services") or []
    except Exception as e:
        print(f"[{SERVICE_NAME}] package read failed for client {client_id}: {e}")
    try:
        from agents.client_agent import get_accounts
        connections = [a.get("platform") for a in get_accounts(client_id)
                       if a.get("status") == "active"]
    except Exception as e:
        print(f"[{SERVICE_NAME}] connections read failed for client {client_id}: {e}")
    return {"services": services, "connections": connections}


def _matches(rule: dict, signals: dict) -> bool:
    if rule.get("always"):
        return True
    # Substring match on services, because recommended_services carries free
    # text from the proposal ("קידום אורגני SEOptimer"), not a fixed enum.
    for token in rule.get("services") or []:
        if any(token in service for service in signals["services"]):
            return True
    return any(platform in signals["connections"] for platform in rule.get("connections") or [])


def is_relevant(feature_key: str, client_id: int, signals: dict = None) -> bool:
    """Would this client care about this feature? Package first, then live
    connections — so a client who connected YouTube without it being in their
    package still counts as relevant, and a client with neither does not.

    Unknown key returns False: an announcement pointing at a feature that no
    longer exists must reach nobody, not everybody."""
    entry = feature(feature_key)
    if not entry:
        return False
    return _matches(entry["relevance"], signals if signals is not None else _client_signals(client_id))


def relevant_features(client_id: int) -> list:
    signals = _client_signals(client_id)
    return [f for f in FEATURES if _matches(f["relevance"], signals)]


def catalog_for_prompt(client_id: int = None) -> str:
    """The catalogue as prompt text. With a client_id, only what applies to
    THEM — the interview must not describe a YouTube add-on to someone who
    doesn't have one. Without one, everything (used where no client context
    exists yet).

    Deliberately compact: this goes into a system prompt where every line is
    latency, and the `access` note is the part that matters most — describing a
    manual service as if it were a button is the specific error this prevents.
    """
    entries = relevant_features(client_id) if client_id else FEATURES
    lines = []
    for f in entries:
        where = f" [{f['where_he']}]" if f["where_he"] else ""
        lines.append(f"- {f['name_he']}{where}: {f['what_he']} "
                     f"({ACCESS_NOTE_HE.get(f['access'], '')})")
    if client_id:
        log_step(SERVICE_NAME, "catalog_for_prompt",
                 f"client {client_id}: {len(entries)}/{len(FEATURES)} features relevant")
    return "\n".join(lines)
