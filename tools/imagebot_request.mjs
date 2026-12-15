// One picture from ImageBot (a bot in the Grok Bot desktop app) for the factory's "imagebot" rung.
// The work is done by the grok-bridge's imagebot_request.mjs, THE shared implementation that Video Studio's rung uses
// too (one lock, one way of pulling the picture out of the chat); this file only runs it.
//
//   node imagebot_request.mjs --prompt-file <utf-8 text file> [--wait 170] [--file <seed>] [--out-dir <folder>]
//   -> prints ONE line of JSON: {ok, path, files, reply, sent, reason, seconds, secs}
//
// Unattended (owner, 2026-12-15): ImageBot attaches the picture to its reply and the bridge saves it to
// F:\ImageBot\<run-id>\ (G:\ImageBot when F: is missing), so no "Allow once" click is needed. The prompt travels only
// in a UTF-8 file, never on the command line.
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const BRIDGE = process.env.GROK_BRIDGE_DIR || 'G:\\C_offload\\Users\\Tarri\\mcp\\grok-bridge';
const shared = path.join(BRIDGE, 'imagebot_request.mjs');

if (!fs.existsSync(shared)) {
  fs.writeSync(1, JSON.stringify({ ok: false, path: '', reply: '', reason: `grok-bridge not found: ${shared}` }) + '\n');
  process.exit(0);
}
const { cli } = await import(pathToFileURL(shared).href);
await cli();
