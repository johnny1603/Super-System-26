/* agent-voice.js — a live voice conversation with an agent, and read-aloud of a message (docs/VOICE.md).
   Client dashboard chat windows. Loaded ONLY after the server said voice is open for this client
   (GET /api/client/voice/status); for every other client this file is never requested.

   WHAT THE PAGE MAY AND MAY NOT DO
   - It never names a client or an agent. It sends the chat window it is in; the server reads the client from the
     session and decides which agent speaks there.
   - The conversation's address and our token are minted by the server; this file only carries them.
   - Nothing is approved by voice. A card an agent opens waits in the chat, in writing, with its button.
   - Read-aloud never sends words: it sends a fingerprint of the message, and the server reads its OWN stored text.
   - THE WAIT BEFORE THE FIRST SOUND (2026-12-07): (1) the audio is played AS IT ARRIVES, not after the whole file;
     (2) a message's audio is kept on THIS device for 30 days (the browser's cache, emptied on sign-out) so a second
     press or a reopened conversation plays at once and asks nobody; (3) the next message is asked for ahead of the
     press ONLY after the two before it were played - and the server decides that again by itself.
   - What is shown while talking is a live view. The record is the server's: the window reloads it at the end.
*/
(function () {
  'use strict';
  if (window.uallakAgentVoice) return;

  var API = '/api/client/voice';
  var SDK = '/assets/vendor/voice-sdk.iife.js';
  var sdkLoading = null, live = null, playing = null;

  var style = document.createElement('style');
  style.textContent = '.cw-say{display:inline-block;margin-top:7px;padding:5px 13px;border:1px solid var(--border);border-radius:100px;'
    + 'background:transparent;color:inherit;cursor:pointer;font-family:inherit;font-size:13px;font-weight:700;line-height:1.4;}'
    + '.cw-say:hover,.cw-say.playing{opacity:1;border-color:var(--accent);color:var(--accent);}'
    + '.cw-say:disabled{opacity:.4;cursor:default;}';
  document.head.appendChild(style);

  function loadSdk() {
    if (window.ElevenLabsClient) return Promise.resolve();
    if (!sdkLoading) sdkLoading = new Promise(function (ok, bad) {
      var s = document.createElement('script'); s.src = SDK; s.onload = function () { ok(); };
      s.onerror = function () { sdkLoading = null; bad(new Error('ERR_VOICE_SDK')); }; document.head.appendChild(s);
    });
    return sdkLoading;
  }

  async function post(path, body) {
    var r = await fetch(API + path, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}) });
    var d = {}; try { d = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok || !d.success) throw new Error((d.detail && d.detail.code) || ('HTTP ' + r.status));
    return d.data;
  }

  function busy(delta) { window.__uallakBusy = Math.max(0, (window.__uallakBusy || 0) + delta); }   // no reload mid-conversation

  // opts: { persona, onState('listening'|'speaking'), onMessage('user'|'agent', text), onEnd(errorCode or '') }
  async function start(opts) {
    if (live) return;
    var session = { persona: opts.persona, id: '', conv: null, ended: false, timer: null, counted: false, opts: opts };
    live = session;
    try {
      var d = await post('/start', { persona: opts.persona });
      session.id = d.session;
      await loadSdk();
      session.conv = await window.ElevenLabsClient.Conversation.startSession({
        signedUrl: d.signed_url, connectionType: 'websocket', customLlmExtraBody: { token: d.token },
        onMessage: function (m) { if (live === session && m && m.message) opts.onMessage(m.source === 'user' ? 'user' : 'agent', m.message); },
        onModeChange: function (m) { if (live === session) opts.onState(m && m.mode === 'speaking' ? 'speaking' : 'listening'); },
        onDisconnect: function () { finish(session, ''); },
        onError: function () { finish(session, 'ERR_VOICE_VENDOR'); },
      });
      if (session.ended) { try { session.conv.endSession(); } catch (e) { /* closed */ } return; }
      opts.onState('listening');
      session.timer = setTimeout(function () { finish(session, ''); }, (d.max_seconds || 900) * 1000);
      busy(1); session.counted = true;
    } catch (e) {
      var mic = e && /NotAllowed|Permission|denied/i.test(String(e.name || '') + String(e.message || ''));
      await finish(session, mic ? 'mic' : String((e && e.message) || 'ERR_VOICE'));
    }
  }

  async function finish(session, error) {
    if (!session || session.ended) return;
    session.ended = true;
    if (session.timer) clearTimeout(session.timer);
    if (session.counted) busy(-1);
    var conversationId = '';
    try { if (session.conv) { conversationId = session.conv.getId() || ''; await session.conv.endSession(); } } catch (e) { /* already closed */ }
    if (live === session) live = null;
    if (session.id) { try { await post('/end', { session: session.id, conversation_id: conversationId }); } catch (e) { /* the cap still counts it */ } }
    try { session.opts.onEnd(error || ''); } catch (e) { /* the page's own drawing */ }
  }

  function stop() { return finish(live, ''); }

  // The same fingerprint the server computes (core/voice_session.digest): SHA-256 of the text, whitespace collapsed
  async function digest(text) {
    var clean = String(text || '').split(/\s+/).filter(Boolean).join(' ');
    var bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(clean));
    return Array.prototype.map.call(new Uint8Array(bytes), function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }

  // ── kept on this device: one entry per window + message, 30 days ──
  var KEPT = 'uallak-voice-v1', KEEP_MS = 30 * 24 * 3600 * 1000, aheadJobs = {};
  function keptAt(persona, d) { return '/voice-kept/' + encodeURIComponent(persona) + '/' + d; }
  async function kept(persona, d) {
    try {
      if (!window.caches) return null;
      var store = await caches.open(KEPT), hit = await store.match(keptAt(persona, d));
      if (!hit) return null;
      if (Date.now() - Number(hit.headers.get('x-kept-at') || 0) > KEEP_MS) { await store.delete(keptAt(persona, d)); return null; }
      return await hit.blob();
    } catch (e) { return null; }
  }
  async function keep(persona, d, blob) {
    try {
      if (!window.caches || !blob || !blob.size) return;
      var store = await caches.open(KEPT);
      await store.put(keptAt(persona, d), new Response(blob, { headers: { 'Content-Type': 'audio/mpeg', 'x-kept-at': String(Date.now()) } }));
    } catch (e) { /* a full or private-mode cache: the next press asks again */ }
  }
  function forget() { try { return window.caches ? caches.delete(KEPT) : Promise.resolve(); } catch (e) { return Promise.resolve(); } }

  function ask(persona, d, ahead) {
    return fetch(API + '/speak', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ persona: persona, digest: d, ahead: !!ahead }) });
  }
  function canStream() {
    try { return !!(window.MediaSource && MediaSource.isTypeSupported && MediaSource.isTypeSupported('audio/mpeg')); } catch (e) { return false; }
  }
  // Plays the answer while it is still arriving; hands the whole audio to `whole` when the last piece is in.
  function streamInto(audio, response, whole) {
    var source = new MediaSource(), url = URL.createObjectURL(source);
    source.addEventListener('sourceopen', async function () {
      var buffer, parts = [], reader = response.body.getReader();
      function add(piece) {
        return new Promise(function (ok, bad) {
          function done() { buffer.removeEventListener('error', fail); ok(); }
          function fail() { buffer.removeEventListener('updateend', done); bad(new Error('buffer')); }
          buffer.addEventListener('updateend', done, { once: true });
          buffer.addEventListener('error', fail, { once: true });
          try { buffer.appendBuffer(piece); } catch (e) { buffer.removeEventListener('updateend', done); buffer.removeEventListener('error', fail); bad(e); }
        });
      }
      try {
        buffer = source.addSourceBuffer('audio/mpeg');
        for (;;) {
          var step = await reader.read();
          if (step.done) break;
          parts.push(step.value);
          await add(step.value);
        }
        if (source.readyState === 'open') source.endOfStream();
        whole(new Blob(parts, { type: 'audio/mpeg' }));
      } catch (e) {
        try { if (source.readyState === 'open') source.endOfStream('network'); } catch (x) { /* closed */ }
      }
    }, { once: true });
    audio.src = url;
    return url;
  }

  // AHEAD OF THE PRESS: called by the page for a new message only after the two before it were played. The server
  // checks the same rule from its own record and answers 204 (nothing made) when it does not hold.
  async function prepare(persona, text) {
    try {
      var d = await digest(text), k = persona + '/' + d;
      if (aheadJobs[k] || await kept(persona, d)) return;
      aheadJobs[k] = (async function () {
        try {
          var r = await ask(persona, d, true);
          if (r.status !== 200) return null;
          var blob = await r.blob();
          await keep(persona, d, blob);
          return blob;
        } catch (e) { return null; } finally { delete aheadJobs[k]; }
      })();
    } catch (e) { /* nothing ahead: the press asks */ }
  }

  // READ ALOUD IS A PLAYER: the button says what pressing it does now - play, pause while it speaks, resume.
  // words: { idle, loading, playing, paused } in the reader's language (the page's own table).
  function show(button, state) {
    var words = button._words || {};
    button.dataset.state = state;
    if (words[state]) button.textContent = words[state];
    button.classList.toggle('playing', state === 'playing');
    button.setAttribute('aria-pressed', state === 'playing' ? 'true' : 'false');
    // the agent standing in that window shows he is the one talking
    var win = button.closest ? button.closest('.chat-window') : null;
    if (win) win.classList.toggle('cw-speaking', state === 'playing');
  }

  async function speak(persona, text, button, words) {
    button._words = words || button._words || { idle: '▶', loading: '…', playing: '⏸', paused: '▶' };
    if (playing && playing.button === button) {
      if (playing.audio.paused) { try { await playing.audio.play(); show(button, 'playing'); } catch (e) { show(button, 'paused'); } }
      else { playing.audio.pause(); show(button, 'paused'); }
      return;
    }
    if (playing) { playing.audio.pause(); show(playing.button, 'idle'); playing = null; }     // one voice at a time
    button.disabled = true; show(button, 'loading');
    var pressed = performance.now();
    try {
      var d = await digest(text), audio = new Audio(), url = '', from = 'device';
      var blob = await kept(persona, d);
      if (!blob && aheadJobs[persona + '/' + d]) { blob = await aheadJobs[persona + '/' + d]; from = 'ahead'; }
      if (blob) { url = URL.createObjectURL(blob); audio.src = url; }
      else {
        var r = await ask(persona, d, false);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        from = r.headers.get('X-Voice-Source') === 'cache' ? 'server' : 'stream';
        if (r.body && canStream()) url = streamInto(audio, r, function (whole) { keep(persona, d, whole); });
        else {                                        // a browser that cannot play a stream: the whole file, as before
          blob = await r.blob(); keep(persona, d, blob);
          if (from === 'stream') from = 'whole';
          url = URL.createObjectURL(blob); audio.src = url;
        }
      }
      playing = { audio: audio, button: button };
      audio.addEventListener('playing', function () {         // the first sound: the wait is measured, the play is noted
        var holder = button.parentNode; if (holder && holder.dataset) holder.dataset.played = '1';
        post('/played', { persona: persona, digest: d, ms: Math.round(performance.now() - pressed), source: from }).catch(function () { /* a note only */ });
      }, { once: true });
      audio.addEventListener('ended', function () {
        URL.revokeObjectURL(url); show(button, 'idle');
        if (playing && playing.button === button) playing = null;
      });
      await audio.play();
      show(button, 'playing');
    } catch (e) {
      show(button, 'idle');
      if (playing && playing.button === button) playing = null;
    }
    button.disabled = false;
  }

  window.addEventListener('pagehide', function () {
    if (live && live.id && navigator.sendBeacon) {
      var id = ''; try { id = live.conv ? live.conv.getId() || '' : ''; } catch (e) { /* none */ }
      navigator.sendBeacon(API + '/end', new Blob([JSON.stringify({ session: live.id, conversation_id: id })], { type: 'application/json' }));
    }
  });

  window.uallakAgentVoice = { start: start, stop: stop, speak: speak, prepare: prepare, forget: forget, digest: digest, live: function () { return live ? live.persona : ''; } };
})();
