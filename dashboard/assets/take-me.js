// "Take me there" (core/destinations, docs/DESTINATIONS.md): a chat message that sends the client somewhere carries
// the destination as a mark at its end, [[go:<key>]]. This script takes the mark out of the shown text and draws, under
// the message, a button and a plain link with the place's on-screen name. A tap shows that place IN THIS PAGE - the
// view, scrolled to its section, and for the organic report the report itself under its box. No navigation, no new
// sign-in, and the chat window is not touched.
//
// The registry is the server's (GET /api/dashboard `.destinations`); this file holds no place and no name. Every
// label goes through the page's translation table (uallakI18n.t): `go_take_me`, the place's `name_key`, `go_close`,
// `go_report_missing`. A mark whose key the registry does not hold draws nothing.
(function () {
  'use strict';
  var MARK = /[ \t]*\[\[go:([a-z_]{1,40})\]\]/g;
  var registry = {};

  // The few rules this draws with, added once (colours follow the message they sit in)
  (function style() {
    var css = '.take-me{margin-top:8px;display:flex;flex-direction:column;gap:6px}'
      + '.take-me-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}'
      + '.take-me-btn{border:0;border-radius:999px;padding:6px 14px;font:inherit;font-weight:700;cursor:pointer;background:#FF4C1F;color:#fff}'
      + '.take-me-btn:focus-visible,.take-me-link:focus-visible,.take-me-close:focus-visible{outline:2px solid currentColor;outline-offset:2px}'
      + '.take-me-link{color:inherit;text-decoration:underline;cursor:pointer}'
      + '.take-me-here{outline:2px solid #FF4C1F;outline-offset:4px;border-radius:12px}'
      + '.take-me-panel{margin:14px 0;border:1px solid rgba(128,128,128,.35);border-radius:12px;overflow:hidden;background:#fff}'
      + '.take-me-panel-head{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 12px;'
      + 'background:#0D0D0D;color:#fff;font-weight:700}'
      + '.take-me-close{border:1px solid rgba(255,255,255,.5);border-radius:999px;background:transparent;color:#fff;'
      + 'font:inherit;padding:3px 12px;cursor:pointer}'
      + '.take-me-frame{display:block;width:100%;height:78vh;border:0;background:#fff}'
      + '.take-me-missing{padding:16px;color:#222}';
    var el = document.createElement('style');
    el.textContent = css;
    document.head.appendChild(el);
  })();

  function t(key) { return window.uallakI18n ? window.uallakI18n.t(key) : key; }

  // {text: the message without its marks, keys: the destinations it carries, in order}
  function split(text) {
    var keys = [];
    var clean = String(text == null ? '' : text).replace(MARK, function (_, key) {
      if (keys.indexOf(key) === -1) keys.push(key);
      return '';
    });
    return { text: clean.replace(/\s+$/, ''), keys: keys };
  }

  function draw(msgEl) {
    var keys = (msgEl.getAttribute('data-go') || '').split(',').filter(Boolean);
    var old = msgEl.querySelector('.take-me');
    if (old) old.remove();
    var known = keys.filter(function (key) { return registry[key]; });
    if (!known.length) return;
    var box = document.createElement('div');
    box.className = 'take-me';
    known.forEach(function (key) {
      var row = document.createElement('div');
      row.className = 'take-me-row';
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'take-me-btn';
      button.textContent = t('go_take_me');
      button.addEventListener('click', function () { go(key); });
      var link = document.createElement('a');
      link.className = 'take-me-link';
      link.href = '#' + registry[key].view;
      link.textContent = t(registry[key].name_key);
      link.addEventListener('click', function (e) { e.preventDefault(); go(key); });
      row.appendChild(button);
      row.appendChild(link);
      box.appendChild(row);
    });
    msgEl.appendChild(box);
  }

  // Called for every message drawn in a chat window. Before the registry arrives the keys wait on the element.
  function decorate(msgEl, keys) {
    if (!msgEl || !keys || !keys.length) return;
    msgEl.setAttribute('data-go', keys.join(','));
    draw(msgEl);
  }

  function setRegistry(table) {
    registry = table && typeof table === 'object' ? table : {};
    document.querySelectorAll('.support-msg[data-go]').forEach(draw);
  }

  // The element exists in the page from the start but may be hidden until its data arrives: wait for it, briefly.
  function whenShown(id, then, otherwise) {
    var tries = 0;
    (function look() {
      var el = document.getElementById(id);
      if (el && !el.hidden && el.offsetParent !== null) return then(el);
      if (++tries < 40) return setTimeout(look, 150);  // up to 6 seconds
      if (otherwise) otherwise();
    })();
  }

  function openPanel(kind, anchorEl, nameKey) {
    if (kind !== 'seo_audit') return;
    var old = document.getElementById('takeMePanel');
    if (old) old.remove();
    var panel = document.createElement('div');
    panel.id = 'takeMePanel';
    panel.className = 'take-me-panel';
    var head = document.createElement('div');
    head.className = 'take-me-panel-head';
    var title = document.createElement('span');
    title.textContent = t(nameKey);
    var close = document.createElement('button');
    close.type = 'button';
    close.className = 'take-me-close';
    close.textContent = t('go_close');
    close.addEventListener('click', function () { panel.remove(); });
    head.appendChild(title);
    head.appendChild(close);
    panel.appendChild(head);
    anchorEl.insertAdjacentElement('afterend', panel);
    fetch('/api/client/seo-audit/view', { credentials: 'same-origin' })
      .then(function (res) { return res.ok ? res.text() : Promise.reject(new Error(String(res.status))); })
      .then(function (html) {
        // the report is the server's own printable page; shown as a document with no script and no access to this page
        var frame = document.createElement('iframe');
        frame.className = 'take-me-frame';
        // no script, no access to this page; the one thing a click inside may do is take the tab to the chat ("ask Uri")
        frame.setAttribute('sandbox', 'allow-top-navigation-by-user-activation');
        frame.setAttribute('title', t(nameKey));
        frame.srcdoc = html;
        panel.appendChild(frame);
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
      })
      .catch(function () {
        var line = document.createElement('div');
        line.className = 'take-me-missing';
        line.textContent = t('go_report_missing');
        panel.appendChild(line);
      });
  }

  function go(key) {
    var place = registry[key];
    if (!place || typeof window.showView !== 'function') return false;
    window.showView(place.view);
    if (place.anchor) {
      whenShown(place.anchor, function (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        el.classList.add('take-me-here');
        setTimeout(function () { el.classList.remove('take-me-here'); }, 2600);
        if (place.panel) openPanel(place.panel, el, place.name_key);
      }, function () {
        // the section never appeared (its box is not shown for this account): what was announced still opens,
        // at the top of the view - the client is never left looking for it
        var view = document.getElementById('view' + place.view.charAt(0).toUpperCase() + place.view.slice(1));
        if (place.panel && view && view.firstElementChild) openPanel(place.panel, view.firstElementChild, place.name_key);
      });
    }
    return true;
  }

  window.uallakTakeMe = { split: split, decorate: decorate, setRegistry: setRegistry, go: go };
})();
