"""The shared base of the client reports (core/report_base, docs/REPORTS.md): one design language for the four
reports, and a base that does not assume the organic report's vine.  Run: python tests/test_report_base.py"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import report_base as rb  # noqa: E402


def _src(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def another_report(lang="he"):
    """A report that is NOT the organic one, built on the base alone, with no motif."""
    body = "".join([
        rb.header("measured 07/12/2026, 10:00", "Google Ads report · paid Google only"),
        rb.title("A report", "client · site"),
        rb.agent_intro(rb.face("Yoav"), "Yoav", "role", "an opening"),
        rb.headline([("12", "one"), ("3", "two")]),
        rb.part("Part A", "Today", "measured only"),
        "<table><tr><th>a</th></tr><tr><td>b</td></tr></table>",
        rb.card("<div>x</div>", lead=True),
        rb.agent_closing(rb.face("Yoav"), "closing", "Ask Yoav", "/dashboard/?ask=google"),
        rb.footer("by Yoav", "at"),
    ])
    return rb.document(lang, "A report", body)


class TheBase(unittest.TestCase):
    def test_the_design_language_is_the_approved_one(self):
        self.assertEqual((rb.BG, rb.TEXT, rb.MUTED, rb.DIM, rb.CARD, rb.LINE, rb.ACCENT), ("#141414", "#F2F0ED", "#8C8780", "#6E6A64", "#1C1A18", "#2A2724", "#E8502A"))
        self.assertEqual(rb.GREENS, ("#1C5A3A", "#2F8F5B", "#5FCF8A"))
        self.assertEqual(rb.MEASURE, 880)
        self.assertTrue(rb.BODY_FONT.startswith("Assistant") and rb.HEAD_FONT.startswith("Rubik"))
        self.assertIn("family=Assistant", rb.FONTS_HREF)
        self.assertIn("family=Rubik", rb.FONTS_HREF)

    def test_a_report_without_a_motif_is_a_whole_page_and_the_base_does_not_know_the_vine(self):
        html = another_report()
        self.assertIn('<html lang="he" dir="rtl">', html)
        self.assertIn('<html lang="en" dir="ltr">', another_report("en"))
        self.assertIn("max-width:880px", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("motif-side\">", html)                                       # nothing is drawn where a motif would stand
        source = _src("core", "report_base.py")
        code = source.split('"""', 2)[2]                                              # past the module's own description
        for word in ("vine", "seg", ".cv", ".dr", ".gr", "view-timeline", "organic", "Uri"):
            self.assertNotIn(word, code, word)
        self.assertNotRegex(code, r"[֐-׿]")                                 # the base holds no copy
        self.assertNotRegex(html, r"border-(left|right):")                            # sides follow the reading direction

    def test_the_reader_sees_which_report_this_is_and_what_it_covers(self):
        self.assertIn("Google Ads report · paid Google only", another_report())
        page = _src("core", "organic_report_page.py")
        self.assertIn('report_base.header(t("measured_at", lang, at=when) if when else "", t("scope", lang))', page)

    def test_print_and_reduced_motion(self):
        css = rb.CSS
        self.assertIn("@media print{", css)
        self.assertIn("print-color-adjust:exact", css)                                # the dark page prints as designed
        self.assertIn(".motif-side,.no-print{display:none!important}", css)
        self.assertIn("break-inside:avoid", css)
        self.assertIn("prefers-reduced-motion:reduce", css)
        self.assertIn('class="no-print"', rb.agent_closing("", "t", "b", "/x"))       # a button has no place on paper

    def test_the_policy_is_one_for_every_report(self):
        csp = rb.page_headers()["Content-Security-Policy"]
        self.assertIn("sandbox allow-top-navigation-by-user-activation", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertNotIn("allow-scripts", csp)
        from core import organic_report_page as pg
        self.assertEqual(pg.page_headers(), rb.page_headers())

    def test_the_organic_report_sits_on_the_base_and_keeps_only_its_motif(self):
        page = _src("core", "organic_report_page.py")
        for call in ("report_base.document(", "report_base.header(", "report_base.title(", "report_base.agent_intro(", "report_base.agent_closing(",
                     "report_base.headline(", "report_base.part(", "report_base.footer(", "report_base.card("):
            self.assertIn(call, page, call)
        self.assertNotIn("<!doctype", page)                                           # the shell is the base's, never a second copy
        self.assertNotIn("fonts.googleapis.com", page)
        self.assertNotIn("Content-Security-Policy", page)
        from core import organic_report_page as pg
        motif = pg.design()["css"]
        self.assertTrue(motif.startswith(".vines{"))                                  # from the design file: the vine alone
        self.assertNotIn("body{", motif)
        self.assertNotIn("table{", motif)
        self.assertEqual(len(re.findall(r'class="seg"', pg.design()["vines"])), 13)

    def test_the_four_reports_are_recorded_and_only_one_spans(self):
        doc = _src("docs", "REPORTS.md")
        for said in ("SEO report", "Google Ads report", "Social report", "Business report", "never pretends to be the business",
                     "core/report_base.py", "reads the characterization"):
            self.assertIn(said, doc, said)


if __name__ == "__main__":
    unittest.main()
