"""THE SHARED BASE of every report a client reads (the owner, 2026-12-07; docs/REPORTS.md).

Four reports are documents of ONE company: the organic report (Uri), the Google Ads report (Yoav), the social report
(Maya) and the business report (Johnny). They sit on this module so a fix is made once and never four times:
the palette, the uallak orange, the typography, the 880 px measure, the card, the agent's intro and closing cards,
the headline-numbers row, the part divider, the table, the source line, the print / PDF behaviour, the page's policy.

WHAT IS NOT HERE: a report's own MOTIF (the organic report's climbing vine). A report hands its motif to `document`
as three opaque strings (`motif_css`, `motif_defs`, `motif_side`); this module never names one, and a test fails if
a vine class appears in it. It holds NO COPY either: every word comes from the report's own translation table.

A report says at a glance WHICH report it is and WHAT IT COVERS: `header(scope=)` draws that line under the logo. A
channel report stays inside its channel; only the business report spans (docs/REPORTS.md).
"""
import base64
import html
from functools import lru_cache

BG, TEXT, MUTED, DIM, SOFT = "#141414", "#F2F0ED", "#8C8780", "#6E6A64", "#C9C4BD"
CARD, LINE, EDGE, ACCENT = "#1C1A18", "#2A2724", "#3A3631", "#E8502A"
GREENS = ("#1C5A3A", "#2F8F5B", "#5FCF8A")
MEASURE = 880                                   # px: the width of the text column of every report
BODY_FONT, HEAD_FONT = "Assistant,system-ui,sans-serif", "Rubik,sans-serif"
FONTS_HREF = "https://fonts.googleapis.com/css2?family=Assistant:wght@300;400;600;700&family=Rubik:wght@500;700&display=swap"
RTL = ("he", "ar")

CSS = f"""
body{{margin:0;background:{BG}}}
a{{color:{ACCENT}}}a:hover{{color:#F4765190}}
table{{border-collapse:collapse;width:100%}}
th,td{{text-align:start;padding:14px 0;border-bottom:1px solid {LINE}}}
th{{font-weight:600;font-size:13px;color:{MUTED};letter-spacing:.04em}}
.bar{{animation:bar 1.4s ease-out both}}
[dir=rtl] .bar{{transform-origin:right}}[dir=ltr] .bar{{transform-origin:left}}
@keyframes bar{{from{{transform:scaleX(0)}}}}
.h2{{font-family:{HEAD_FONT};font-weight:500;font-size:28px;margin:0 0 8px}}
.sub{{margin:0 0 20px;color:{MUTED};font-size:16px}}
.src{{margin:14px 0 64px;font-size:13px;color:{DIM}}}
.box{{background:{CARD};padding:22px 26px}}
.agent{{display:flex;gap:20px;align-items:flex-start;background:{CARD};border-inline-start:3px solid {ACCENT};padding:26px 28px}}
.face{{flex:0 0 auto;width:56px;height:56px;border-radius:50%;background:#2E2A26;display:flex;align-items:center;justify-content:center;font-family:{HEAD_FONT};font-weight:500;font-size:22px;color:{ACCENT};object-fit:cover}}
.num{{font-family:{HEAD_FONT};font-weight:500}}
.ac{{color:{ACCENT}}}
.note{{display:block;font-size:13px;color:{ACCENT};margin-top:4px}}
.small{{display:block;font-size:13px;color:{MUTED};margin-top:4px}}
.mark{{font-size:13px;color:{ACCENT};white-space:nowrap}}
.part{{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:baseline;border-top:2px solid {ACCENT};padding-top:18px;margin:0 0 40px}}
.end{{text-align:end}}
@media (max-width:640px){{.wrap{{padding:0 18px!important}}h1{{font-size:34px!important}}.nums{{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
table{{font-size:15px}}}}
@media (prefers-reduced-motion:reduce){{.bar{{animation:none;transform:none}}}}
@media print{{
@page{{margin:14mm 12mm}}
*{{-webkit-print-color-adjust:exact;print-color-adjust:exact;animation:none!important;transition:none!important}}
.motif-side,.no-print{{display:none!important}}
.bar{{transform:none!important}}
.wrap{{max-width:none!important;padding:0!important}}
.box,.agent,.nums,.card,tr,li{{break-inside:avoid}}
.h2,.part{{break-after:avoid}}
a{{text-decoration:none}}
}}
"""


def e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def page_headers() -> dict:
    """A report's own policy: no script, no access to the dashboard's session (sandbox without same-origin). The one
    thing a click may do is take the whole tab to the dashboard (the agent's button)."""
    csp = "; ".join(["sandbox allow-top-navigation-by-user-activation", "default-src 'none'", "style-src 'unsafe-inline' https://fonts.googleapis.com",
                     "font-src https://fonts.gstatic.com", "img-src data:", "base-uri 'none'", "form-action 'none'", "object-src 'none'",
                     "frame-ancestors 'self'"])
    return {"Cache-Control": "no-store", "Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex",
            "Referrer-Policy": "no-referrer"}


@lru_cache(maxsize=16)
def portrait(path: str) -> str:
    """An agent's real portrait as a data address (the page's policy loads no file of ours). "" when unreadable."""
    try:
        with open(path, "rb") as f:
            return "data:image/webp;base64," + base64.b64encode(f.read()).decode("ascii")
    except Exception:
        return ""


def face(name: str, src: str = "") -> str:
    if src:
        return f'<img class="face" alt="{e(name)}" src="{src}">'
    return f'<div class="face">{e(str(name)[:1])}</div>'


def header(measured: str = "", scope: str = "") -> str:
    """The logo, when it was measured (already worded, in Israel time), and WHICH report this is and what it covers."""
    return ('<div style="padding:56px 0 28px;border-bottom:2px solid ' + ACCENT + '">'
            '<div style="display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;align-items:baseline">'
            f'<div style="font-family:{HEAD_FONT};font-weight:700;font-size:22px;letter-spacing:-.01em;color:{TEXT}">uallak</div>'
            + (f'<div style="font-size:14px;color:{MUTED}">{e(measured)}</div>' if measured else "") + "</div>"
            + (f'<div style="font-size:14px;color:{ACCENT};margin-top:10px">{e(scope)}</div>' if scope else "") + "</div>")


def title(text: str, under: str = "") -> str:
    return (f'<h1 style="margin:40px 0 6px;font-family:{HEAD_FONT};font-weight:700;font-size:46px;line-height:1.15;letter-spacing:-.02em">{e(text)}</h1>'
            f'<div style="font-size:21px;color:{MUTED};margin-bottom:44px">{e(under)}</div>')


def agent_intro(face_html: str, name: str, role: str, body_html: str) -> str:
    """The agent's opening card. `body_html` is the report's own, already escaped where it must be."""
    return (f'<div class="agent" style="margin-bottom:52px">{face_html}<div style="min-width:0"><div style="font-weight:700;font-size:17px">{e(name)}</div>'
            f'<div style="font-size:14px;color:{MUTED};margin-bottom:14px">{e(role)}</div><p style="margin:0;font-size:19px;line-height:1.6">{body_html}</p></div></div>')


def agent_closing(face_html: str, text: str, button: str, href: str) -> str:
    return (f'<div class="agent">{face_html}<div style="min-width:0"><p style="margin:0 0 16px;font-size:18px;line-height:1.6">{e(text)}</p>'
            f'<a class="no-print" href="{e(href)}" target="_top" rel="noopener" style="display:inline-block;background:{ACCENT};color:{BG};font-weight:700;font-size:16px;text-decoration:none;padding:13px 26px">'
            f'{e(button)}</a></div></div>')


def headline(cells: list) -> str:
    """The row of headline numbers: [(value, label_html)], the first in the accent colour. Nothing when empty."""
    if not cells:
        return ""
    drawn = "".join(f'<div style="background:{BG};padding:22px 4px 20px"><div style="font-family:{HEAD_FONT};font-weight:700;font-size:40px;'
                    f'{"color:" + ACCENT + ";" if i == 0 else ""}line-height:1">{e(value)}</div>'
                    f'<div style="font-size:13px;color:{MUTED};margin-top:6px">{label}</div></div>' for i, (value, label) in enumerate(cells))
    return (f'<div class="nums" style="display:grid;grid-template-columns:repeat({len(cells)},minmax(0,1fr));gap:1px;background:{LINE};margin-bottom:64px">'
            + drawn + "</div>")


def part(label: str, name: str, under: str) -> str:
    return (f'<div class="part"><div style="font-family:{HEAD_FONT};font-weight:700;font-size:15px;letter-spacing:.08em;color:{ACCENT}">{e(label)}</div>'
            f'<div style="font-family:{HEAD_FONT};font-weight:700;font-size:34px;line-height:1.15">{e(name)}</div>'
            f'<div style="flex:1 1 100%;font-size:17px;color:{MUTED}">{e(under)}</div></div>')


def card(inner_html: str, lead: bool = False, extra_class: str = "", after: str = "") -> str:
    """One card of a row of cards (an audience, a track, a horizon): the accent edge marks the leading one."""
    cls = ("card " + extra_class).strip()
    return (f'<div class="{cls}" style="background:{CARD};padding:30px 28px;border-top:3px solid {ACCENT if lead else EDGE}">'
            f'{inner_html}{after}</div>')


def footer(left: str, right: str = "") -> str:
    return (f'<div style="margin-top:56px;padding-top:22px;border-top:1px solid {LINE};display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between;font-size:13px;color:{DIM}">'
            f'<div>{e(left)}</div>' + (f'<div>{e(right)}</div>' if right else "") + "</div>")


def document(lang: str, page_title: str, body: str, motif_css: str = "", motif_defs: str = "", motif_side: str = "",
             more_css: str = "", banner: str = "") -> str:
    """The whole page. The motif is the report's own and arrives as strings; with none the page is complete without it."""
    direction = "rtl" if lang in RTL else "ltr"
    side = f'<div class="motif-side">{motif_side}</div>' if motif_side else ""
    return (f'<!doctype html>\n<html lang="{e(lang)}" dir="{direction}">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<title>{e(page_title)}</title>\n'
            f'<link rel="stylesheet" href="{FONTS_HREF}">\n'
            f'<style>{CSS}{more_css}{motif_css}</style>\n</head>\n<body>\n'
            f'<div style="background:{BG};color:{TEXT};font-family:{BODY_FONT};font-weight:400;line-height:1.65;padding:0 0 96px;position:relative;overflow:clip">\n'
            + (f'<div class="no-print" style="background:{ACCENT};color:{BG};font:700 14px system-ui,sans-serif;padding:10px 16px" dir="ltr">{e(banner)}</div>\n' if banner else "") +
            f'<div class="wrap" style="max-width:{MEASURE}px;margin:0 auto;padding:0 32px;position:relative">\n{motif_defs}\n{side}\n{body}\n</div>\n</div>\n</body>\n</html>')
