"""A claim about the state of the world is guarded like a claim about money (the owner, 2026-12-05).

WHAT HAPPENED. The account manager opened a priced card by himself and wrote
"the site is live and the Google and Meta campaigns are running" to a client
with no campaign at all. No field said so: the opening was given what was
BOUGHT, what was CONNECTED and what was PLANNED, and composed what is RUNNING
out of them. The price in that same message was protected in code; reality was
not. A false claim about a client's own business is the more damaging of the two.

THE RULE. Wherever we write to a client UNPROMPTED (nobody asked, so nobody is
there to notice a wrong premise) the model is told what the system can SEE now
(`seen` -> `block`), told that nothing else may be said to be live, running or
online (`RULE`), and its text is CHECKED: a sentence that says a campaign is
running or a site is live with nothing seen behind it is removed (`guard`).
Sentences are removed, never rewritten; the caller falls back to its fixed
line when nothing is left. The owner hears each case once (`report`).

`seen()` is three account reads that already exist (core/client_state, their
own cache): the two campaign lists and the website. Could not be read = NOT
KNOWN, and what is not known may not be claimed.

A SITE IS LIVE ONLY WHEN IT ANSWERS (the owner, 2026-12-05). "Connected" is our
access to the site, not the site: a connected site that is down is not live.
`site_answers` is ONE ordinary anonymous GET of the client's own home page, a
few seconds at most; anything but an answer below 400 - an error page, a
timeout, a refused connection, a failed check - is NOT LIVE. The answer is
remembered for a few minutes so three messages in a row are one request.

WHAT THIS IS NOT. The check is a net of word patterns in five languages. It
catches the plain sentence ("X is running", "X is live"); it does not
understand language, and a claim phrased around it will pass. It is measured,
not trusted: the prompt and the data come first.

"Running" here means the platform lists the campaign as enabled / active. It
does not mean it is serving or spending.
"""
import re

SERVICE_NAME = "state_claims"
RUNNING_STATUSES = ("ENABLED", "ACTIVE")
PLATFORMS = ("google", "meta")
SECTION = {"google": "google_campaigns", "meta": "meta_campaigns"}
SITE_CHECK_SECONDS = 5           # how long the site gets to answer; no answer in that time = not live
SITE_CHECK_REMEMBERED = 300      # one request serves the messages of the next five minutes
_site_checks = {}                # url -> (checked_at, answered)

RULE = """

THE STATE OF THE WORLD (`seen_now`): what our system can see in this client's account right now. It is the ONLY
source for saying that something is live, running, active, online, published or working. What was bought, what is
connected and what is planned are NOT that: a connected ad account has no running campaign until `seen_now` says
one is running; a campaign that exists and is paused is not running. If `seen_now` does not show it, or says it
could not be read, do not say it and do not imply it - say nothing about it. A sentence that states it anyway is
deleted before the client sees the message."""


# ─── What the system can see ─────────────────────────────────────────────────

def _section(client_id: int, name: str):
    """One existing account read, through its own cache. None = could not be read."""
    from core import client_state
    fetch = {"google_campaigns": client_state._google_campaigns, "meta_campaigns": client_state._meta_campaigns,
             "website": client_state._website}[name]
    value, ok = client_state._section(client_id, name, lambda: fetch(client_id), False)
    return value if ok and isinstance(value, dict) else None


def _campaigns(section) -> dict:
    if section is None or section.get("needs_reconnect"):
        return {"state": "unknown", "running": 0, "paused": 0}
    if not section.get("connected"):
        return {"state": "not_connected", "running": 0, "paused": 0}
    counts = section.get("count_by_status") or {}
    running = sum(int(n or 0) for status, n in counts.items() if str(status).upper() in RUNNING_STATUSES)
    other = sum(int(n or 0) for status, n in counts.items() if str(status).upper() not in RUNNING_STATUSES)
    return {"state": "running" if running else ("paused_only" if other else "none"), "running": running, "paused": other}


def _fetch_site(url: str) -> int:
    """The status of ONE anonymous GET of the client's own home page. Raises when it does not answer in time."""
    import httpx
    return httpx.get(url, timeout=SITE_CHECK_SECONDS, follow_redirects=True, headers={"User-Agent": "uallak-site-check"}).status_code


def site_answers(url: str) -> bool:
    """Does the site answer a visitor right now? Anything but an answer below
    400 is False: an error page, a timeout, a failed check. Never raises."""
    url = str(url or "").strip()
    if not re.match(r"https?://[^\s/]+", url, re.I):
        return False
    import time
    hit = _site_checks.get(url)
    if hit and hit[0] > time.time() - SITE_CHECK_REMEMBERED:
        return hit[1]
    try:
        answered = int(_fetch_site(url)) < 400
    except Exception as e:
        print(f"[{SERVICE_NAME}] site check did not answer ({type(e).__name__})")
        answered = False
    _site_checks[url] = (time.time(), answered)
    return answered


def seen(client_id: int) -> dict:
    """{"site": "live" | "not_live" | "not_connected" | "unknown",
        "campaigns": {"google": {"state", "running", "paused"}, "meta": {...}}}
    site: live = the home page answered just now; not_live = connected and it
    did not. state: running | paused_only | none | not_connected | unknown. Never raises."""
    out = {"site": "unknown", "campaigns": {p: {"state": "unknown", "running": 0, "paused": 0} for p in PLATFORMS}}
    try:
        site = _section(client_id, "website")
        if site is not None:
            out["site"] = ("not_connected" if not site.get("connected")
                           else "live" if site_answers(site.get("site_url")) else "not_live")
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: website not read ({type(e).__name__})")
    for platform in PLATFORMS:
        try:
            out["campaigns"][platform] = _campaigns(_section(client_id, SECTION[platform]))
        except Exception as e:
            print(f"[{SERVICE_NAME}] client {client_id}: {platform} campaigns not read ({type(e).__name__})")
    return out


def running_now(client_id: int, platform: str) -> bool:
    """Does the platform list a running campaign for this client right now? Unknown = False. Never raises."""
    try:
        return _campaigns(_section(client_id, SECTION[platform]))["state"] == "running"
    except Exception as e:
        print(f"[{SERVICE_NAME}] client {client_id}: {platform} campaigns not read ({type(e).__name__})")
        return False


def campaigns_running(state: dict, platform: str = None) -> bool:
    campaigns = (state or {}).get("campaigns") or {}
    names = (platform,) if platform else PLATFORMS
    return any((campaigns.get(p) or {}).get("state") == "running" for p in names)


def block(state: dict) -> dict:
    """`seen_now` for a prompt: plain English, one line a thing."""
    def line(c):
        c = c or {}
        return {"running": f"{c.get('running')} running" + (f", {c.get('paused')} not running" if c.get("paused") else ""),
                "paused_only": f"{c.get('paused')} exist and NONE is running (paused)",
                "none": "no campaign exists - nothing is running",
                "not_connected": "the ad account is not connected - nothing is running",
                }.get(c.get("state"), "could not be read now - say nothing about it")
    campaigns = (state or {}).get("campaigns") or {}
    return {"website": {"live": "the website answered a visit just now - it is live",
                        "not_live": "a website is connected and did NOT answer a visit just now - it is not live",
                        "not_connected": "no website is connected"}.get(
                (state or {}).get("site"), "could not be read now - say nothing about it"),
            "google_campaigns": line(campaigns.get("google")), "meta_campaigns": line(campaigns.get("meta"))}


# ─── The check ───────────────────────────────────────────────────────────────

SUBJECT = {
    "campaigns": re.compile(r"קמפיינ|קמפיין|מודעות|campaign|\bads?\b|advert|campagne|annonce|حمل|إعلان|кампани|реклам", re.I),
    "site": re.compile(r"\bה?אתר\b|\bsite\b|website|الموقع|сайт", re.I),
}
LIVE = re.compile(
    r"\bרצים\b|\bרצות\b|\bרץ\b|\bרצה\b|באוויר|\bפעיל(?:ים|ה)?\b|"
    r"\brunning\b|\blive\b|\blaunched\b|\bactive\b|\bonline\b|"
    r"en ligne|\btourne(?:nt)?\b|\bacti(?:f|fs|ve|ves)\b|\blancée?s?\b|"
    r"تعمل|يعمل|نشط|مباشر|انطلق|"
    r"работа(?:ет|ют)|запущен|активн", re.I)
# Not a claim that it IS so: a denial, a condition, a plan
NOT_A_CLAIM = re.compile(
    r"\bלא\b|\bאין\b|\bכש|ברגע ש|אחרי ש|לפני ש|\bעד ש|"
    r"\bnot\b|n['’]t\b|\bno\b|\bwhen\b|\bonce\b|\bwill\b|\bbefore\b|\bafter\b|\buntil\b|"
    r"\bpas\b|\baucun|\bquand\b|lorsqu|dès que|\bsera|\bseront\b|"
    r"\bلا\b|\bلم\b|ليس|عندما|بعد أن|"
    r"\bне\b|\bнет\b|когда|будет|будут|после", re.I)
PLATFORM_WORDS = {
    "google": re.compile(r"גוגל|google|חיפוש|search|recherche|جوجل|غوغل|البحث|гугл|поиск", re.I),
    "meta": re.compile(r"מטא|meta\b|פייסבוק|facebook|אינסטגרם|instagram|רשתות|social|réseaux|فيسبوك|إنستغرام|الشبكات|соцсет", re.I),
}
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def _unbacked(sentence: str, state: dict) -> list:
    """Why this sentence may not stand: [] or the claims in it that nothing seen supports."""
    if sentence.rstrip().endswith("?") or not LIVE.search(sentence) or NOT_A_CLAIM.search(sentence):
        return []
    why = []
    if SUBJECT["campaigns"].search(sentence):
        named = [p for p in PLATFORMS if PLATFORM_WORDS[p].search(sentence)]
        if named:
            why += [f"{p}_campaigns_running" for p in named if not campaigns_running(state, p)]
        elif not campaigns_running(state):
            why.append("campaigns_running")
    if SUBJECT["site"].search(sentence) and (state or {}).get("site") != "live":
        why.append("site_live")
    return why


def guard(text: str, state: dict) -> tuple:
    """(the text without the sentences that claim what was not seen, what was removed).
    removed: [{"sentence", "claims"}]. Nothing is rewritten."""
    removed, lines = [], []
    for line in str(text or "").split("\n"):
        kept = []
        for sentence in _SENTENCE.split(line):
            claims = _unbacked(sentence, state) if sentence.strip() else []
            if claims:
                removed.append({"sentence": sentence.strip(), "claims": claims})
            else:
                kept.append(sentence)
        joined = " ".join(s for s in kept if s.strip()).strip()
        if joined or not line.strip():
            lines.append(joined)
    clean = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", clean), removed


def report(client_id: int, where: str, removed: list):
    """The owner hears that a message of ours claimed what the system could not see - once a place and claim."""
    if not removed:
        return
    for item in removed:
        print(f"[{SERVICE_NAME}] client {client_id}: {where} claimed {item['claims']} with nothing seen behind it - sentence removed")
    try:
        from core import chat_fallback
        claims = sorted({c for item in removed for c in item["claims"]})
        chat_fallback.alert_once(
            SERVICE_NAME, client_id, f"state_claim:{where}:{','.join(claims)}",
            f"client {client_id}: an unprompted message ({where}) stated something as live that the system does not "
            f"see ({', '.join(claims)}). The sentence was removed before the client saw it: "
            f"\"{removed[0]['sentence'][:200]}\"", 7)
    except Exception as e:
        print(f"[{SERVICE_NAME}] report failed ({type(e).__name__})")
