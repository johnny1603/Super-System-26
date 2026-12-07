/* איציק — the owner's operator as a floating chat on every admin page
   (core/operator_agent, docs/OPERATOR.md).

   Self-contained: one <script src="/assets/itzik-chat.js" defer>, its own CSS,
   its own DOM under one root, no page globals except window.ItzikChat. The
   mobile app reuses it as is.

   ADMIN-ONLY: nothing is drawn until GET /api/admin/operator/presence answers
   with the admin session. Without it (a client, a logged-out admin, any
   error) the page gets nothing at all. Only admin pages load this file.

   The look follows the client agent chat (dashboard/client/index.html):
   minimised = the standing figure waiting in the corner; open = the window
   with the portrait in the header. Minimise/restore is the .minimized class
   ONLY — no node is ever moved (the CLAUDE.md re-parenting trap).

   PRESENCE: a badge on the figure for new alerts / a pending approval / a
   post-deploy problem (core/operator_presence). When the new deploy looks
   wrong, ONE proactive line with the one-tap rollback — at most once per
   browser session per signature (sessionStorage), so it returns only when
   something new happens.

   SECURITY: unchanged. Tier 2 buttons call the same audited routes; a Tier 3
   approval still needs the emailed one-time code, checked server-side. */
(function () {
  'use strict';
  if (window.ItzikChat) return;

  const API = '/api/admin/operator';
  const FACE = '/assets/agents/itzik-';
  const SCENE = '/assets/agents/figures/itzik';      // the photograph in the open window
  const NAME = 'איציק';
  const WORKSPACE = '/admin/operator/';
  // The build of THIS file. Every admin page asks for /assets/itzik-chat.js?v=<BUILD> (tests keep them equal), so a
  // copy kept anywhere between the server and the screen is never the one that runs; the window shows it on hover.
  const BUILD = '20261208a';
  const SIZE_KEY = 'itzik_size';             // localStorage: the window's size, as he dragged it
  const TZ = 'Asia/Jerusalem';
  const SEEN_KEY = 'itzik_seen_at';          // localStorage: alerts older than this were seen
  const PROACTIVE_KEY = 'itzik_proactive';   // sessionStorage: proactive signature already shown
  const POLL_MS = 90000;

  // ─── Storage that never throws (private windows, blocked storage) ──────────
  function getStore(kind, key) { try { return window[kind].getItem(key); } catch (e) { return null; } }
  function setStore(kind, key, value) { try { window[kind].setItem(key, value); } catch (e) { /* fine */ } }

  // ─── API ───────────────────────────────────────────────────────────────────
  async function call(path, opts) {
    const r = await fetch(API + path, Object.assign({ credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } }, opts || {}));
    if (r.status === 401 || r.status === 403) { const e = new Error('auth'); e.auth = true; throw e; }
    let body = {}; try { body = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) { const d = body.detail || {}; throw new Error((d.code || ('HTTP ' + r.status)) + (d.detail ? ' — ' + d.detail : '')); }
    return body.data;
  }
  const post = (path, data) => call(path, { method: 'POST', body: JSON.stringify(data || {}) });

  const ERR_HE = {
    ERR_ALREADY_MERGED: 'השינוי כבר מוזג ל-master, אז אין מה לבטל. אפשר רק לנקות את הענף שלו.',
    ERR_PR_NOT_CLOSED: 'GitHub לא אישר שה-PR נסגר. השינוי נשאר פתוח, אפשר לנסות שוב.',
    ERR_GATE_WRONG: 'קוד שגוי', ERR_GATE_EXPIRED: 'הקוד פג תוקף או כבר נוצל — בקש קוד חדש', ERR_GATE_LOCKED: 'יותר מדי ניסיונות — בקש קוד חדש',
    ERR_GATE_MISMATCH: 'הקוד לא שייך לפעולה הזו או לחלון הזה', ERR_GATE_DISABLED: 'שינויי קוד כבויים (חסרות הגדרות)',
    ERR_TESTS_FAILED: 'הבדיקות נכשלו ב-PR — לא ממזג', ERR_TESTS_PENDING: 'הבדיקות של ה-PR עוד רצות, אז לא מיזגתי ולא שלחתי קוד.',
    ERR_PR_CHANGED: 'מישהו דחף ל-PR אחרי שביקשת אישור — בקש קוד חדש', ERR_MASTER_MOVED: 'master השתנה מתחת לשינוי — בקש מאיציק להציע מחדש',
    ERR_OWNER_TAP_ONLY: 'רק בלחיצה שלך', ERR_NO_PREVIOUS_REVISION: 'אין גרסה קודמת מוכנה', ERR_FLAG_OWNER_ONLY: 'את זה אפשר רק לכבות מכאן',
    ERR_MESSAGE_TRUNCATED: 'ההודעה נשמרה מקוצרת (לפני 1.11) — לא שולח שוב', ERR_AUDIT_UNAVAILABLE: 'יומן הפעולות לא זמין — לא בוצע כלום',
    ERR_NOTHING_TO_ARCHIVE: 'אין עדיין מה לשמור בארכיון', ERR_NO_SUCH_CONVERSATION: 'השיחה הזו כבר לא בארכיון',
    ERR_CONFIRM_PHRASE: 'כדי למחוק צריך להקליד: מחק', ERR_NOT_ARCHIVED: 'אפשר למחוק רק שיחה מהארכיון',
    ERR_WRONG_STATE: 'השלב הזה כבר בוצע', ERR_GATE_EMAIL_FAILED: 'המייל עם הקוד לא נשלח', ERR_GATE_UNAVAILABLE: 'לא הצלחתי לשמור את בקשת הקוד כרגע',
    ERR_DEPLOY_NOT_STARTED: 'המיזוג בוצע אבל הפריסה לא התחילה', ERR_PR_NOT_OPEN: 'ה-PR כבר לא פתוח',
    ERR_VOICE_NOT_CONFIGURED: 'הקול עוד לא הוגדר: חסר המפתח (scripts/set_elevenlabs_agents_key.sh)',
    ERR_VOICE_NOT_SET_UP: 'הקול עוד לא הוגדר: צריך להריץ scripts/voice_setup.sh run', ERR_VOICE_DAILY_CAP: 'הגענו לתקרת דקות השיחה להיום',
    ERR_VOICE_VENDOR: 'שירות הקול לא ענה כרגע', ERR_VOICE_SDK: 'רכיב השיחה לא נטען', ERR_VOICE_MIC: 'אין גישה למיקרופון בדפדפן',
    ERR_VOICE_NOTHING_TO_READ: 'אין בהודעה הזו טקסט להקראה', ERR_VOICE_SESSION: 'השיחה הזו כבר נסגרה'
  };
  function errCode(e) { return String((e && e.message) || e || '').split(' — ')[0]; }
  // After these the SAME emailed code still works (nothing consumed it); after anything else it is dead
  const CODE_STILL_LIVE = ['ERR_GATE_WRONG', 'ERR_TESTS_PENDING'];
  function asList(v) {
    if (Array.isArray(v)) return v.map(x => String(x == null ? '' : x).trim()).filter(Boolean);
    return String(v || '').split('\n').map(x => x.replace(/^\s*(?:[•*\-–]|\d+[.)])\s+/, '').trim()).filter(Boolean);
  }
  function errText(e) { if (e && e.auth) return '⚠ לא מחובר לניהול'; const code = String(e.message || e).split(' — ')[0]; return '⚠ ' + (ERR_HE[code] || e.message || e); }

  // ─── DOM helpers ───────────────────────────────────────────────────────────
  function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function when(iso) { if (!iso) return '—'; try { return new Date(iso).toLocaleString('he-IL', { dateStyle: 'short', timeStyle: 'short' }); } catch (e) { return iso; } }
  function changed() { try { window.dispatchEvent(new CustomEvent('itzik:changed')); } catch (e) { /* old browser */ } }

  // A face: WebP first, then the PNG, then the initial — like the client chat.
  function picture(kind, cls) {
    const holder = el('span', cls); holder.dataset.initial = 'א';
    const pic = document.createElement('picture');
    const src = document.createElement('source'); src.type = 'image/webp'; src.srcset = FACE + kind + '.webp';
    const img = document.createElement('img'); img.alt = ''; img.decoding = 'async'; img.src = FACE + kind + '.png';
    img.addEventListener('error', () => {
      if (src.parentNode && !img.dataset.retried) { img.dataset.retried = '1'; src.remove(); img.src = FACE + kind + '.png'; return; }
      holder.classList.add('failed');
    });
    pic.appendChild(src); pic.appendChild(img); holder.appendChild(pic);
    return holder;
  }

  // ─── Actions and cards (shared with the workspace page) ────────────────────
  function summarize(r) {
    if (!r) return '';
    if (r.to) return (r.done ? 'התנועה עברה ל-' : 'נשלח, עוד מתעדכן: ') + r.to + ' (מ-' + r.from + ')';
    if (r.flag) return r.flag + ': ' + (r.after ? 'פעיל' : 'כבוי');
    if ('sent' in r) return r.sent ? 'נשלח' : 'השליחה נכשלה שוב';
    if (r.platform) return r.platform + ': ' + r.state;
    return JSON.stringify(r).slice(0, 300);
  }
  async function runAction(name, params, btn, out) {
    btn.disabled = true; out.textContent = 'מבצע…';
    try {
      const d = await post('/actions/' + name, { params: params || {} });
      // Built from what the call RETURNED: an action that changed nothing is never shown as done
      const did = d.happened !== false;
      out.textContent = (did ? '✓ בוצע. ' : 'לא בוצע דבר. ') + (d.text_he || summarize(d.result)) + (did && d.undo_he ? '\nביטול: ' + d.undo_he : '');
      if (!did) btn.disabled = false;
      changed();
    } catch (e) { out.textContent = errText(e); btn.disabled = false; }
  }
  function actionCard(c) {
    const s = el('div', 'itz-card'); s.appendChild(el('div', null, '🔘 ' + c.label_he));
    if (c.reason_he) s.appendChild(el('div', 'itz-muted', c.reason_he));
    const row = el('div', 'itz-row'), out = el('div', 'itz-result');
    const b = el('button', 'itz-b ' + (c.danger ? 'danger' : 'primary'), c.button_he || 'בצע עכשיו');
    b.type = 'button'; b.onclick = () => runAction(c.action, c.params, b, out); row.appendChild(b);
    s.appendChild(row); s.appendChild(out);
    if (c.undo_he) s.appendChild(el('div', 'itz-muted', 'ביטול: ' + c.undo_he));
    return s;
  }
  function diffPre(text) {
    const pre = el('pre', 'itz-diff');
    String(text || '').split('\n').forEach(line => {
      const cls = line.startsWith('+++') || line.startsWith('---') || line.startsWith('@@') ? 'h' : line.startsWith('+') ? 'a' : line.startsWith('-') ? 'd' : null;
      pre.appendChild(el('span', cls, line + '\n'));
    });
    return pre;
  }
  const STATUS_HE = { proposed: 'הוצע — לא נדחף לשום מקום', pr_open: 'PR פתוח — ממתין לאישור מיזוג ופריסה', merged: 'מוזג',
    deploying: 'בפריסה…', deployed: 'נפרס ✓', deploy_failed: 'הפריסה נכשלה', closed: 'נסגר בלי ביצוע',
    deploy_held: 'מוזג ל-master ולא נפרס: הפריסה הבאה תעלה אותו' };
  // why a closed change closed: a withdrawal carries its own words after "withdrawn: "
  function closedText(reason) {
    const r = String(reason || '');
    return r.indexOf('withdrawn') === 0 ? 'בוטל לבקשה. שום דבר לא הגיע ל-master.' : (CLOSED_HE[r] || r);
  }
  // an approval nobody completed closes itself and says why (core/operator_stale)
  const CLOSED_HE = { not_approved_in_time: 'לא אושר בזמן. שום דבר לא נדחף.', pr_not_merged_in_time: 'ה-PR לא מוזג בזמן ונסגר. הקוד באוויר לא השתנה.',
    pr_already_closed: 'ה-PR כבר היה סגור.', pr_merged_outside: 'ה-PR מוזג שלא דרך איציק.',
    deploy_result_never_read: 'תוצאת הפריסה לא נקראה. לא ידוע אם עלתה - כדאי לבדוק את הגרסה.' };
  // The Tier 3 approval card: each step asks for an emailed code; the server (operator_changes + operator_gate)
  // is what checks it. Three rules of the flow (the owner, 2026-12-06):
  // 1. THE CODE BOX HAS NO TIMER. A card with its box open is "engaged" and nothing redraws it - not the page's
  //    refresh, not a poll. It goes away only when he submits the code or closes it himself.
  // 2. NEVER QUIET. The moment he approves the card says it got the code and is working, and it keeps saying where
  //    the change is (PR opened, tests running, merged, deploying, deployed) - `say` + `watchChange`.
  // 3. THE SAME FROM EVERY WINDOW. Every card of one change, in the chat and on the workspace page, is redrawn
  //    together from the server's state (a card drawn from the chat history is a snapshot and goes stale), and ONE
  //    live code serves them all: a second click anywhere reuses the code already sent instead of mailing another.
  const TESTS_HE = { pending: 'הבדיקות על ה-PR עוד רצות', passed: 'הבדיקות על ה-PR עברו ✓', failed: 'הבדיקות על ה-PR נכשלו', none: 'אין בדיקות על ה-PR הזה' };
  const GATES_KEY = 'itzik_gates';           // sessionStorage: the live code request per change + step (never the code)
  const WATCH_MS = 10000, WATCH_MAX_MS = 45 * 60 * 1000;
  const timeline = {}, watchers = {}, lastSeen = {};
  function gates() { try { return JSON.parse(getStore('sessionStorage', GATES_KEY) || '{}') || {}; } catch (e) { return {}; } }
  function liveGate(key) { const g = gates()[key]; return g && g.until > Date.now() + 20000 ? g : null; }
  function keepGate(key, g) {
    const all = gates();
    Object.keys(all).forEach(k => { if (!(all[k] && all[k].until > Date.now())) delete all[k]; });
    if (g) all[key] = g; else delete all[key];
    setStore('sessionStorage', GATES_KEY, JSON.stringify(all));
  }
  function changeCards(id) { return document.querySelectorAll('[data-change="' + CSS_ESCAPE(id) + '"]'); }
  function say(id, line) {
    (timeline[id] = timeline[id] || []).push(line);
    changeCards(id).forEach(n => { const t = n.querySelector('.itz-timeline'); if (t) t.textContent = timeline[id].join('\n'); });
  }
  // Every card of this change, wherever it is drawn. An engaged card (its code box is open) is left alone unless forced.
  function redrawChange(ch, force) {
    changeCards(ch.id).forEach(n => { if (force || !n.dataset.engaged) n.replaceWith(renderChange(ch)); });
  }
  async function refreshChange(id, force) {
    try { const fresh = await call('/changes/' + id + '/progress'); redrawChange(fresh, force); watchChange(fresh); return fresh; }
    catch (e) { return null; }
  }
  // The workspace page's lists: in place, so an engaged card keeps its box, its text and its focus
  function syncChanges(box, list) {
    const have = {};
    Array.prototype.forEach.call(box.children, n => { if (n.dataset && n.dataset.change) have[n.dataset.change] = n; });
    (list || []).forEach(ch => {
      const old = have[ch.id]; delete have[ch.id];
      if (!old) box.appendChild(renderChange(ch));
      else if (!old.dataset.engaged) old.replaceWith(renderChange(ch));
    });
    Object.keys(have).forEach(id => { if (!have[id].dataset.engaged) have[id].remove(); });
  }
  function stopWatching(id) { if (watchers[id]) { clearInterval(watchers[id].timer); delete watchers[id]; } }
  // Follows a change that is moving by itself (tests running, deploy running) and says each new stage once
  function watchChange(ch, started) {
    const moving = ch.status === 'merged' || ch.status === 'deploying'
      || (ch.status === 'pr_open' && (started || ch.tests === 'pending'));
    if (!moving || watchers[ch.id]) return;
    lastSeen[ch.id] = ch.status + ':' + (ch.tests || (ch.status === 'pr_open' ? 'pending' : ''));
    const since = Date.now();
    const tick = async () => {
      if (document.hidden) return;
      if (Date.now() - since > WATCH_MAX_MS) { stopWatching(ch.id); say(ch.id, 'הפסקתי לעקוב אחרי 45 דקות. "בדוק סטטוס" או רענון הדף מראים את המצב.'); return; }
      let p; try { p = await call('/changes/' + ch.id + '/progress'); } catch (e) { return; }
      const now = p.status + ':' + (p.tests || '');
      if (now === lastSeen[ch.id] || (p.status === 'pr_open' && p.tests === 'unknown')) return;
      lastSeen[ch.id] = now;
      let done = false;
      if (p.status === 'pr_open') {
        if (p.tests === 'passed') { say(p.id, '✓ הבדיקות עברו. מחכה לאישור שלך למיזוג ולפריסה.'); done = true; }
        else if (p.tests === 'failed') { say(p.id, '✗ הבדיקות נכשלו ב-PR. לא ממזג.'); done = true; }
        else if (p.tests === 'none') { say(p.id, 'אין בדיקות על ה-PR הזה. מחכה לאישור שלך למיזוג ולפריסה.'); done = true; }
      } else if (p.status === 'deploying') say(p.id, 'הפריסה לייצור רצה…');
      else if (p.status === 'deployed') { say(p.id, '✓ נפרס לייצור. הגרסה החדשה באוויר.'); done = true; }
      else if (p.status === 'deploy_failed') { say(p.id, '✗ הפריסה נכשלה. המיזוג בוצע; הגרסה הקודמת עדיין באוויר.'); done = true; }
      else done = true;
      redrawChange(p, false);
      if (done) { stopWatching(p.id); changed(); }
    };
    watchers[ch.id] = { timer: setInterval(tick, WATCH_MS) };
  }
  function afterStep(res) {
    if (res.status === 'pr_open') say(res.id, '✓ הענף וה-PR נפתחו' + (res.pr_number ? ' (PR #' + res.pr_number + ')' : '') + '. הבדיקות רצות עכשיו; אעדכן כאן כשיסתיימו.');
    else if (res.status === 'deploying') { say(res.id, '✓ מוזג ל-master.'); say(res.id, 'הפריסה לייצור התחילה; אעדכן כאן כשתסתיים.'); }
    else if (res.status === 'merged') say(res.id, '✓ מוזג ל-master.');
    redrawChange(res, true); watchChange(res, true); changed();
  }
  function renderChange(ch) {
    const s = el('div', 'itz-card'); s.dataset.change = ch.id;
    s.appendChild(el('div', null, '🧩 שינוי קוד #' + ch.id + ': ' + ch.title));
    s.appendChild(el('div', 'itz-muted', (STATUS_HE[ch.status] || ch.status) + (ch.status === 'pr_open' && TESTS_HE[ch.tests] ? ' · ' + TESTS_HE[ch.tests] : '')
      + (ch.status === 'closed' ? ' · ' + closedText(ch.closed_reason) : '')
      + (ch.branch && ch.branch_deleted ? ' · הענף נמחק' : '')));
    // the owner decides what goes up: everything else on master that this deploy would carry (2026-12-08)
    if (ch.status === 'pr_open' && ch.also_ships && ch.also_ships.text_he) s.appendChild(el('div', 'itz-warn', '⚠ ' + ch.also_ships.text_he));
    if (ch.what_he) s.appendChild(el('div', null, 'מה משתנה: ' + ch.what_he));
    if (ch.why_he) s.appendChild(el('div', null, 'למה: ' + ch.why_he));
    s.appendChild(el('div', 'itz-muted', 'קבצים: ' + (ch.files || []).join(', ')));
    if (ch.pr_url) { const a = el('a', 'itz-a', 'ה-PR ב-GitHub ←'); a.href = ch.pr_url; a.target = '_blank'; a.rel = 'noopener'; s.appendChild(a); }
    const det = el('details'); det.appendChild(el('summary', null, 'ה-diff המלא')); det.appendChild(diffPre(ch.diff)); s.appendChild(det);
    const out = el('div', 'itz-result'), row = el('div', 'itz-row');
    const said = el('div', 'itz-timeline'); said.setAttribute('role', 'status'); said.textContent = (timeline[ch.id] || []).join('\n');
    const step = ch.status === 'proposed' ? ['open_pr', 'אשר: פתח ענף ו-PR', '/open-pr'] : ch.status === 'pr_open' ? ['merge_deploy', 'אשר: מזג ופרוס לייצור', '/merge-deploy'] : null;
    if (step) {
      const key = ch.id + ':' + step[0] + ':' + (ch.head_sha || '');
      const b = el('button', 'itz-b primary', step[1] + ' (קוד במייל)'); b.type = 'button';
      const release = () => { delete s.dataset.engaged; b.disabled = false; };
      // The step was already done from another window: this card was old. Say so and show the real state.
      const stale = async () => {
        keepGate(key, null); release();
        const fresh = await refreshChange(ch.id, true);
        if (!fresh) out.textContent = 'השלב הזה כבר בוצע מחלון אחר. רענן את הדף כדי לראות את המצב.';
        else say(ch.id, 'השלב הזה כבר בוצע מחלון אחר; עדכנתי את הכרטיס למצב הנוכחי.');
      };
      const openEntry = async (fresh) => {
        b.disabled = true; s.dataset.engaged = '1';
        const old = s.querySelector('.itz-entry'); if (old) old.remove();
        try {
          let g = fresh ? null : liveGate(key);
          if (g) out.textContent = 'כבר שלחתי קוד ל-' + g.sent_to + ' והוא עדיין בתוקף. אותו קוד עובד מכל חלון. הקלד אותו:';
          else {
            out.textContent = 'שולח קוד…';
            g = await post('/changes/' + ch.id + '/request-code', { step: step[0] });
            g.until = Date.now() + (g.expires_in_minutes || 10) * 60000; keepGate(key, g);
            out.textContent = 'שלחתי קוד ל-' + g.sent_to + ' (בתוקף ' + g.expires_in_minutes + ' דקות). החלון נשאר פתוח עד שתאשר או תסגור אותו. הקלד את הקוד:';
          }
          const r2 = el('div', 'itz-row itz-entry'), inp = el('input', 'itz-code'); inp.inputMode = 'numeric'; inp.maxLength = 6; inp.autocomplete = 'one-time-code';
          inp.setAttribute('aria-label', 'קוד אישור');
          const ok = el('button', 'itz-b primary', 'אשר'); ok.type = 'button';
          const again = el('button', 'itz-b', 'שלח קוד חדש'); again.type = 'button';
          const close = el('button', 'itz-b', 'סגור'); close.type = 'button';
          const lock = (on) => { ok.disabled = again.disabled = close.disabled = on; };
          close.onclick = () => { r2.remove(); release(); out.textContent = 'סגרת את חלון הקוד. הקוד שנשלח נשאר בתוקף עד שיפוג; הכפתור פותח את החלון שוב.'; };
          again.onclick = () => openEntry(true);
          ok.onclick = async () => {
            const typed = inp.value.trim();
            if (!typed) { out.textContent = 'הקלד את הקוד מהמייל ואז "אשר".'; inp.focus(); return; }
            lock(true); out.textContent = '';
            say(ch.id, step[0] === 'open_pr' ? 'קיבלתי את האישור. פותח ענף ו-PR…' : 'קיבלתי את האישור. בודק את ה-PR והבדיקות, ואז ממזג ומתחיל פריסה…');
            try { const res = await post('/changes/' + ch.id + step[2], { gate_id: g.gate_id, code: inp.value.trim() });
                  keepGate(key, null); afterStep(res); }
            catch (e) {
              // The box is ALWAYS emptied and the reason is said. A code that can still be used stays
              // usable (type it again); a code that is dead takes the box away and offers a new one.
              const code = errCode(e); inp.value = '';
              if (code === 'ERR_WRONG_STATE') { await stale(); return; }
              say(ch.id, 'לא בוצע: ' + errText(e).replace(/^⚠ /, ''));
              if (CODE_STILL_LIVE.indexOf(code) >= 0) { out.textContent = errText(e) + (code === 'ERR_TESTS_PENDING' ? ' הקוד לא נוצל והוא עדיין בתוקף: הקלד אותו שוב כשהבדיקות יסתיימו.' : ' הקלד שוב.'); lock(false); inp.focus(); }
              else { keepGate(key, null); r2.remove(); release(); out.textContent = errText(e) + ' הקוד הזה כבר לא שמיש. לחיצה על הכפתור שולחת קוד חדש.'; }
            }
          };
          inp.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); ok.click(); } });
          r2.appendChild(inp); r2.appendChild(ok); r2.appendChild(again); r2.appendChild(close); s.appendChild(r2); inp.focus();
        } catch (e) {
          if (errCode(e) === 'ERR_WRONG_STATE') { await stale(); return; }
          out.textContent = errText(e); release();
        }
      };
      b.onclick = () => openEntry(false);
      row.appendChild(b);
    }
    if (ch.status === 'deploying' || ch.status === 'merged' || ch.status === 'pr_open') {
      const b = el('button', 'itz-b', ch.status === 'pr_open' ? 'בדוק את הבדיקות' : 'בדוק סטטוס פריסה'); b.type = 'button';
      b.onclick = async () => { b.disabled = true; const fresh = await refreshChange(ch.id, false); if (!fresh) out.textContent = 'לא הצלחתי לקרוא את המצב כרגע.'; b.disabled = false; changed(); };
      row.appendChild(b);
    }
    // WITHDRAW: what was opened is closed from here (the PR on GitHub, the change, its branch) - never by hand on GitHub
    if (ch.status === 'proposed' || ch.status === 'pr_open') {
      const x = el('button', 'itz-b', ch.status === 'pr_open' ? 'סגור את השינוי וה-PR' : 'בטל את השינוי'); x.type = 'button';
      x.onclick = async () => {
        if (x.dataset.sure !== '1') { x.dataset.sure = '1'; x.textContent = 'בטוח? לחיצה נוספת סוגרת'; return; }
        x.disabled = true; out.textContent = 'סוגר…';
        try {
          const r = await post('/changes/' + ch.id + '/close', {});
          say(ch.id, '✓ נסגר' + (r.pr === 'closed' ? ', ה-PR נסגר ב-GitHub' : '') + (r.branch === 'deleted' ? ', הענף נמחק' : '') + '.');
          redrawChange(r.change, false); stopWatching(ch.id); changed();
        } catch (e) { out.textContent = errText(e); x.disabled = false; delete x.dataset.sure; x.textContent = 'נסה שוב לסגור'; }
      };
      row.appendChild(x);
    }
    if (ch.deploy_run && ch.deploy_run.url) { const a = el('a', 'itz-a', 'ריצת הפריסה ←'); a.href = ch.deploy_run.url; a.target = '_blank'; a.rel = 'noopener'; row.appendChild(a); }
    s.appendChild(row); s.appendChild(out); s.appendChild(said);
    return s;
  }
  // The ONE budget card: the task paused at its cost cap; "continue" is the
  // only way it goes on (core/operator_agent.ask with continue_task)
  function budgetCard(c) {
    const s = el('div', 'itz-card'); s.dataset.task = c.task_id;
    s.appendChild(el('div', null, '⏸ ' + c.label_he));
    const row = el('div', 'itz-row'), out = el('div', 'itz-result');
    const b = el('button', 'itz-b primary', c.button_he || 'המשך'); b.type = 'button';
    b.onclick = () => { b.disabled = true; continueTask(c.task_id, out); };
    row.appendChild(b); s.appendChild(row); s.appendChild(out);
    return s;
  }
  // A card's content as plain text — what the owner sees when a card cannot be
  // drawn (an unknown type, a broken payload). Never a card that silently vanishes.
  // An improvement idea he raised after a diagnosis. Nothing runs from here:
  // "prepare the fix" only SENDS him a message, and code still needs the two
  // emailed codes. "not now" marks it dismissed in his list.
  function ideaCard(c) {
    const idea = c.idea || {};
    const s = el('div', 'itz-card'); s.dataset.idea = idea.id || '';
    s.appendChild(el('div', null, '💡 ' + (idea.title || '')));
    if (idea.why_he) s.appendChild(el('div', 'itz-small', idea.why_he));
    const meta = [];
    if (idea.effort) meta.push('מאמץ: ' + ({ small: 'קטן', medium: 'בינוני', large: 'גדול' }[idea.effort] || idea.effort));
    if (idea.tier) meta.push({ tier2: 'פעולה בטוחה', tier3: 'שינוי קוד — באישור במייל', owner: 'רק אתה יכול' }[idea.tier] || '');
    if (meta.length) s.appendChild(el('div', 'itz-small', meta.filter(Boolean).join(' · ')));
    const row = el('div', 'itz-row'), out = el('div', 'itz-result');
    if (idea.tier !== 'owner') {
      const go = el('button', 'itz-b primary', 'תכין הצעה'); go.type = 'button';
      go.onclick = () => { if (busy) { out.textContent = NAME + ' באמצע משימה — נסה שוב כשיסיים.'; return; } go.disabled = true; runAsk({ message: 'תכין הצעת תיקון לרעיון: ' + (idea.title || '') }, 'תכין הצעה: ' + (idea.title || '')); };
      row.appendChild(go);
    }
    const no = el('button', 'itz-b', 'לא עכשיו'); no.type = 'button';
    no.onclick = async () => { no.disabled = true; try { await post('/ideas/' + encodeURIComponent(idea.id) + '/dismissed', {}); out.textContent = 'ירד מהרשימה.'; } catch (e) { out.textContent = errText(e); no.disabled = false; } };
    row.appendChild(no); s.appendChild(row); s.appendChild(out);
    return s;
  }
  function cardText(c) {
    if (!c || typeof c !== 'object') return '';
    if (c.type === 'idea' && c.idea) return '💡 רעיון לשיפור: ' + (c.idea.title || '') + (c.idea.why_he ? '\n' + c.idea.why_he : '');
    if (c.type === 'report' && c.report) return reportText(c.report);
    if (c.type === 'change' && c.change) return '🧩 הצעת שינוי קוד: ' + (c.change.title || '') + (c.change.what_he ? '\nמה משתנה: ' + c.change.what_he : '');
    if (c.type === 'action') return '🔘 הצעה: ' + (c.label_he || '') + (c.reason_he ? '\n' + c.reason_he : '');
    return c.text_he || c.label_he || c.summary_he || c.title || '';
  }
  function renderCard(c) {
    if (c && c.type === 'report') return null;     // a report is drawn as its own message
    try {
      if (c.type === 'action') return actionCard(c);
      if (c.type === 'budget') return budgetCard(c);
      if (c.type === 'done') { const s = el('div', 'itz-card'); s.appendChild(el('div', null, (c.happened === false ? 'לא בוצע: ' : '✓ ') + c.label_he)); s.appendChild(el('div', 'itz-small', c.text_he || summarize(c.result))); return s; }
      if (c.type === 'change') return renderChange(c.change);
      if (c.type === 'idea' && c.idea && c.idea.id) return ideaCard(c);
    } catch (e) { /* drawn as text below */ }
    const t = cardText(c);
    return t ? el('div', 'itz-card itz-small', t) : null;
  }
  function reportText(r) {
    const lines = ['📋 ' + (r.title || ''), '', r.summary_he || '', '', 'סיבה משוערת: ' + (r.cause_he || '')];
    const evidence = asList(r.evidence), steps = asList(r.owner_steps);
    if (evidence.length) lines.push('', 'ראיות:', ...evidence.map(e => '• ' + e));
    if (r.next_he) lines.push('', 'הלאה: ' + r.next_he);
    if (steps.length) lines.push('', 'מה רק אתה יכול לעשות:', ...steps.map((s, i) => (i + 1) + '. ' + s));
    return lines.join('\n');
  }

  // ─── Badge + proactive decisions (pure; the tests read these) ──────────────
  function badgeText(presence) { const n = (presence && presence.badge) || 0; return n > 0 ? (n > 9 ? '9+' : String(n)) : ''; }
  function proactiveToShow(presence, shownSignature) {
    const p = presence && presence.proactive;
    return p && p.signature && p.signature !== shownSignature ? p : null;
  }

  // ─── The window ────────────────────────────────────────────────────────────
  const CSS = `
/* Tokens on the cards too: the workspace page renders approval cards outside the root */
.itz-root, .itz-card { --itz-bg:#171717; --itz-bg2:#1F1F1F; --itz-accent:#FF4C1F; --itz-accent-dim:rgba(255,76,31,.12);
  --itz-text:#F7F4EF; --itz-gray:#8A8A85; --itz-border:rgba(255,255,255,.09); --itz-green:#00C96E; --itz-red:#FF3B3B; }
.itz-root { position:fixed; left:20px; bottom:20px; z-index:900; font-family:'Heebo',system-ui,sans-serif; color:var(--itz-text);
  font-size:14px; direction:rtl; text-align:right; }
.itz-root *, .itz-root *::before, .itz-root *::after { box-sizing:border-box; }
.itz-window { width:min(var(--itz-w, 640px), calc(100vw - 40px)); height:min(var(--itz-h, 580px), calc(100vh - 40px)); background:var(--itz-bg); border:1px solid var(--itz-border);
  border-radius:18px; display:flex; flex-direction:column; overflow:hidden; box-shadow:0 20px 60px rgba(0,0,0,.55); position:relative; }
.itz-figure { display:none; }
/* HIS SCENE IN THE WINDOW: a photograph fills a strip on the left of the panel and fades into it on the messages' side.
   Decoration only: full from 560px, slim from 440px, never on a phone - there the round portrait stays. */
.itz-person { display:none; position:absolute; top:0; bottom:0; left:0; width:var(--itz-person, 0px); overflow:hidden; pointer-events:none; }
.itz-person-body, .itz-person-body picture { display:block; width:100%; height:100%; }
.itz-person-body img { display:block; width:100%; height:100%; object-fit:cover; object-position:50% 12%;
  -webkit-mask-image:linear-gradient(to right, #000 56%, transparent 100%); mask-image:linear-gradient(to right, #000 56%, transparent 100%); }
@media (min-width:641px) {
  .itz-window.person-full { --itz-person:220px; }
  .itz-window.person-slim { --itz-person:150px; }
  .itz-window.person-full:not(.minimized), .itz-window.person-slim:not(.minimized) { padding-left:var(--itz-person); }
  .itz-window.person-full .itz-person, .itz-window.person-slim .itz-person { display:block; }
  .itz-window.person-full .itz-ava, .itz-window.person-slim .itz-ava { display:none; }
}
.itz-person-waves { position:absolute; left:14px; bottom:14px; display:none; align-items:flex-end; gap:3px; height:26px; padding:5px 9px;
  border-radius:100px; background:rgba(13,13,13,.62); z-index:2; }
.itz-person-waves i { display:block; width:4px; height:8px; border-radius:2px; background:var(--itz-accent, #FF4C1F); }
.itz-window.itz-speaking .itz-person-waves { display:flex; }
@media (prefers-reduced-motion:no-preference) {
  .itz-window.itz-speaking .itz-person-waves i { animation:itzWave .7s ease-in-out infinite; }
  .itz-window.itz-speaking .itz-person-waves i:nth-child(2) { animation-delay:.15s; }
  .itz-window.itz-speaking .itz-person-waves i:nth-child(3) { animation-delay:.3s; }
}
@keyframes itzWave { 0%, 100% { height:5px; } 50% { height:16px; } }
.itz-window.minimized { width:auto; height:auto; background:transparent; border:none; box-shadow:none; overflow:visible; }
.itz-window.minimized > :not(.itz-figure) { display:none !important; }
.itz-window.minimized .itz-figure { display:flex; flex-direction:column; align-items:center; position:relative; padding-top:4px; }
.itz-stage { position:relative; display:block; height:150px; padding:0; border:0; background:none; cursor:pointer;
  font-family:inherit; color:inherit; -webkit-tap-highlight-color:transparent; }
.itz-stage::before { content:''; position:absolute; left:-18%; right:-18%; top:6%; bottom:0; border-radius:50% 50% 40% 40%;
  pointer-events:none; background:radial-gradient(ellipse at 50% 55%, rgba(255,255,255,.20), rgba(255,255,255,.06) 55%, transparent 72%); }
.itz-stage:focus-visible { outline:2px solid var(--itz-accent); outline-offset:4px; border-radius:12px; }
.itz-body { position:relative; z-index:1; display:block; height:100%; filter:drop-shadow(0 6px 10px rgba(0,0,0,.45));
  transform-origin:50% 100%; transition:transform .18s ease; }
@media (hover:hover) { .itz-stage:hover .itz-body { transform:translateY(-3px); } }
.itz-body picture, .itz-ava picture { display:block; height:100%; }
.itz-body img, .itz-ava img { display:block; height:100%; width:auto; }
.itz-ava img { width:100%; object-fit:cover; }
.itz-body.failed picture, .itz-ava.failed picture { display:none; }
.itz-body.failed::after, .itz-ava.failed::after { content:attr(data-initial); display:flex; align-items:center; justify-content:center;
  width:56px; height:56px; margin-top:60px; border-radius:50%; background:var(--itz-accent); color:#fff; font-weight:900; font-size:24px; }
.itz-ava.failed::after { width:100%; height:100%; margin:0; font-size:16px; }
.itz-shadow { position:absolute; left:50%; bottom:-3px; width:62%; height:10px; transform:translateX(-50%); border-radius:50%;
  background:radial-gradient(closest-side, rgba(0,0,0,.55), transparent); }
.itz-badge { position:absolute; top:2px; right:-4px; z-index:2; min-width:22px; height:22px; padding:0 6px; border-radius:11px;
  background:var(--itz-red); color:#fff; font-size:12px; font-weight:700; line-height:22px; text-align:center;
  box-shadow:0 0 0 2px #0D0D0D; }
.itz-badge[hidden] { display:none; }
.itz-name { margin-top:6px; font-size:11.5px; font-weight:700; background:var(--itz-bg); border:1px solid var(--itz-border);
  border-radius:100px; padding:2px 10px; white-space:nowrap; box-shadow:0 4px 12px rgba(0,0,0,.35); }
.itz-say { position:absolute; bottom:calc(100% + 6px); left:0; width:max-content; max-width:220px; background:var(--itz-bg);
  border:1px solid var(--itz-red); border-radius:12px; padding:7px 10px; font-size:12.5px; line-height:1.4; cursor:pointer;
  box-shadow:0 8px 20px rgba(0,0,0,.45); }
.itz-say[hidden] { display:none; }
.itz-head { padding:11px 12px; border-bottom:1px solid var(--itz-border); display:flex; align-items:center; gap:8px;
  background:linear-gradient(180deg,#1c1c1c,var(--itz-bg)); }
.itz-ava { width:38px; height:38px; border-radius:50%; overflow:hidden; flex-shrink:0; background:var(--itz-accent-dim); }
.itz-titles { flex:1; min-width:0; }
.itz-title { display:block; font-size:14px; font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.itz-sub { display:block; font-size:11px; color:var(--itz-green); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.itz-btn { min-width:34px; height:34px; padding:0 9px; border-radius:9px; background:var(--itz-bg2); border:1px solid var(--itz-border);
  color:var(--itz-gray); cursor:pointer; font-size:15px; font-family:inherit; display:flex; align-items:center; justify-content:center;
  flex-shrink:0; text-decoration:none; white-space:nowrap; gap:5px; }
.itz-btn span { font-size:12px; font-weight:700; }
/* TOP = managing the conversation (wraps under the name when the window is narrow). BOTTOM = talking to him. */
.itz-head { flex-wrap:wrap; }
.itz-head .itz-titles { min-width:110px; }
.itz-input { flex-wrap:wrap; }
.itz-input textarea { flex:1 1 100% !important; }
.itz-input .itz-send { margin-inline-start:auto; }
.itz-btn.itz-talk { height:38px; border-radius:19px; padding:0 13px; font-size:13px; }
.itz-window .cw-input-area.recording .itz-talk { display:none; }
.itz-btn:hover { border-color:var(--itz-accent); color:var(--itz-accent); }
.itz-attention { padding:8px 12px; border-bottom:1px solid var(--itz-border); background:rgba(255,59,59,.07); font-size:12.5px; }
.itz-attention[hidden] { display:none; }
.itz-attention div + div { margin-top:3px; }
.itz-messages { flex:1; overflow-y:auto; padding:14px; display:flex; flex-direction:column; gap:10px; overscroll-behavior:contain; }
.itz-msg { max-width:88%; padding:9px 13px; border-radius:14px; line-height:1.55; white-space:pre-wrap; word-wrap:break-word; overflow-wrap:anywhere; }
.itz-msg.owner { align-self:flex-start; background:var(--itz-accent-dim); border:1px solid rgba(255,76,31,.35); }
.itz-msg.operator { align-self:flex-end; background:var(--itz-bg2); border:1px solid var(--itz-border); }
.itz-msg.report { border-color:rgba(0,201,110,.45); }
.itz-msg.proactive { border-color:var(--itz-red); }
.itz-card { margin-top:8px; padding:9px; border-radius:10px; background:#121212; border:1px solid var(--itz-border); white-space:normal; }
.itz-muted { color:var(--itz-gray); font-size:12.5px; }
.itz-warn { color:#b7791f; font-size:12.5px; font-weight:700; }
.itz-small { font-size:12px; color:var(--itz-gray); white-space:pre-wrap; overflow-wrap:anywhere; }
.itz-row { display:flex; flex-wrap:wrap; gap:6px; align-items:center; margin-top:8px; }
.itz-result { font-size:12.5px; margin-top:6px; white-space:pre-wrap; overflow-wrap:anywhere; }
.itz-b { font-family:inherit; font-size:13px; font-weight:700; border-radius:9px; padding:8px 12px; min-height:40px; cursor:pointer;
  background:var(--itz-bg2); color:var(--itz-text); border:1px solid var(--itz-border); }
.itz-b.primary { background:var(--itz-accent); border-color:var(--itz-accent); color:#fff; }
.itz-b.danger { background:var(--itz-red); border-color:var(--itz-red); color:#fff; }
.itz-b:disabled { opacity:.45; cursor:default; }
.itz-b.stop { background:transparent; border-color:var(--itz-red); color:var(--itz-red); }
.itz-b.stop[hidden] { display:none; }
.itz-a { color:var(--itz-accent); }
.itz-code { font-family:inherit; font-size:18px; letter-spacing:5px; width:8.5em; text-align:center; padding:7px; border-radius:9px;
  border:1px solid var(--itz-border); background:#0a0a0a; color:var(--itz-text); direction:ltr; }
.itz-diff { direction:ltr; text-align:left; font:11.5px/1.45 ui-monospace,Consolas,monospace; background:#0a0a0a; padding:8px;
  border-radius:8px; overflow-x:auto; max-height:300px; margin-top:6px; white-space:pre; }
.itz-diff .a { color:#7be3a7; } .itz-diff .d { color:#ff8b8b; } .itz-diff .h { color:#8ab4ff; }
.itz-root details summary { cursor:pointer; color:var(--itz-gray); font-size:12.5px; margin-top:6px; }
.itz-timeline { margin-top:6px; padding:6px 9px; border-radius:9px; background:rgba(0,201,110,.08); font-size:12.5px; line-height:1.55; white-space:pre-wrap; }
.itz-timeline:empty { display:none; }
.itz-btn.live { border-color:var(--itz-red); color:var(--itz-red); }
.itz-btn.itz-talk { border-color:rgba(255,76,31,.55); color:var(--itz-text); font-weight:700; gap:4px; }
.itz-btn:disabled { opacity:.45; cursor:default; }
.itz-day { align-self:center; font-size:11px; color:var(--itz-gray); background:var(--itz-bg2); border:1px solid var(--itz-border);
  border-radius:100px; padding:1px 10px; }
.itz-foot { display:flex; align-items:center; gap:8px; margin-top:5px; font-size:11px; color:var(--itz-gray); white-space:normal; }
.itz-time { direction:ltr; font-variant-numeric:tabular-nums; }
.itz-resize { position:absolute; z-index:3; touch-action:none; }
.itz-resize[data-dir="y"] { top:0; left:18px; right:18px; height:6px; cursor:ns-resize; }
.itz-resize[data-dir="x"] { top:18px; bottom:18px; right:0; width:6px; cursor:ew-resize; }
.itz-resize[data-dir="xy"] { top:0; right:0; width:16px; height:16px; cursor:nesw-resize; }
.itz-window.minimized .itz-resize { display:none; }
.itz-send { width:40px; height:40px; border-radius:50%; border:0; background:var(--itz-accent); cursor:pointer; flex-shrink:0;
  display:flex; align-items:center; justify-content:center; padding:0; }
.itz-send:disabled { opacity:.45; cursor:default; }
.itz-input { --border:var(--itz-border); --panel:var(--itz-bg); --panel-2:var(--itz-bg2); --accent:var(--itz-accent); --gray:var(--itz-gray); }
.itz-voice { padding:6px 14px; border-bottom:1px solid var(--itz-border); background:rgba(255,76,31,.08); font-size:12.5px; }
.itz-voice[hidden] { display:none; }
.itz-speak { padding:5px 13px; border:1px solid var(--itz-border); border-radius:100px; background:var(--itz-bg); color:var(--itz-text);
  cursor:pointer; font-family:inherit; font-size:13px; font-weight:700; line-height:1.4; }
.itz-speak:hover, .itz-speak.playing { border-color:var(--itz-accent); color:var(--itz-accent); }
.itz-speak:disabled { opacity:.45; cursor:default; }
.itz-thinking { padding:0 14px 8px; color:var(--itz-gray); font-size:12.5px; }
.itz-thinking[hidden] { display:none; }
.itz-threads { padding:10px 12px; border-bottom:1px solid var(--itz-border); background:#121212; max-height:55%; overflow-y:auto; }
.itz-threads[hidden] { display:none; }
.itz-thread { padding:8px 0; border-top:1px solid var(--itz-border); }
.itz-thread:first-of-type { border-top:none; }
.itz-input { padding:10px 12px; border-top:1px solid var(--itz-border); display:flex; gap:8px; align-items:flex-end; }
.itz-input textarea { flex:1; min-width:0; font-family:inherit; font-size:14px; resize:none; height:44px; max-height:140px; padding:10px 12px;
  border-radius:12px; border:1px solid var(--itz-border); background:#0f0f0f; color:var(--itz-text); }
@media (max-width:640px) {
  .itz-root { left:8px; bottom:8px; }
  .itz-root.open { right:8px; }
  .itz-window:not(.minimized) { width:100%; height:min(82vh, calc(100vh - 16px)); }
  .itz-stage { height:68px; }
  .itz-name { display:none; }
  .itz-resize { display:none; }
  .itz-say { max-width:calc(100vw - 32px); }
}`;

  let root = null, win = null, parts = {}, presence = null, historyLoaded = false, pollTimer = null;

  function build() {
    const style = el('style'); style.id = 'itzik-chat-css'; style.textContent = CSS; document.head.appendChild(style);
    root = el('div', 'itz-root'); root.setAttribute('dir', 'rtl'); root.dataset.itzik = '1';
    win = el('div', 'itz-window minimized'); win.setAttribute('role', 'dialog'); win.setAttribute('aria-label', "הצ'אט עם " + NAME);

    // Minimised: the standing figure, the badge, the one proactive line
    const fig = el('div', 'itz-figure');
    const stage = el('button', 'itz-stage'); stage.type = 'button'; stage.setAttribute('aria-label', "פתיחת הצ'אט עם " + NAME);
    stage.appendChild(picture('figure', 'itz-body')); stage.appendChild(el('span', 'itz-shadow'));
    const badge = el('span', 'itz-badge'); badge.hidden = true; badge.setAttribute('aria-live', 'polite'); stage.appendChild(badge);
    const say = el('div', 'itz-say'); say.hidden = true; say.setAttribute('role', 'status');
    fig.appendChild(say); fig.appendChild(stage); fig.appendChild(el('span', 'itz-name', NAME));
    win.appendChild(fig);

    // Open: header with the portrait, attention strip, log, composer
    const head = el('div', 'itz-head');
    head.appendChild(picture('portrait', 'itz-ava'));
    const titles = el('span', 'itz-titles'); titles.appendChild(el('span', 'itz-title', NAME));
    titles.appendChild(el('span', 'itz-sub', 'השותף הטכני שלך · רק אתה רואה אותו')); head.appendChild(titles);
    titles.title = 'גרסת החלון: ' + BUILD;
    const ws = el('a', 'itz-btn', '📋 '); ws.appendChild(el('span', '', 'הדף שלי')); ws.href = WORKSPACE; ws.title = 'הדף שלי: דוחות, יומן פעולות, אישורים וחזרה לאחור';
    ws.setAttribute('aria-label', 'הדף שלי');
    const dl = el('button', 'itz-btn', '⬇ '); dl.appendChild(el('span', '', 'הורדה')); dl.type = 'button'; dl.title = 'הורדת השיחה כקובץ טקסט'; dl.setAttribute('aria-label', dl.title);
    const min = el('button', 'itz-btn', '–'); min.type = 'button'; min.setAttribute('aria-label', 'מזעור');
    const th = el('button', 'itz-btn', '🗂 '); th.appendChild(el('span', '', 'שיחות')); th.type = 'button'; th.title = 'שיחות: חדשה, ארכיון, מחיקה';
    th.setAttribute('aria-label', 'שיחות'); th.setAttribute('aria-expanded', 'false');
    const talk = el('button', 'itz-btn itz-talk', TALK_OFF); talk.type = 'button'; talk.title = 'שיחה קולית עם ' + NAME;
    talk.setAttribute('aria-label', 'שיחה קולית עם ' + NAME);
    head.appendChild(th); head.appendChild(dl); head.appendChild(ws); head.appendChild(min); win.appendChild(head);
    const voiceLine = el('div', 'itz-voice'); voiceLine.hidden = true; voiceLine.setAttribute('role', 'status'); win.appendChild(voiceLine);
    const threads = el('div', 'itz-threads'); threads.hidden = true; win.appendChild(threads);
    const attention = el('div', 'itz-attention'); attention.hidden = true; win.appendChild(attention);
    const log = el('div', 'itz-messages'); log.setAttribute('aria-live', 'polite'); win.appendChild(log);
    const thinking = el('div', 'itz-thinking', NAME + ' בודק — לוגים, גרסאות, התראות… (עד כ-3 דקות)'); thinking.hidden = true; win.appendChild(thinking);
    const input = el('div', 'itz-input cw-input-area');      // cw-input-area: the dictation strip's own styles (voice-input.js)
    const ta = el('textarea'); ta.placeholder = 'מה קרה? למשל: האתר לא עולה'; ta.setAttribute('aria-label', 'הודעה ל' + NAME);
    ta.rows = 1; ta.dir = 'auto';
    const send = el('button', 'itz-send support-send'); send.type = 'button'; send.title = 'שליחה'; send.setAttribute('aria-label', 'שליחה');
    send.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2.5"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>';
    const stop = el('button', 'itz-b stop', '⏹ עצור'); stop.type = 'button'; stop.hidden = true;
    stop.setAttribute('aria-label', 'לעצור את ' + NAME + ' אחרי הצעד הנוכחי');
    // the box on its own line, then everything for TALKING to him: dictation (added by attachDictation), voice call, stop, send
    input.appendChild(ta); input.appendChild(talk); input.appendChild(stop); input.appendChild(send); win.appendChild(input);

    ['y', 'x', 'xy'].forEach(dir => { const h = el('div', 'itz-resize'); h.dataset.dir = dir; win.appendChild(h); wireResize(h, dir); });
    applySize(readSize());
    // His scene in the open window, on its left: a photograph (not the cut-out). No picture = no strip, the portrait stays.
    const person = el('div', 'itz-person'); person.setAttribute('aria-hidden', 'true');
    const scene = el('span', 'itz-person-body');
    const scenePic = document.createElement('picture');
    const sceneSrc = document.createElement('source'); sceneSrc.type = 'image/webp'; sceneSrc.srcset = SCENE + '.webp';
    const sceneImg = document.createElement('img'); sceneImg.alt = ''; sceneImg.decoding = 'async'; sceneImg.draggable = false; sceneImg.src = SCENE + '.png';
    let sceneOk = true;
    scenePic.appendChild(sceneSrc); scenePic.appendChild(sceneImg); scene.appendChild(scenePic); person.appendChild(scene);
    const waves = el('span', 'itz-person-waves'); for (let i = 0; i < 3; i++) waves.appendChild(el('i')); person.appendChild(waves);
    win.appendChild(person);
    const fitPerson = () => {
      if (win.classList.contains('minimized')) return;
      const w = sceneOk ? (win.offsetWidth || 640) : 0;
      win.classList.toggle('person-full', w >= 560); win.classList.toggle('person-slim', w >= 440 && w < 560);
    };
    sceneImg.addEventListener('error', () => { sceneOk = false; fitPerson(); });
    if (window.ResizeObserver) new ResizeObserver(fitPerson).observe(win);
    root.appendChild(win); document.body.appendChild(root);
    parts = { stage, badge, say, attention, log, thinking, ta, send, stop, min, threads, th, talk, voiceLine, input, dl };
    dl.addEventListener('click', downloadConversation);
    ta.addEventListener('input', growInput);
    attachDictation();
    talk.addEventListener('click', () => { if (voice) endVoice(voice); else startVoice(); });
    th.addEventListener('click', toggleThreads);
    stop.addEventListener('click', requestStop);

    stage.addEventListener('click', open);
    say.addEventListener('click', open);
    min.addEventListener('click', minimize);
    send.addEventListener('click', sendMessage);
    // Like the client windows: Enter sends, Shift+Enter is a new line; on a touch keyboard Enter stays a new line
    ta.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.keyCode === 229) return;
      if (touchKeyboard() && !(e.ctrlKey || e.metaKey)) return;
      e.preventDefault(); sendMessage();
    });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !win.classList.contains('minimized')) minimize(); });
  }

  // ─── Times, like the client windows: HH:MM under each message, a line between days (Israel time) ───
  let lastDay = '';
  function zoned(at, opts) {
    const d = at ? new Date(at) : new Date(); if (isNaN(d.getTime())) return '';
    try { return new Intl.DateTimeFormat('he-IL', Object.assign({ timeZone: TZ }, opts)).format(d); } catch (e) { return ''; }
  }
  function dayKey(at) { return zoned(at, { year: 'numeric', month: '2-digit', day: '2-digit' }); }
  function clock(at) { return zoned(at, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }); }
  function dayLabel(at) {
    const key = dayKey(at);
    if (key === dayKey()) return 'היום';
    if (key === dayKey(Date.now() - 86400000)) return 'אתמול';
    return key;
  }
  function addMessage(role, text, cards, extraCls, id, at) {
    const day = dayKey(at);
    if (day && day !== lastDay) { lastDay = day; parts.log.appendChild(el('div', 'itz-day', dayLabel(at))); }
    const box = el('div', 'itz-msg ' + (role === 'owner' ? 'owner' : 'operator') + (extraCls ? ' ' + extraCls : ''), text);
    (cards || []).forEach(c => { const n = renderCard(c); if (n) box.appendChild(n); });
    const foot = el('div', 'itz-foot'), time = el('span', 'itz-time', clock(at));
    time.title = zoned(at, { dateStyle: 'short', timeStyle: 'medium' });
    foot.appendChild(time);
    if (role !== 'owner' && id && text) foot.appendChild(speakButton(id));
    box.appendChild(foot);
    parts.log.appendChild(box);
    return box;
  }

  // ─── The composer and the window, like the client windows ──────────────────
  function touchKeyboard() { try { return window.matchMedia('(pointer: coarse)').matches; } catch (e) { return false; } }
  function growInput() { const ta = parts.ta; ta.style.height = 'auto'; ta.style.height = Math.min(140, Math.max(44, ta.scrollHeight)) + 'px'; }
  function setInput(text) { parts.ta.value = text; growInput(); }
  // Dictation (dashboard/assets/voice-input.js, the same one the client windows use): the words land in the box as
  // TEXT, nothing is sent until he sends it. Drawn only where the browser can do it.
  const DICTATE_HE = { voice_start: 'הכתבה: הדיבור הופך לטקסט בתיבה', voice_cancel: 'ביטול', voice_done: 'סיימתי', voice_listening: 'מקליט — אפשר לדבר',
    voice_review: 'זה מה שנקלט. אפשר לתקן את הטקסט ואז לשלוח.', voice_nothing: 'לא נקלט דיבור. אפשר לנסות שוב, או פשוט להקליד.',
    voice_denied: 'אין גישה למיקרופון. אפשר לאשר אותה בהגדרות האתר בדפדפן — או פשוט להקליד.', voice_no_mic: 'לא נמצא מיקרופון במכשיר. אפשר פשוט להקליד.',
    voice_network: 'ההמרה לטקסט לא זמינה כרגע. אפשר לנסות שוב בעוד רגע, או להקליד.', voice_failed: 'ההקלטה לא הצליחה הפעם. אפשר לנסות שוב, או להקליד.',
    voice_limit: 'הגענו לאורך המרבי של הקלטה (2 דקות). הטקסט כאן — אפשר לתקן ולשלוח.' };
  function attachDictation() {
    const go = () => {
      if (!window.uallakVoice || !window.uallakVoice.supported() || parts.dictation) return;
      parts.dictation = window.uallakVoice.attach({ area: parts.input, input: parts.ta, before: parts.send,
        t: key => DICTATE_HE[key] || key, lang: () => 'he', word: () => 'הכתבה', setText: setInput });
    };
    if (window.uallakVoice) { go(); return; }
    const s = document.createElement('script'); s.src = '/assets/voice-input.js'; s.onload = go; document.head.appendChild(s);
  }
  function stopDictation() { try { if (parts.dictation) parts.dictation.stop(); } catch (e) { /* nothing was recording */ } }

  // The size is his, per browser: the top edge, the right edge or the corner (the window sits at the bottom-left)
  function sizeLimits() { return { minW: 320, minH: 380, maxW: Math.max(320, window.innerWidth - 40), maxH: Math.max(380, window.innerHeight - 40) }; }
  function readSize() { try { return JSON.parse(getStore('localStorage', SIZE_KEY) || 'null') || null; } catch (e) { return null; } }
  function applySize(size) {
    if (!size) return;
    const l = sizeLimits();
    if (size.w) win.style.setProperty('--itz-w', Math.min(l.maxW, Math.max(l.minW, size.w)) + 'px');
    if (size.h) win.style.setProperty('--itz-h', Math.min(l.maxH, Math.max(l.minH, size.h)) + 'px');
  }
  function wireResize(handle, dir) {
    handle.addEventListener('pointerdown', (e) => {
      if (win.classList.contains('minimized')) return;
      e.preventDefault();
      const box = win.getBoundingClientRect(), start = { x: e.clientX, y: e.clientY, w: box.width, h: box.height };
      let size = { w: box.width, h: box.height };
      const move = (m) => {
        size = { w: dir === 'y' ? start.w : start.w + (m.clientX - start.x), h: dir === 'x' ? start.h : start.h - (m.clientY - start.y) };
        applySize(size);
      };
      const up = () => {
        window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
        const l = sizeLimits();
        setStore('localStorage', SIZE_KEY, JSON.stringify({ w: Math.round(Math.min(l.maxW, Math.max(l.minW, size.w))),
          h: Math.round(Math.min(l.maxH, Math.max(l.minH, size.h))) }));
      };
      window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
    });
  }

  // The conversation as a text file, read from the server's record (never from what the screen happens to show)
  function conversationText(rows) {
    return (rows || []).map(m => '[' + zoned(m.created_at, { dateStyle: 'short', timeStyle: 'short' }) + '] '
      + (m.role === 'owner' ? 'אתה' : NAME) + ': ' + (m.content || '')).join('\n\n');
  }
  async function downloadConversation() {
    parts.dl.disabled = true;
    try {
      const rows = await call('/messages');
      const url = URL.createObjectURL(new Blob(['\ufeff' + conversationText(rows)], { type: 'text/plain;charset=utf-8' }));
      const a = el('a'); a.href = url; a.download = 'itzik-' + dayKey().replace(/\D+/g, '-') + '.txt';
      document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 4000);
    } catch (e) { addMessage('operator', errText(e)); scrollDown(); }
    parts.dl.disabled = false;
  }
  function scrollDown() { parts.log.scrollTop = parts.log.scrollHeight; }

  async function loadHistory() {
    let rows; try { rows = await call('/messages'); } catch (e) { return; }
    historyLoaded = true;
    // History goes ABOVE anything already in the log (a proactive line)
    const first = parts.log.firstChild;
    const frag = document.createDocumentFragment();
    const hold = parts.log; parts.log = frag;
    Array.from(hold.querySelectorAll ? hold.querySelectorAll('.itz-day') : []).forEach(n => n.remove());
    lastDay = '';
    if (!rows.length) addMessage('operator', 'היי, אני ' + NAME + '. ספר לי מה קרה — אני בודק גרסאות ופריסות, לוגים, התראות, מצב לקוח וקוד, ואומר לך מה מצאתי, מה הראיות ומה אני ממליץ. רוצה את הרשימה המלאה? כתוב "מה אתה יכול לעשות".');
    rows.forEach(m => addMessage(m.role, m.content, m.cards, m.kind === 'report' ? 'report' : '', m.kind === 'message' ? m.id : 0, m.created_at));
    // what was already in the log (a proactive line) was written today
    if (first && lastDay !== dayKey()) { lastDay = dayKey(); frag.appendChild(el('div', 'itz-day', dayLabel())); }
    parts.log = hold; hold.insertBefore(frag, first);
    scrollDown();
  }

  // ─── Conversations (core/operator_threads): archive first, delete only from the archive ───
  async function toggleThreads() {
    const box = parts.threads, open = box.hidden;
    box.hidden = !open; parts.th.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) await renderThreads();
  }
  async function renderThreads(note) {
    const box = parts.threads; box.textContent = '';
    if (note) box.appendChild(el('div', 'itz-result', note));
    const row = el('div', 'itz-row');
    const fresh = el('button', 'itz-b primary', '➕ שיחה חדשה'); fresh.type = 'button';
    fresh.title = 'השיחה הנוכחית נשמרת בארכיון, שום דבר לא נמחק';
    const out = el('div', 'itz-result');
    fresh.onclick = async () => {
      if (busy) { out.textContent = NAME + ' באמצע משימה — אפשר אחרי שיסיים.'; return; }
      fresh.disabled = true;
      try { const a = await post('/conversations/archive', {});
            parts.log.textContent = ''; lastDay = ''; historyLoaded = false; await loadHistory();
            await renderThreads('✓ השיחה "' + a.title + '" נשמרה בארכיון. מתחילים שיחה חדשה.'); }
      catch (e) { out.textContent = errText(e); fresh.disabled = false; }
    };
    row.appendChild(fresh); box.appendChild(row); box.appendChild(out);
    box.appendChild(el('div', 'itz-small', 'שיחה חדשה שומרת את הנוכחית בארכיון. מחיקה אפשרית רק לשיחה מהארכיון, ויומן הפעולות נשאר תמיד.'));
    let d; try { d = await call('/conversations'); } catch (e) { box.appendChild(el('div', 'itz-result', errText(e))); return; }
    const list = d.archived || [];
    if (!list.length) { box.appendChild(el('div', 'itz-muted', 'אין שיחות בארכיון.')); return; }
    list.forEach(a => box.appendChild(threadRow(a)));
  }
  function threadRow(a) {
    const s = el('div', 'itz-thread');
    s.appendChild(el('div', null, a.title || 'שיחה'));
    s.appendChild(el('div', 'itz-small', when(a.started_at) + ' – ' + when(a.ended_at) + ' · ' + (a.count || 0) + ' הודעות'));
    const row = el('div', 'itz-row'), out = el('div', 'itz-result');
    const view = el('button', 'itz-b', 'פתח לקריאה'); view.type = 'button';
    view.onclick = async () => {
      view.disabled = true;
      try { const t = await call('/conversations/' + encodeURIComponent(a.id));
            const pane = el('div', 'itz-card');
            (t.messages || []).forEach(m => pane.appendChild(el('div', 'itz-small', (m.role === 'owner' ? 'אתה: ' : NAME + ': ') + m.content)));
            s.appendChild(pane); }
      catch (e) { out.textContent = errText(e); view.disabled = false; }
    };
    const del = el('button', 'itz-b danger', 'מחיקה…'); del.type = 'button';
    del.onclick = () => {
      // In-page confirmation (no browser dialog): type the word, then a second button
      del.disabled = true;
      out.textContent = 'המחיקה סופית: ההודעות של השיחה הזו יימחקו. דוחות שמורים ויומן הפעולות נשארים. כדי לאשר, הקלד "מחק":';
      const r2 = el('div', 'itz-row'), inp = el('input', 'itz-code'); inp.style.letterSpacing = '0'; inp.style.direction = 'rtl';
      inp.setAttribute('aria-label', 'הקלד מחק כדי לאשר');
      const ok = el('button', 'itz-b danger', 'מחק לצמיתות'); ok.type = 'button';
      const no = el('button', 'itz-b', 'ביטול'); no.type = 'button';
      no.onclick = () => { r2.remove(); out.textContent = ''; del.disabled = false; };
      ok.onclick = async () => {
        ok.disabled = true;
        try { await post('/conversations/' + encodeURIComponent(a.id) + '/delete', { confirm: inp.value.trim() });
              await renderThreads('✓ השיחה נמחקה. יומן הפעולות לא השתנה.'); }
        catch (e) { out.textContent = errText(e); ok.disabled = false; }
      };
      r2.appendChild(inp); r2.appendChild(ok); r2.appendChild(no); s.appendChild(r2); inp.focus();
    };
    row.appendChild(view); row.appendChild(del); s.appendChild(row); s.appendChild(out);
    return s;
  }

  async function loadPending() {
    // Approval cards live in the chat: the pending changes, newest first
    const waiting = presence && (presence.items || []).some(i => i.kind === 'approval');
    if (!waiting && !parts.log.querySelector('[data-change]')) return;
    let d; try { d = await call('/status'); } catch (e) { return; }
    (d.changes || []).forEach(ch => {
      // a card from the chat history shows the change as it was when proposed: redraw it as it is NOW
      if (parts.log.querySelector('[data-change="' + CSS_ESCAPE(ch.id) + '"]')) { redrawChange(ch, false); watchChange(ch); return; }
      if (ch.status !== 'proposed' && ch.status !== 'pr_open') return;
      const m = addMessage('operator', 'מחכה לאישור שלך:', [], 'pending');
      m.appendChild(renderChange(ch));
    });
    scrollDown();
  }
  function CSS_ESCAPE(s) { return String(s).replace(/[^a-zA-Z0-9_-]/g, ''); }

  function renderPresence() {
    const text = badgeText(presence);
    parts.badge.textContent = text; parts.badge.hidden = !text;
    parts.stage.setAttribute('aria-label', "פתיחת הצ'אט עם " + NAME + (text ? ' — ' + text + ' דברים מחכים לך' : ''));
    const items = (presence && presence.items) || [];
    parts.attention.textContent = '';
    items.forEach(i => parts.attention.appendChild(el('div', null, '• ' + i.text_he)));
    parts.attention.hidden = !items.length;
    const p = proactiveToShow(presence, getStore('sessionStorage', PROACTIVE_KEY));
    if (p) {
      // ONE line per session per signature: remembered before it is drawn
      setStore('sessionStorage', PROACTIVE_KEY, p.signature);
      addMessage('operator', p.text_he, [{ type: 'action', action: 'rollback', params: { revision: p.revision },
        label_he: 'חזרה לגרסה הקודמת (' + p.revision + ')', button_he: '↩ חזור עכשיו', danger: true,
        undo_he: 'כפתור "חזרה לגרסה האחרונה" בדף שלי' }], 'proactive');
      if (win.classList.contains('minimized')) { parts.say.textContent = '⚠ הגרסה החדשה מייצרת שגיאות — יש לי המלצה'; parts.say.hidden = false; }
      else scrollDown();
    }
  }

  async function refresh() {
    const since = getStore('localStorage', SEEN_KEY) || '';
    presence = await call('/presence?since=' + encodeURIComponent(since));
    renderPresence();
    return presence;
  }

  function open() {
    win.classList.remove('minimized'); root.classList.add('open'); parts.say.hidden = true;
    setStore('localStorage', SEEN_KEY, new Date().toISOString());
    const first = historyLoaded ? Promise.resolve() : loadHistory();
    first.then(loadPending).then(() => refresh().catch(() => {}));
    scrollDown();
    setTimeout(() => { try { parts.ta.focus({ preventScroll: true }); } catch (e) { /* fine */ } }, 0);
  }
  function minimize() { stopDictation(); win.classList.add('minimized'); root.classList.remove('open'); }

  // ─── Stop: the Stop button or a stop word while he works ───────────────────
  // Same words as core/operator_agent.STOP_RX (tests compare them). The loop
  // halts BETWEEN steps; whatever already started finishes.
  const STOP_RX = /^(stop|wait|hold on|עצור|עצרי|תעצור|חכה|חכי|רגע|תפסיק|הפסק|די)[\s!.]*$/i;
  const THINKING_HE = NAME + ' בודק — לוגים, גרסאות, התראות… (אפשר לעצור בכל רגע)';
  let busy = false;
  function isStopWord(text) { return STOP_RX.test(String(text || '').trim()); }
  // While he works: ONE progress line (the step in plain words, how many checks
  // are done, the measured usual time). Polled only while a task runs and the
  // tab is visible; any failure just leaves the calm default line.
  const PROGRESS_MS = 2500;
  let progressTimer = null, stopping = false;
  function progressText(p) {
    if (!p || !p.running || !p.line_he) return '';
    return NAME + ' — ' + p.line_he + ' (אפשר לעצור בכל רגע)';
  }
  async function pollProgress() {
    if (!busy || stopping || document.hidden) return;
    try { const t = progressText(await call('/progress')); if (t && busy && !stopping) parts.thinking.textContent = t; }
    catch (e) { /* the default line stays */ }
  }
  function setBusy(on) {
    busy = on; stopping = false;
    parts.stop.hidden = !on; parts.stop.disabled = false;
    parts.thinking.textContent = THINKING_HE; parts.thinking.hidden = !on;
    if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
    if (on) progressTimer = setInterval(pollProgress, PROGRESS_MS);
    // the warm-up never reloads the page while a task runs (dashboard/assets/warmup.js)
    window.__uallakBusy = Math.max(0, (window.__uallakBusy || 0) + (on ? 1 : -1));
  }
  async function requestStop() {
    if (!busy) return;
    parts.stop.disabled = true; stopping = true; parts.thinking.textContent = 'עוצר אחרי הצעד הנוכחי…';
    try { await post('/stop', {}); }
    catch (e) { parts.thinking.textContent = errText(e); parts.stop.disabled = false; stopping = false; }
  }

  // One request at a time; the reply (normal / stopped / paused at the cap) renders the same way
  async function runAsk(body, ownerText) {
    setBusy(true);
    addMessage('owner', ownerText); scrollDown();
    try {
      const d = await post('/ask', body);
      const m = addMessage('operator', d.reply, d.cards, '', d.message_id);
      (d.cards || []).filter(c => c.type === 'report').forEach(c => addMessage('operator', reportText(c.report), [], 'report'));
      m.scrollIntoView({ block: 'start' });
      changed();
    } catch (e) {
      // A dropped phone connection doesn't lose the answer: it is stored server-side
      addMessage('operator', errText(e) + '\nאם החיבור נפל — התשובה נשמרת אצלי; פתח שוב בעוד דקה.');
    }
    setBusy(false);
  }

  async function sendMessage() {
    const text = parts.ta.value.trim(); if (!text) return;
    if (busy) {
      if (isStopWord(text)) { setInput(''); addMessage('owner', text); scrollDown(); requestStop(); }
      else parts.thinking.textContent = NAME + ' באמצע משימה — "עצור" או הכפתור עוצרים אותה; ההודעה שלך מחכה כאן.';
      return;
    }
    stopDictation(); setInput('');
    await runAsk({ message: text }, text);
  }

  async function continueTask(taskId, out) {
    if (busy) { out.textContent = NAME + ' באמצע משימה אחרת — נסה שוב כשהיא תסתיים.'; return; }
    out.textContent = '';
    await runAsk({ message: 'המשך', continue_task: taskId }, 'המשך');
  }

  // ─── Read aloud (core/voice_meter.speak): the page sends the message ID only - never text ───
  let playing = null;
  const SAY = { idle: '▶ הקראה', loading: 'טוען…', playing: '⏸ השהיה', paused: '▶ המשך' };
  function sayState(b, state) {
    b.dataset.state = state; b.textContent = SAY[state]; b.classList.toggle('playing', state === 'playing');
    b.setAttribute('aria-pressed', state === 'playing' ? 'true' : 'false');
    if (win) win.classList.toggle('itz-speaking', state === 'playing');      // the figure shows he is the one talking
  }
  function speakButton(id) {
    // A PLAYER: the button says what pressing it does now - play, pause while he speaks, resume
    const b = el('button', 'itz-speak', SAY.idle); b.type = 'button'; b.title = 'להקריא בקול של ' + NAME; b.setAttribute('aria-label', b.title);
    b.addEventListener('click', async () => {
      if (playing && playing.btn === b) {
        if (playing.audio.paused) { try { await playing.audio.play(); sayState(b, 'playing'); } catch (e) { sayState(b, 'paused'); } }
        else { playing.audio.pause(); sayState(b, 'paused'); }
        return;
      }
      if (playing) { playing.audio.pause(); sayState(playing.btn, 'idle'); playing = null; }      // one voice at a time
      b.disabled = true; sayState(b, 'loading');
      try {
        const r = await fetch(API + '/speak', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message_id: id }) });
        if (!r.ok) { let d = {}; try { d = (await r.json()).detail || {}; } catch (e) { /* empty */ } throw new Error(d.code || ('HTTP ' + r.status)); }
        const url = URL.createObjectURL(await r.blob()), audio = new Audio(url);
        playing = { audio, btn: b };
        audio.addEventListener('ended', () => { URL.revokeObjectURL(url); sayState(b, 'idle'); if (playing && playing.btn === b) playing = null; });
        await audio.play();
        sayState(b, 'playing');
      } catch (e) { b.title = errText(e); sayState(b, 'idle'); if (playing && playing.btn === b) playing = null; }
      b.disabled = false;
    });
    return b;
  }

  // ─── A real conversation (core/voice_session, docs/VOICE.md) ───────────────
  // The server mints the signed address and OUR token after the admin check; this page only carries them. What is
  // shown while talking is a live view - the RECORD is the server's, and the log is reloaded from it at the end.
  // Voice approves nothing: a card he opens waits here, in writing.
  const VOICE_SDK = '/assets/vendor/voice-sdk.iife.js';
  let voice = null, sdkLoading = null;
  const TALK_OFF = '📞 שיחה', TALK_ON = '⏹ סיום';
  function loadVoiceSdk() {
    if (window.ElevenLabsClient) return Promise.resolve();
    if (!sdkLoading) sdkLoading = new Promise((ok, bad) => {
      const s = document.createElement('script'); s.src = VOICE_SDK; s.onload = () => ok();
      s.onerror = () => { sdkLoading = null; bad(new Error('ERR_VOICE_SDK')); }; document.head.appendChild(s);
    });
    return sdkLoading;
  }
  function voiceUi(on, line) {
    parts.talk.textContent = on ? TALK_ON : TALK_OFF; parts.talk.classList.toggle('live', !!on);
    parts.talk.title = on ? 'סיום השיחה' : 'שיחה קולית עם ' + NAME;
    parts.voiceLine.hidden = !line; parts.voiceLine.textContent = line || '';
    if (!on && win) win.classList.remove('itz-speaking');
  }
  async function startVoice() {
    if (voice || busy) return;
    parts.talk.disabled = true; voiceUi(false, 'מתחבר…');
    const session = { id: '', conv: null, ended: false, timer: null };
    try {
      const d = await post('/voice/start', {});
      session.id = d.session; voice = session;
      await loadVoiceSdk();
      session.conv = await window.ElevenLabsClient.Conversation.startSession({
        signedUrl: d.signed_url, connectionType: 'websocket', customLlmExtraBody: { token: d.token },
        onMessage: (m) => { if (voice === session && m && m.message) { addMessage(m.source === 'user' ? 'owner' : 'operator', m.message); scrollDown(); } },
        onModeChange: (m) => { if (voice === session && win) win.classList.toggle('itz-speaking', !!(m && m.mode === 'speaking'));
        if (voice === session) voiceUi(true, m && m.mode === 'speaking' ? NAME + ' מדבר…' : 'מקשיב… (אישורים נשארים בכתב)'); },
        onDisconnect: () => endVoice(session),
        onError: () => endVoice(session),
      });
      if (session.ended) { try { session.conv.endSession(); } catch (e) { /* closed */ } }
      else {
        voiceUi(true, 'מקשיב… (אישורים נשארים בכתב)');
        session.timer = setTimeout(() => endVoice(session), (d.max_seconds || 900) * 1000);
        window.__uallakBusy = (window.__uallakBusy || 0) + 1;        // no reload in the middle of a conversation
        session.counted = true;
      }
    } catch (e) {
      const mic = e && /NotAllowed|Permission|denied/i.test(String(e.name || '') + String(e.message || ''));
      await endVoice(session, true);
      addMessage('operator', mic ? '⚠ ' + ERR_HE.ERR_VOICE_MIC : errText(e)); scrollDown();
    }
    parts.talk.disabled = false;
  }
  async function endVoice(session, quiet) {
    if (!session || session.ended) return;
    session.ended = true;
    if (session.timer) clearTimeout(session.timer);
    if (session.counted) window.__uallakBusy = Math.max(0, (window.__uallakBusy || 0) - 1);
    let conversationId = '';
    try { if (session.conv) { conversationId = session.conv.getId() || ''; await session.conv.endSession(); } } catch (e) { /* already closed */ }
    if (voice === session) voice = null;
    voiceUi(false, '');
    if (session.id) { try { await post('/voice/end', { session: session.id, conversation_id: conversationId }); } catch (e) { /* metered by the cap */ } }
    if (!quiet) { parts.log.textContent = ''; lastDay = ''; await loadHistory(); changed(); }      // the record, as the server stored it
  }
  window.addEventListener('pagehide', () => {
    if (voice && voice.id && navigator.sendBeacon) {
      let id = ''; try { id = voice.conv ? voice.conv.getId() || '' : ''; } catch (e) { /* none */ }
      navigator.sendBeacon(API + '/voice/end', new Blob([JSON.stringify({ session: voice.id, conversation_id: id })], { type: 'application/json' }));
    }
  });

  // Admin-only: draw NOTHING until the presence call proves the admin session.
  async function mount() {
    if (root) return true;
    let first;
    try {
      const since = getStore('localStorage', SEEN_KEY) || '';
      first = await call('/presence?since=' + encodeURIComponent(since));
    } catch (e) { return false; }
    build(); presence = first; renderPresence();
    pollTimer = setInterval(() => { if (!document.hidden) refresh().catch(() => {}); }, POLL_MS);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh().catch(() => {}); });
    return true;
  }

  window.ItzikChat = { mount, open, minimize, refresh, call, post, errText, summarize, runAction, renderChange, syncChanges,
    reportText, badgeText, proactiveToShow, isStopWord, conversationText, NAME, BUILD };

  const me = document.currentScript;
  if (!me || me.dataset.mount !== 'manual') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
  }
})();
