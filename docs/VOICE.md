# Voice: a real conversation with an agent, and "read this aloud"

Built 2026-12-06. Stage 1 = Itzik (admin only). **Nothing here has run against the live vendor.**

## The one rule: one brain

The vendor's voice agent is the voice layer only (speech in, speech out, turn taking, interruption). It has no model
of its own and no tools. Its "model" is our server: the vendor's documented *custom LLM* setting points at
`/api/voice/llm/v1`, an OpenAI-style chat-completions endpoint that answers as a stream. Every spoken turn arrives
there as text, runs the REAL agent (`operator_agent.ask(..., voice=True)`), and the text we return is what is spoken,
word for word. There is no second prompt, memory or tool set to maintain.

Why custom LLM and not "a tool the vendor's model calls": with a tool, their model rewrites our answer before
speaking it, so a spoken number can differ from the stored one. That breaks the honesty rules of
`knowledge/client-governance.md`.

## What is enforced in code

| Requirement | Where |
|---|---|
| Identity is minted by the server | `voice_session.start` after the admin session check: the vendor's signed address + OUR signed token (session, agent, client, expiry). The page sends nothing to mint it and only carries the token. |
| The vendor's call is ours | `voice_session.authorize`: the header secret configured on the vendor agent AND a valid token for a stored session. Both derived from `SESSION_SECRET_KEY`. |
| One record | The agent's own entry point stores the heard text and the answer in `operator_messages` (`meta.voice`). Fixed lines we speak (first line, "still working") are stored too. The page reloads the log from the server when the conversation ends. |
| Voice approves nothing | `operator_agent.ask(voice=True)`: no change tools (write is capped to read), no draft submit / cancel, no "continue". A card waits in the chat in writing. |
| A cap | 15 minutes a conversation; admin setting `voice_daily_minutes_cap` (60) a day, said only when hit. |
| Metered | `voice_meter`: every conversation and every read-aloud is a log line and a `client_costs` row (bucket `voice`). |
| Client agents are closed | `voice_agents.AGENTS` stage 2: no session and no read-aloud until the privacy policy covers voice. |

## The wait

Our round trip sits inside the conversation. The vendor's own filler is OFF (`soft_timeout_config.timeout_seconds = -1`, 2026-12-07): until then
it spoke a fixed line at 2 s, before the agent's own words could be heard and outside our record. One layer owns the
"I am looking into it" moment - ours (`voice_session`, the agent's own words at `WAIT_SECONDS`). What that leaves:
a turn that takes under `WAIT_SECONDS` is answered after a silence with nothing said in it; the gap stopwatch in
`scripts/voice_report.sh` shows how long those silences really are. Two layers remain: (2) our stream keeps the connection alive with
comments while the brain works; (3) after 25 s we answer the fixed line "still working, the answer will appear in the
chat", the brain keeps working and stores its answer in the chat; a new turn meanwhile gets a fixed line, never a
second run.

### The page hung up on every call (2026-12-08, found after the turn fix below)

The vendor's records, Uri, client 27, every call after the custom-LLM fix: 0-2 s, one agent message (the greeting),
no user message, `termination_reason: "Client disconnected: 1000"` = a clean close by OUR page. The cause, reproduced
by running the real file (`tests/js/voice_call_harness.js`): `agent-voice.js` declared `show` and `ask` TWICE in one
scope - the call's `show(session)` / `ask(session)` and read-aloud's `show(button, state)` / `ask(persona, d, ahead)`.
The later declaration silently replaced the earlier, so right after the line connected the call ran read-aloud's
`show`, which threw `TypeError: Cannot set properties of undefined (setting 'state')`; `start()` caught it at stage
`connect` and `finish()` closed the line. The asker meant to fetch an owed answer was calling read-aloud's `ask` too.
It came in with c258942 (2026-12-07 22:54): every call after that deploy died this way. The 2 s first-words change
was not involved. The earlier note "the page's drawing can never end a call" was wrong: only `onState` was guarded,
not `show` itself. Read-aloud's helpers are now `showButton` / `askSpeech`; `tests/test_voice_page_calls.py` fails
on a name declared twice and runs the file against a stub line that connects and greets.
The greeting the vendor records ("Agent Greeting") is OURS: the vendor's `first_message` is empty and the page hands
the greeting over as the `firstMessage` override on the call's first connection (`/start` returns `greeting`).

### The turn never blocks (2026-12-08, the owner's root cause)

The vendor's own records of client 27's calls: `termination_reason: "custom_llm generation failed"`, error 1002
`llm_error`. The turn that asked Uri to check Search Console positions ran that work INSIDE the turn, sent no words for
6 s (`WAIT_SECONDS` was 6; stream comments are not counted on), and the vendor ended the call - and charged it (the
69 s dead call: 505 of their units). One cause behind the minute-long waits, the zero-turn calls, "disconnect reason:
error" and "voice not available".

- **First words by `FIRST_WORDS_SECONDS` (2 s).** The answer, when it is ready by `WAIT_SECONDS` (1.6 s); else his
  "I am looking into it" (his own line when it is written in time - started at `HOLD_AT_SECONDS`, waited for at most
  `HOLD_GRACE_SECONDS` - else the fixed net). The work goes on outside the turn and the answer is SPOKEN when ready
  (the owed answer + the page's `READY` nudge: the same path as before, now reached in 2 s instead of 6).
  The vendor documents NO time limit for a custom model (custom-llm, llm-cascading, conversation-flow pages read
  2026-12-08). The nearest figure, `cascade_timeout_seconds` (2-15 s, default 4), is documented for the backup
  cascade - UNVERIFIED that it applies to a custom model. 2 s keeps well inside it either way.
- **Silence is skipped, deliberately.** The "..." turns are the vendor's `user_turn_timeout`: on silence it makes a
  user turn up (`turn.turn_timeout`, 1-30 s by their docs, default not stated; now set to `TURN_TIMEOUT_SECONDS` = 15).
  Such a turn never reaches the agent and he stays silent with the vendor's documented system tool `skip_turn`
  (`built_in_tools.skip_turn` in the template; the tool arrives in the request's `tools`; we answer one tool call).
  UNVERIFIED live: the streamed shape of that call (their page shows the call, not the stream). Without the tool in
  the request: the empty answer, as before. Run `bash scripts/voice_setup.sh all run` once so the agents get both settings.
- **Paid for nothing is on the record.** Settling a call reads the vendor's `termination_reason` and `error`; a call
  ended by our endpoint (`llm_error` / "custom_llm") carries `failed: "llm_error"` on its cost row - the activity
  timeline shows it as "paid, nothing came of it" - and `scripts/voice_report.sh` counts them and their units.
- **The model is `eleven_v4_turbo`** in production (the vendor's records), not `eleven_v3`: the read-aloud default
  follows it (`voice_meter.DEFAULT_TTS_MODEL`); the streaming note below was written for v3 and is still unverified.

## Read aloud

`POST /api/admin/operator/speak {message_id}`: the server reads the text of that stored message (the page never sends
text), strips what cannot be said, and returns MP3 in Itzik's voice. The same text in the same voice is sent to the
vendor once per server instance (content cache in memory).

### The wait before the first sound (2026-12-07, NEVER RUN LIVE)

The client pressed play and waited for the whole file. Three steps, cheapest first:

1. **Streamed.** `POST /api/client/voice/speak` answers from the first piece of audio
   (`voice_meter.speak_stream` -> the vendor's `/v1/text-to-speech/{voice_id}/stream`, read in their reference
   2026-12-07; same text, same model, same characters). The page plays it as it arrives (MediaSource; a browser that
   cannot - iPhone Safari before 17.1 - gets the whole file as before). One making per text per instance: a second
   request meanwhile reads the same making. A stream the vendor refuses is asked once as a whole file.
   NOT VERIFIED: that the model in use (`eleven_v4_turbo` unless `voice_tts_model` is set - production's model by the
   vendor's records, 2026-12-08; this note assumed `eleven_v3` before) can be streamed, and that the
   streamed answer carries the `character-cost` header - their reference says neither. The report shows both
   (`asked whole after a refused stream`, `sent with a vendor charge figure`).
2. **Kept per message - on the client's device.** The browser's cache (`uallak-voice-v1`), 30 days, emptied on
   sign-out. A second press, a replay, a reopened conversation: no request, no charge. WE STORE NO AUDIO. So it does
   NOT follow the conversation's history (kept on our side until the client is deleted): another device, a cleared
   browser, or day 31 = made again, charged again. Storing audio on our side is a new kind of personal data and
   belongs to the privacy-policy round for voice.
3. **Ahead, narrow.** The page asks for a new message's audio before the press only when the two messages of the
   agent before it were played; the server decides the same from its own record (`voice_meter.may_prepare`, plays
   noted by `POST /api/client/voice/played` into `voice_played:<client>` - fingerprints only, cleared with the
   client) and answers 204 otherwise. A conversation nobody plays makes nothing.

Measured, by `bash scripts/voice_report.sh`: per making, our server's time to the first piece (the wait now) and to
the whole file (the wait before); per press, the page's own stopwatch from the press to the first sound, by where
the audio came from.

## Cost: what is measured and how

- Conversation: our clock (start to end) + the vendor's own record of the conversation (duration, charge in its
  credits, a money figure when the record carries one), read after it closes.
- Read aloud: characters requested, characters actually sent (not from cache), and the charge the vendor's answer
  reports in its `character-cost` header when present.
- We hold no price list. Money for a credits figure appears only when the owner typed what a credit costs him:
  `bash scripts/voice_setup.sh rate 0.0002`.
- `bash scripts/voice_report.sh`: cost per minute of conversation; cost per 1,000 characters read aloud with and
  without the cache; median and longest turn time. "not measured" is printed, never zero.

Hebrew quality (names, numbers, professional terms) is judged by ear; the report gives the times and the cost.

## To try it (owner)

1. `bash scripts/set_elevenlabs_agents_key.sh` (uallak's own key: text to speech + agents permissions).
2. Deploy.
3. `bash scripts/voice_setup.sh` (dry run: prints the body), then `bash scripts/voice_setup.sh run`.
4. Any admin page, Itzik's window: the microphone button starts a conversation, the speaker on a message reads it.
5. `bash scripts/voice_report.sh`.

## Verified in the vendor's docs / SDK source vs. assumed (2026-12-06)

Read in the docs or the SDK source, never run:
- custom LLM = chat-completions URL, stream of `data:` chunks ending `data: [DONE]`;
- the page passes `customLlmExtraBody` at session start (SDK source) and the agent needs
  `platform_settings.overrides.custom_llm_extra_body`;
- `custom_llm.request_headers`, `auth.enable_auth`, signed-URL endpoint, conversation details with duration and cost,
  `privacy.record_voice` / `retention_days`.

Assumed, the first live run decides:
- that the extra body reaches our server under `elevenlabs_extra_body` (we also accept `custom_llm_extra_body`).
  **If the token does not arrive, the conversation fails closed (401) and the fallback is the tool approach - the
  owner's decision, no workaround.**
- that `language: "he"` is accepted and which speech model reads Hebrew well;
- that the bridge lines play while our server is working;
- that the text-to-speech answer carries a `character-cost` header;
- the exact create-agent body (a refusal is printed in the vendor's own words by `voice_setup.sh run`).

## Before any client speaks (stage 2)

- The privacy policy is frozen for Google's round 2 and does not mention voice. Stage 2 is blocked until it does.
- What the vendor keeps: its docs say conversation data (transcript and audio) is retained two years by default;
  per agent there are settings for retention days, not recording audio, deleting audio, deleting transcript and PII,
  and a zero-retention mode. The zero-retention page could not be read, so **whether it is available on our plan is
  not known** - check in the workspace or with the vendor.
- Itzik's agent is created with audio recording off and 30-day retention (our choice).
- The policy will have to say: voice audio and its transcript are sent to a voice vendor for processing; what that
  vendor keeps and for how long; that the transcript is stored in the chat history with us; that no approval is
  taken by voice; and that read-aloud sends the message text to the same vendor.

## The client agents: open per client (2026-12-06, NEVER RUN LIVE)

All eight agents have a voice. Who may talk is decided per CLIENT, in one place: `core/voice_agents.open_for`.

- Itzik: the owner, admin session only, never inside a client's account.
- Johnny, Nissim, Elinor, Uri, Yoav, Maya, Lior: only for a client whose id is in the admin setting
  `voice_open_client_ids`. Default `27` (the owner's own test account). Every other client is closed until the
  privacy policy covers voice. An unreadable setting falls back to the default; it never opens anybody else.
- Change the list: `bash scripts/voice_setup.sh open 27` (comma-separated ids).
- Create the seven vendor agents: `bash scripts/voice_setup.sh all` (dry run), then `bash scripts/voice_setup.sh all run`.
  A vendor agent existing opens nothing.

What the page may do: `GET /api/client/voice/status` says open or not. Closed = nothing is drawn and
`/assets/agent-voice.js` is not requested. The page sends only the chat window it is in; the client comes from the
session and the agent from the client's own record (`voice_agents.agent_for`). Staff viewing as the client get nothing.

One brain: a spoken turn is the chat endpoint's own turn (`_client_chat_turn`), with the same guards and the same
history, run under `core/voice_mode`. Nothing is decided by voice, enforced in code: `agent_actions.decide` refuses
(`not_by_voice`), `chat_approval.fast_turn` never reads a spoken yes as the click, `decide_from_chat` answers with the
fixed line, and a runs-on-ask action stays a card that waits in writing. In-package research still starts by itself.
Voice does not open on the manager's window while the deep characterization is running.

Read aloud: the page sends the SHA-256 of the message text; the server finds its own stored message in that client's
window and reads that. The page never supplies the words. Metered like Itzik's (`voice_meter`, content cache).

## One turn at a time (2026-12-06, after the first live call with client 27)

What happened live: the recogniser sent "..." for noise, each one was run as a turn, and every call that arrived while
the first was still being answered got a holding line. The real answer was never spoken.

- A turn with nothing in it (`voice_session.heard`: fewer than two letters and no digit) is never forwarded to an
  agent. With nothing owed: "I did not hear" once, then a stream that says nothing (UNVERIFIED with the vendor).
- A conversation has ONE line of work (`_job`): turns are answered in order, one at a time. A call that arrives while
  a turn is being answered waits for the answer and speaks it. There is no "still on the previous request" line.
- An answer nobody spoke (its call was hung up on, or it took longer than `WAIT_SECONDS`) is spoken by the next call
  of the conversation. It is in the chat either way: the agent's own entry point stores it.
- Work that outlives its call: the service calls itself (`POST /api/voice/llm/hold`, the header secret) so a request
  stays open until the answer is written. Best effort, one instance.

## Spoken turns are on the record, marked (2026-12-07)

A voice conversation is written into the SAME history as the typed chat (`client_communications`, the window's own
channel), both sides, in order, with their times: it is the chat's own turn (`_client_chat_turn`) run as voice.
How a turn arrived is a property of the turn: `via = 'voice'` (migrations/2026-12-07-spoken-turns.sql; set in
`log_communication` for everything stored while a voice turn runs; typed = null). Until the migration is applied the
turn is still stored, unmarked. THE AUDIO IS NOT STORED - only the text. Decided by the owner, not provisional.

- The client's window: a small microphone beside the time of a spoken turn. Same bubble, no label.
- The agents: `"spoken": true` on the history entry, and `voice_mode.SPOKEN_RULE` in both system prompts - a spoken
  line is a transcription; nonsense or a contradiction with what is known is asked about naturally, never acted on,
  never corrected back at the client. This part is a prompt and is only as good as a prompt.
- The 08:00 rollover: same windows, same archive; the summary is given the mark and told to keep what was said aloud.

## One call is one conversation (2026-12-07) — NEVER RUN LIVE

Found on client 27: the agent introduced himself again mid-conversation and the window reloaded after every spoken
turn. In the code the page opens ONE vendor session per call - not one per utterance. What re-greeted was a NEW call:
the vendor's line closed after a turn, the page ended the call and reloaded the history, and the next press started a
call with the vendor's own first message. WHY the vendor closes the line is not known (no production logs were read);
the reconnect reasons below are recorded to find out.

- **The line may drop; the call does not.** `voice_session.resume` gives a new signed address for the SAME session
  (same record, same turns, `legs`), with no greeting and no opening note. Refused when the call ended, under 20 s are
  left, or after `MAX_LEGS`. Routes `POST /api/client/voice/resume` and `/pending` (client from the session).
- **The greeting is the page's, once.** The vendor agent is configured with an empty first message and the page sends
  the greeting only on the first connection (`voice_agents.greets_by_page`). **Takes effect only after the vendor
  agents are re-synced: `bash scripts/voice_setup.sh`.** Until then the old behaviour stays (a dropped line ends the
  call with a plain notice). The override and the empty first message are from the vendor's reference - unverified.
- **Nothing reloads.** Spoken turns are appended to the window like typed ones; ending a call no longer reloads the
  history.
- **He speaks for the whole call.** Long answers are spoken (cap `SPOKEN_MAX_CHARS`), not cut to a sentence.
- **Slow work is said out loud.** Past `WAIT_SECONDS` he says a fixed line that he is looking into it (`LOOKING`,
  rotated - fixed words, and no minutes are promised because none is measured). The answer is kept (`owed`); the page
  asks `/pending` and, when ready, nudges the line (`READY`, never a turn of the client) and he speaks it.
- **No waiting for a second message.** A spoken turn skips the chat's collection window (3 s of pure silence before).
- **The gap is measured on the page:** the client's words arrived -> the agent's answer began (`gap_ms`), plus
  reconnects and their reasons. `bash scripts/voice_report.sh` prints BEFORE (our server's part only - the full gap
  was never timed before this version) and AFTER (the page's stopwatch). No figure exists until a live call.
- The admin's voice page (the operator) is not changed by this.

### "I am looking into it" in his own words (2026-12-07, later the same day) — NEVER RUN LIVE

The three fixed lines above are now only the NET. While a turn is still running (`HOLD_AT_SECONDS`) the agent's own
line is written behind it: one small model call (standard tier - the client hears it; metered as voice) given the
agent's own character (`support_agent.PERSONAS[...]["voice"]`, the manager's voice, the operator's), what the client
just asked, and the holding lines already said in this call. Code checks it (`holding_ok`): short, no question, NO
length of time in any of the five languages and no digit at all, not a repeat of this call's lines or their opening.
A line that fails the check or has not arrived `HOLD_GRACE_SECONDS` past the wait is replaced by a fixed line - never
silence. `scripts/voice_report.sh` shows how many were his own words. Cost: a turn that takes 2.5-6 s pays for a line
that is never spoken. Whether the line arrives in time on a real call is not measured yet.

## Client 27's call of 2026-12-07: three faults

Heard: the vendor's two fixed lines, then "I did not hear you" to room noise, then the greeting again and a reconnection.

1. **One owner of "I am looking into it": ours.** The vendor's soft timeout is sent as `-1` (off, by their
   documentation). It fired on ordinary latency, not on work, and always before our line. Our timer was NOT moved.
2. **An utterance with no words is not a turn and gets no reply.** The cause was ours: `turn` deliberately answered
   the first noise of a call with `NOT_HEARD` ("asked once to repeat") whenever nothing was pending on that instance.
   It now answers with silence, always; `NOT_HEARD` is spoken by nothing. A call the vendor drops while its question is
   being answered marks the answer as OWED on the stored row (`late`), so the next call - on any instance - speaks it:
   the question is never discarded. A failed answer says `TROUBLE`, never "I did not hear".
3. **The greeting once a call.** Three nets, because the cause is NOT proven (no log was read): `no_second_greeting`
   takes the greeting's sentences out of anything the agent answers; the spoken rule tells the agent it is mid-call;
   after `voice_setup.sh` the vendor's agent is READ BACK (`stored_settings`) and a line is reconnected only when the
   vendor really holds no greeting (`vendor_holds` in the script's output) - otherwise a drop ends the call; and a
   reconnected line starts silent on the page, so a greeting on it is neither heard nor shown.

UNVERIFIED until a live call: that `-1` is accepted, that an empty answer is simply not spoken (it may itself be what
dropped the line), the shape of the agent read-back, and `setVolume` on the page. The disconnect reasons are in
`bash scripts/voice_report.sh` ("reasons").

## Where the wait goes (2026-12-07, measurement only)

The report's "gap" (5.24 s) is the page's stopwatch to the FIRST thing the agent says. Past `WAIT_SECONDS` that is the
holding line, not the answer - the answer, when it was ready, and whether it was ever spoken were not timed. Now:

- `core/chat_timing.note_read`: every data read inside a chat turn by name (`parallel.gather` sources,
  `client_state` sections as `state.<name>`), kept in the timing row's `stages.reads` (no migration).
- `voice_session._drain` keeps a trace per real turn: reached us, stood in line, the agent's turn, and INSIDE it the
  chat's own timing row (stages, model calls, reads); ready; handed to the line directly / when he came back / never.
- The page sends its own time marks (`note_marks`: event names and numbers, never a word).
- `core/voice_trace.breakdown` lays one call out turn by turn; `bash scripts/voice_trace.sh [client] [session]`
  (`GET /api/admin/voice/trace`, stored rows only). Not measurable from here, and said so: the vendor's listening and
  transcription before the words appear, and its speech synthesis apart from the network.
- Why his own holding line was not spoken is kept on the turn (`own_why`: not_arrived / error:<type> / check:<rule>).

**He said he would check and went silent** - a fault of the page, fixed: `/pending` answers "nothing owed" during the
first wait (the answer is still expected on the open line), and the page stopped asking there for good. It asks again
while it waits, and at the moment he stops speaking.

**Three states** (`show` in agent-voice.js, `drawVoiceState` on the client page): listening / thinking / speaking, each
drawn differently. Thinking counts the seconds since the client stopped (measured) and, past a few seconds, says
whether our server confirms the work is alive, is silent about it, or the connection itself dropped. A wordless
transcript is not shown and starts no wait.

## How the call feels (2026-12-08, the owner's design brief)

The voice works; what is designed here is how it FEELS. The governing idea: the problem is not the wait, it is the
silence. A professional on the phone does not vanish while he checks: he names what he is opening, says what he sees,
and comes back with the answer.

1. **The question is the turn.** A greeting is said once, by the line, when the call opens. Small talk said in a call
   gets `voice_mode.SMALL_TALK_NOTE` (a few warm words, NO question) instead of the chat's "say how you are and ask
   back"; every spoken turn tells the model that a concrete question IS the turn (`voice_mode.NOTE`), and in code
   `voice_session.no_counter_question` takes out any sentence of his answer that asks how the client is or what he
   wants (removed, never rewritten). "Good morning, Uri" is usually one breath from the question: a greeting-only turn
   waits `GREETING_BEAT_SECONDS` for the rest, and a newer turn of the call means it is not answered on its own.
2. **He names the question before going to work.** The holding line (`HOLD_SYSTEM`) restates the client's own question
   in a few words and says where he is looking (`SOURCES`, per agent, in plain words) - never a bare "one moment". The
   same call writes a `topic`: the question as a heading, for the screen.
3. **The work, said while it happens.** A reader that learns a real fact calls `voice_mode.narrate(key, **facts)`
   (today: Uri's live positions - how many phrases, how many on page one). Only when the client's question is about it
   (`NARRATION[key]["about"]`), once per key per turn, in the client's language, with the reader's own count - never
   an estimate. Before he said he is looking into it, the line is said right after that sentence; after it, it is OWED
   and the page nudges the line to say it. The answer's model is given `said_while_you_worked` and never repeats it.
   Nothing outside a call narrates. A new reader narrates by adding a row to `NARRATION` and one call where it READ
   the fact.
4. **The microphone is closed while he speaks** (`mic` in agent-voice.js, the SDK's `setMicMuted`): his own voice is
   never transcribed as the client, and the client is not pushed to talk over the answer. It opens the moment he
   stops; when the turn passes to the client, two soft notes (WebAudio, no file) and "your turn to talk" on screen.
   A failed mute is reported by the SDK through the call's error handler - it is NEVER treated as a drop. The page
   never nudges over his own sentence.
5. **The thinking state shows the client his own question** - "Uri is checking: which phrases you are on page one
   for" (`/pending` returns `now`: his `topic` and the `steps` he said; until it arrives, the client's own words with
   the greeting left out), the steps beneath it.
6. **What the client says while he works joins the same answer.** "ok" / "thanks" said while he works is folded:
   nothing is queued, nothing restarts (`folded` on the turn). A real addition waits in line behind the question and
   its answer is spoken TOGETHER with the first one (`carry` in `_drain`) - one answer, never a competing second turn.

`tests/test_voice_feel.py`.

### The second round (2026-12-08, the owner's own solution)

- **One spoken piece is at most 240 characters** (`voice_mode.CHUNK_MAX_CHARS`): two or three short sentences, about 15
  seconds heard in Hebrew, written by the model in a second or two. The point is the WAIT: he opens his mouth after
  one short piece, not after a monologue. When the answer needs more the model sets `voice_more`; `voice_mode.remember`
  keeps the turn's own prompt and data, and `_drain` writes each next piece (`voice_mode.next_piece`, one model call,
  nothing read again) WHILE the one before is spoken - at most `MAX_PIECES` (5) in one answer. Each piece passes the
  same nets as every spoken word (`_clean_piece`: what cannot be said, a second greeting, a question back, vendor
  names, the platform-words backstop) and is stored in the chat. Itzik is not split (his own voice path).
- **While he works: one bar in continuous motion** under the client's question, kept across redraws; it is gone the
  moment he speaks or the turn is the client's. "Your turn" is never shown while work is running: `/pending` says
  `working` while an answer or its next piece is owed OR the line of work is running on ANY instance (`working_at`
  on the stored row, believed for at most `WORKING_BELIEVED_SECONDS` so a crashed instance never locks the
  microphone).
- **The microphone is open ONLY on the client's turn** (`mic(session, s === 'listening')`): closed from his question
  until the whole answer is out - through the holding line, the work and every piece. It opens once, with the signal.
  This replaces point 6 of the first round: the client can no longer add words while he works.
- **No social question, ever.** The greetings are a few warm words with no question ("היי, אני אורי. אני כאן.");
  `no_counter_question` also takes out "מה איתך", "על מה נדבר", "הכול טוב?" and the like (only as questions - a
  sentence like "here is how you can improve it" is never touched).
- **A thanks ends the topic.** In a call an acknowledgement is never read as a yes to an offer (`chat_route.classify`:
  voice approves nothing anyway) and is routed as small talk; `SMALL_TALK_NOTE` forbids saying he will check anything;
  and a small-talk turn never gets "I am looking into it". (Until 2026-12-12 "its few words are spoken when they are
  ready" meant an EMPTY answer first - see the next section: that ended calls. A greeting / a thanks is now answered at
  once by a line of ours.)

## A real turn is never answered with nothing (2026-12-12, from the vendor's own records)

The owner's report: he finishes speaking, the page keeps "recording", nothing comes back, he hangs up. Five calls of
client 27 on 2026-12-11, none with a completed answer from our endpoint.

**What the vendor's records show (read through its API, not reasoned from the code):**

| | 8 Dec, the call that worked | 8 Dec, one minute earlier, same session | 11 Dec |
|---|---|---|---|
| conversation | `conv_6501m9a1kq...` | `conv_0001m9a1gb...` | `conv_4401m9kjgg...` |
| what the client said | a thanks; the page's nudge | "מה שלומך אורי?" | "מה שלומך, אורי?" |
| our first byte | 1.9 s, 3.4 s, 1.4 s | none recorded | none recorded |
| end | 165 s, ended by the client | failed at 14 s | failed at 15 s |

- The vendor's agent was the SAME version in all of them (`agtvrsn_8401m98v...`): nothing on its side changed.
- End of speech is NOT the 15 s `turn_timeout`. On the call that worked the vendor measured 0.38 s from the end of
  the client's words to starting the turn (`convai_turn_silence_before_initiation`), with `turn_timeout` already 15.
  `turn_timeout` only decides when a SILENT client is prompted. It stays 15.
- The vendor's agent holds `cascade_timeout_seconds: 4` (its default; we never sent it). Every turn that got our
  first words inside 3.4 s was spoken. The same sentence failed on both days: a greeting.

**What our endpoint did with that sentence** (from the code of each day; not measured - no log existed):
- 8 Dec: greeting beat 1.0 s + wait 1.6 s + four database calls BEFORE the first byte (the vendor measured 3.4 s on
  a holding line planned for 2.0, so about 1.4 s of storing) = past 4 s.
- 11 Dec (after "a thanks never gets I am looking into it"): beat 1.0 s + wait 1.6 s, then an EMPTY answer, because
  the agent's turn for a greeting takes about 10 s (on 8 Dec the answer to a thanks was ready 12 s later).
- And one more way into silence: the vendor closes a call the moment the client makes a sound. We marked that as
  "he already said he is looking into it" - and every later call of the conversation got an empty answer.

The vendor has nothing to say on an empty answer; it does not close the client's turn (the page stays on
"recording", his next words are appended to the same turn - visible in `conv_0401...` and `conv_4401m9kjjb...`) and
after its limit ends the call.

**What changed:**
- **A greeting / a thanks is answered at once by a line of ours** (`voice_session.QUICK`, Hebrew, rotated, a
  time-of-day greeting returned): no agent turn, no wait. Stored in the chat both ways. Small talk in another
  language takes the agent's own path with a holding line.
- **What the client says while he works gets a short spoken line** (`ADDED` for a question, `STILL_ON_IT` for a
  thanks), never an empty answer. An empty answer remains only where nobody is owed words: noise, the page's own
  nudge with nothing waiting, a turn another call already answered - each logged with its reason.
- **The words leave before anything is stored** (`_fixed`): a line nobody was handed is not stored.
- **A closed call marks nothing.** The next call waits for the same answer or says the holding line; an answer that
  lands with no call on the line goes to the stored row (`_publish`, `waiters`) and the page nudges for it - the page
  now asks `/pending` on the client's turn too (`IDLE_ASK_MS`), and gives a turn with no answer 8 s, not 20.
- **The same turn, said on** (the vendor sends it again, longer) is ONE question (`_enqueue`, `_said_on`).
- **The vendor's settings** (`voice_agents.config`, applied by `bash scripts/voice_setup.sh`): `speculative_turn`
  false - it was found ON and makes the vendor call us before the client finished; `cascade_timeout_seconds` 15 - the
  net for a slow moment, UNVERIFIED that it governs a custom model. The setup run prints what the vendor holds after.
- **Greeting beat 0.5 s** (was 1.0).

**The log (asked for first):** every call of the vendor to our endpoint writes one line and one entry on the call's
row (`voice_session.answered`): the vendor's conversation id, HTTP status, bytes, spoken characters, empty or not and
why, time to the first byte, how it ended (done / cancelled by the vendor / error). A refused call (401) is kept too
(`refused`). The conversation id comes from the request when the vendor fills `{{system__conversation_id}}` into the
prompt (UNVERIFIED), else from the page (`getId()` right after connecting).
`bash scripts/voice_trace.sh 27` (or `27 conv_...`) prints it; `bash scripts/voice_llm_log.sh [conv_...]` reads the
same lines from the service log. Calls before this deploy have no entries.

**Not verified until a live call:** the effect of `speculative_turn: false` on end-of-speech time; that
`cascade_timeout_seconds` is the limit that applies; that `skip_turn` / an empty answer on a NOISE turn is harmless
(the log now shows every such turn and what followed). `tests/test_voice.py`.