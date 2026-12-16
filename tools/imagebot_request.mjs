#!/usr/bin/env node
// imagebot_request.mjs - ask Grok Bot's "ImageBot" for one picture: Video Factory's own copy (owner, 2026-12-15: each repo
// holds its own code). It drives the app through tools/grok.mjs, this repo's copy of the grok-bridge library; it does not
// use the grok-bridge folder. Video Studio has its own caller; the two share only the lock file and F:\ImageBot.
//
//   node imagebot_request.mjs --prompt-file <utf-8 .txt> [--wait 170] [--file <seed picture>] [--out-dir <folder>]
//   node imagebot_request.mjs --batch-file <utf-8 .json {"prompt": "...", "scenes": [3, 7, 9]}> [--out-dir <folder>]
//     BATCH (Grok Bot's review, 2026-12-15): up to 8 scenes in ONE message; waits 60 s + 45 s per picture; the pictures
//     are saved in reply order as scene_NN.<ext> -> {ok, scenes: {"3": path, ...}, missing: [9], ...}. The caller checks
//     each picture against its own scene, so a picture in the wrong place is rejected, never used.
//   import { run } from './imagebot_request.mjs'; await run({ prompt, wait, seedFile, outDir })
//
// Prints ONE line of JSON: {ok, path, files, reply, sent, reason, seconds, secs}  (sent = the exact prompt ImageBot got)
//   ok    true only when the reply carries a picture and it was saved to this PC
//   path  the first saved picture: F:\ImageBot\<run-id>\image-<row>-<n>.<ext> (G:\ImageBot when F: is missing)
//
// Fully unattended (owner, 2026-12-15): ImageBot is told to ATTACH the picture to its reply instead of copying it to the
// PC (each copy needed an "Allow once" click); the bridge's saveImages() pulls the attachment out of the chat.
// The prompt is read ONLY from a UTF-8 file (or run({prompt})), never from argv: Windows quoting breaks on hyphens,
// quotes, newlines and & | < >.
// Never restarts Grok Bot: when its debug port is not answering it returns ok:false at once (the bridge's ensureApp()
// would kill and relaunch the app, closing its window - not something to do mid-render).
// One request at a time across processes: <ImageBot>\.imagebot.lock, created exclusively ('wx', PID inside), stale
// after 10 min. Busy -> ok:false at once (one 1.5 s retry at most); a beat never queues.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

process.env.GROK_HIDDEN = process.env.GROK_HIDDEN ?? '0';
const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = process.env.IMAGEBOT_DIR || (fs.existsSync('F:\\') ? 'F:\\ImageBot' : 'G:\\ImageBot');
export const LOCK = process.env.IMAGEBOT_LOCK || path.join(ROOT, '.imagebot.lock');
const PORT = Number(process.env.GROK_CDP_PORT || 9333);
const LOCK_STALE_MS = 10 * 60 * 1000;
export const ATTACH_LINE = 'Attach the image to your reply. Do not copy it to the PC.';
export const ATTACH_EVERY = 'Attach every image to your reply, in scene order. Do not copy them to the PC.';
export const BATCH_MAX = 8;
export const batchWait = k => 60 + 45 * k;
const sleep = ms => new Promise(r => setTimeout(r, ms));

/** The prompt as sent: the caller's text, then the attach instruction (once). */
export function withAttach(prompt) {
  const p = String(prompt || '').trim();
  return p.includes(ATTACH_LINE) ? p : `${p}\n\n${ATTACH_LINE}`;
}

export function runId(now = new Date()) {
  const z = n => String(n).padStart(2, '0');
  return `${now.getFullYear()}${z(now.getMonth() + 1)}${z(now.getDate())}_${z(now.getHours())}${z(now.getMinutes())}` +
    `${z(now.getSeconds())}_${process.pid}`;
}

// A lock whose holder was killed (a timed-out call is killed by its caller, so its finally never runs) is stale at once,
// not after 10 min: otherwise every later try would read "busy". Only a PID we can see is not running counts as gone.
function holderGone(lock) {
  const pid = Number(fs.readFileSync(lock, 'utf8').trim());
  if (!Number.isInteger(pid) || pid <= 0 || pid === process.pid) return false;
  try { process.kill(pid, 0); return false; } catch (e) { return e.code === 'ESRCH'; }
}

async function takeLock(lock, deadline) {
  for (;;) {
    try {
      fs.mkdirSync(path.dirname(lock), { recursive: true });
      const fd = fs.openSync(lock, 'wx'); fs.writeSync(fd, String(process.pid)); fs.closeSync(fd);
      return true;
    } catch {
      try {
        const old = Date.now() - fs.statSync(lock).mtimeMs > LOCK_STALE_MS, gone = !old && holderGone(lock);
        if (old || gone) {   // which rule fired goes to stderr (a reused PID falls back to the 10-minute rule)
          process.stderr.write(`imagebot lock: stale (${old ? 'older than 10 min' : 'its holder PID is not running'}) - taken over\n`);
          fs.rmSync(lock, { force: true }); continue;
        }
      } catch {}
      if (Date.now() >= deadline) return false;
      await sleep(500);
    }
  }
}

/**
 * One picture from ImageBot -> {ok, path, files, reply, reason}. Never throws.
 * opts.grok lets a test pass a mocked bridge; opts.portCheck a mocked "is Grok Bot up".
 */
export async function run({ prompt, wait = 170, seedFile = null, outDir = null, grok = null, portCheck = null,
                            lock = LOCK, quietMs = 30000, pollMs = 3000 } = {}) {
  const t0 = Date.now();
  wait = Math.max(20, Number(wait) || 170);
  if (!String(prompt || '').trim()) return { ok: false, reason: 'empty prompt' };
  // tests: show what would be sent, touch nothing (no port check, no lock, no Grok Bot)
  if (process.env.IMAGEBOT_DRY_RUN === '1') return { ok: false, reason: 'dry run', sent: withAttach(prompt) };
  const up = portCheck ? await portCheck() : await fetch(`http://127.0.0.1:${PORT}/json/version`,
    { signal: AbortSignal.timeout(2000) }).then(r => r.ok, () => false);
  if (!up) return { ok: false, reason: `Grok Bot is not reachable on its debug port ${PORT}; not restarting it` };
  if (!(await takeLock(lock, t0 + 1500))) return { ok: false, reason: 'busy: another ImageBot request is running' };
  try {
    grok = grok || await import(pathToFileURL(path.join(HERE, 'grok.mjs')).href);
    const dir = outDir || path.join(ROOT, runId());
    const text = res => (res?.messages || []).filter(m => m.kind === 'bot').map(m => m.text).join('\n').trim();
    const sent = withAttach(prompt);
    const files = seedFile && fs.existsSync(seedFile) ? [seedFile] : undefined;
    const r = await grok.exclusive(() => grok.sendMessage(sent, { bot: 'ImageBot', waitSeconds: wait, files }));
    const deadline = t0 + wait * 1000;
    let reply = text(r), last = reply, quietSince = Date.now();
    // The bridge calls a bot "done" whenever it pauses (e.g. after "Making it now." while Grok Imagine works), so keep
    // looking for the picture until it is there or the time is up; stop early only when ImageBot is idle and quiet.
    for (;;) {
      const imgs = await grok.replyImages({ bot: 'ImageBot' }).catch(() => []);
      if (imgs.length) {
        const saved = await grok.saveImages(dir, { bot: 'ImageBot' }).catch(e => ({ error: e }));
        if (Array.isArray(saved) && saved.length) {
          const fresh = text(await grok.waitForReply(r.afterIndex, 1500).catch(() => null)) || reply;
          return { ok: true, path: saved[0].file, files: saved, reply: fresh.slice(0, 2000), sent };
        }
      }
      if (Date.now() >= deadline) break;
      await sleep(pollMs);
      reply = text(await grok.waitForReply(r.afterIndex, 1500).catch(() => null)) || reply;
      let st = {};
      try { st = await grok.fullStatus(); } catch {}
      if (reply !== last || st.working || st.pending_approval) { last = reply; quietSince = Date.now(); }
      else if (Date.now() - quietSince > quietMs) break;
    }
    return { ok: false, reply: reply.slice(0, 2000), sent,
             reason: Date.now() >= deadline ? `no picture within ${wait} s` : reply ? 'the reply has no picture' : 'empty reply' };
  } catch (e) {
    return { ok: false, reason: `bridge: ${String(e?.message || e).slice(0, 300)}` };
  } finally {
    dropOwnLock(lock);
  }
}

/**
 * Up to BATCH_MAX pictures from ONE ImageBot message -> {ok, scenes: {n: path}, missing, reply, sent, reason}. Never throws.
 * Same lock, port check and attach rule as run(); the lock is held for the whole batch.
 */
export async function runBatch({ prompt, scenes, wait = null, outDir = null, grok = null, portCheck = null,
                                 lock = LOCK, quietMs = 45000, pollMs = 3000 } = {}) {
  const t0 = Date.now();
  scenes = (scenes || []).map(Number).filter(n => Number.isFinite(n)).slice(0, BATCH_MAX);
  if (!scenes.length) return { ok: false, scenes: {}, missing: [], reason: 'no scenes' };
  if (!String(prompt || '').trim()) return { ok: false, scenes: {}, missing: scenes, reason: 'empty prompt' };
  wait = Math.max(20, Number(wait) || batchWait(scenes.length));
  const sent = String(prompt).includes(ATTACH_EVERY) ? String(prompt).trim() : `${String(prompt).trim()}\n\n${ATTACH_EVERY}`;
  if (process.env.IMAGEBOT_DRY_RUN === '1') return { ok: false, scenes: {}, missing: scenes, reason: 'dry run', sent, wait };
  const up = portCheck ? await portCheck() : await fetch(`http://127.0.0.1:${PORT}/json/version`,
    { signal: AbortSignal.timeout(2000) }).then(r => r.ok, () => false);
  if (!up) return { ok: false, scenes: {}, missing: scenes, reason: `Grok Bot is not reachable on its debug port ${PORT}; not restarting it` };
  if (!(await takeLock(lock, t0 + 1500))) return { ok: false, scenes: {}, missing: scenes, reason: 'busy: another ImageBot request is running' };
  try {
    grok = grok || await import(pathToFileURL(path.join(HERE, 'grok.mjs')).href);
    const dir = outDir || path.join(ROOT, runId());
    const text = res => (res?.messages || []).filter(m => m.kind === 'bot').map(m => m.text).join('\n').trim();
    const r = await grok.exclusive(() => grok.sendMessage(sent, { bot: 'ImageBot', waitSeconds: Math.min(wait, 120) }));
    const deadline = t0 + wait * 1000;
    let reply = text(r), last = reply, quietSince = Date.now(), imgs = [];
    for (;;) {   // until every picture is there, the time is up, or ImageBot is idle and quiet
      imgs = await grok.replyImages({ bot: 'ImageBot' }).catch(() => imgs);
      if (imgs.length >= scenes.length || Date.now() >= deadline) break;
      await sleep(pollMs);
      reply = text(await grok.waitForReply(r.afterIndex, 1500).catch(() => null)) || reply;
      let st = {};
      try { st = await grok.fullStatus(); } catch {}
      if (reply !== last || st.working || st.pending_approval) { last = reply; quietSince = Date.now(); }
      else if (Date.now() - quietSince > quietMs) break;
    }
    const saved = imgs.length ? await grok.saveImages(dir, { bot: 'ImageBot' }).catch(() => []) : [];
    const out = {};
    (Array.isArray(saved) ? saved : []).slice(0, scenes.length).forEach((f, i) => {
      const dest = path.join(dir, `scene_${String(scenes[i]).padStart(2, '0')}${path.extname(f.file)}`);
      try { fs.renameSync(f.file, dest); out[scenes[i]] = dest; } catch { out[scenes[i]] = f.file; }
    });
    const missing = scenes.filter(n => !out[n]);
    return { ok: Object.keys(out).length > 0, scenes: out, missing, reply: reply.slice(0, 2000), sent,
             reason: missing.length ? `${Object.keys(out).length} of ${scenes.length} picture(s)` +
               (Date.now() >= deadline ? ` within ${wait} s` : '') : '' };
  } catch (e) {
    return { ok: false, scenes: {}, missing: scenes, reason: `bridge: ${String(e?.message || e).slice(0, 300)}` };
  } finally {
    dropOwnLock(lock);
  }
}

/** Remove the lock only when this process holds it (never another app's). */
function dropOwnLock(lock = LOCK) {
  try { if (fs.readFileSync(lock, 'utf8').trim() === String(process.pid)) fs.rmSync(lock, { force: true }); } catch {}
}

function arg(name, dflt = null) {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 && i + 1 < process.argv.length ? process.argv[i + 1] : dflt;
}

/** The CLI: argv -> run() -> one JSON line. Exported so a project's wrapper can be the same program. */
export async function cli() {
  const t0 = Date.now();
  const print = obj => {
    const s = Math.round((Date.now() - t0) / 100) / 10;
    // written synchronously: exiting with the bridge's socket open can trip a libuv assertion after this line
    fs.writeSync(1, JSON.stringify({ ok: false, path: '', reply: '', reason: '', ...obj, seconds: s, secs: s }) + '\n');
    process.exit(0);
  };
  const bf = arg('batch-file');
  if (bf) {
    if (!fs.existsSync(bf)) return print({ reason: 'no --batch-file' });
    const b = JSON.parse(fs.readFileSync(bf, 'utf8').replace(/^\uFEFF/, ''));
    const k = Math.min(BATCH_MAX, (b.scenes || []).length);
    const bw = Math.max(20, Number(arg('wait', 0)) || batchWait(k));
    setTimeout(() => { dropOwnLock(); print({ reason: `timeout after ${bw + 10} s`, scenes: {}, missing: b.scenes || [] }); },
               (bw + 10) * 1000).unref();
    return print(await runBatch({ prompt: b.prompt, scenes: b.scenes, wait: bw, outDir: arg('out-dir') }));
  }
  const wait = Math.max(20, Number(arg('wait', 170)) || 170);
  setTimeout(() => { dropOwnLock(); print({ reason: `timeout after ${wait + 10} s` }); },
             (wait + 10) * 1000).unref();
  const pf = arg('prompt-file');
  if (!pf || !fs.existsSync(pf)) return print({ reason: 'no --prompt-file' });
  const prompt = fs.readFileSync(pf, 'utf8').replace(/^\uFEFF/, '');
  print(await run({ prompt, wait, seedFile: arg('file'), outDir: arg('out-dir') }));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  cli().catch(e => { fs.writeSync(1, JSON.stringify({ ok: false, reason: `crashed: ${String(e?.message || e).slice(0, 300)}` }) + '\n'); process.exit(1); });
}
