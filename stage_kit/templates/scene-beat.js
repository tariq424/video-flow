/* SCENE BEAT (owner, 2026-11-30): "The Style Card is a visual grammar (how things look), not a set design (what things are)."
 *
 * The old templates poured every narration into one pre-built set (the glass bottles, the pop-up book). Here NOTHING is
 * pre-built. A beat supplies a SCENE: a list of 3D objects that stand for the story's own things, and what each one does.
 * A LOOK supplies only the grammar: materials, light, floor, backdrop, camera and grade. Any scene renders in any look.
 *
 *   window.STAGE_CONTENT = {
 *     look: "glass" | "paper" | "blueprint" | "clay" | "neon" | "model",
 *     kicker, title, line,                                   // a small caption (optional)
 *     camera: "dolly" | "orbit" | "crane" | "track",
 *     objects: [ { kind, label?, color?, at: [x, z], size?, enter?: seconds, motion?: "rise|drop|fly|grow|fade", ...per kind } ],
 *     duration, width, height }
 *
 *   kinds: airliner, fragments (shards that assemble into `into`: airliner|sphere|sheet|ring, or scatter with assemble:false),
 *          path (points [[x,z,height]...], a line that draws itself with a marker), document, screen (text), globe, pin, tower,
 *          building, person, phone, box, cylinder, sphere, ring, bars (values), gauge (value 0-1), clock, arrow, question,
 *          check, cross, signal, extrude (points [[x,y]...], depth), lathe (profile [[r,y]...])
 * Positions are on a stage: x -1 (left) .. 1 (right), z -1 (back) .. 1 (front). The camera frames whatever is there, for 16:9
 * and 9:16. update(t) sets the whole scene for time t (the kit's rule), so every motion is a pure function of t.
 */
(function () {
  window.STYLES = window.STYLES || {};
  const K = window.K;
  const C = window.STAGE_CONTENT || {};
  const NAME = C.name || 'scene-beat';
  const SANS = '"Inter", "Segoe UI", sans-serif';
  const D = Math.max(3, Math.min(12, Number(C.duration) || 6));
  const W = Number(C.width) || 1920, H = Number(C.height) || 1080, PORTRAIT = H > W;
  const PAL = { amber: '#ffb52e', blue: '#4f9bff', teal: '#22e0b0', red: '#ff5a4f', green: '#6fe06a', violet: '#a87bff', pink: '#ff7ac8',
                gold: '#ffd84a', cyan: '#8af3ff', grey: '#b9c2cc', white: '#f4f1ea', orange: '#ff8a3c', navy: '#1b4e9b', ink: '#22262e' };
  const hex = (c, d) => PAL[c] || (/^#[0-9a-f]{6}$/i.test(String(c || '')) ? c : d);

  // ------------------------------------------------------------------ LOOKS: grammar only (no objects)
  const LOOKS = {
    glass: { bg: '#050608', floor: '#060709', floorRough: 0.62, env: [['#fff3e0', 2.2], ['#ffffff', 6], ['#ffffff', 5]], key: ['#fff1dc', 0.55], fill: 0.03, band: '#fff1dc', floorEnv: 0.035,
             accent: '#9fe9ff', text: '#ffffff', finish: { exposure: 1.0, vignette: 0.5, grain: 0.022, contrast: 1.08, sat: 1.05 }, base: 'cyan', fov: 30 },
    paper: { bg: '#3a2416', floor: '#8a5a36', floorRough: 0.75, env: [['#ffe2b8', 1.6], ['#fff3dd', 3], ['#ffd9a8', 2]], key: ['#ffdcae', 2.6], fill: 0.5,
             accent: '#e2552b', text: '#2a1c12', finish: { exposure: 1.02, vignette: 0.35, grain: 0.03, contrast: 1.04, sat: 1.0 }, base: 'white', fov: 32 },
    blueprint: { bg: '#0a2a4f', floor: '#0c315c', floorRough: 0.9, env: [['#9fd3ff', 1.2], ['#ffffff', 1.5], ['#ffffff', 1.5]], key: ['#cfe8ff', 1.4], fill: 0.9,
             accent: '#8fd6ff', text: '#eaf6ff', finish: { exposure: 1.0, vignette: 0.3, grain: 0.02, contrast: 1.05, sat: 0.95 }, base: 'cyan', fov: 30, grid: true },
    clay: { bg: '#e9dccb', floor: '#e3d3bf', floorRough: 0.95, env: [['#fff4e6', 1.8], ['#ffffff', 2.4], ['#ffe9d6', 2]], key: ['#fff1e0', 2.2], fill: 0.85,
             accent: '#d2603a', text: '#3a2d22', finish: { exposure: 1.0, vignette: 0.2, grain: 0.018, contrast: 1.0, sat: 1.05 }, base: 'orange', fov: 30 },
    neon: { band: '#ff2fb0', bg: '#04040a', floor: '#08080f', floorRough: 0.18, env: [['#3a2cff', 1.0], ['#ff2fb0', 1.2], ['#12f0ff', 1.2]], key: ['#b9a8ff', 0.8], fill: 0.1,
             accent: '#ff4fd0', text: '#ffffff', finish: { exposure: 1.05, vignette: 0.55, grain: 0.025, contrast: 1.12, sat: 1.15 }, base: 'pink', fov: 30 },
    model: { bg: '#d9dde2', floor: '#eef0f2', floorRough: 0.9, env: [['#ffffff', 2.0], ['#ffffff', 2.6], ['#f2f6ff', 2.2]], key: ['#ffffff', 2.4], fill: 1.0,
             accent: '#e2552b', text: '#22262e', finish: { exposure: 1.0, vignette: 0.18, grain: 0.015, contrast: 1.0, sat: 0.9 }, base: 'white', fov: 28 },
  };
  const LOOKNAME = LOOKS[C.look] ? C.look : 'glass';
  const L = LOOKS[LOOKNAME];
  const OBJ = (Array.isArray(C.objects) ? C.objects : []).slice(0, 7);
  const SPREAD = PORTRAIT ? 0.42 : 0.95, DEPTH = 0.38, SCALE = PORTRAIT ? 0.85 : 1;
  const px = (o) => (Array.isArray(o.at) ? K.clamp(Number(o.at[0]) || 0, -1, 1) : 0) * SPREAD;
  const pz = (o) => (Array.isArray(o.at) ? K.clamp(Number(o.at[1]) || 0, -1, 1) : 0) * DEPTH;
  const enterOf = (o, i) => K.clamp(Number.isFinite(Number(o.enter)) ? Number(o.enter) : 0.3 + i * (D - 2) / Math.max(1, OBJ.length), 0, D - 1.2);

  window.STYLES[NAME] = {
    name: 'Scene beat (' + LOOKNAME + ')', duration: D, width: W, height: H, fps: 30, samples: 24, shutter: 0.5,
    fonts: [`700 80px ${SANS}`, `500 40px ${SANS}`, `800 30px ${SANS}`],
    finish: Object.assign({ lift: [0, 0.003, 0.008], gain: [1, 1, 1.02] }, L.finish),

    overlay(g, t, w, h) {                                // a small caption, lower left, on a panel; never a wall of words
      const words = (txt, n) => { txt = String(txt || '').replace(/\s+/g, ' ').trim(); if (txt.length <= n) return txt;
        const cut = txt.slice(0, n + 1).replace(/\s+\S*$/, ''); return (cut || txt.slice(0, n)).replace(/[,;:\-]+$/, '') + '\u2026'; };
      const title = words(C.title, 40), kick = words(String(C.kicker || '').toUpperCase(), 28), line0 = words(C.line, 96);
      if (!title && !line0) return;
      const a = Math.min(K.seg(t, 0.2, 0.7), 1); if (a <= 0) return;
      const u = Math.min(w, h) / 1080, x = (PORTRAIT ? 64 : 80) * u, pad = 22 * u, maxW = Math.min(w - x * 2 - pad * 2, (PORTRAIT ? 940 : 1100) * u);
      const font = (wt, sz) => { g.font = `${wt} ${Math.round(sz)}px ${SANS}`; };
      let ts = (PORTRAIT ? 70 : 58) * u; font(700, ts); while (title && g.measureText(title).width > maxW && ts > 26 * u) { ts -= 2; font(700, ts); }
      const ls = (PORTRAIT ? 38 : 31) * u; font(500, ls);
      const rows = []; let cur = '';                       // the line wraps at word boundaries, at most two rows
      for (const wd of line0.split(' ').filter(Boolean)) { const tryL = cur ? cur + ' ' + wd : wd;
        if (g.measureText(tryL).width <= maxW || !cur) cur = tryL; else { rows.push(cur); cur = wd; } }
      if (cur) rows.push(cur);
      if (rows.length > 2) { let r2 = rows[1]; while (r2 && g.measureText(r2 + ' \u2026').width > maxW) r2 = r2.replace(/\s*\S+$/, ''); rows.length = 2; rows[1] = (r2 || rows[1]) + ' \u2026'; }
      const ks = 24 * u, gap = 10 * u;
      const hh = (kick ? ks + gap : 0) + (title ? ts : 0) + rows.length * (ls * 1.3) + (title && rows.length ? gap : 0);
      font(700, ts); let ww = title ? g.measureText(title).width : 0; font(500, ls); rows.forEach((r) => { ww = Math.max(ww, g.measureText(r).width); });
      font(800, ks); ww = Math.max(ww, g.measureText(kick).width);
      const yb = h - (PORTRAIT ? 300 : 70) * u, top = yb - hh;
      const dark = LOOKNAME === 'glass' || LOOKNAME === 'neon' || LOOKNAME === 'blueprint';
      g.globalAlpha = a;
      g.fillStyle = dark ? 'rgba(4,6,10,0.62)' : 'rgba(250,244,232,0.9)';  // a smoked panel on dark looks, a paper one on light looks
      const px0 = x - pad, py0 = top - pad, pw = ww + pad * 2, ph = hh + pad * 1.7, rr = 14 * u;
      g.beginPath(); g.moveTo(px0 + rr, py0); g.arcTo(px0 + pw, py0, px0 + pw, py0 + ph, rr); g.arcTo(px0 + pw, py0 + ph, px0, py0 + ph, rr);
      g.arcTo(px0, py0 + ph, px0, py0, rr); g.arcTo(px0, py0, px0 + pw, py0, rr); g.closePath(); g.fill();
      const ink = dark ? '#ffffff' : '#1f1812', accent = dark ? L.accent : '#b8401c';
      g.textBaseline = 'top'; let y = top;
      if (kick) { g.fillStyle = accent; font(800, ks); g.fillText(kick, x, y); y += ks + gap; }
      if (title) { g.fillStyle = ink; font(700, ts); g.fillText(title, x, y); y += ts + (rows.length ? gap : 0); }
      g.fillStyle = ink; g.globalAlpha = a * 0.9; font(500, ls); rows.forEach((r) => { g.fillText(r, x, y); y += ls * 1.3; });
      g.globalAlpha = 1;
    },

    build(S) {
      const T = S.THREE, scene = S.scene, R = S.renderer;
      // ---------------------------------------------------------------- the look: backdrop, light, floor, materials
      const pools = [];   // caustic light pools under glass objects (glass look)
      let lamp = null, lampXZ = null;
      if (LOOKNAME === 'glass') {
        // Glass and Light, the reference card's own rig (templates/glass-beat.js): a dark stone table, a back-lit wall with one bright
        // band, a moving lamp behind the subject, hard rims, and caustic pools where light comes through the glass.
        scene.background = new T.Color('#050608');
        const envScene = new T.Scene(); envScene.background = new T.Color('#020203');
        const glow = (w, h, x, y, z, ry, c, k) => { const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color(c).multiplyScalar(k), side: T.DoubleSide })); m.position.set(x, y, z); m.rotation.y = ry; envScene.add(m); };
        glow(30, 2.2, 0, 0.6, -8, 0, '#fff3e0', 2.2); glow(2.2, 4, -5, 2, 1, Math.PI / 2, '#ffffff', 6); glow(2.2, 4, 5, 2, 1, -Math.PI / 2, '#ffffff', 5); glow(3, 1.5, 0, 4, 4, Math.PI, '#ffffff', 1.5);
        scene.environment = new T.PMREMGenerator(R).fromScene(envScene, 0.03).texture;
        const back = new T.Mesh(new T.PlaneGeometry(14, 6), new T.MeshBasicMaterial({ map: K.canvas(1024, 512, (g, w, h) => {
          const gr = g.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, '#010102'); gr.addColorStop(0.5, '#040508'); gr.addColorStop(0.585, '#2c3340'); gr.addColorStop(0.635, '#fff1dc'); gr.addColorStop(0.675, '#8d98aa'); gr.addColorStop(0.73, '#14171d'); gr.addColorStop(1, '#050608');
          g.fillStyle = gr; g.fillRect(0, 0, w, h);
          for (let k = 0; k < 9; k++) { const x = w * (0.1 + k * 0.1) + (k % 2) * 20; g.fillStyle = k % 3 === 0 ? 'rgba(0,0,0,0.55)' : 'rgba(0,0,0,0.25)'; g.fillRect(x, h * 0.45, 10 + (k % 3) * 8, h * 0.35); }
          const v = g.createRadialGradient(w / 2, h * 0.64, 10, w / 2, h * 0.64, w * 0.6); v.addColorStop(0, 'rgba(0,0,0,0)'); v.addColorStop(1, 'rgba(0,0,0,0.7)'); g.fillStyle = v; g.fillRect(0, 0, w, h);
        }) }));
        back.position.set(0, 1.2, -2.6); scene.add(back);
        const stone = K.canvas(1024, 1024, (g, w, h) => {
          g.fillStyle = '#0c0d0f'; g.fillRect(0, 0, w, h);
          const r = K.rng(3); for (let k = 0; k < 9000; k++) { const v = 12 + r() * 18; g.fillStyle = `rgba(${v},${v},${v + 3},${0.25 + r() * 0.3})`; g.fillRect(r() * w, r() * h, 1 + r() * 3, 1 + r() * 3); }
          for (let k = 0; k < 30; k++) { g.strokeStyle = `rgba(90,92,98,${0.04 + r() * 0.06})`; g.lineWidth = 1 + r() * 2; g.beginPath(); let x = r() * w, y = r() * h; g.moveTo(x, y); for (let q = 0; q < 8; q++) { x += (r() - 0.5) * 160; y += (r() - 0.3) * 120; g.lineTo(x, y); } g.stroke(); }
        });
        stone.wrapS = stone.wrapT = T.RepeatWrapping; stone.repeat.set(3, 3);
        const table = new T.Mesh(new T.PlaneGeometry(10, 10), new T.MeshStandardMaterial({ map: stone, color: '#5a5e66', roughness: 0.42, metalness: 0, envMapIntensity: 0.06 }));
        table.rotation.x = -Math.PI / 2; table.receiveShadow = true; scene.add(table);
        lamp = new T.SpotLight('#fff1dc', 26, 0, 0.42, 0.8, 2);
        lamp.castShadow = true; lamp.shadow.mapSize.set(2048, 2048); lamp.shadow.bias = -0.0004; lamp.shadow.normalBias = 0.02;
        scene.add(lamp, lamp.target); lamp.target.position.set(0, 0.15, 0.1); S.softLight(lamp, 0.25); lampXZ = new T.Vector2();
        scene.add(new T.HemisphereLight('#a8b8d0', '#050505', 0.07));
        const rimL = new T.DirectionalLight('#ffffff', 0.6); rimL.position.set(-3, 1.2, 0.4); scene.add(rimL);
        const rimR = new T.DirectionalLight('#ffffff', 0.5); rimR.position.set(3, 1.2, 0.2); scene.add(rimR);
        const front = new T.DirectionalLight('#fff4e6', 0.3); front.position.set(0.3, 1.0, 3); scene.add(front);
        const caustic = K.canvas(512, 512, (g, w, h) => {
          const rg = g.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2); rg.addColorStop(0, 'rgba(255,255,255,0.9)'); rg.addColorStop(0.45, 'rgba(255,255,255,0.35)'); rg.addColorStop(1, 'rgba(255,255,255,0)');
          g.fillStyle = rg; g.fillRect(0, 0, w, h); const r = K.rng(11); g.globalCompositeOperation = 'lighter';
          for (let k = 0; k < 16; k++) { const rr = w * (0.12 + r() * 0.3), a0 = r() * 6.28, sp = 0.6 + r() * 1.4; g.strokeStyle = `rgba(255,255,255,${0.25 + r() * 0.45})`; g.lineWidth = 1.5 + r() * 3;
            g.beginPath(); for (let q = 0; q <= 40; q++) { const a = a0 + (q / 40) * sp, wob = Math.sin(q * 0.7 + k) * w * 0.02; g.lineTo(w / 2 + Math.cos(a) * (rr + wob), h / 2 + Math.sin(a) * (rr + wob) * 0.8); } g.stroke(); } });
        S.pool = (c) => { const m = new T.Mesh(new T.PlaneGeometry(1, 1), new T.MeshBasicMaterial({ map: caustic, color: '#ffffff', transparent: true, blending: T.AdditiveBlending, depthWrite: false }));
          m.rotation.x = -Math.PI / 2; m.position.y = 0.002; scene.add(m); pools.push({ m, c }); return m; };
      } else {
        scene.background = new T.Color(L.bg);
        const envScene = new T.Scene(); envScene.background = new T.Color(L.bg).multiplyScalar(0.4);
        const glow = (w, h, x, y, z, ry, c, k) => { const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color(c).multiplyScalar(k), side: T.DoubleSide })); m.position.set(x, y, z); m.rotation.y = ry; envScene.add(m); };
        glow(30, 2.2, 0, 0.8, -8, 0, L.env[0][0], L.env[0][1]); glow(2.4, 4, -5, 2, 1, Math.PI / 2, L.env[1][0], L.env[1][1]); glow(2.4, 4, 5, 2, 1, -Math.PI / 2, L.env[2][0], L.env[2][1]); glow(3, 1.5, 0, 4, 4, Math.PI, '#ffffff', 1.2);
        scene.environment = new T.PMREMGenerator(R).fromScene(envScene, 0.03).texture;
        const floorTex = K.canvas(1024, 1024, (g, w, h) => {
          g.fillStyle = L.floor; g.fillRect(0, 0, w, h);
          const r = K.rng(7);
          if (L.grid) { g.strokeStyle = 'rgba(160,215,255,0.35)'; g.lineWidth = 2; for (let i = 0; i <= 16; i++) { g.beginPath(); g.moveTo(i * w / 16, 0); g.lineTo(i * w / 16, h); g.moveTo(0, i * h / 16); g.lineTo(w, i * h / 16); g.stroke(); } }
          else for (let i = 0; i < 7000; i++) { const v = r() * 22 - 11; g.fillStyle = `rgba(${128 + v},${128 + v},${128 + v},0.05)`; g.fillRect(r() * w, r() * h, 1 + r() * 3, 1 + r() * 3); }
        });
        floorTex.wrapS = floorTex.wrapT = T.RepeatWrapping; floorTex.repeat.set(3, 3);
        const floor = new T.Mesh(new T.PlaneGeometry(14, 9.6), new T.MeshStandardMaterial({ map: floorTex, roughness: L.floorRough, metalness: LOOKNAME === 'neon' ? 0.6 : 0, envMapIntensity: L.floorEnv != null ? L.floorEnv : LOOKNAME === 'neon' ? 1.2 : 0.25 }));
        floor.rotation.x = -Math.PI / 2; floor.position.z = 2.4; floor.receiveShadow = true; scene.add(floor);   // ends at the backdrop (z -2.4)
        if (L.band) {   // the look's back light: a soft horizontal band on a wall behind the stage, just above the floor line
          const bt = K.canvas(1024, 1024, (g, w, h) => {
            const gr = g.createLinearGradient(0, 0, 0, h);            // the wall spans y -0.5 .. 5.5, so the floor line is at 0.917
            gr.addColorStop(0, '#000000'); gr.addColorStop(0.7, '#030406'); gr.addColorStop(0.83, '#14181f'); gr.addColorStop(0.856, L.band);
            gr.addColorStop(0.868, 'rgb(150,160,178)'); gr.addColorStop(0.886, '#1a1d24'); gr.addColorStop(1, '#050608');
            g.fillStyle = gr; g.fillRect(0, 0, w, h);
            const v = g.createRadialGradient(w / 2, h * 0.85, 10, w / 2, h * 0.85, w * 0.62); v.addColorStop(0, 'rgba(0,0,0,0)'); v.addColorStop(1, 'rgba(0,0,0,0.9)');
            g.fillStyle = v; g.fillRect(0, 0, w, h); });
          const back = new T.Mesh(new T.PlaneGeometry(18, 6), new T.MeshBasicMaterial({ map: bt })); back.position.set(0, 2.5, -2.4); scene.add(back);
          [-1, 0, 1].forEach((k) => { const sp = new T.SpotLight('#fff3e0', 1.4, 6, 0.34, 0.9, 1.6); sp.position.set(k * 1.0, 2.6, 0.6); sp.target.position.set(k * 0.8, 0, 0); sp.castShadow = k === 0; scene.add(sp); scene.add(sp.target); });
        }
        const key = new T.DirectionalLight(L.key[0], L.key[1]); key.position.set(-1.6, 3.2, 2.2); key.castShadow = true;
        key.shadow.mapSize.set(2048, 2048); Object.assign(key.shadow.camera, { left: -2.4, right: 2.4, top: 2.4, bottom: -2.4, near: 0.5, far: 9 }); key.shadow.bias = -0.0004; scene.add(key);
        scene.add(new T.AmbientLight('#ffffff', L.fill));
        if (LOOKNAME === 'glass' || LOOKNAME === 'neon') { const rim = new T.PointLight(L.accent, 3.5, 6); rim.position.set(0, 1.6, -1.8); scene.add(rim); }
      }

      // one material per look: THE SAME geometry reads as glass, paper, blueprint line-work, clay, neon or a white model
      const mat = (color, role) => {
        const c = new T.Color(hex(color, PAL[L.base]));
        if (LOOKNAME === 'glass') return role === 'solid'
          // an accent is tinted glass, like the reference card's liquids (never opaque plastic)
          ? new T.MeshPhysicalMaterial({ color: c.clone().lerp(new T.Color('#ffffff'), 0.5), transmission: 0.9, thickness: 0.3, ior: 1.4, attenuationColor: c, attenuationDistance: 0.35, roughness: 0.03, envMapIntensity: 1.4, specularIntensity: 1, clearcoat: 1, clearcoatRoughness: 0.03 })
          // everything else is clear glass, made as the reference card makes it (glass-beat.js glassShell)
          : new T.MeshPhysicalMaterial({ color: '#000000', roughness: 0.04, metalness: 0, clearcoat: 1, clearcoatRoughness: 0.03, envMapIntensity: 2.4,
              transparent: true, blending: T.AdditiveBlending, depthWrite: false, side: T.DoubleSide, specularIntensity: 1 });
        if (LOOKNAME === 'paper') return new T.MeshStandardMaterial({ color: c.clone().lerp(new T.Color('#f6ead6'), role === 'solid' ? 0.15 : 0.45), roughness: 0.92, metalness: 0 });
        if (LOOKNAME === 'blueprint') return new T.MeshBasicMaterial({ color: c.clone().lerp(new T.Color('#bfe6ff'), 0.5), wireframe: role !== 'solid', transparent: true, opacity: role === 'solid' ? 0.9 : 0.75 });
        if (LOOKNAME === 'clay') return new T.MeshStandardMaterial({ color: c.clone().lerp(new T.Color('#f2e2d0'), 0.3), roughness: 0.98, metalness: 0 });
        if (LOOKNAME === 'neon') return new T.MeshStandardMaterial({ color: new T.Color('#0b0b14'), emissive: c, emissiveIntensity: role === 'solid' ? 2.4 : 1.1, roughness: 0.35, metalness: 0.4 });
        return new T.MeshStandardMaterial({ color: role === 'solid' ? c.clone().lerp(new T.Color('#ffffff'), 0.25) : new T.Color('#f3f4f6'), roughness: 0.85, metalness: 0 });
      };
      const glassBody = (color) => new T.MeshPhysicalMaterial({ color: '#ffffff', transmission: 1, thickness: 0.3, ior: 1.52, roughness: 0.0, dispersion: 0.8,
        envMapIntensity: 0.9, specularIntensity: 1,
        attenuationColor: (hex(color, '') && color !== 'white' && color !== 'grey' ? new T.Color(hex(color, '#bfe9ff')).lerp(new T.Color('#ffffff'), 0.35) : new T.Color('#d6f1fb')), attenuationDistance: 1.1 });
      const mesh = (geo, color, role) => {
        if (LOOKNAME === 'glass' && role !== 'solid') {   // the reference card's glass: a refractive body with the clearcoated shell over it
          const body = new T.Mesh(geo, glassBody(color)); body.castShadow = false; body.receiveShadow = false;
          const shell = new T.Mesh(geo, mat(color, role)); shell.renderOrder = 2; body.add(shell);
          return body;
        }
        const m = new T.Mesh(geo, mat(color, role)); m.castShadow = true; m.receiveShadow = true; return m; };
      const plate = (text, w = 0.34) => {                 // a small name plate, the only words on an object
        const t = String(text || '').toUpperCase().slice(0, 14); if (!t) return null;
        const tex = K.canvas(512, 128, (g, cw, ch) => { g.clearRect(0, 0, cw, ch); let s = 78; g.font = `800 ${s}px ${SANS}`; while (g.measureText(t).width > cw * 0.92 && s > 20) { s -= 4; g.font = `800 ${s}px ${SANS}`; }
          g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillStyle = L.text; g.fillText(t, cw / 2, ch / 2); });
        const m = new T.Mesh(new T.PlaneGeometry(w, w / 4), new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false })); m.rotation.x = -Math.PI / 2; return m;
      };

      // ---------------------------------------------------------------- GEOMETRY: built from the scene description
      const airliner = (g, color) => {
        // a 737-like jet, nose to +x. Every surface is a flat outline laid in the plane it lives in, so nothing is mirrored
        // after a rotation (2026-11-30: the old wings were rotated, then scaled by -1, and one came out as a slab).
        const Y = 0.2, R = 0.036;
        const body = mesh(new T.CylinderGeometry(R, R, 0.42, 28), color); body.rotation.z = Math.PI / 2; body.position.y = Y; g.add(body);
        const nose = mesh(new T.SphereGeometry(R, 28, 18), color); nose.scale.set(1.9, 1, 1); nose.position.set(0.21, Y, 0); g.add(nose);
        const tailc = mesh(new T.ConeGeometry(R, 0.13, 28), color); tailc.rotation.z = Math.PI / 2; tailc.position.set(-0.275, Y + 0.008, 0); g.add(tailc);
        // a horizontal surface: outline [x, z] (z = out along the span), laid flat at height y, on both sides
        const flat = (pts, y, col, thick = 0.007) => [1, -1].forEach((side) => {
          const sh = new T.Shape(); pts.forEach(([x, z], i) => (i ? sh.lineTo(x, z * side) : sh.moveTo(x, z * side))); sh.closePath();
          const geo = new T.ExtrudeGeometry(sh, { depth: thick, bevelEnabled: false }); geo.rotateX(Math.PI / 2); geo.translate(0, y + thick / 2, 0);
          const m = mesh(geo, col); m.material.side = T.DoubleSide; g.add(m); });
        // main wings: a wide root (0.15) tapering to a narrow tip (0.045), swept ~25 degrees, 5 degrees of dihedral, a winglet
        const wingPts = [[0.085, 0], [-0.065, 0], [-0.135, 0.255], [-0.09, 0.255]];
        [1, -1].forEach((side) => {
          const sh = new T.Shape(); wingPts.forEach(([x, z], k) => (k ? sh.lineTo(x, z) : sh.moveTo(x, z))); sh.closePath();
          const geo = new T.ExtrudeGeometry(sh, { depth: 0.008, bevelEnabled: true, bevelThickness: 0.002, bevelSize: 0.002, bevelSegments: 1 });
          geo.rotateX(Math.PI / 2);                  // the outline's second axis now runs out along +z
          const w = mesh(geo, color); w.material.side = T.DoubleSide;
          const pivot = new T.Group(); pivot.position.set(0, Y - 0.018, side * R * 0.75); pivot.add(w);
          pivot.scale.z = side;                       // the mirror is applied to the pivot, before any rotation
          pivot.rotation.x = -side * 0.087;           // dihedral: the tip rises
          g.add(pivot);
          const wl = mesh(new T.BoxGeometry(0.04, 0.035, 0.004), color); wl.position.set(-0.115, 0.017, 0.255); wl.rotation.z = 0.35; pivot.add(wl);   // winglet
          const e = mesh(new T.CylinderGeometry(0.018, 0.015, 0.08, 24), color); e.rotation.z = Math.PI / 2; e.position.set(0.06, -0.03, 0.09); pivot.add(e);   // engine, ahead of the leading edge
          const py = mesh(new T.BoxGeometry(0.035, 0.02, 0.006), color); py.position.set(0.035, -0.012, 0.09); pivot.add(py);
        });
        flat([[-0.225, R * 0.3], [-0.27, R * 0.3], [-0.31, 0.1], [-0.285, 0.1]], Y + 0.012, color, 0.005);   // tailplanes
        const fin = new T.Shape(); fin.moveTo(-0.2, 0); fin.lineTo(-0.29, 0); fin.lineTo(-0.325, 0.12); fin.lineTo(-0.285, 0.12); fin.closePath();   // vertical fin
        const fg = new T.ExtrudeGeometry(fin, { depth: 0.007, bevelEnabled: false }); fg.translate(0, Y + R * 0.6, -0.0035);
        g.add(mesh(fg, 'orange', 'solid'));
        const pose = new T.Group(); pose.position.y = Y; [...g.children].forEach((c) => { c.position.y -= Y; pose.add(c); });
        pose.rotation.set(0.42, -0.55, 0.06); g.add(pose);   // bank toward the camera, nose three-quarter left
        return 0.36;
      };
      const SHAPES = {
        airliner: (u) => { const part = u[1], a = u[2] * Math.PI * 2;
          if (part < 0.5) { const x = K.lerp(-0.3, 0.27, u[0]), rr = 0.036 * (x > 0.2 ? K.lerp(1, 0.35, (x - 0.2) / 0.07) : x < -0.2 ? K.lerp(1, 0.4, (-0.2 - x) / 0.1) : 1); return [x, 0.2 + Math.sin(a) * rr, Math.cos(a) * rr]; }   // fuselage
          if (part < 0.84) { const side = u[2] < 0.5 ? 1 : -1, sp = u[0]; return [0.03 - sp * 0.12 + (u[2] % 0.5) * 0.12 * (1 - sp * 0.6), 0.19, side * (0.035 + sp * 0.27)]; }                                              // swept wings
          if (part < 0.93) return [-0.2 - u[0] * 0.09, 0.235 + u[0] * 0.1 * (0.4 + u[2] * 0.6), 0];                                                                                                                        // tail fin
          const side = u[2] < 0.5 ? 1 : -1; return [-0.24 - u[0] * 0.04, 0.21, side * (0.03 + u[0] * 0.09)]; },                                                                                                           // tailplanes
        sphere: (u) => { const a = u[0] * Math.PI * 2, b = Math.acos(2 * u[1] - 1); return [Math.sin(b) * Math.cos(a) * 0.17, 0.2 + Math.cos(b) * 0.17, Math.sin(b) * Math.sin(a) * 0.17]; },
        sheet: (u) => [(u[0] - 0.5) * 0.3, 0.05 + u[1] * 0.38, 0],
        ring: (u) => { const a = u[0] * Math.PI * 2; return [Math.cos(a) * 0.18, 0.22 + Math.sin(a) * 0.18, (u[1] - 0.5) * 0.03]; },
      };
      const BUILD = {
        airliner: (g, o) => airliner(g, o.color || 'white'),
        fragments: (g, o) => {
          const n = 150, r = K.rng(11 + OBJ.indexOf(o) * 7), into = SHAPES[o.into] ? o.into : 'sphere', parts = [];
          for (let i = 0; i < n; i++) {
            const s = 0.014 + r() * 0.016, sh = mesh(new T.TetrahedronGeometry(s, 0), i % 5 === 0 ? (o.accent || 'amber') : (o.color || L.base), i % 5 === 0 ? 'solid' : undefined);
            const u = [r(), r(), r()], h0 = SHAPES[into](u), a = r() * Math.PI * 2, d = 0.25 + r() * 0.45;
            const bank = into === 'airliner' ? 0.95 : 0, yaw = into === 'airliner' ? -0.35 : 0, yy = h0[1] - 0.2, zz = h0[2];
            const y1 = yy * Math.cos(bank) + zz * Math.sin(bank), z1 = -yy * Math.sin(bank) + zz * Math.cos(bank);
            const home = [h0[0] * Math.cos(yaw) + z1 * Math.sin(yaw), 0.3 + y1, -h0[0] * Math.sin(yaw) + z1 * Math.cos(yaw)];
            parts.push({ m: sh, home, away: [Math.cos(a) * d, 0.03 + r() * 0.5, Math.sin(a) * d * 0.7], spin: [r() * 6, r() * 6, r() * 6], lag: r() * 0.5 }); g.add(sh);
          }
          g.userData.tick = (t, k) => { const dur = Math.max(1.2, Math.min(3.2, D - 1.6));
            parts.forEach((p) => { let u = K.ease(K.seg(t - (g.userData.t0 || 0) - p.lag, 0.2, dur)); if (o.assemble === false) u = 1 - u;
              p.m.position.set(K.lerp(p.away[0], p.home[0], u), K.lerp(p.away[1], p.home[1], u), K.lerp(p.away[2], p.home[2], u));
              p.m.rotation.set(p.spin[0] * (1 - u) + t * 0.2 * (1 - u), p.spin[1] * (1 - u), p.spin[2] * (1 - u)); }); };
          return 0.42;
        },
        path: (g, o) => {
          let pts = (Array.isArray(o.points) ? o.points : []).filter((p) => Array.isArray(p)).slice(0, 8).map((p) => new T.Vector3((Number(p[0]) || 0) * SPREAD, 0.06 + K.clamp(Number(p[2]) || 0, 0, 1) * 0.5, (Number(p[1]) || 0) * DEPTH));
          if (pts.length < 2) pts = [new T.Vector3(-0.5 * SPREAD, 0.45, 0), new T.Vector3(0, 0.3, 0.1), new T.Vector3(0.5 * SPREAD, 0.08, 0)];
          const curve = new T.CatmullRomCurve3(pts), tube = mesh(new T.TubeGeometry(curve, 120, 0.008, 10, false), o.color || 'amber', 'solid'); g.add(tube);
          const dot = mesh(new T.SphereGeometry(0.026, 20, 14), o.accent || 'red', 'solid'); g.add(dot);
          const total = tube.geometry.index ? tube.geometry.index.count : 0; g.userData.absolute = true;
          g.userData.tick = (t) => { const u = K.ease(K.seg(t - (g.userData.t0 || 0), 0, Math.max(1.5, D - (g.userData.t0 || 0) - 1.2)));
            tube.geometry.setDrawRange(0, Math.floor(total * u / 3) * 3); dot.position.copy(curve.getPoint(Math.min(0.999, u))); };
          return 0.5;
        },
        document: (g, o) => { const tex = K.canvas(384, 512, (c, w, h) => { c.fillStyle = '#fbf8f1'; c.fillRect(0, 0, w, h); c.fillStyle = '#2a2f38'; c.fillRect(34, 40, w * 0.5, 22);
            const r = K.rng(5); for (let i = 0; i < 11; i++) { c.fillStyle = 'rgba(42,47,56,0.55)'; c.fillRect(34, 96 + i * 34, (w - 68) * (0.55 + r() * 0.45), 10); } });
          const m = new T.Mesh(new T.BoxGeometry(0.24, 0.32, 0.008), [mat('white'), mat('white'), mat('white'), mat('white'), new T.MeshStandardMaterial({ map: tex, roughness: 0.9 }), mat('white')]);
          m.castShadow = true; m.position.y = 0.19; m.rotation.x = -0.25; m.rotation.y = 0.25; g.add(m); return 0.36; },
        screen: (g, o) => { const txt = String(o.text || o.label || '').toUpperCase().slice(0, 8);
          const tex = K.canvas(512, 256, (c, w, h) => { c.fillStyle = '#06090d'; c.fillRect(0, 0, w, h); let s = 170; c.font = `800 ${s}px ${SANS}`; while (c.measureText(txt).width > w * 0.84 && s > 30) { s -= 6; c.font = `800 ${s}px ${SANS}`; }
            c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillStyle = hex(o.color, '#ffb52e'); c.shadowColor = hex(o.color, '#ffb52e'); c.shadowBlur = 24; c.fillText(txt, w / 2, h / 2 + 6); });
          const body = mesh(new T.BoxGeometry(0.4, 0.22, 0.03), 'ink', 'solid'); body.position.y = 0.2; g.add(body);
          const face = new T.Mesh(new T.PlaneGeometry(0.37, 0.19), new T.MeshBasicMaterial({ map: tex })); face.position.set(0, 0.2, 0.016); g.add(face);
          const foot = mesh(new T.BoxGeometry(0.12, 0.09, 0.08), 'grey', 'solid'); foot.position.y = 0.045; g.add(foot); return 0.32; },
        globe: (g, o) => { const s = mesh(new T.SphereGeometry(0.17, 40, 28), o.color || 'blue'); s.position.y = 0.2; g.add(s);
          const lines = new T.Mesh(new T.SphereGeometry(0.172, 16, 10), new T.MeshBasicMaterial({ color: L.accent, wireframe: true, transparent: true, opacity: 0.45 })); lines.position.y = 0.2; g.add(lines);
          g.userData.tick = (t) => { s.rotation.y = lines.rotation.y = t * 0.35; }; return 0.38; },
        pin: (g, o) => { const h = mesh(new T.SphereGeometry(0.06, 24, 16), o.color || 'red', 'solid'); h.position.y = 0.24; g.add(h); const c = mesh(new T.ConeGeometry(0.045, 0.2, 20), o.color || 'red', 'solid'); c.rotation.x = Math.PI; c.position.y = 0.1; g.add(c); return 0.3; },
        tower: (g, o) => { const s = mesh(new T.CylinderGeometry(0.035, 0.05, 0.34, 20), o.color || 'grey'); s.position.y = 0.17; g.add(s); const cab = mesh(new T.CylinderGeometry(0.085, 0.06, 0.08, 8), o.accent || 'cyan'); cab.position.y = 0.38; g.add(cab);
          const roof = mesh(new T.CylinderGeometry(0.03, 0.09, 0.03, 8), 'grey', 'solid'); roof.position.y = 0.435; g.add(roof); return 0.46; },
        building: (g, o) => { const r = K.rng(3 + OBJ.indexOf(o)); [[-0.09, 0.3], [0.03, 0.42], [0.13, 0.22]].forEach(([x, h], i) => { const b = mesh(new T.BoxGeometry(0.1, h, 0.1), i === 1 ? (o.color || L.base) : 'grey'); b.position.set(x, h / 2, (r() - 0.5) * 0.06); g.add(b); }); return 0.44; },
        person: (g, o) => { const b = mesh(new T.CylinderGeometry(0.035, 0.07, 0.24, 20), o.color || L.base); b.position.y = 0.12; g.add(b); const h = mesh(new T.SphereGeometry(0.055, 24, 16), o.color || L.base); h.position.y = 0.31; g.add(h); return 0.37; },
        phone: (g, o) => { const b = mesh(new T.BoxGeometry(0.15, 0.3, 0.018), 'ink', 'solid'); b.position.y = 0.17; b.rotation.x = -0.2; g.add(b); const f = mesh(new T.BoxGeometry(0.13, 0.26, 0.004), o.color || 'cyan', 'solid'); f.position.set(0, 0.172, 0.012); f.rotation.x = -0.2; g.add(f); return 0.34; },
        box: (g, o) => { const b = mesh(new T.BoxGeometry(0.24, 0.24, 0.24), o.color); b.position.y = 0.12; g.add(b); return 0.26; },
        cylinder: (g, o) => { const b = mesh(new T.CylinderGeometry(0.11, 0.11, 0.3, 40), o.color); b.position.y = 0.15; g.add(b); return 0.32; },
        sphere: (g, o) => { const b = mesh(new T.SphereGeometry(0.15, 40, 28), o.color); b.position.y = 0.16; g.add(b); return 0.32; },
        ring: (g, o) => { const b = mesh(new T.TorusGeometry(0.15, 0.022, 20, 60), o.color, 'solid'); b.position.y = 0.19; g.add(b); g.userData.tick = (t) => { b.rotation.y = t * 0.5; }; return 0.36; },
        bars: (g, o) => { const vals = (Array.isArray(o.values) ? o.values : [1, 2, 3]).slice(0, 6).map((v) => Math.max(0, Number(v) || 0)), mx = Math.max(...vals, 1e-6), n = vals.length, bars = [];
          vals.forEach((v, i) => { const b = mesh(new T.BoxGeometry(0.07, 1, 0.07), i === n - 1 ? (o.accent || 'amber') : o.color, i === n - 1 ? 'solid' : undefined); b.position.x = (i - (n - 1) / 2) * 0.1; g.add(b); bars.push([b, 0.06 + 0.36 * v / mx]); });
          g.userData.tick = (t) => bars.forEach(([b, h], i) => { const u = K.easeOut(K.seg(t - (g.userData.t0 || 0), 0.2 + i * 0.18, 1.0 + i * 0.18)); b.scale.y = Math.max(0.001, h * u); b.position.y = h * u / 2; }); return 0.44; },
        gauge: (g, o) => { const v = K.clamp(Number(o.value) || 0.7), dial = mesh(new T.TorusGeometry(0.16, 0.016, 16, 60, Math.PI), o.color || 'grey', 'solid'); dial.position.y = 0.08; g.add(dial);
          const needle = mesh(new T.BoxGeometry(0.15, 0.012, 0.012), o.accent || 'red', 'solid'); needle.geometry.translate(0.075, 0, 0); needle.position.y = 0.08; g.add(needle);
          g.userData.tick = (t) => { const u = K.back(K.seg(t - (g.userData.t0 || 0), 0.3, 1.6)); needle.rotation.z = Math.PI - Math.PI * v * u; }; return 0.28; },
        clock: (g, o) => { const f = mesh(new T.CylinderGeometry(0.15, 0.15, 0.02, 48), o.color || 'white'); f.rotation.x = Math.PI / 2; f.position.y = 0.18; g.add(f);
          const hand = mesh(new T.BoxGeometry(0.012, 0.12, 0.01), 'ink', 'solid'); hand.geometry.translate(0, 0.06, 0); hand.position.set(0, 0.18, 0.014); g.add(hand);
          const hand2 = mesh(new T.BoxGeometry(0.014, 0.08, 0.01), 'red', 'solid'); hand2.geometry.translate(0, 0.04, 0); hand2.position.set(0, 0.18, 0.016); g.add(hand2);
          g.userData.tick = (t) => { hand.rotation.z = -t * 1.6; hand2.rotation.z = -t * 0.14 - 1; }; return 0.36; },
        arrow: (g, o) => { const s = mesh(new T.BoxGeometry(0.26, 0.04, 0.04), o.color || 'amber', 'solid'); s.position.y = 0.16; g.add(s); const hd = mesh(new T.ConeGeometry(0.06, 0.12, 4), o.color || 'amber', 'solid'); hd.rotation.z = -Math.PI / 2; hd.position.set(0.19, 0.16, 0); g.add(hd);
          g.rotation.y = (Number(o.turn) || 0) * Math.PI / 180; return 0.26; },
        question: (g, o) => { const arc = mesh(new T.TorusGeometry(0.075, 0.024, 16, 40, Math.PI * 1.35), o.color || 'amber', 'solid'); arc.position.y = 0.31; arc.rotation.z = -Math.PI * 0.35; g.add(arc);
          const stem = mesh(new T.BoxGeometry(0.046, 0.09, 0.046), o.color || 'amber', 'solid'); stem.position.y = 0.17; g.add(stem); const dot = mesh(new T.SphereGeometry(0.03, 20, 14), o.color || 'amber', 'solid'); dot.position.y = 0.06; g.add(dot); return 0.42; },
        check: (g, o) => { const a = mesh(new T.BoxGeometry(0.1, 0.04, 0.04), o.color || 'green', 'solid'); a.position.set(-0.06, 0.13, 0); a.rotation.z = -0.8; g.add(a); const b = mesh(new T.BoxGeometry(0.24, 0.04, 0.04), o.color || 'green', 'solid'); b.position.set(0.05, 0.19, 0); b.rotation.z = 0.9; g.add(b); return 0.34; },
        cross: (g, o) => { [0.78, -0.78].forEach((r) => { const a = mesh(new T.BoxGeometry(0.28, 0.045, 0.045), o.color || 'red', 'solid'); a.position.y = 0.18; a.rotation.z = r; g.add(a); }); return 0.34; },
        signal: (g, o) => { const core = mesh(new T.SphereGeometry(0.04, 20, 14), o.color || 'red', 'solid'); core.position.y = 0.2; g.add(core); const rings = [0, 1, 2].map((k) => { const r = new T.Mesh(new T.TorusGeometry(0.1, 0.006, 8, 48), new T.MeshBasicMaterial({ color: hex(o.color, PAL.red), transparent: true })); r.position.y = 0.2; g.add(r); return r; });
          g.userData.tick = (t) => rings.forEach((r, k) => { const ph = (t * 0.7 + k / 3) % 1; r.scale.setScalar(0.4 + ph * 1.8); r.material.opacity = (1 - ph) * 0.8; }); return 0.44; },
        extrude: (g, o) => { const pts = (Array.isArray(o.points) ? o.points : []).filter((p) => Array.isArray(p) && p.length >= 2).slice(0, 24); if (pts.length < 3) return BUILD.box(g, o);
          const xs = pts.map((p) => Number(p[0]) || 0), ys = pts.map((p) => Number(p[1]) || 0), w = Math.max(...xs) - Math.min(...xs) || 1, h = Math.max(...ys) - Math.min(...ys) || 1, k = 0.4 / Math.max(w, h);
          const sh = new T.Shape(); pts.forEach((p, i) => { const x = ((Number(p[0]) || 0) - Math.min(...xs) - w / 2) * k, y = ((Number(p[1]) || 0) - Math.min(...ys)) * k; i ? sh.lineTo(x, y) : sh.moveTo(x, y); }); sh.closePath();
          const m = mesh(new T.ExtrudeGeometry(sh, { depth: K.clamp(Number(o.depth) || 0.04, 0.01, 0.2), bevelEnabled: false }), o.color); m.position.y = 0.02; g.add(m); return h * k + 0.04; },
        lathe: (g, o) => { const pr = (Array.isArray(o.profile) ? o.profile : []).filter((p) => Array.isArray(p) && p.length >= 2).slice(0, 24); if (pr.length < 2) return BUILD.cylinder(g, o);
          const mr = Math.max(...pr.map((p) => Math.abs(Number(p[0]) || 0)), 1e-6), ys = pr.map((p) => Number(p[1]) || 0), h = Math.max(...ys) - Math.min(...ys) || 1, k = 0.4 / Math.max(h, mr * 2);
          const m = mesh(new T.LatheGeometry(pr.map((p) => new T.Vector2(Math.abs(Number(p[0]) || 0) * k, ((Number(p[1]) || 0) - Math.min(...ys)) * k)), 64), o.color); m.material.side = T.DoubleSide; g.add(m); return h * k + 0.02; },
      };

      const items = OBJ.map((o, i) => {
        const g = new T.Group(), kind = BUILD[o.kind] ? o.kind : 'box';
        if (S.pool && !['path'].includes(o.kind)) g.userData.pool = S.pool(o.color || 'white');
        const top = BUILD[kind](g, o) || 0.3, sc = SCALE * K.clamp(({ s: 0.75, m: 1, l: 1.35 })[o.size] || Number(o.size) || 1, 0.5, 1.6);
        const home = g.userData.absolute ? new T.Vector3(0, 0, 0) : new T.Vector3(px(o), 0, pz(o));
        if (!g.userData.absolute) { g.scale.setScalar(sc); const p = plate(o.label); if (p) { p.position.set(0, 0.004, 0.24 / sc + 0.02); p.scale.setScalar(1 / sc * (PORTRAIT ? 0.8 : 1)); g.add(p); } }
        g.userData.t0 = enterOf(o, i); scene.add(g);
        return { g, o, home, top: top * sc, t0: g.userData.t0, motion: ['rise', 'drop', 'fly', 'grow', 'fade'].includes(o.motion) ? o.motion : (kind === 'airliner' ? 'fly' : 'rise') };
      });
      // frame whatever is there: the middle and the spread of the objects decide the camera, for both orientations
      const xs = items.filter((it) => !it.g.userData.absolute).map((it) => it.home.x), cx = xs.length ? (Math.min(...xs) + Math.max(...xs)) / 2 : 0;
      const span = xs.length ? Math.max(...xs) - Math.min(...xs) : 0, topY = Math.max(0.35, ...items.map((it) => it.top));
      const dist0 = (PORTRAIT ? 2.8 : 1.6) + span * (PORTRAIT ? 1.5 : 0.6), CAM = ['dolly', 'orbit', 'crane', 'track'].includes(C.camera) ? C.camera : 'dolly';

      return function update(t) {
        if (lamp && lampXZ) { const sw = Math.sin(t * 0.38 + 0.4) * 0.9; lampXZ.set(sw, -1.7); }
        items.forEach((it) => {
          const u = K.easeOut(K.seg(t, it.t0, it.t0 + 0.8)), g = it.g; g.visible = t >= it.t0 - 0.02;
          if (!g.userData.absolute) {
            g.position.copy(it.home);
            if (it.motion === 'rise') g.position.y = K.lerp(-it.top - 0.05, 0, u);
            else if (it.motion === 'drop') g.position.y = K.lerp(1.4, 0, K.back(K.seg(t, it.t0, it.t0 + 0.9), 1.1));
            else if (it.motion === 'fly') { g.position.x = K.lerp(it.home.x - 1.8, it.home.x, u); g.position.y = K.lerp(0.35, 0, u); }
            else if (it.motion === 'grow') { const s = Math.max(0.001, K.back(K.seg(t, it.t0, it.t0 + 0.8))); g.scale.setScalar(s * SCALE * K.clamp(({ s: 0.75, m: 1, l: 1.35 })[it.o.size] || Number(it.o.size) || 1, 0.5, 1.6)); }
          }
          if (g.userData.tick) g.userData.tick(t);
          const pl = g.userData.pool;                    // light through the glass lands on the table, away from the lamp
          if (pl) { const o = new T.Vector2(g.position.x, g.position.z), dir = o.clone().sub(lampXZ).normalize(), rad = 0.09 * g.scale.x, cc = o.clone().add(dir.clone().multiplyScalar(rad + 0.2));
            pl.position.x = cc.x; pl.position.z = cc.y; pl.rotation.z = -Math.atan2(dir.y, dir.x) + Math.PI / 2; pl.scale.set(rad * 3.2, rad * 4.6, 1);
            const k = g.visible ? K.clamp((t - it.t0) / 0.8) : 0; pl.material.color.set(hex(it.o.color, '#ffffff')).multiplyScalar(0.55 * k); pl.visible = k > 0.01; }
        });
        if (lamp) { const sw = Math.sin(t * 0.38 + 0.4) * 0.9; lamp.position.set(sw, 2.3, -1.7); lampXZ.set(sw, -1.7); }
        const u = K.ease(K.seg(t, 0.2, D)), drift = Math.sin(t * 0.3) * 0.03, ty = LOOKNAME === 'glass' ? Math.min(0.34, topY * 0.62) : Math.min(0.3, topY * 0.5);
        // glass: eye level with the subject, so the back-lit band is BEHIND it and shines through; other looks look down a little
        const gl = LOOKNAME === 'glass';
        let x = cx + drift + K.lerp(0, 0.08, u), y = PORTRAIT ? K.lerp(gl ? 0.6 : 0.95, gl ? 0.5 : 0.8, u) : K.lerp(gl ? 0.44 : 0.68, gl ? 0.38 : 0.56, u), z = K.lerp(dist0, dist0 * 0.78, u);
        if (CAM === 'orbit') { const a = K.lerp(-0.28, 0.28, u); x = cx + Math.sin(a) * dist0 * 0.9; z = Math.cos(a) * dist0 * 0.9; }
        else if (CAM === 'crane') { y = K.lerp(1.7, 0.6, u); z = dist0 * 0.92; }
        else if (CAM === 'track') { x = cx + K.lerp(-0.35, 0.35, u); z = dist0 * 0.9; }
        S.cam.pos.set(x, y, z); S.cam.target.set(cx, ty, 0); S.cam.fov = PORTRAIT ? L.fov + 4 : L.fov;
        S.cam.focus = new T.Vector3(cx, ty, 0.05); S.cam.aperture = LOOKNAME === 'blueprint' ? 0 : K.lerp(0.006, 0.012, u);
      };
    },

    sound(k) {
      k.bed('room', 0, D, { gain: 0.7 }); k.bed('pad', 0.2, D, { gain: 0.9, notes: LOOKNAME === 'neon' ? ['C3', 'G3', 'D#4'] : ['D3', 'A3', 'F#4'] });
      OBJ.forEach((o, i) => k.play(o.kind === 'fragments' ? 'chime' : 'clink', enterOf(o, i) + 0.1, { gain: 0.45, f: ['E7', 'G7', 'C7', 'D7'][i % 4], pan: (i % 2 ? 0.4 : -0.4) }));
    },
  };
})();
