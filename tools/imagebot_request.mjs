// One picture from ImageBot (a bot in the Grok Bot desktop app), through the local grok-bridge.
// owner, 2026-12-15: the factory's "imagebot" rung, after grok. ImageBot makes the picture with Grok Imagine, copies it to
// F:\ImageBot\<name>.jpg on this PC and replies with that path on its own line.
//
//   node imagebot_request.mjs --prompt-file <utf-8 text file> [--wait 170]
//   -> prints ONE line of JSON: {ok, path, reply, reason, secs}
//
// Never restarts Grok Bot: the bridge's exclusive() relaunches the app when its debug port is down, which closes the
// window mid-render, so a closed port is answered with ok:false instead. One request at a time across processes (the
// bridge drives a single window): F:\ImageBot\.imagebot.lock; a busy lock is answered at once (beats never wait).
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const BRIDGE = process.env.GROK_BRIDGE_DIR || 'G:\\C_offload\\Users\\Tarri\\mcp\\grok-bridge';
const OUT_DIR = process.env.IMAGEBOT_DIR || 'F:\\ImageBot';
const PORT = Number(process.env.GROK_CDP_PORT || 9333);
const LOCK = path.join(OUT_DIR, '.imagebot.lock');
const LOCK_STALE_MS = 10 * 60 * 1000;
const APPROVAL_RE = /\bAllow once\b/i;
const PATH_RE = /[A-Za-z]:\\ImageBot\\[^\r\n"'<>|*?]+?\.(?:jpe?g|png|webp)/gi;

const t0 = Date.now();
let lockFd = null;

function done(obj) {
  if (lockFd !== null) { try { fs.closeSync(lockFd); fs.unlinkSync(LOCK); } catch {} lockFd = null; }
  // written synchronously: exiting with the bridge's socket open can trip a libuv assertion after this line
  fs.writeSync(1, JSON.stringify({ ok: false, path: '', reply: '', reason: '', ...obj,
    secs: Math.round((Date.now() - t0) / 100) / 10 }) + '\n');
  process.exit(0);
}

function arg(name, dflt) {
  const i = process.argv.indexOf(name);
  return i > 0 && i + 1 < process.argv.length ? process.argv[i + 1] : dflt;
}

export function findPath(reply, since, exists = fs.existsSync, mtime = p => fs.statSync(p).mtimeMs) {
  const paths = [...String(reply || '').matchAll(PATH_RE)].map(m => m[0].trim());
  for (const p of paths.reverse()) {   // the last path in the reply is the one it just saved
    if (exists(p) && mtime(p) >= since - 2000) return p;
  }
  return '';
}

async function cdpUp() {
  try { return (await fetch(`http://127.0.0.1:${PORT}/json/version`, { signal: AbortSignal.timeout(1500) })).ok; }
  catch { return false; }
}

function takeLock() {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  try {
    if (Date.now() - fs.statSync(LOCK).mtimeMs > LOCK_STALE_MS) fs.unlinkSync(LOCK);
  } catch {}
  try { lockFd = fs.openSync(LOCK, 'wx'); fs.writeSync(lockFd, String(process.pid)); return true; }
  catch { return false; }
}

async function main() {
  const promptFile = arg('--prompt-file', '');
  const wait = Math.max(10, Number(arg('--wait', 170)));
  if (!promptFile) done({ reason: 'no --prompt-file' });
  const prompt = fs.readFileSync(promptFile, 'utf8').trim();
  if (!prompt) done({ reason: 'empty prompt' });
  setTimeout(() => done({ reason: `timeout after ${wait + 15} s` }), (wait + 15) * 1000).unref();
  if (!(await cdpUp())) done({ reason: `Grok Bot is not running with its debug port (${PORT}); not restarting it` });
  if (!takeLock()) done({ reason: 'busy: another ImageBot request is running' });
  process.env.GROK_HIDDEN = '0';   // read by grok.mjs when it loads
  const grok = await import(pathToFileURL(path.join(BRIDGE, 'grok.mjs')).href);
  const since = Date.now();
  const r = await grok.exclusive(() => grok.sendMessage(prompt, { bot: 'ImageBot', waitSeconds: wait }));
  const text = res => (res.messages || []).filter(m => m.kind === 'bot').map(m => m.text).join('\n').trim();
  let reply = text(r), p = findPath(reply, since), asked = APPROVAL_RE.test(reply);
  // The bridge calls a bot "done" whenever it pauses - after "Making it now." while Grok Imagine works, and when it
  // stops to ask for approval ("Allow once" to copy the file to this PC). So keep reading until the path shows up or
  // the time is up; stop early only when it is idle, not asking for approval, and its reply has not changed for 30 s.
  let lastSig = reply, quietSince = Date.now();
  while (!p && Date.now() < since + wait * 1000) {
    await new Promise(res => setTimeout(res, 3000));
    reply = text(await grok.waitForReply(r.afterIndex, 2000));
    p = findPath(reply, since);
    if (APPROVAL_RE.test(reply)) asked = true;
    let st = {};
    try { st = await grok.fullStatus(); } catch {}
    if (reply !== lastSig || st.working || st.pending_approval) { lastSig = reply; quietSince = Date.now(); }
    else if (Date.now() - quietSince > 30000) break;
  }
  if (p) done({ ok: true, path: p, reply: reply.slice(0, 2000), approved: asked });
  done({ reply: reply.slice(0, 2000),
         reason: Date.now() >= since + wait * 1000 && asked ? `no reply within ${wait} s: an "Allow once" approval is waiting in Grok Bot`
               : (!r.done || Date.now() >= since + wait * 1000) ? `no reply within ${wait} s`
               : reply ? 'no new F:\\ImageBot\\ file in the reply' : 'empty reply' });
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  main().catch(e => done({ reason: `${e.name || 'Error'}: ${String(e.message || e).slice(0, 200)}` }));
}
