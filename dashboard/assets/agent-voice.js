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
   - ONE CALL IS ONE CONVERSATION (2026-12-07). The call lives until the client ends it. A line that drops is
     reconnected INSIDE the same call (the server's /resume: same record, no second greeting) - the greeting is handed
     to the line by this page on the call's FIRST connection only. Nothing reloads the window, during or after.
   - HE COMES BACK. When the agent said he is looking into something, the page asks the server whether the answer
     is ready (/pending) and nudges the line so he SPEAKS it; the client never waits in silence for his own next word.
   - THE GAP IS TIMED HERE: the client's words ended -> the agent's answer started. Numbers only, sent to /pending.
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

  var RESUME_MIN_MS = 4000;      // a line that drops again sooner than this is not reconnected a second time in a row
  var ASK_AFTER_MS = 2500, ASK_EVERY_MS = 2500;   // early: the screen shows his heading of the question (`now`) sooner
  // 8 s since 2026-12-12 (was 20): our server answers every real turn inside 2 s, so 8 s of nothing with nothing in
  // work is a turn that got no answer - the microphone opens again instead of a closed one for 20 s
  var QUIET_GIVE_UP_MS = 8000;   // our server says nothing is in work for this long after his last word: back to listening
  // ON HIS TURN TOO the page asks, slowly, whether an answer is waiting (2026-12-12): an answer that became ready
  // with no call of the vendor on the line used to wait for a question nobody was asking - the page only asked after
  // it had seen the client's words, and the vendor does not always send them.
  var IDLE_ASK_MS = 3000;

  // THE PAGE'S OWN TIME MARKS of the call (its clock; event names and numbers only, never a word): what the owner's
  // breakdown is built from (scripts/voice_trace.sh). Sent with the next question to the server and at the end.
  function mark(session, e, n) {
    if (session.marks.length < 400) session.marks.push(n == null ? { t: Date.now(), e: e } : { t: Date.now(), e: e, n: n });
  }
  // The recogniser writes "..." for a noise in the room. No words = nobody spoke: it is not shown and starts nothing.
  function wordy(text) {
    var letters = String(text || '').match(/[A-Za-z\u0590-\u05FF\u0600-\u06FF\u0400-\u04FF\u00C0-\u024F]/g);
    return (letters && letters.length >= 2) || /\d/.test(String(text || ''));
  }
  // THREE STATES, always one of them: listening (the client's turn), thinking (he is working on it and coming
  // back), speaking. Thinking carries when it began and whether our server confirms the work is alive.
  function show(session) {
    var s = session.speaking ? 'speaking' : (session.waiting ? 'thinking' : 'listening');
    if (s !== session.state) {
      var before = session.state;
      session.state = s; mark(session, s);
      if (s === 'thinking') session.thinkingAt = Date.now();
      if (s === 'listening' && before) yourTurn(session);      // the turn passes to the client: a clear, soft signal
    }
    // THE MICROPHONE IS OPEN ONLY ON THE CLIENT'S TURN: closed from his question until the WHOLE answer is spoken -
    // through the holding line, the work and every piece of a long answer - never between two pieces
    mic(session, s === 'listening');
    // THINKING SHOWS THE CLIENT HIS OWN QUESTION (the owner, 2026-12-08): his heading of it from the server (`topic`),
    // until then the client's own words; and what he said on the way (`steps`). Never generic dots alone.
    var info = s === 'thinking' ? { since: session.thinkingAt, alive: session.alive, question: session.question,
                                    topic: (session.now && session.now.topic) || '', steps: (session.now && session.now.steps) || [] }
                                : (s === 'listening' ? { turn: true } : null);
    // The page's drawing can NEVER end a call: an error in it used to escape into start() and close a working line
    try { session.opts.onState(s, info); }
    catch (e) { mark(session, 'draw_failed'); }
  }
  // The microphone (the owner, 2026-12-08): his own voice is never transcribed as the client, and the client never
  // finds himself talking into the middle of an answer. It opens once, when the whole answer is finished.
  function mic(session, open) {
    if (!session.conv || session.micOpen === open) return;
    try { session.conv.setMicMuted(!open); session.micOpen = open; } catch (e) { mark(session, 'mic_failed'); }
  }
  // Two short soft notes: "your turn". WebAudio only - no file, no request. Silent where audio is not allowed.
  function yourTurn(session) {
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      var ctx = session.chime || (session.chime = new Ctx());
      [[660, 0], [880, 0.11]].forEach(function (n) {
        var o = ctx.createOscillator(), g = ctx.createGain(), at = ctx.currentTime + n[1];
        o.type = 'sine'; o.frequency.value = n[0];
        g.gain.setValueAtTime(0.0001, at); g.gain.exponentialRampToValueAtTime(0.05, at + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, at + 0.16);
        o.connect(g); g.connect(ctx.destination); o.start(at); o.stop(at + 0.18);
      });
      mark(session, 'your_turn');
    } catch (e) { /* a signal only */ }
  }
  // The client's question as the screen shows it before his heading arrives: a greeting in front of it is left out
  function question(text) {
    var parts = String(text || '').replace(/([.!?,،])\s+/g, '$1\n').split('\n');
    while (parts.length > 1 && parts[0].split(/\s+/).length <= 3) parts.shift();
    var q = parts.join(' ').replace(/[?؟]+\s*$/, '').trim();
    return q.length > 90 ? q.slice(0, 88) + '…' : q;
  }

  // ONE connection of the call (a "leg"). The first carries the greeting; a reconnection carries none.
  async function connect(session, d, greeting) {
    var leg = ++session.leg;
    var mine = function () { return live === session && !session.ended && session.leg === leg; };
    session.connectedAt = Date.now();
    var config = {
      signedUrl: d.signed_url, connectionType: 'websocket', customLlmExtraBody: { token: d.token },
      onMessage: function (m) {
        if (!mine() || !m || !m.message || m.message === session.ready) return;
        var user = m.source === 'user';
        if (user && !wordy(m.message)) return;
        // A reconnected line starts SILENT (below). A greeting on it is neither heard nor shown; anything else is.
        if (session.hushed) {
          if (!user && same(m.message, session.greeting)) { session.hushedGreeting = true; return; }
          unhush(session);
        }
        mark(session, user ? 'user' : 'agent', String(m.message).length);
        if (user) {
          // Said while he works: the same question goes on (it is folded into the answer under way, on the server)
          if (!session.waiting) { session.question = question(m.message); session.now = null; }
          session.userAt = performance.now(); session.askAt = Date.now() + ASK_AFTER_MS;
          session.waiting = true; session.alive = 'working'; session.saidAt = Date.now(); session.heardBack = false;
        } else {
          session.heardBack = true;
          if (session.userAt && session.bridges.indexOf(m.message) < 0) {
            session.gaps.push(Math.round(performance.now() - session.userAt)); session.userAt = 0;    // the first thing he said
          }
        }
        try { session.opts.onMessage(user ? 'user' : 'agent', m.message); } catch (e) { mark(session, 'draw_failed'); }
        show(session);
      },
      onModeChange: function (m) {
        if (!mine()) return;
        var speaking = m && m.mode === 'speaking';
        if (session.hushed && session.hushedGreeting && !speaking) unhush(session);     // the greeting nobody heard is over
        // he stopped speaking: ask at once whether more is owed (a holding line is followed by the real answer)
        if (session.speaking && !speaking) session.askAt = Date.now();
        session.speaking = !!speaking;
        show(session);
      },
      onDisconnect: function (details) { if (mine()) dropped(session, (details && (details.reason || details.message)) || 'closed'); },
      onError: function (message) {
        if (!mine()) return;
        // The SDK reports a failed mute through this same handler ("Failed to set input muted state"): the line is
        // fine, so it is NEVER treated as a drop - the microphone simply stays as it was.
        if (/muted state/i.test(String(message || ''))) { session.micOpen = null; mark(session, 'mic_failed'); return; }
        dropped(session, 'error ' + String(message || '').slice(0, 40));
      },
    };
    if (greeting) { config.overrides = {}; config.overrides['agent'] = { firstMessage: greeting }; }   // words only: who speaks is the server's
    var conv = await window.ElevenLabsClient.Conversation.startSession(config);
    if (!mine()) { try { conv.endSession(); } catch (e) { /* closed */ } return; }
    session.conv = conv; session.micOpen = null;
    // WHICH conversation of the vendor this connection is (an id, never a word): what our server's log of its own
    // answers is keyed to (scripts/voice_trace.sh). Sent at once, before the client says anything.
    try {
      var vendorId = conv.getId() || '';
      if (vendorId) post('/pending', { session: session.id, conversation_id: vendorId }).catch(function () { /* a record only */ });
    } catch (e) { /* a record only */ }
    if (!session.askAt) session.askAt = Date.now() + IDLE_ASK_MS;
    mic(session, false);                             // closed until the greeting is over and it is the client's turn
    if (!greeting && leg > 1) {
      // THE GREETING IS SAID ONCE A CALL. This is a reconnection: if the line greets by itself anyway, nobody hears it.
      session.hushed = true; session.hushedGreeting = false;
      try { conv.setVolume({ volume: 0 }); } catch (e) { session.hushed = false; }
      setTimeout(function () { if (mine() && session.hushed && !session.hushedGreeting) unhush(session); }, 2500);
    }
    show(session);
  }

  function same(a, b) {
    var clean = function (t) { return String(t || '').replace(/[^\u0590-\u05FFA-Za-z0-9]+/g, ''); };
    return !!clean(b) && clean(a) === clean(b);
  }

  function unhush(session) {
    session.hushed = false; session.hushedGreeting = false;
    try { if (session.conv) session.conv.setVolume({ volume: 1 }); } catch (e) { /* the line is gone */ }
  }

  // The line closed and the client did not end the call: the same call goes on, on a new line, without a greeting.
  async function dropped(session, why) {
    if (session.ended || session.resuming) return;
    var quick = Date.now() - session.connectedAt < RESUME_MIN_MS;
    if (!session.canResume || (quick && session.quickDrops++ >= 1)) return finish(session, 'ERR_VOICE_DROPPED');
    if (!quick) session.quickDrops = 0;
    session.resuming = true; session.conv = null; session.speaking = false; mark(session, 'drop');
    try {
      var d = await post('/resume', { session: session.id, reason: String(why).replace(/[^A-Za-z0-9_ :.-]/g, '').slice(0, 80) });
      session.resuming = false; mark(session, 'resume');
      if (!session.ended) await connect(session, d, '');
    } catch (e) { session.resuming = false; await finish(session, 'ERR_VOICE_DROPPED'); }
  }

  // While an answer is owed ("I am looking into it"), ask whether it is ready, and nudge the line so he speaks it.
  async function ask(session) {
    if (session.ended || session.asking || !session.askAt || Date.now() < session.askAt || !session.conv) return;
    session.asking = true;
    try {
      var gaps = session.gaps.splice(0, session.gaps.length), marks = session.marks.splice(0, session.marks.length);
      var d = await post('/pending', { session: session.id, gaps: gaps, marks: marks });
      mark(session, 'asked');
      if (d.now && session.waiting) session.now = d.now;
      if (d.state === 'ready' && session.speaking) {
        session.askAt = Date.now() + 400;            // never nudged over his own sentence: right after it ends
      } else if (d.state === 'ready' && session.conv && !session.ended) {
        mark(session, 'nudge');
        session.waiting = true; session.alive = 'working';
        session.conv.sendUserMessage(session.ready); session.askAt = Date.now() + 6000;
      } else if (d.state === 'working') {
        session.waiting = true; session.alive = 'working'; session.askAt = Date.now() + ASK_EVERY_MS;
      } else {
        // Nothing is owed BY THE SERVER'S RECORD. Inside the first wait that is normal (the answer is on its way on
        // the open line), so the question is asked AGAIN - it used to stop here, and an answer that became ready a
        // second later was never asked for: he said he would check and went silent.
        var quiet = Date.now() - (session.saidAt || 0);
        if (session.waiting && (session.heardBack || quiet > QUIET_GIVE_UP_MS) && !session.speaking) session.waiting = false;
        else if (session.waiting && quiet > 8000) session.alive = 'unknown';
        session.askAt = Date.now() + (session.waiting ? ASK_EVERY_MS : IDLE_ASK_MS);
      }
    } catch (e) { session.alive = 'offline'; session.askAt = Date.now() + ASK_EVERY_MS * 2; }
    session.asking = false;
    if (!session.ended) show(session);
  }

  // opts: { persona, onState('listening'|'thinking'|'speaking', {since, alive} while thinking),
  //         onMessage('user'|'agent', text), onEnd(errorCode or '') }
  async function start(opts) {
    if (live) return;
    var session = { persona: opts.persona, id: '', conv: null, ended: false, timer: null, counted: false, opts: opts, leg: 0,
      canResume: false, resuming: false, quickDrops: 0, connectedAt: 0, gaps: [], userAt: 0, askAt: 0, asking: false,
      ready: '', bridges: [], asker: null, greeting: '', hushed: false, hushedGreeting: false,
      marks: [], state: '', speaking: false, waiting: false, alive: 'working', thinkingAt: 0, saidAt: 0, heardBack: false,
      micOpen: null, question: '', now: null, chime: null };
    live = session;
    var stage = 'start';
    try {
      var d = await post('/start', { persona: opts.persona });
      stage = 'sdk';
      session.id = d.session; session.ready = d.ready || ''; session.bridges = d.bridges || [];
      session.greeting = d.first_message || d.greeting || '';
      session.canResume = !!d.greeting;         // a line that greets by itself would greet again: it is not reconnected
      await loadSdk();
      session.timer = setTimeout(function () { finish(session, ''); }, (d.max_seconds || 900) * 1000);
      busy(1); session.counted = true;
      stage = 'connect';
      await connect(session, d, d.greeting || '');
      stage = 'call';
      if (session.ready) session.asker = setInterval(function () { ask(session); }, 1000);
    } catch (e) {
      var mic = e && /NotAllowed|Permission|denied/i.test(String(e.name || '') + String(e.message || ''));
      var code = mic ? 'mic' : String((e && e.message) || 'ERR_VOICE');
      // WHAT FAILED, never a word of the conversation: the stage and the error's own code / class, so it is fixed
      // instead of guessed. The server keeps it (voice_trace.sh shows it) and hands it to the engineer.
      if (!mic) {
        try {
          await post('/failed', { session: session.id, persona: opts.persona, stage: stage,
                                  code: String((e && e.name && e.name !== 'Error' ? e.name + ': ' : '') + code).slice(0, 160) });
        } catch (x) { /* the notice still says it plainly */ }
      }
      await finish(session, /^ERR_VOICE_(DAILY_CAP|NOT_NOW)$/.test(code) || mic ? code : 'ERR_VOICE_FAILED');
    }
  }

  async function finish(session, error) {
    if (!session || session.ended) return;
    session.ended = true;
    if (session.timer) clearTimeout(session.timer);
    if (session.asker) clearInterval(session.asker);
    if (session.counted) busy(-1);
    try { if (session.chime) session.chime.close(); } catch (e) { /* a signal only */ }
    var conversationId = '';
    try { if (session.conv) { conversationId = session.conv.getId() || ''; await session.conv.endSession(); } } catch (e) { /* already closed */ }
    if (live === session) live = null;
    if (session.id) {
      try { if (session.gaps.length) await post('/pending', { session: session.id, gaps: session.gaps.splice(0, session.gaps.length) }); } catch (e) { /* a measure only */ }
      try { await post('/end', { session: session.id, conversation_id: conversationId, marks: session.marks.splice(0, session.marks.length) }); } catch (e) { /* the cap still counts it */ }
    }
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

  function askSpeech(persona, d, ahead) {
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
          var r = await askSpeech(persona, d, true);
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
  function showButton(button, state) {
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
      if (playing.audio.paused) { try { await playing.audio.play(); showButton(button, 'playing'); } catch (e) { showButton(button, 'paused'); } }
      else { playing.audio.pause(); showButton(button, 'paused'); }
      return;
    }
    if (playing) { playing.audio.pause(); showButton(playing.button, 'idle'); playing = null; }     // one voice at a time
    button.disabled = true; showButton(button, 'loading');
    var pressed = performance.now();
    try {
      var d = await digest(text), audio = new Audio(), url = '', from = 'device';
      var blob = await kept(persona, d);
      if (!blob && aheadJobs[persona + '/' + d]) { blob = await aheadJobs[persona + '/' + d]; from = 'ahead'; }
      if (blob) { url = URL.createObjectURL(blob); audio.src = url; }
      else {
        var r = await askSpeech(persona, d, false);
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
        URL.revokeObjectURL(url); showButton(button, 'idle');
        if (playing && playing.button === button) playing = null;
      });
      await audio.play();
      showButton(button, 'playing');
    } catch (e) {
      showButton(button, 'idle');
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
