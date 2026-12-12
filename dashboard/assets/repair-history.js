/* Repair history (core/repair_history): ONE renderer for the two places the owner looks - the operator's own page
   (every client) and each client's "תיקונים" tab in the Control Room. Admin pages only. Draws from the server's
   answer and nothing else; every text goes in as textContent. Read only: it has no button that changes anything. */
(function () {
  'use strict';
  var AGENT = { johnny: "ג'וני", yoav: 'יואב', maya: 'מאיה', uri: 'אורי', lior: 'ליאור' };
  var STATE = {
    queued: ['ממתין בתור לטיפול', 'amber'], waiting: ['בטיפול', 'amber'], shipping: ['התיקון בדרך לאוויר', 'amber'],
    change_waits_for_owner: ['תיקון מוכן, מחכה לאישור שלך', 'red'], nothing_open: ['אף אחד לא מטפל בזה', 'red'],
    fixed_and_deployed: ['תוקן ועלה לאוויר', 'green'], answered_no_code_change: ['טופל בלי שינוי קוד', 'green'],
    folded_into_an_earlier_one: ['צורף לתקלה זהה שכבר אצלו', 'gray'], change_withdrawn: ['התיקון בוטל', 'gray'],
    deploy_failed: ['הפריסה נכשלה', 'red'], failed: ['הטיפול נכשל', 'red'], refused: ['הבקשה נדחתה', 'gray'] };
  var EVENT = { raised: 'התקלה עלתה', picked_up: 'הטיפול התחיל', change_proposed: 'הוכן תיקון קוד',
    change_deployed: 'התיקון עלה לאוויר', change_deploy_failed: 'הפריסה נכשלה', change_closed: 'התיקון נסגר', closed: 'נסגר' };
  var BASIS = { cost_rows: 'נמדד: כל שורות העלות שנרשמו בזמן התיקון', operator_run: 'נמדד: ריצת הטיפול בתקלה',
    proposing_turn: 'נמדד חלקית: רק ההודעה שבה הוצע התיקון', not_measured: 'לא נמדד' };
  var COLOR = { red: '#e5484d', amber: '#d9930d', green: '#2f9e63', gray: '#8a8f98' };

  function el(tag, text, style) {
    var n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (style) n.style.cssText = style;
    return n;
  }
  function when(iso) {
    if (!iso) return '—';
    try { return new Date(iso).toLocaleString('he-IL', { dateStyle: 'short', timeStyle: 'short' }); } catch (e) { return String(iso); }
  }
  function long(sec) {
    if (sec == null) return '—';
    if (sec < 60) return 'פחות מדקה';
    if (sec < 3600) return Math.round(sec / 60) + ' דק׳';
    if (sec < 86400) return (Math.round(sec / 360) / 10) + ' שע׳';
    return (Math.round(sec / 8640) / 10) + ' ימים';
  }
  function money(cost) {
    if (!cost || cost.usd == null) return 'לא נמדד';
    var usd = '$' + Number(cost.usd).toFixed(cost.usd < 0.1 ? 3 : 2);
    return cost.credits != null ? Number(cost.credits).toLocaleString('he-IL') + ' קרדיטים (' + usd + ')' : usd;
  }
  function who(c) {
    if (c.raised_by === 'owner') return 'אתה, בצ׳אט הניהול';
    if (c.raised_by === 'system') return 'התראת מערכת' + (c.raised_by_name ? ' (' + c.raised_by_name + ')' : '');
    return AGENT[c.raised_by_name] || c.raised_by_name || 'סוכן';
  }
  function line(box, label, value) {
    if (value == null || value === '') return;
    var row = el('div', null, 'display:flex;gap:8px;font-size:12.5px;padding:3px 0;');
    row.appendChild(el('span', label, 'color:var(--gray,#8a8f98);min-width:118px;flex:none;'));
    var v = el('span', String(value), 'white-space:pre-wrap;overflow-wrap:anywhere;'); v.dir = 'auto';
    row.appendChild(v); box.appendChild(row);
  }

  function caseNode(c, opts) {
    var st = STATE[c.state] || [c.state, 'gray'];
    var d = el('details', null, 'border:1px solid var(--border,#2a2d34);border-radius:10px;padding:9px 12px;margin-top:8px;');
    var s = el('summary', null, 'cursor:pointer;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;font-size:13px;');
    s.appendChild(el('span', '● ' + st[0], 'color:' + COLOR[st[1]] + ';font-weight:700;white-space:nowrap;'));
    s.appendChild(el('span', when(c.raised_at), 'color:var(--gray,#8a8f98);white-space:nowrap;'));
    if (opts.showClient) s.appendChild(el('span', c.client_id ? 'לקוח ' + c.client_id : 'המערכת', 'white-space:nowrap;'));
    s.appendChild(el('span', 'העלה: ' + who(c), 'white-space:nowrap;'));
    var what = el('span', c.what_broke || '', 'flex:1;min-width:200px;overflow-wrap:anywhere;'); what.dir = 'auto';
    s.appendChild(what);
    s.appendChild(el('span', money(c.cost), 'white-space:nowrap;font-weight:700;'));
    d.appendChild(s);

    var body = el('div', null, 'margin-top:8px;');
    line(body, 'מה נשבר', c.what_broke);
    line(body, 'מי העלה', who(c) + (c.client_waiting ? ' · לקוח מחכה לתשובה' : ''));
    line(body, 'מי טיפל', c.handled_by ? (c.handled_by_name || AGENT[c.handled_by] || 'מנהל המערכת') : 'אף אחד');
    line(body, 'מצב עכשיו', st[0]);
    line(body, 'חיכה עד שהתחילו לטפל', c.picked_up_at || c.open ? long(c.waited_seconds) : '—');
    line(body, c.open ? 'פתוח כבר' : 'מהעלאה עד סגירה', long(c.took_seconds));
    line(body, 'מה נעשה', c.what_was_done);
    line(body, 'שינוי קוד', c.code_change);
    if (c.client_answer) line(body, 'התשובה ללקוח', c.client_answer === 'answered' ? 'נמסרה ללקוח בצ׳אט' : 'עדיין חייבים ללקוח תשובה');
    var ch = c.change || {};
    if (ch.id) {
      line(body, 'מה התיקון שינה', (ch.title || '') + (ch.what_he ? '\n' + ch.what_he : ''));
      line(body, 'קבצים', (ch.files || []).join(', '));
      line(body, 'מי שחרר', ch.autonomous ? 'המערכת, בלי קוד אישור' : 'באישור שלך');
      if (ch.pr_url) {
        var row = el('div', null, 'display:flex;gap:8px;font-size:12.5px;padding:3px 0;');
        row.appendChild(el('span', 'בקשת המיזוג', 'color:var(--gray,#8a8f98);min-width:118px;flex:none;'));
        var a = el('a', ch.pr_url); a.href = ch.pr_url; a.target = '_blank'; a.rel = 'noopener'; a.dir = 'ltr';
        a.style.color = 'var(--accent,#6c8cff)';
        if (/^https:\/\/github\.com\//.test(ch.pr_url)) { row.appendChild(a); body.appendChild(row); }
      }
      line(body, 'שגיאה', ch.error || ch.closed_reason);
    }
    var cost = c.cost || {};
    line(body, 'עלות התיקון', money(cost) + ' · ' + (BASIS[cost.basis] || cost.basis || ''));
    if (cost.model_calls != null) line(body, 'ריצות מודל', String(cost.model_calls) + (cost.model ? ' · ' + String(cost.model).replace(/^claude-/, '') : ''));
    if (cost.parts) line(body, 'פירוט העלות', Object.keys(cost.parts).map(function (k) {
      return (k === 'answer_to_the_client' ? 'התשובה החוזרת ללקוח' : k === 'claude_operator' ? 'ריצות המודל של הטיפול' : k) + ': $' + Number(cost.parts[k]).toFixed(3);
    }).join(' · '));
    if (cost.unpriced_rows) line(body, 'בלי מחיר', cost.unpriced_rows + ' שורות עלות בלי סכום (לא נספרו כאפס)');
    if ((cost.tools || []).length) line(body, 'קריאות נתונים וכלים', cost.tools.join(' · ') + '\n(קריאות לוגים, מסד נתונים ו-GitHub אינן מתומחרות לפי קריאה)');
    line(body, 'ציר הזמן', (c.events || []).map(function (e) { return when(e.at) + ' — ' + (EVENT[e.what] || e.what); }).join('\n'));
    d.appendChild(body);
    return d;
  }

  function render(box, data, opts) {
    opts = opts || {};
    box.textContent = '';
    var t = data.totals || {}, cases = data.cases || [];
    var head = el('div', null, 'font-size:13px;display:flex;gap:16px;flex-wrap:wrap;');
    head.appendChild(el('span', 'תקלות: ' + (t.cases || 0)));
    head.appendChild(el('span', 'פתוחות עכשיו: ' + (t.open || 0), t.open ? 'color:' + COLOR.red + ';font-weight:700;' : ''));
    var total = t.cost_measured_cases ? (t.credits != null ? Number(t.credits).toLocaleString('he-IL') + ' קרדיטים ($' + Number(t.usd).toFixed(2) + ')'
      : '$' + Number(t.usd).toFixed(2)) : 'לא נמדד';
    head.appendChild(el('span', 'עלות כל התיקונים: ' + total, 'font-weight:700;'));
    if (t.cost_not_measured_cases) head.appendChild(el('span', t.cost_not_measured_cases + ' בלי מדידת עלות (לא נכללות בסכום)', 'color:var(--gray,#8a8f98);'));
    box.appendChild(head);
    if (!data.rate_set) box.appendChild(el('div', 'ערך הקרדיט עוד לא הוגדר, לכן העלות מוצגת בדולרים בלבד.', 'font-size:12px;color:var(--gray,#8a8f98);margin-top:4px;'));
    if ((data.unread || []).length) box.appendChild(el('div', 'לא נקרא הפעם, ולכן לא מוצג: ' + data.unread.join(' · '), 'font-size:12px;color:' + COLOR.amber + ';margin-top:4px;'));
    if (!cases.length) { box.appendChild(el('div', opts.empty || 'אין תקלות רשומות.', 'color:var(--gray,#8a8f98);font-size:13px;margin-top:10px;')); return; }
    cases.forEach(function (c) { box.appendChild(caseNode(c, opts)); });
  }

  window.RepairHistory = { render: render, long: long, money: money };
})();
