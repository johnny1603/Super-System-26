"""A place we name is a place the client can reach in one tap (core/destinations).

Client 27, 2026-12-04: "your organic report is ready. It is waiting for you in
the organic area" - no screen had an area by that name, and the message gave no
way to get there.

    python tests/test_destinations.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import destinations as dest        # noqa: E402

NODE = shutil.which("node")


def _src(*parts) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


PAGE = _src("dashboard", "client", "index.html")


def page_names(key: str) -> dict:
    """The dashboard's own translation entry for a key: {lang: text}."""
    line = re.search(r"^\s*" + re.escape(key) + r": \{(.*)\},?\s*$", PAGE, re.M)
    if not line:
        return {}
    return {lang: text.replace("\\'", "'") for lang, text in re.findall(r"(\w\w):'((?:[^'\\]|\\.)*)'", line.group(1))}


class TheRegistryIsTheScreen(unittest.TestCase):
    def test_every_destination_is_a_real_view_a_real_element_and_the_name_on_screen(self):
        views = re.search(r"const VIEWS = \[(.*?)\];", PAGE).group(1)
        for key, place in dest.REGISTRY.items():
            self.assertIn(f"'{place['view']}'", views, key)
            self.assertIn(f'id="view{place["view"].capitalize()}"', PAGE, key)
            if place.get("anchor"):
                self.assertIn(f'id="{place["anchor"]}"', PAGE, key)
            # the name the server writes is, word for word, the one the screen shows - in every language
            self.assertEqual(dest.NAMES[place["name_key"]], page_names(place["name_key"]), key)
            self.assertEqual(set(dest.NAMES[place["name_key"]]), set(dest.LANGS), key)

    def test_every_tab_of_the_client_navigation_is_registered(self):
        shown = set(re.findall(r'class="nav-item[^"]*" data-view="(\w+)"(?! id="navOutreach")', PAGE))
        self.assertEqual(shown - {"outreach"}, {p["view"] for p in dest.REGISTRY.values()})   # outreach: hidden behind a flag

    def test_the_labels_go_through_the_translation_table_in_every_language(self):
        for key in ("go_take_me", "go_close", "go_report_missing"):
            self.assertEqual(set(page_names(key)), set(dest.LANGS), key)
        self.assertEqual(page_names("go_take_me")["he"], "קח אותי")
        script = _src("dashboard", "assets", "take-me.js")
        self.assertFalse(re.search(r"[֐-׿؀-ۿЀ-ӿ]", script))     # no words of its own
        self.assertIn("t('go_take_me')", script)
        self.assertIn("t(registry[key].name_key)", script)
        self.assertNotIn("'performance'", script)                                             # no place of its own either

    def test_the_dashboard_gets_the_one_registry(self):
        server = _src("core", "api_server.py")
        self.assertEqual(server.count('"destinations": _destinations_table()'), 2)
        self.assertEqual(dest.table()["organic_report"],
                         {"view": "performance", "anchor": "seoBox", "name_key": "seo_box_title", "panel": "seo_audit"})
        self.assertIn("uallakTakeMe.setRegistry(d.destinations)", PAGE)


class AMessageWithADestination(unittest.TestCase):
    def test_the_mark_is_only_for_a_registered_place(self):
        self.assertEqual(dest.mark("organic_report"), " [[go:organic_report]]")
        with self.assertRaises(KeyError):
            dest.mark("organic_area")
        self.assertEqual(dest.split("מוכן. [[go:organic_report]] [[go:nowhere]]"), ("מוכן.", ["organic_report"]))

    def test_a_text_built_by_code_is_left_as_written(self):
        text = "הדוח האורגני שלכם מוכן." + dest.mark("organic_report")
        self.assertEqual(dest.guard(text, "he"), (text, []))
        self.assertEqual(dest.guard("x [[go:nowhere]]", "he"), ("x", []))                     # an unregistered mark is dropped

    def test_a_real_place_named_as_the_screen_names_it_gets_its_button(self):
        for sentence, lang, key in (("הפוסטים מחכים לאישור שלכם בלשונית סושיאל.", "he", "social"),
                                    ("The drafts are waiting for you in the Social tab.", "en", "social"),
                                    ("Le rapport vous attend dans la section Performance.", "fr", "performance"),
                                    ("Он ждёт вас в разделе Результаты.", "ru", "performance"),
                                    ("الصور جاهزة في قسم الوسائط.", "ar", "media"),
                                    ("הדוח מוכן ומחכה לכם בלשונית ביצועים, תחת דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל.", "he", "organic_report")):
            clean, cases = dest.guard(sentence, lang)
            self.assertEqual((clean, cases), (sentence + dest.mark(key), []), sentence)

    def test_the_sentence_client_27_read_is_replaced_by_the_real_name_and_the_button(self):
        said = "הדוח האורגני שלכם מוכן. הוא מחכה לכם באזור האורגני, ואפשר לשאול אותי עליו כאן."
        clean, cases = dest.guard(said, "he")
        self.assertEqual(clean, "הדוח האורגני שלכם מוכן. זה מחכה לכם כאן: דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל. [[go:organic_report]]")
        self.assertEqual([(c["kind"], c["key"]) for c in cases], [("wrong_name", "organic_report")])
        for sentence, lang in (("It is waiting for you in the organic section.", "en"), ("Il vous attend dans la section organique.", "fr"),
                               ("ينتظركم في القسم العضوي.", "ar"), ("Он ждёт вас в органическом разделе.", "ru")):
            clean, cases = dest.guard(sentence, lang)
            self.assertIn(dest.name("organic_report", lang), clean, sentence)
            self.assertTrue(clean.endswith(dest.mark("organic_report")), sentence)
            self.assertEqual(cases[0]["kind"], "wrong_name", sentence)

    def test_a_place_no_screen_has_is_removed(self):
        clean, cases = dest.guard("סיימתי את הטיוטה. היא מחכה לכם באזור הטיוטות החדש. נדבר מחר.", "he")
        self.assertEqual(clean, "סיימתי את הטיוטה. נדבר מחר.")
        self.assertEqual([(c["kind"], c["key"]) for c in cases], [("unknown_place", "")])
        self.assertEqual(dest.guard("It is ready in the reports tab.", "en")[0], "")          # nothing left: the caller's fixed line

    def test_ordinary_sentences_are_left_exactly_as_written(self):
        for text in ("בוקר טוב דנה, נכנסו 3 לידים חדשים מאז אתמול.", "דף הנחיתה שלכם מוכן לאישור.",
                     "Your landing page is ready for approval.", "איפה נמצא הדוח?", "הקמפיין בגוגל מושהה.",
                     "The form on your landing page is ready.", "מחכה לאישור שלך: דף הנחיתה. https://x.example/a?b=1"):
            self.assertEqual(dest.guard(text, "he"), (text, []), text)

    def test_the_language_is_read_only_when_a_line_of_ours_is_written(self):
        asked = []
        dest.guard("הכול מוכן בלשונית מדיה.", lambda: asked.append(1) or "he")
        self.assertEqual(asked, [])
        dest.guard("מחכה לכם באזור האורגני.", lambda: asked.append(1) or "he")
        self.assertEqual(asked, [1])

    def test_the_owner_hears_each_case_once_and_the_check_never_raises(self):
        from core import chat_fallback
        sent, saved = [], chat_fallback.alert_once
        chat_fallback.alert_once = lambda source, client_id, key, message, days: sent.append((source, client_id, key, message))
        try:
            out = dest.outbound("הוא מחכה לכם באזור האורגני.", 27, "chat reply", "he")
            dest.outbound("הוא מחכה לכם באזור האורגני.", 27, "chat reply", "he")
        finally:
            chat_fallback.alert_once = saved
        self.assertTrue(out.endswith(dest.mark("organic_report")))
        self.assertEqual(len({key for _, _, key, _ in sent}), 1)                              # one key: the alert sink dedupes it
        self.assertIn("client 27", sent[0][3])
        self.assertEqual(dest.outbound(None, 27, "x", "he"), "")


class TheOrganicReadyMessage(unittest.TestCase):
    def test_it_resolves_to_the_report_itself(self):
        from core import seo_audit as sa
        finish = _src("core", "seo_audit.py").split("def _finish(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('+ destinations.mark("organic_report")', finish)
        for key in ("told_ready", "told_updated"):
            for lang in dest.LANGS:
                line = sa.t(key, lang) + dest.mark("organic_report")
                self.assertEqual(dest.guard(line, lang), (line, []), (key, lang))             # no place named in words, nothing to correct
                self.assertEqual(dest.guard(sa.t(key, lang), lang), (sa.t(key, lang), []), (key, lang))
        place = dest.REGISTRY["organic_report"]
        self.assertEqual((place["view"], place["anchor"], place["panel"]), ("performance", "seoBox", "seo_audit"))
        script = _src("dashboard", "assets", "take-me.js")
        self.assertIn("fetch('/api/client/seo-audit/view'", script)                           # the report, not the top of a page
        self.assertIn("frame.setAttribute('sandbox', 'allow-top-navigation-by-user-activation')", script)   # no script, no same origin
        self.assertNotIn("window.location", script)                                           # in this page: no sign-in round trip
        self.assertNotIn("window.open", script)

    def test_the_mark_survives_everything_a_stored_message_passes_through(self):
        from core import client_speech, vendor_names
        from core.redaction import redact
        from core import seo_audit as sa
        line = sa.t("told_ready", "he") + dest.mark("organic_report")
        self.assertEqual(redact(line), line)
        self.assertEqual(vendor_names.scrub_auto(line), line)
        self.assertEqual(client_speech.enforce(line, "he"), line)


class EveryMessageAClientReadsIsChecked(unittest.TestCase):
    def test_the_chat_reply_and_every_stored_chat_message(self):
        answer = _src("core", "api_server.py").split("def _client_chat_answer(", 1)[1].split("\ndef ", 1)[0]
        self.assertLess(answer.index("destinations.outbound(result[\"reply\"]"), answer.rindex("log_communication(client_id, \"outbound\", channel, result[\"reply\"])"))
        stored = _src("agents", "client_agent.py").split("def log_communication(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('str(channel or "").startswith("dashboard_chat")', stored)
        self.assertIn("destinations.outbound(content, client_id", stored)
        prompts = _src("agents", "support_agent.py")
        self.assertEqual(prompts.count("+ STUDIO_RULE + destinations.RULE + NO_SECRETS_RULE"), 2)   # the manager and every specialist
        self.assertIn("דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל / Status report and action plan — your presence on Google", dest.RULE)
        self.assertNotIn("{", dest.RULE)                                                      # it is added to a format template

    def test_the_chat_draws_it_and_the_download_does_not_carry_the_mark(self):
        self.assertIn("uallakTakeMe.split(text)", PAGE)
        self.assertIn("uallakTakeMe.decorate(msg, go.keys)", PAGE)
        self.assertIn("uallakTakeMe.split(e.content || '').text", PAGE)
        self.assertIn('<script src="/assets/take-me.js"></script>', PAGE)


FAKE_PAGE = r"""
const made = [];
function el(tag) {
  const node = { tag, children: [], attrs: {}, listeners: {}, className: '', textContent: '', hidden: false, offsetParent: {},
    classList: { add() {}, remove() {} },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    appendChild(c) { this.children.push(c); c.parent = this; return c; },
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); },
    addEventListener(name, fn) { this.listeners[name] = fn; },
    querySelector(sel) { return this.children.find(c => '.' + c.className === sel) || null; },
    scrollIntoView() { this.scrolled = true; }, insertAdjacentElement(where, c) { this.after = c; return c; } };
  made.push(node);
  return node;
}
const byId = {};
global.document = { head: el('head'), createElement: el, getElementById: id => byId[id] || null,
                    querySelectorAll: () => made.filter(n => n.attrs['data-go']) };
const NAMES = { go_take_me: 'קח אותי', seo_box_title: 'דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל', nav_social: 'סושיאל', go_close: 'סגירה', go_report_missing: 'x' };
const shown = [];
global.window = { uallakI18n: { t: k => NAMES[k] || k }, showView: v => shown.push(v) };
global.setTimeout = fn => fn();
global.fetch = url => { global.fetched = url; return Promise.resolve({ ok: true, text: () => Promise.resolve('<html>report</html>') }); };
require(process.argv[process.argv.length - 1]);
const T = window.uallakTakeMe;
const out = {};
out.split = T.split('הדוח מוכן. [[go:organic_report]]');
const msg = el('div'); msg.className = 'support-msg';
T.decorate(msg, out.split.keys);
out.before_registry = msg.children.length;
T.setRegistry({ organic_report: { view: 'performance', anchor: 'seoBox', name_key: 'seo_box_title', panel: 'seo_audit' } });
const row = msg.children[0].children[0];
out.button = row.children[0].textContent; out.link = row.children[1].textContent; out.href = row.children[1].attrs.href || row.children[1].href;
const unknown = el('div'); T.decorate(unknown, ['nowhere']); out.unknown = unknown.children.length;
byId.seoBox = el('div');
row.children[0].listeners.click();
out.shown = shown; out.scrolled = !!byId.seoBox.scrolled; out.panel = byId.seoBox.after ? byId.seoBox.after.className : '';
Promise.resolve().then(() => Promise.resolve()).then(() => Promise.resolve()).then(() => {
  const frame = byId.seoBox.after.children.find(c => c.tag === 'iframe');
  out.fetched = global.fetched; out.frame = frame ? { sandbox: frame.attrs.sandbox, doc: frame.srcdoc } : null;
  console.log(JSON.stringify(out));
});
"""


@unittest.skipUnless(NODE, "node is not installed: the script's behaviour is not run here")
class TheButtonInTheChat(unittest.TestCase):
    def test_a_message_with_a_registered_destination_draws_the_button_and_the_link_and_the_tap_opens_the_report(self):
        run = subprocess.run([NODE, "-e", FAKE_PAGE, os.path.join(ROOT, "dashboard", "assets", "take-me.js")],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertEqual(out["split"], {"text": "הדוח מוכן.", "keys": ["organic_report"]})
        self.assertEqual(out["before_registry"], 0)                                           # waits for the registry, then draws
        self.assertEqual((out["button"], out["link"]), ("קח אותי", "דוח מצב ותכנית פעולה — הנוכחות שלכם בגוגל"))
        self.assertEqual(out["unknown"], 0)                                                   # a key the registry lacks draws nothing
        self.assertEqual((out["shown"], out["scrolled"], out["panel"]), (["performance"], True, "take-me-panel"))
        self.assertEqual(out["fetched"], "/api/client/seo-audit/view")
        self.assertEqual(out["frame"], {"sandbox": "allow-top-navigation-by-user-activation", "doc": "<html>report</html>"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
