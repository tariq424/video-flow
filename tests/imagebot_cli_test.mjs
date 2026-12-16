// Tests for the factory's ImageBot CLI (tools/imagebot_request.mjs + tools/grok.mjs): node tests/imagebot_cli_test.mjs
//  1. run() with a mocked bridge: the attach line is sent, the picture saved, misses answered ok:false.
//  2. saveImages() against a MOCKED Grok Bot page: a headless Chromium on a spare debug port shows a fake transcript
//     (rows, an avatar, an icon, a small picture and a real reply picture); the real bridge code pulls the picture out.
//     Skipped when no Chromium is found (set CHROME to its path).
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { pathToFileURL, fileURLToPath } from 'node:url';

const TOOLS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'tools');

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'imagebot-test-'));
const sleep = ms => new Promise(r => setTimeout(r, ms));
let failed = 0;
async function test(name, fn) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (e) { failed++; console.log(`FAIL ${name}\n     ${e.stack || e}`); }
}

// a real 300x200 PNG (red), made without any image library
function png(w = 300, h = 200) {
  const zlib = await_zlib();
  const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = b => { let c = 0xffffffff; for (const x of b) c = crcTable[(c ^ x) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const o = y * (w * 3 + 1) + 1 + x * 3; raw[o] = 200 + ((x * 7 + y * 13) % 50); raw[o + 1] = (x * y) % 97; raw[o + 2] = (x ^ y) & 0xff; }
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}
let _z; function await_zlib() { return _z; }
_z = await import('node:zlib');

const ib = await import(pathToFileURL(path.join(TOOLS, 'imagebot_request.mjs')).href);

await test('withAttach adds the attach line once, prompt text unchanged', async () => {
  const p = `A pilot's view - "climb" & bank <left> | 50% throttle\nsecond line: it's 5 o'clock`;
  const s = ib.withAttach(p);
  assert.ok(s.startsWith(p));
  assert.ok(s.endsWith(ib.ATTACH_LINE));
  assert.equal(ib.withAttach(s), s);
});

function mockGrok({ images = 1, replyText = 'Here it is.' } = {}) {
  const calls = { sent: null, saved: null };
  return {
    calls,
    exclusive: fn => fn(),
    sendMessage: async (text, opts) => { calls.sent = { text, opts }; return { done: true, afterIndex: 10, messages: [{ kind: 'bot', text: replyText }] }; },
    replyImages: async () => Array.from({ length: images }, (_, k) => ({ row: 11, k, src: 'sand-media://image/x', width: 900, height: 506 })),
    saveImages: async dir => {
      fs.mkdirSync(dir, { recursive: true });
      const f = path.join(dir, 'image-11-1.png'); fs.writeFileSync(f, png());
      calls.saved = dir; return [{ file: f, bytes: fs.statSync(f).size, width: 300, height: 200 }];
    },
    waitForReply: async () => ({ done: true, messages: [{ kind: 'bot', text: replyText }] }),
    fullStatus: async () => ({ working: false }),
  };
}

await test('run(): sends prompt + attach line to ImageBot, saves the picture, returns its path', async () => {
  const g = mockGrok();
  const prompt = `Wing - "smoke" test, it's 1903\n& | < >`;
  const r = await ib.run({ prompt, grok: g, portCheck: async () => true, outDir: path.join(TMP, 'run1'), lock: path.join(TMP, 'l1.lock') });
  assert.equal(r.ok, true, JSON.stringify(r));
  assert.equal(g.calls.sent.opts.bot, 'ImageBot');
  assert.equal(g.calls.sent.text, `${prompt}\n\n${ib.ATTACH_LINE}`);
  assert.ok(fs.existsSync(r.path) && r.path.startsWith(path.join(TMP, 'run1')));
  assert.ok(!fs.existsSync(path.join(TMP, 'l1.lock')), 'lock released');
});

await test('run(): a reply with no picture -> ok:false (the rung climbs)', async () => {
  const r = await ib.run({ prompt: 'x', grok: mockGrok({ images: 0 }), portCheck: async () => true, outDir: path.join(TMP, 'run2'),
                          lock: path.join(TMP, 'l2.lock'), wait: 20, quietMs: 50, pollMs: 10 });
  assert.equal(r.ok, false); assert.match(r.reason, /no picture/);
});

await test('run(): closed debug port -> ok:false at once, never restarts Grok Bot', async () => {
  const g = mockGrok(); let touched = false; g.sendMessage = async () => { touched = true; };
  const r = await ib.run({ prompt: 'x', grok: g, portCheck: async () => false, lock: path.join(TMP, 'l3.lock') });
  assert.equal(r.ok, false); assert.match(r.reason, /debug port/); assert.equal(touched, false);
});

await test('run(): another app holds the lock -> busy at once; its lock is left alone', async () => {
  const lock = path.join(TMP, 'l4.lock'); fs.writeFileSync(lock, '424242');
  const t = Date.now();
  const r = await ib.run({ prompt: 'x', grok: mockGrok(), portCheck: async () => true, lock });
  assert.equal(r.ok, false); assert.match(r.reason, /busy/); assert.ok(Date.now() - t < 4000);
  assert.equal(fs.readFileSync(lock, 'utf8'), '424242');
});

// ---- 2. the real saveImages() against a mocked Grok Bot page ----
const CHROME = process.env.CHROME || [
  path.join(process.env.LOCALAPPDATA || '', 'ms-playwright'),
].flatMap(d => { try { return fs.readdirSync(d).filter(x => x.startsWith('chromium-')).map(x => path.join(d, x, 'chrome-win64', 'chrome.exe')); } catch { return []; } })
 .find(p => fs.existsSync(p));

if (!CHROME) console.log('skip saveImages() on a mocked page: no Chromium (set CHROME)');
else await test('saveImages(): pulls only the reply picture (>= 256 px, not avatar/icon/older rows) from a mocked page', async () => {
  const site = path.join(TMP, 'site', 'renderer'); fs.mkdirSync(site, { recursive: true });
  const pic = png(300, 200), small = png(64, 64);
  const data = b => 'data:image/png;base64,' + b.toString('base64');
  fs.writeFileSync(path.join(site, 'index.html'), `<!doctype html><html><body>
    <div class="sand-agent-item" aria-label="ImageBot"></div>
    <div class="sand-chat-header__name">ImageBot</div>
    <div class="sand-virtual-transcript" style="height:600px;overflow:auto">
      <div class="sand-transcript-row" data-index="1" data-row-key="t1" data-role="assistant"><div class="sand-message-prose">old reply</div>
        <button><img class="sand-attachment__image" src="${data(pic)}"></button></div>
      <div class="sand-transcript-row" data-index="2" data-row-key="nonce:u" data-role="user"><div class="sand-message-prose">make a picture</div></div>
      <div class="sand-transcript-row" data-index="3" data-row-key="t3" data-role="assistant">
        <img class="sand-avatar" src="${data(pic)}"><span class="sand-icon"><img src="${data(pic)}"></span>
        <div class="sand-message-prose">Here it is.</div><img src="${data(small)}">
        <button aria-label="Open image full screen"><img class="sand-attachment__image" alt="red" src="${data(pic)}"></button></div>
    </div></body></html>`);
  const port = 9555 + Math.floor(Math.random() * 300);
  const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, '--remote-debugging-address=127.0.0.1',
    `--user-data-dir=${path.join(TMP, 'profile')}`, '--no-first-run', pathToFileURL(path.join(site, 'index.html')).href], { stdio: 'ignore' });
  try {
    for (let i = 0; i < 60; i++) { try { if ((await fetch(`http://127.0.0.1:${port}/json/version`)).ok) break; } catch {} await sleep(250); }
    await sleep(1500);
    process.env.GROK_CDP_PORT = String(port);
    const grok = await import(pathToFileURL(path.join(TOOLS, 'grok.mjs')).href + `?port=${port}`);
    const imgs = await grok.replyImages();
    assert.equal(imgs.length, 1, JSON.stringify(imgs));
    const out = path.join(TMP, 'saved');
    const files = await grok.saveImages(out);
    assert.equal(files.length, 1, JSON.stringify(files));
    assert.match(files[0].file, /image-3-1\.png$/);
    assert.deepEqual(fs.readFileSync(files[0].file), pic, 'saved bytes are the picture itself');
    assert.equal(files[0].width, 300); assert.equal(files[0].height, 200);
    const again = await grok.saveImages(out);
    assert.match(again[0].file, /image-3-1-2\.png$/, 'a second save never overwrites');
  } finally { chrome.kill(); }
});

try { fs.rmSync(TMP, { recursive: true, force: true, maxRetries: 5 }); } catch {}
console.log(failed ? `${failed} FAILED` : 'all passed');
process.exit(failed ? 1 : 0);
