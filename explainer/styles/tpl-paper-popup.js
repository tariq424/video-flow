/* tpl-paper-popup - the Paper Pop-Up look, filled from data (window.SCENE_DATA), for the Video Factory.
 *
 * SCENE_DATA = {
 *   duration: 12.5,                         // seconds (the scene's narration length)
 *   kicker: "HOW BLENDER MCP WORKS",       // small line above every caption (optional)
 *   steps: [                                // 1-3 spreads, shown one after another
 *     { title: "You ask", line: "Plain words, typed to Claude",
 *       pieces: [ {kind: "screen", label: "Claude"}, {kind: "person", label: "You"} ],   // 1-3
 *       link: true, packet: "code" }       // optional: a bridge between the two front pieces, packets crossing it
 *   ]
 * }
 * kinds: building screen document box person tree gear coin cloud sign cup chart (anything else -> sign)
 */
(function () {
  window.STYLES = window.STYLES || {};
  const SD = window.SCENE_DATA || {};
  const clampStr = (s, n) => String(s || '').trim().slice(0, n);
  const STEPS = (Array.isArray(SD.steps) && SD.steps.length ? SD.steps : [{ title: 'Your title', line: '', pieces: [{ kind: 'sign', label: 'Hello' }] }])
    .slice(0, 3).map((s) => ({ title: clampStr(s.title, 28) || ' ', line: clampStr(s.line, 46),
      pieces: (Array.isArray(s.pieces) ? s.pieces : []).slice(0, 3).map((p) => ({ kind: String(p.kind || 'sign').toLowerCase(), label: clampStr(p.label, 14) })),
      link: !!s.link, packet: clampStr(s.packet, 10) }));
  STEPS.forEach((s) => { if (!s.pieces.length) s.pieces.push({ kind: 'sign', label: s.title.slice(0, 14) }); });
  const N = STEPS.length;
  const D = Math.max(4, Math.min(60, Number(SD.duration) || 10));
  const KICKER = clampStr(SD.kicker, 34).toUpperCase();

  // timeline scaled to the duration
  const TD = Math.min(1.3, 0.16 * D / Math.max(1, N - 1) + 0.4);
  const OPEN = [0.1, 0.1 + Math.min(0.9, 0.12 * D)];
  const TURNS = []; for (let i = 0; i < N - 1; i++) { const b = D * (i + 1) / N - TD / 2; TURNS.push([b, b + TD]); }

  const PAL = { paper: '#f2e8d3', ink: '#2b2622', red: '#c23b2c', cloth: '#5d2626' };
  const COLORS = ['#cc7a5a', '#2f5d8f', '#5f8f3a', '#e0a33a', '#7b5ea7', '#2f6f73', '#c94f6d'];
  const SERIF = '"Fraunces", "Georgia", serif';

  window.STYLES['tpl-paper-popup'] = {
    name: 'Paper Pop-Up (template)', duration: D, fps: 30, samples: 32, shutter: 0.5,
    fonts: [`900 120px ${SERIF}`, `800 60px ${SERIF}`, `600 60px ${SERIF}`],
    finish: { exposure: 1.05, vignette: 0.55, grain: 0.03, contrast: 1.06, sat: 0.95, lift: [0.025, 0.015, 0.005], gain: [1.04, 1.0, 0.93] },

    build(S) {
      const T = S.THREE, K = S.K, scene = S.scene;
      const PW = 1.0, PD = 1.3, Y0 = 0.062;
      scene.background = new T.Color('#0c0907'); scene.fog = new T.Fog('#0c0907', 3.2, 7.5);

      // ------------------------------------------------ table + book body
      const wood = K.canvas(1024, 1024, (g, w, h) => {
        const r = K.rng(7), grd = g.createLinearGradient(0, 0, w, 0); grd.addColorStop(0, '#5a3a22'); grd.addColorStop(1, '#4a2f1c'); g.fillStyle = grd; g.fillRect(0, 0, w, h);
        for (let i = 0; i < 260; i++) { const y = r() * h, a = 0.04 + r() * 0.1; g.strokeStyle = r() < 0.6 ? `rgba(30,16,8,${a})` : `rgba(150,100,60,${a})`; g.lineWidth = 0.5 + r() * 2.5;
          g.beginPath(); for (let x = 0; x <= w; x += 16) g.lineTo(x, y + Math.sin(x * 0.006 + i) * 8 + Math.sin(x * 0.02 + i * 3) * 2); g.stroke(); }
      });
      wood.wrapS = wood.wrapT = T.RepeatWrapping; wood.repeat.set(2.5, 2.5);
      const table = new T.Mesh(new T.PlaneGeometry(12, 12), new T.MeshStandardMaterial({ map: wood, roughness: 0.55 })); table.rotation.x = -Math.PI / 2; table.receiveShadow = true; scene.add(table);
      const cloth = new T.MeshStandardMaterial({ color: PAL.cloth, roughness: 0.9 }), block = new T.MeshStandardMaterial({ color: '#e8dcc2', roughness: 0.95 });
      for (const s of [-1, 1]) {
        const cover = new T.Mesh(new T.BoxGeometry(PW + 0.05, 0.014, PD + 0.07), cloth); cover.position.set(s * (PW + 0.05) / 2, 0.007, 0); cover.castShadow = cover.receiveShadow = true; scene.add(cover);
        const pages = new T.Mesh(new T.BoxGeometry(PW - 0.01, Y0 - 0.016, PD), block); pages.position.set(s * (PW / 2 + 0.005), 0.014 + (Y0 - 0.016) / 2, 0); pages.castShadow = pages.receiveShadow = true; scene.add(pages);
      }

      // ------------------------------------------------ page prints
      const PX = 1024, PY = Math.round(1024 * PD / PW);
      const paper = (g, w, h, spineRight, seed) => {
        g.fillStyle = PAL.paper; g.fillRect(0, 0, w, h);
        const r = K.rng(seed); for (let i = 0; i < 1600; i++) { g.fillStyle = r() < 0.5 ? 'rgba(120,90,50,0.05)' : 'rgba(255,255,255,0.08)'; g.fillRect(r() * w, r() * h, 1 + r() * 2, 1 + r() * 2); }
        const gr = g.createLinearGradient(spineRight ? w : 0, 0, spineRight ? w - 160 : 160, 0); gr.addColorStop(0, 'rgba(70,45,20,0.35)'); gr.addColorStop(1, 'rgba(70,45,20,0)'); g.fillStyle = gr; g.fillRect(0, 0, w, h);
      };
      const fitFont = (g, text, weight, size, maxW) => { let s = size; g.font = `${weight} ${s}px ${SERIF}`; while (s > 20 && g.measureText(text).width > maxW) { s -= 4; g.font = `${weight} ${s}px ${SERIF}`; } return s; };
      const twoLines = (t) => { const w = t.split(/\s+/); if (w.length < 2 || t.length < 11) return [t]; let best = 1, diff = 1e9;
        for (let i = 1; i < w.length; i++) { const d = Math.abs(w.slice(0, i).join(' ').length - w.slice(i).join(' ').length); if (d < diff) { diff = d; best = i; } } return [w.slice(0, best).join(' '), w.slice(best).join(' ')]; };
      const caption = (g, w, h, i) => {
        const sp = STEPS[i], x = 150;
        if (KICKER) { g.fillStyle = PAL.red; fitFont(g, KICKER, 800, 50, w - x - 60); g.fillText(KICKER, x, h * 0.40); }
        g.fillStyle = PAL.ink; g.font = `900 300px ${SERIF}`; g.fillText(String(i + 1), x - 10, h * 0.64);
        const lines = twoLines(sp.title), tx = x + 215, maxW = w - tx - 50;
        const sz = Math.min(...lines.map((l) => fitFont(g, l, 900, 120, maxW)));
        g.font = `900 ${sz}px ${SERIF}`;
        if (lines.length === 1) g.fillText(lines[0], tx, h * 0.6); else { g.fillText(lines[0], tx, h * 0.54); g.fillText(lines[1], tx, h * 0.54 + sz * 0.95); }
        if (sp.line) { g.fillStyle = '#3f352d'; fitFont(g, sp.line, 600, 60, w - x - 60); g.fillText(sp.line, x, h * 0.75); }
        g.strokeStyle = PAL.red; g.lineWidth = 8; g.beginPath(); g.moveTo(x, h * 0.79); g.lineTo(x + 220, h * 0.79); g.stroke();
      };
      const BGS = [
        (g, w, h) => { g.fillStyle = '#d9b98c'; g.fillRect(30, h * 0.05, w - 60, h * 0.9); g.strokeStyle = 'rgba(120,80,40,0.25)'; g.lineWidth = 4; for (let i = 0; i < 14; i++) { g.beginPath(); g.moveTo(30, h * (0.08 + i * 0.065)); g.lineTo(w - 30, h * (0.08 + i * 0.065) + 6); g.stroke(); } },
        (g, w, h) => { g.fillStyle = '#9ccbd6'; g.fillRect(0, h * 0.06, w, h * 0.3); g.fillStyle = '#b9d38f'; g.fillRect(0, h * 0.36, w, h * 0.59); },
        (g, w, h) => { g.fillStyle = '#d7d9dc'; g.fillRect(30, h * 0.05, w - 60, h * 0.9); g.strokeStyle = 'rgba(60,70,80,0.25)'; g.lineWidth = 3;
          for (let i = 0; i <= 12; i++) { const x = 30 + i * (w - 60) / 12; g.beginPath(); g.moveTo(x, h * 0.05); g.lineTo(x, h * 0.95); g.stroke(); }
          for (let j = 0; j <= 14; j++) { const y = h * 0.05 + j * h * 0.9 / 14; g.beginPath(); g.moveTo(30, y); g.lineTo(w - 30, y); g.stroke(); } },
      ];
      const leftDraw = (i) => (g, w, h) => { paper(g, w, h, true, 11 + i); caption(g, w, h, i); };
      const rightDraw = (i) => (g, w, h) => { paper(g, w, h, false, 21 + i); BGS[i % BGS.length](g, w, h); };
      const mirror = (draw) => (g, w, h) => { g.translate(w, 0); g.scale(-1, 1); draw(g, w, h); };
      const pageMat = (draw, side) => new T.MeshStandardMaterial({ map: K.canvas(PX, PY, draw), roughness: 0.92, side, shadowSide: T.DoubleSide });
      const flatPage = (draw, x) => { const m = new T.Mesh(new T.PlaneGeometry(PW, PD), pageMat(draw, T.FrontSide)); m.rotation.x = -Math.PI / 2; m.position.set(x, Y0, 0); m.receiveShadow = true; scene.add(m); };
      flatPage(leftDraw(0), -PW / 2);
      flatPage(rightDraw(N - 1), PW / 2);

      // ------------------------------------------------ turning leaves (N-1 of them)
      const SEG = 40, NL = N - 1, E = 0.0028;
      const leaves = [];
      for (let i = 0; i < NL; i++) {
        const geo = new T.PlaneGeometry(PW, PD, SEG, 1); geo.rotateX(-Math.PI / 2); geo.translate(PW / 2, 0, 0);
        const u = []; const p = geo.attributes.position; for (let v = 0; v < p.count; v++) u.push(p.getX(v) / PW);
        const front = new T.Mesh(geo, pageMat(rightDraw(i), T.FrontSide)), back = new T.Mesh(geo, pageMat(mirror(leftDraw(i + 1)), T.BackSide));
        front.castShadow = true; front.receiveShadow = back.receiveShadow = true;
        const holder = new T.Group(); holder.add(front, back); scene.add(holder);
        const pivot = new T.Group(); scene.add(pivot);
        const fg = new T.Group(); pivot.add(fg); const bg = new T.Group(); bg.rotation.z = Math.PI; pivot.add(bg);
        leaves.push({ geo, u, holder, pivot, fg, bg });
      }
      const baseL = new T.Group(); baseL.position.y = Y0; scene.add(baseL);
      const baseR = new T.Group(); baseR.position.y = Y0; scene.add(baseR);
      function setLeaf(L, i, p) {
        const th = Math.PI * p, beta = -0.85 * Math.sin(th), yoff = K.lerp((NL - i) * E, (i + 1) * E, p) + Math.sin(th) * 0.004;
        L.holder.position.y = Y0 + yoff;
        const pos = L.geo.attributes.position, xs = [0], ys = [0];
        for (let j = 1; j <= SEG; j++) { const a = th + beta * ((j - 0.5) / SEG); xs.push(xs[j - 1] + Math.cos(a) * PW / SEG); ys.push(ys[j - 1] + Math.sin(a) * PW / SEG); }
        for (let v = 0; v < pos.count; v++) { const j = Math.round(L.u[v] * SEG); pos.setX(v, xs[j]); pos.setY(v, ys[j]); }
        pos.needsUpdate = true; L.geo.computeVertexNormals(); L.geo.computeBoundingSphere();
        L.pivot.position.set(0, Y0 + yoff, 0); L.pivot.rotation.z = th + beta * 0.25;
      }
      const rightGroup = (i) => (i === N - 1 ? baseR : leaves[i].fg);

      // ------------------------------------------------ shapes + pieces
      const rrect = (x0, y0, x1, y1, r) => { const s = new T.Shape(); s.moveTo(x0 + r, y0); s.lineTo(x1 - r, y0); s.quadraticCurveTo(x1, y0, x1, y0 + r); s.lineTo(x1, y1 - r); s.quadraticCurveTo(x1, y1, x1 - r, y1); s.lineTo(x0 + r, y1); s.quadraticCurveTo(x0, y1, x0, y1 - r); s.lineTo(x0, y0 + r); s.quadraticCurveTo(x0, y0, x0 + r, y0); return s; };
      const poly = (pts) => { const s = new T.Shape(); pts.forEach(([x, y], i) => (i ? s.lineTo(x, y) : s.moveTo(x, y))); s.closePath(); return s; };
      const disc = (cx, cy, r) => { const s = new T.Shape(); s.absarc(cx, cy, r, 0, Math.PI * 2, false); return s; };
      const blob = (cx, cy, R, bumps, amp, seed, sy = 0.85) => { const r = K.rng(seed), ph = r() * 6, pts = []; for (let i = 0; i < 72; i++) { const a = (i / 72) * Math.PI * 2, rr = R * (1 + amp * Math.sin(a * bumps + ph)); pts.push([cx + Math.cos(a) * rr, cy + Math.sin(a) * rr * sy]); } return poly(pts); };
      const gearShape = (cx, cy, r, teeth) => { const pts = []; for (let i = 0; i < teeth * 4; i++) { const a = (i / (teeth * 4)) * Math.PI * 2, rr = (i % 4 < 2) ? r : r * 0.8; pts.push([cx + Math.cos(a) * rr, cy + Math.sin(a) * rr]); } return poly(pts); };
      const stalk = (h) => rrect(-0.008, 0, 0.008, h, 0.003);
      const label = (g, info, str, x, y, size, color, maxW, weight = 800) => {
        if (!str) return; g.save(); g.translate(x, y); g.scale(1 / info.px, -1 / info.px);
        let px = Math.round(size * info.px); g.font = `${weight} ${px}px ${SERIF}`;
        while (px > 8 && g.measureText(str).width > maxW * info.px) { px -= 2; g.font = `${weight} ${px}px ${SERIF}`; }
        g.fillStyle = color; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(str, 0, 0); g.restore();
      };
      const spinners = [];
      function piece(kind, lab, col) {
        const W = '#f6efdf';
        switch (kind) {
          case 'building': return K.card([rrect(-0.11, 0, 0.11, 0.4, 0.02), poly([[-0.12, 0.4], [0.12, 0.4], [0, 0.48]])], { color: col, print: (g, i) => {
            for (let r = 0; r < 4; r++) for (let c = 0; c < 2; c++) { g.fillStyle = W; g.fillRect(-0.07 + c * 0.08, 0.05 + r * 0.055, 0.06, 0.035); }
            g.fillStyle = 'rgba(0,0,0,0.25)'; g.fillRect(-0.11, 0.28, 0.22, 0.06); label(g, i, lab, 0, 0.31, 0.034, '#fff', 0.2); } });
          case 'screen': return K.card([rrect(-0.17, 0.08, 0.17, 0.32, 0.015), rrect(-0.015, 0.02, 0.015, 0.09, 0.004), rrect(-0.08, 0, 0.08, 0.025, 0.01)], { color: '#3d4650', print: (g, i) => {
            g.fillStyle = '#f4f1ea'; g.fillRect(-0.15, 0.1, 0.3, 0.2); g.fillStyle = col; g.fillRect(-0.15, 0.255, 0.3, 0.045); label(g, i, lab, 0, 0.278, 0.03, '#fff', 0.28);
            g.fillStyle = '#ddd5c6'; [0.13, 0.165, 0.2].forEach((y, k) => g.fillRect(-0.13, y, [0.24, 0.18, 0.21][k], 0.016)); } });
          case 'document': return K.card(poly([[-0.11, 0], [0.11, 0], [0.11, 0.25], [0.06, 0.3], [-0.11, 0.3]]), { color: W, print: (g, i) => {
            g.fillStyle = '#d9ceb8'; g.beginPath(); g.moveTo(0.06, 0.3); g.lineTo(0.06, 0.25); g.lineTo(0.11, 0.25); g.fill();
            label(g, i, lab, -0.0, 0.255, 0.03, col, 0.15); g.fillStyle = '#bdb3a0'; for (let k = 0; k < 5; k++) g.fillRect(-0.085, 0.05 + k * 0.035, [0.17, 0.14, 0.16, 0.12, 0.15][k], 0.012); } });
          case 'box': return K.card(rrect(-0.14, 0, 0.14, 0.2, 0.01), { color: '#c9a46a', print: (g, i) => {
            g.fillStyle = 'rgba(90,60,30,0.35)'; g.fillRect(-0.02, 0, 0.04, 0.2); g.fillStyle = W; g.fillRect(-0.11, 0.07, 0.22, 0.06); label(g, i, lab, 0, 0.1, 0.034, '#5a3d1e', 0.2); } });
          case 'person': return K.card([disc(0, 0.29, 0.05), poly([[-0.085, 0], [0.085, 0], [0.07, 0.2], [0.03, 0.235], [-0.03, 0.235], [-0.07, 0.2]])], { color: col, print: (g, i) => {
            g.fillStyle = '#e8c4a0'; g.beginPath(); g.arc(0, 0.29, 0.05, 0, 7); g.fill(); label(g, i, lab, 0, 0.1, 0.03, '#fff', 0.13); } });
          case 'tree': return K.card([blob(0, 0.28, 0.13, 6, 0.08, 9), rrect(-0.02, 0, 0.02, 0.16, 0.005)], { color: '#5f8f3a', print: (g, i) => {
            g.fillStyle = '#7a4a2a'; g.fillRect(-0.025, 0, 0.05, 0.16); label(g, i, lab, 0, 0.29, 0.034, '#fff', 0.2); } });
          case 'gear': { const c = K.card(stalk(0.2), { color: '#3d4650' });
            const gp = new T.Group(); gp.position.set(0, 0.2, 0.006); c.add(gp);
            const gc = K.card(gearShape(0, 0, 0.12, 10), { color: col, print: (g, i) => { g.fillStyle = W; g.beginPath(); g.arc(0, 0, 0.055, 0, 7); g.fill(); } }); gp.add(gc);
            const lb = K.card(disc(0, 0, 0.05), { color: W, depth: 0.003, print: (g, i) => label(g, i, lab, 0, 0, 0.022, '#2b2622', 0.085) }); lb.position.z = 0.006; c.add(lb); lb.position.y = 0.2; lb.position.z = 0.013;
            spinners.push(gp); c.userData.h = 0.32; return c; }
          case 'coin': return K.card([disc(0, 0.2, 0.11), stalk(0.1)], { color: '#e0b43a', print: (g, i) => {
            g.strokeStyle = '#b8892a'; g.lineWidth = 0.008; g.beginPath(); g.arc(0, 0.2, 0.09, 0, 7); g.stroke(); label(g, i, lab, 0, 0.2, 0.04, '#6b4a12', 0.15); } });
          case 'cloud': return K.card([blob(0, 0.24, 0.15, 5, 0.12, 31, 0.55), stalk(0.18)], { color: '#eef3f8', print: (g, i) => label(g, i, lab, 0, 0.24, 0.036, col, 0.22) });
          case 'cup': return K.card([poly([[-0.1, 0.02], [0.1, 0.02], [0.13, 0.2], [-0.13, 0.2]]), rrect(-0.16, 0, 0.16, 0.025, 0.012)], { color: W, print: (g, i) => {
            g.fillStyle = col; g.fillRect(-0.14, 0.09, 0.28, 0.05); label(g, i, lab, 0, 0.115, 0.028, '#fff', 0.24); } });
          case 'chart': return K.card([rrect(-0.15, 0, 0.15, 0.03, 0.005), rrect(-0.12, 0.03, -0.05, 0.13, 0.004), rrect(-0.035, 0.03, 0.035, 0.21, 0.004), rrect(0.05, 0.03, 0.12, 0.3, 0.004)], { color: col, print: (g, i) => {
            g.fillStyle = '#2b2622'; g.fillRect(-0.15, 0, 0.3, 0.03); label(g, i, lab, 0, 0.015, 0.022, '#fff', 0.28); } });
          default: return K.card([rrect(-0.16, 0.12, 0.16, 0.26, 0.015), stalk(0.13)], { color: col, print: (g, i) => label(g, i, lab, 0, 0.19, 0.05, '#fff', 0.28, 900) });
        }
      }

      const pieces = [], packets = [];
      function stand(parent, page, card, x, z, delay) {
        const pv = new T.Group(); pv.position.set(x, 0.0015, z); pv.add(card); parent.add(pv);
        pieces.push({ pv, page, delay, x, size: card.userData.h || 0.3 }); return card;
      }
      const LAYOUT = { 1: [[0.5, -0.15]], 2: [[0.27, -0.15], [0.74, -0.15]], 3: [[0.5, -0.45], [0.2, -0.02], [0.8, -0.02]] };
      const SCALE = { 1: 1.6, 2: 1.4, 3: 1.2 };
      STEPS.forEach((st, si) => {
        const grp = rightGroup(si), lay = LAYOUT[st.pieces.length];
        st.pieces.forEach((p, k) => { const c = piece(p.kind, p.label, COLORS[(si * 3 + k) % COLORS.length]); c.scale.setScalar(SCALE[st.pieces.length] * (st.pieces.length === 3 && k === 0 ? 1.25 : 1));
          c.userData.h = (c.userData.h || 0.3) * c.scale.x; stand(grp, 'R' + si, c, lay[k][0], lay[k][1], 0.08 + k * 0.12); });
        if (st.link && st.pieces.length >= 2) {
          const [a, b] = st.pieces.length === 3 ? [lay[1], lay[2]] : [lay[0], lay[1]];
          const span = b[0] - a[0] - 0.1, deck = 0.11, z = a[1] + 0.1;   // in front of the two pieces, low, so both stay visible
          const bridge = poly([[-span / 2, 0], [-span / 2 + 0.015, 0], [-span / 2 + 0.015, deck - 0.03], [span / 2 - 0.015, deck - 0.03],
            [span / 2 - 0.015, 0], [span / 2, 0], [span / 2, deck], [-span / 2, deck]]);
          stand(grp, 'R' + si, K.card(bridge,
            { color: '#9aa3ab', print: (g) => { g.strokeStyle = '#6f7880'; g.lineWidth = 0.006; for (let x = -span / 2; x < span / 2 - 0.02; x += 0.03) { g.beginPath(); g.moveTo(x, deck - 0.03); g.lineTo(x + 0.03, deck); g.stroke(); } } }),
            (a[0] + b[0]) / 2, z, 0.3);
          for (let k = 0; k < 2; k++) {
            const pk = K.card(rrect(-0.05, 0, 0.05, 0.05, 0.01), { color: '#fff8e8', depth: 0.004, print: (g, i) => label(g, i, st.packet || '•••', 0, 0.025, 0.024, '#2f5d8f', 0.09, 900) });
            pk.position.z = z + 0.012; grp.add(pk); packets.push({ pk, step: si, k, x0: a[0] + 0.07, x1: b[0] - 0.07, y: deck + 0.0015 });
          }
        }
      });

      // ------------------------------------------------ lights
      const key = new T.SpotLight('#ffc485', 62, 0, 0.62, 0.7, 2);
      key.position.set(-1.45, 2.7, 1.05); key.target.position.set(0.1, 0, -0.1); scene.add(key, key.target);
      key.castShadow = true; key.shadow.mapSize.set(2048, 2048); key.shadow.bias = -0.0003; key.shadow.normalBias = 0.015; key.shadow.camera.near = 0.8; key.shadow.camera.far = 7;
      S.softLight(key, 0.28);
      scene.add(new T.HemisphereLight('#ffe0bf', '#24160c', 0.45));
      const rim = new T.DirectionalLight('#9db3ff', 0.5); rim.position.set(2.2, 1.6, -2.4); scene.add(rim);

      // ------------------------------------------------ timing (pure functions of t)
      const P = (t, i) => K.ease(K.seg(t, TURNS[i][0], TURNS[i][1]));
      const open0 = (t) => K.smooth(K.seg(t, OPEN[0], OPEN[1]));
      const rightOpen = (t, s) => (s === 0 ? open0(t) : K.smooth(K.seg(P(t, s - 1), 0.12, 0.45))) * (s === N - 1 ? 1 : 1 - K.smooth(K.seg(P(t, s), 0, 0.3)));
      const rise = (pc, t) => K.seg(rightOpen(t, Number(pc.page.slice(1))), pc.delay, pc.delay + 0.55);
      this._timing = { pieces, rise, packets, rightOpen };

      return function update(t) {
        leaves.forEach((L, i) => setLeaf(L, i, P(t, i)));
        for (const pc of pieces) { const u = rise(pc, t); pc.pv.visible = u > 0.002; pc.pv.rotation.x = -(Math.PI / 2) * (1 - K.back(u, 1.4)); }
        spinners.forEach((g, k) => { g.rotation.z = -t * (1.4 + k * 0.3); });
        for (const p of packets) {
          const show = K.seg(rightOpen(t, p.step), 0.85, 1);
          const u = ((t * 0.35) + p.k * 0.5) % 1;
          p.pk.visible = show > 0.01; p.pk.position.x = K.lerp(p.x0, p.x1, u); p.pk.position.y = p.y;
          p.pk.scale.setScalar(Math.max(0.001, show * K.smooth(K.seg(u, 0, 0.1)) * (1 - K.smooth(K.seg(u, 0.9, 1)))));
        }
        const drift = Math.sin(t * 0.45) * 0.04, push = K.smooth(K.seg(t, 0, D));
        S.cam.pos.set(0.06 + drift, K.lerp(1.72, 1.6, push), K.lerp(2.3, 2.14, push));
        S.cam.target.set(0.04 + drift * 0.4, 0.12, -0.02);
        S.cam.focus = new T.Vector3(0.0, 0.1, 0.05); S.cam.fov = 32; S.cam.aperture = 0.013;
      };
    },

    sound(k) {
      const tm = this._timing, K = window.K;
      k.bed('room', 0, D, { gain: 1 });
      if (tm) for (const pc of tm.pieces) for (let t = 0; t < D; t += 1 / 60) if (tm.rise(pc, t) >= 0.999) { k.play('pop', t - 0.04, { gain: 0.5 + pc.size, f: 160 + 120 / (0.3 + pc.size), pan: K.clamp(pc.x - 0.3, -0.8, 0.8) }); break; }
      TURNS.forEach(([a, b]) => { k.play('flip', a + 0.05, { gain: 0.8, dur: (b - a) * 0.8 }); k.play('land', b - 0.06, { gain: 0.7 }); });
      if (tm && tm.packets.length) for (let t = 0.5; t < D; t += 1.4) {
        if (tm.packets.some((p) => tm.rightOpen(t, p.step) > 0.9)) k.play('tick', t, { gain: 0.3, f: 'E6', minor: true, pan: 0.3 });
      }
    },
  };
})();
