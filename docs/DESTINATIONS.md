# "Take me there" — a place we name is a place the client can reach in one tap

The owner, 2026-12-05. Seen live on client 27 (2026-12-04): the website specialist wrote "your organic report is
ready. It is waiting for you in the organic area". No tab, page or area of the client's screen has that name, and the
message carried no way to get there. A client must never have to search for something an agent announced.

## The registry (`core/destinations.py`)

`REGISTRY` is the ONE list of places a client can be sent to. Each entry: the dashboard view (`showView`), the element
inside it to scroll to, the dashboard's own translation key of the name the screen shows (`name_key`), and what opens
on top (`panel`). `NAMES` holds the same words in five languages for text the server writes;
`tests/test_destinations.py` reads `dashboard/client/index.html` and fails when a view, an element or a name differs
from the page. Every tab of the client navigation is registered (the outreach tab, hidden behind its flag, is not).

Adding a place = one entry in `REGISTRY` (+ its `NAMES` row when the key is new). Nothing else names a place.

## A message with a destination

The destination travels as a mark at the end of the stored text: `[[go:<key>]]` (`destinations.mark`, refused for a
key that is not registered). `dashboard/assets/take-me.js` takes the mark out of the shown text and draws under the
message a button (`go_take_me`: "קח אותי") and a plain link with the place's on-screen name (`name_key`). Both labels
come from the page's translation table; the script holds no word and no place of its own. The registry reaches the page
in `GET /api/dashboard` (`.destinations`).

A tap shows the place IN THE SAME PAGE: the view, scrolled to its section. Nothing navigates, so there is no sign-in
round trip and the chat window is not touched. For the organic report the report itself opens under its box — the
server's own printable page, fetched with the session and shown in a sandboxed frame (no script, no access to the
dashboard). If the box is not shown for the account, the report still opens at the top of the view.

The chat's TXT download leaves the mark out. Admin views of a thread show it as written.

## Naming a place is a state claim

`destinations.guard` runs after the model, on the chat reply (`_client_chat_answer`) and on every stored chat message
(`client_agent.log_communication`, channels `dashboard_chat*`):

| The sentence | What happens |
|---|---|
| says something waits in a registered place, by its on-screen name | kept; the destination is attached |
| uses a known wrong name (`ALIASES`: "the organic area") | replaced by the fixed line with the registry's name; destination attached; owner alerted |
| sends the client to a place the registry does not hold | removed (there is no real place to put in its stead); owner alerted |
| already carries a mark (built by code) | left as written |

One alert per case (`chat_fallback.alert_once`, keyed by the sentence). A reply with nothing left gets the persona's
fixed line; a stored line with nothing left is not stored.

The prompt side: `destinations.RULE` (the manager and every specialist) lists the places with their names in five
languages and says no other place may be named.

**Limits.** The check is a net of word patterns in five languages ("waits / ready / you will find" + "in the X
section / tab / area / screen / menu"). A place named another way passes. "Page" is deliberately not in the net:
"your landing page is ready" is the client's own page. fr / ar / ru patterns were not checked by a native reader.

## The organic report (first use)

Where it is shown today: the **Performance** tab ("ביצועים"), in the box titled **"דוח קידום אורגני"** (`#seoBox`),
through the link "לפתוח את הדוח האורגני" → `/api/client/seo-audit/view` (a new tab). That box is drawn only when
`GET /api/client/seo-report` answers that the report is available and the package could be read; the audit's link is
loaded after it, and appears only when `GET /api/client/seo-audit` answers `has_audit`.

The "report is ready" / "report was updated" lines no longer name a place in words: they carry `organic_report`.
