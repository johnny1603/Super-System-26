// Runs dashboard/assets/agent-voice.js with a stub vendor SDK and a stub server; reports who closed the line and why.
const fs = require('fs');
const path = process.argv[2];
const src = fs.readFileSync(path, 'utf8');
const log = [];
const doc = { head: { appendChild() {} }, createElement() { return { style: {} }; } };
const posts = [];
global.window = { addEventListener() {}, __uallakBusy: 0 };
global.document = doc;
global.performance = { now: () => Date.now() };
global.fetch = async (url, init) => {
  const body = init && init.body ? JSON.parse(init.body) : {};
  posts.push({ url, body });
  const data = url.endsWith('/start') ? { session: 's1', token: 't', signed_url: 'wss://x', greeting: 'היי, אני אורי. על מה נדבר?',
                                           ready: '[[uallak:ready]]', max_seconds: 900 } : {};
  return { ok: true, status: 200, json: async () => ({ success: true, data }) };
};
window.ElevenLabsClient = { Conversation: { startSession: async (config) => {
  log.push('connected');
  setTimeout(() => config.onMessage({ source: 'ai', message: 'היי, אני אורי. על מה נדבר?' }), 50);   // the greeting
  return { getId: () => 'conv_1', endSession: async () => { log.push('PAGE CALLED endSession (close 1000)'); },
           setVolume() {}, sendUserMessage() {} };
} } };
eval(src);
const ended = [];
window.uallakAgentVoice.start({ persona: 'website', onState() {}, onMessage() {}, onEnd: (e) => ended.push(e) });
setTimeout(() => {
  console.log(log.join('\n'));
  console.log('onEnd:', JSON.stringify(ended));
  const failed = posts.find(p => p.url.endsWith('/failed'));
  console.log('posted /failed:', failed ? JSON.stringify(failed.body) : 'no');
  const speak = posts.filter(p => p.url.endsWith('/speak'));
  console.log('read-aloud /speak requests made by the call:', speak.length);
  process.exit(0);
}, 3500);
