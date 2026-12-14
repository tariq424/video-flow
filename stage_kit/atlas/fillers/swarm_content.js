  // ---------------------------------------------------------------- content: FILLED IN for one beat (atlas_beats.py)
  // Generic shapes for the Particle Swarm style (owner, 2026-11-30): STORY 'burst' (a mass heats, strains and bursts:
  // an explosion, an eruption, a rupture) or 'grow' (a small patch spreads, multiplies and covers the frame: algae,
  // a colony, a spill, a crowd). The beads are the stuff itself; the four captions come from the narration.
  const C = window.SWARM_CONTENT || {};
  const STORY = C.story === 'grow' ? 'grow' : 'burst';
  const DURATION = 10;
  const WALL = C.wall || '#2a5a63';
  const SHARE = { main: 0.95, minor: 0.05 };
  const T = STORY === 'grow' ? { heat: 2.3, press: 4.7, pop: 7.0 } : { heat: 1.9, press: 4.5, pop: 6.8 };
  const MAIN = C.main || ['#9fd36a', '#4f9a3a', '#2e6b2a'];      // light, mid, dark
  const HOT = C.hot || ['#f6b040', '#ee7410', '#e2340a'];
  const MINOR = C.minor || ['#7cc4ff', '#1d7fe6', '#1463c8'];
  const CX = 480, CY = 262;

  const ramp = (ctx, y0, y1, colors) => { const g = ctx.createLinearGradient(0, y0, 0, y1); colors.forEach((c, i) => g.addColorStop(i / (colors.length - 1), c)); return g; };
  // a soft, irregular blob: radius r, its own wobble from seed k
  const blobPath = (ctx, x, y, r, k = 0, sx = 1, sy = 1) => {
    ctx.beginPath();
    for (let i = 0; i <= 90; i++) { const a = i / 90 * Math.PI * 2, w = 1 + 0.08 * Math.sin(3 * a + k * 2.1) + 0.05 * Math.sin(5 * a + k * 3.7); ctx.lineTo(x + r * w * Math.cos(a) * sx, y + r * w * Math.sin(a) * sy); }
    ctx.closePath();
  };
  const blob = (x, y, r, colors, k = 0, sx = 1, sy = 1) => (ctx) => { blobPath(ctx, x, y, r, k, sx, sy); ctx.fillStyle = ramp(ctx, y - r, y + r, colors); ctx.fill(); };
  const many = (list, colors) => (ctx) => list.forEach(([x, y, r], k) => {   // patches drawn back to front, each keeps its own edge
    ctx.globalCompositeOperation = 'destination-out'; blobPath(ctx, x, y, r + 3, k); ctx.fill();
    ctx.globalCompositeOperation = 'source-over'; blob(x, y, r, colors, k)(ctx);
  });
  const glowUp = (lo, hi) => (x, y) => lo + (hi - lo) * Math.min(1, Math.max(0, (y - 60) / 400));

  // burst: the pieces fly out to a ring of fragments around where the mass was
  const FRAG = []; { const r = K.rng(31); for (let i = 0; i < 26; i++) { const a = i / 26 * Math.PI * 2 + r.range(-0.12, 0.12), d = r.range(150, 330); FRAG.push([CX + Math.cos(a) * d * 1.35, CY + Math.sin(a) * d * 0.8, r.range(16, 34)]); } }
  // grow: one patch, then a few, then a field that covers the frame
  const SEED = [[CX, CY + 20, 62]];
  const FEW = [[CX, CY + 20, 70], [CX - 160, CY + 70, 48], [CX + 150, CY - 30, 52], [CX - 60, CY - 110, 40], [CX + 70, CY + 120, 44]];
  const FIELD = []; { const r = K.rng(17); for (let gy = 0; gy < 5; gy++) for (let gx = 0; gx < 9; gx++) FIELD.push([70 + gx * 102 + r.range(-26, 26), 70 + gy * 100 + r.range(-24, 24), r.range(56, 74)]); }
  const dots = (n, seed, spread) => { const r = K.rng(seed), out = []; for (let i = 0; i < n; i++) out.push([CX + r.range(-spread, spread) * 1.5, CY + r.range(-spread, spread) * 0.8, r.range(7, 12)]); return out; };

  const TARGETS = STORY === 'burst' ? [
    { id: 'cloud', cloud: { at: [2.5, 0.8, 4.5], size: [5.5, 3.0, 3.5] } },
    { id: 'whole', swell: 1, parts: {
      main: { puff: 0.62, draw: blob(CX, CY, 205, MAIN, 1, 1.05, 1) },
      minor: { puff: 0.6, restless: 0.012, draw: blob(CX + 10, CY + 10, 48, MINOR, 2) } } },
    { id: 'hot', swell: 1, parts: {
      main: { puff: 0.62, glow: glowUp(0.0, 0.8), draw: blob(CX, CY, 205, [MAIN[0], HOT[1], HOT[2]], 1, 1.05, 1) },
      minor: { puff: 0, float: 0.4, restless: 0.06, draw: blob(CX, CY, 150, ['#f2f8ff', '#f2f8ff'], 3) } } },
    { id: 'strained', swell: 1, parts: {
      main: { puff: 0.62, glow: glowUp(0.4, 1), draw: blob(CX, CY, 205, HOT, 1, 1.05, 1) },
      minor: { puff: 0, float: 0.3, restless: 0.05, draw: blob(CX, CY, 175, ['#f2f8ff', '#f2f8ff'], 3) } } },
    { id: 'burst', parts: {
      main: { puff: 0.5, glow: 0.35, draw: many(FRAG, HOT) },
      minor: { cloud: { at: [0.8, 8.5, 1.0], size: [3.0, 0.9, 0.8] } } } },
  ] : [
    { id: 'cloud', cloud: { at: [2.5, 0.8, 4.5], size: [5.5, 3.0, 3.5] } },
    { id: 'seed', parts: {
      main: { puff: 0.7, draw: many(SEED, MAIN) },
      minor: { puff: 0.5, restless: 0.03, draw: many(dots(14, 5, 230), MINOR) } } },
    { id: 'few', parts: {
      main: { puff: 0.66, draw: many(FEW, MAIN) },
      minor: { puff: 0.5, restless: 0.03, draw: many(dots(10, 6, 260), MINOR) } } },
    { id: 'field', parts: {
      main: { puff: 0.5, body: 0.42, draw: many(FIELD, MAIN) },
      minor: { cloud: { at: [0.8, 8.5, 1.0], size: [3.0, 0.9, 0.8] } } } },
  ];

  const FLIGHTS = STORY === 'burst' ? [
    { to: 'whole', t0: -1.45, dur: 1.2, spread: 0.6, waves: 3, wave: [-1, 0.3, 0], push: 1.2, flow: 1.4, lift: 5, swirl: 0.5, late: 0.5 },
    { to: 'hot', t0: T.heat, dur: 0.9, spread: 1.1, waves: 1, wave: [0, 1, 0], push: 0, flow: 0.25, lift: 0, swirl: 0, scatter: 0.6, late: 0 },
    { to: 'strained', t0: T.press, dur: 0.9, spread: 0.7, waves: 1, wave: [0, 1, 0], push: 0, flow: 0.15, lift: 0, swirl: 0, scatter: 0.5, late: 0 },
    { to: 'burst', t0: T.pop, dur: 1.05, spread: 0.14, waves: 1, wave: [0, 0, 1], push: 0.9, flow: 0.45, lift: 2, swirl: 0.2, late: 0.4 },
  ] : [
    { to: 'seed', t0: -1.45, dur: 1.2, spread: 0.6, waves: 3, wave: [-1, 0.3, 0], push: 1.2, flow: 1.4, lift: 5, swirl: 0.5, late: 0.5 },
    { to: 'few', t0: T.heat, dur: 1.1, spread: 0.9, waves: 1, wave: [0, 0, 1], push: 0.35, flow: 0.5, lift: 1, swirl: 0.1, late: 0.3 },
    { to: 'field', t0: T.press, dur: 1.3, spread: 1.4, waves: 2, wave: [0, 0, 1], push: 0.4, flow: 0.6, lift: 1, swirl: 0.1, late: 0.5 },
  ];

  const DIALS = STORY === 'burst' ? {
    swell: (t) => { const u = K.seg(t, T.press, T.pop); return 0.075 * Math.pow(u, 1.4) + 0.011 * u * u * Math.sin(t * 2 * Math.PI * 9) + 0.05 * K.seg(t, T.pop - 0.22, T.pop, K.ease.in); },
    shake: (t) => K.seg(t, T.heat - 0.3, T.heat + 0.8) * (1 + 1.3 * K.seg(t, T.press, T.pop)),
    heat: (t) => K.seg(t, T.heat - 0.4, T.heat + 1.2, K.ease.inOut) * (1 + 0.5 * K.seg(t, T.press, T.pop)) * (1 - 0.8 * K.seg(t, T.pop, T.pop + 1.6, K.ease.out)),
  } : {
    swell: (t) => 0.012 * Math.sin(t * 2 * Math.PI * 0.6),       // a slow breath: it is alive
    shake: (t) => 0.25,
    heat: (t) => 0,
  };

  const CAP = Array.isArray(C.captions) ? C.captions : [];
  const CAPTIONS = [
    { t0: 0.25, t1: T.heat - 0.05, text: CAP[0] || '' },
    { t0: T.heat + 0.2, t1: T.press - 0.05, text: CAP[1] || '' },
    { t0: T.press + 0.2, t1: T.pop - 0.1, text: CAP[2] || '' },
    { t0: T.pop + 0.8, t1: 99, text: CAP[3] || '' },
  ].filter((c) => c.text);

