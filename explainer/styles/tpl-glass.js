/* tpl-glass - the Glass and Light look, filled from data (window.SCENE_DATA), for the Video Factory.
 *
 * SCENE_DATA = {
 *   duration: 14,                                   // seconds (the scene's narration length)
 *   kicker: "HOW BLENDER MCP WORKS",                // small line above every caption (optional)
 *   jar: "BLENDER",                                  // label printed on the jar
 *   pours: [ {label: "YOUR ASK", color: "amber", title: "You ask", line: "Plain words go to Claude"} ],   // 1-3, in order
 *   mix:   {title: "Blender runs it", line: "..."},  // optional: lid on, shaken, one milky colour
 *   fix:   {label: "FIX", color: "cyan", title: "It looks, then fixes", line: "..."},   // optional: drops clear it
 *   final_color: "green"                             // the colour it ends on after the mix or the fix
 * }
 * colours: amber orange red pink violet blue cyan teal green yellow white
 */
(function () {
  window.STYLES = window.STYLES || {};
  const SD = window.SCENE_DATA || {};
  const HEX = { amber: '#ffb52e', orange: '#ff8a3d', red: '#ff4a4a', pink: '#ff7fbf', violet: '#a77bff', blue: '#4f9bff', cyan: '#8af3ff',
    teal: '#22c9c0', green: '#22e0b0', yellow: '#ffe14a', white: '#f4f7fb' };
  const col = (c, d) => HEX[String(c || '').toLowerCase()] || HEX[d];
  const str = (s, n) => String(s || '').trim().slice(0, n);
  const POURS = (Array.isArray(SD.pours) && SD.pours.length ? SD.pours : [{ label: 'INPUT', color: 'amber', title: 'Step one' }]).slice(0, 3)
    .map((p, i) => ({ label: str(p.label, 12).toUpperCase() || 'STEP ' + (i + 1), color: col(p.color, ['amber', 'blue', 'violet'][i]), title: str(p.title, 30), line: str(p.line, 60) }));
  const MIX = SD.mix ? { title: str(SD.mix.title, 30), line: str(SD.mix.line, 60) } : null;
  const FIX = SD.fix ? { label: str(SD.fix.label, 8).toUpperCase() || 'FIX', color: col(SD.fix.color, 'cyan'), title: str(SD.fix.title, 30), line: str(SD.fix.line, 60) } : null;
  const FINAL = col(SD.final_color, 'green');
  const JAR = str(SD.jar, 10).toUpperCase() || 'RESULT';
  const KICKER = str(SD.kicker, 34).toUpperCase();
  const D = Math.max(4, Math.min(60, Number(SD.duration) || 12));

  // steps and their windows, scaled to the duration
  const STEPS = [...POURS.map((p) => ({ kind: 'pour', ...p })), ...(MIX ? [{ kind: 'mix', ...MIX }] : []), ...(FIX ? [{ kind: 'fix', ...FIX }] : [])];
  const T0 = 0.25, span = (D - T0) / STEPS.length;
  STEPS.forEach((s, i) => { s.a = T0 + i * span; s.b = s.a + span; });
  const at = (s, u) => s.a + (s.b - s.a) * u;
  const pourSeq = (s) => ({ lift: [at(s, 0.02), at(s, 0.25)], pour: [at(s, 0.25), at(s, 0.75)], back: [at(s, 0.75), at(s, 0.97)] });
  const mixStep = STEPS.find((s) => s.kind === 'mix'), fixStep = STEPS.find((s) => s.kind === 'fix');
  const LID = mixStep ? { down: [at(mixStep, 0.02), at(mixStep, 0.15)], shake: [at(mixStep, 0.18), at(mixStep, 0.72)], up: [at(mixStep, 0.8), at(mixStep, 0.97)] } : null;
  const VIAL = fixStep ? { lift: [at(fixStep, 0.02), at(fixStep, 0.3)], drops: [0.36, 0.46, 0.56].map((u) => at(fixStep, u)), back: [at(fixStep, 0.68), at(fixStep, 0.95)] } : null;
  const CLEAR = fixStep ? [at(fixStep, 0.38), at(fixStep, 0.85)] : mixStep ? [at(mixStep, 0.72), at(mixStep, 0.95)] : null;
  const SANS = '"Inter", "Segoe UI", sans-serif';
  const KK = () => window.K;

  window.STYLES['tpl-glass'] = {
    name: 'Glass and Light (template)', duration: D, fps: 30, samples: 32, shutter: 0.5,
    fonts: [`700 80px ${SANS}`, `500 40px ${SANS}`, `800 30px ${SANS}`],
    finish: { exposure: 1.0, vignette: 0.5, grain: 0.022, contrast: 1.08, sat: 1.05, lift: [0.0, 0.004, 0.01], gain: [1.0, 1.0, 1.03] },

    overlay(g, t, W, H) {
      const K = KK();
      STEPS.forEach((b, i) => {
        if (!b.title) return;
        const a = Math.min(K.seg(t, b.a, b.a + 0.4), 1 - K.seg(t, b.b - 0.3, b.b));
        if (a <= 0) return;
        const y = H - 110 + (1 - K.easeOut(a)) * 18;
        const grd = g.createLinearGradient(0, H - 330, 0, H); grd.addColorStop(0, 'rgba(0,0,0,0)'); grd.addColorStop(1, `rgba(0,0,0,${0.55 * a})`);
        g.fillStyle = grd; g.fillRect(0, H - 330, W, 330);
        g.globalAlpha = a; g.shadowColor = 'rgba(0,0,0,0.6)'; g.shadowBlur = 12;
        g.fillStyle = '#9fe9ff'; g.font = `800 30px ${SANS}`; g.letterSpacing = '4px';
        g.fillText((KICKER ? KICKER + '  ·  ' : '') + `${i + 1} / ${STEPS.length}`, 110, y - (b.line ? 130 : 76));
        g.letterSpacing = '0px'; g.fillStyle = '#ffffff'; g.font = `700 80px ${SANS}`; g.fillText(b.title, 106, b.line ? y - 50 : y + 4);
        if (b.line) { g.fillStyle = 'rgba(255,255,255,0.86)'; g.font = `500 40px ${SANS}`; g.fillText(b.line, 110, y + 6); }
        g.globalAlpha = 1; g.shadowBlur = 0;
      });
    },

    build(S) {
      const T = S.THREE, K = S.K, scene = S.scene, R = S.renderer;
      scene.background = new T.Color('#050608');

      // environment: dark room, bright horizon, two softboxes (white rims on every rounded edge)
      const envScene = new T.Scene(); envScene.background = new T.Color('#020203');
      const glow = (w, h, x, y, z, ry, c, k) => { const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color(c).multiplyScalar(k), side: T.DoubleSide })); m.position.set(x, y, z); m.rotation.y = ry; envScene.add(m); };
      glow(30, 2.2, 0, 0.6, -8, 0, '#fff3e0', 2.2); glow(2.2, 4, -5, 2, 1, Math.PI / 2, '#ffffff', 6); glow(2.2, 4, 5, 2, 1, -Math.PI / 2, '#ffffff', 5); glow(3, 1.5, 0, 4, 4, Math.PI, '#ffffff', 1.5);
      scene.environment = new T.PMREMGenerator(R).fromScene(envScene, 0.03).texture;

      const back = new T.Mesh(new T.PlaneGeometry(14, 6), new T.MeshBasicMaterial({ map: K.canvas(1024, 512, (g, w, h) => {
        const gr = g.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, '#010102'); gr.addColorStop(0.5, '#040508'); gr.addColorStop(0.585, '#2c3340'); gr.addColorStop(0.635, '#fff1dc'); gr.addColorStop(0.675, '#8d98aa'); gr.addColorStop(0.73, '#14171d'); gr.addColorStop(1, '#050608');
        g.fillStyle = gr; g.fillRect(0, 0, w, h);
        for (let i = 0; i < 9; i++) { const x = w * (0.1 + i * 0.1) + (i % 2) * 20; g.fillStyle = i % 3 === 0 ? 'rgba(0,0,0,0.55)' : 'rgba(0,0,0,0.25)'; g.fillRect(x, h * 0.45, 10 + (i % 3) * 8, h * 0.35); }
        const v = g.createRadialGradient(w / 2, h * 0.64, 10, w / 2, h * 0.64, w * 0.6); v.addColorStop(0, 'rgba(0,0,0,0)'); v.addColorStop(1, 'rgba(0,0,0,0.7)'); g.fillStyle = v; g.fillRect(0, 0, w, h);
      }) }));
      back.position.set(0, 1.2, -2.6); scene.add(back);
      const stone = K.canvas(1024, 1024, (g, w, h) => {
        g.fillStyle = '#0c0d0f'; g.fillRect(0, 0, w, h);
        const r = K.rng(3); for (let i = 0; i < 9000; i++) { const v = 12 + r() * 18; g.fillStyle = `rgba(${v},${v},${v + 3},${0.25 + r() * 0.3})`; g.fillRect(r() * w, r() * h, 1 + r() * 3, 1 + r() * 3); }
      });
      stone.wrapS = stone.wrapT = T.RepeatWrapping; stone.repeat.set(3, 3);
      const table = new T.Mesh(new T.PlaneGeometry(10, 10), new T.MeshStandardMaterial({ map: stone, roughness: 0.38, envMapIntensity: 0.12 }));
      table.rotation.x = -Math.PI / 2; table.receiveShadow = true; scene.add(table);

      const glassShell = () => new T.MeshPhysicalMaterial({ color: '#000000', roughness: 0.04, clearcoat: 1, clearcoatRoughness: 0.03, envMapIntensity: 2.2,
        transparent: true, blending: T.AdditiveBlending, depthWrite: false, side: T.DoubleSide, specularIntensity: 1 });
      const glassSolid = () => new T.MeshPhysicalMaterial({ color: '#ffffff', transmission: 1, thickness: 0.06, ior: 1.5, roughness: 0.02, envMapIntensity: 1.5, dispersion: 0.4 });
      const liquidMat = (c) => new T.MeshPhysicalMaterial({ color: new T.Color(c).lerp(new T.Color('#ffffff'), 0.55), transmission: 0.9, thickness: 0.35, ior: 1.34,
        attenuationColor: new T.Color(c), attenuationDistance: 0.4, roughness: 0.03, envMapIntensity: 1.2 });
      const steel = new T.MeshStandardMaterial({ color: '#b9bec4', metalness: 1, roughness: 0.32, envMapIntensity: 1.4 });
      const fit = (g, text, w, h, weight = 800) => { let s = h * 0.7; g.font = `${weight} ${Math.round(s)}px ${SANS}`; const m = g.measureText(text).width;
        if (m > w * 0.86) { s *= (w * 0.86) / m; g.font = `${weight} ${Math.round(s)}px ${SANS}`; } g.fillStyle = '#ffffff'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(text, w / 2, h * 0.55); };
      const print = (r, y, h, arc, draw, px = 512) => {
        const tex = K.canvas(Math.round(px * arc * r / h) || 64, px, (g, w, hh) => { g.clearRect(0, 0, w, hh); draw(g, w, hh); });
        const m = new T.Mesh(new T.CylinderGeometry(r, r, h, 48, 1, true, -arc / 2, arc), new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false }));
        m.position.y = y + h / 2; return m;
      };
      const lathe = (pts, seg = 96) => new T.LatheGeometry(pts.map(([x, y]) => new T.Vector2(x, y)), seg);
      function vessel({ r, h, neck = null, foot = 0.035, wall = 0.006 }) {
        const g = new T.Group(), outer = [], inner = [];
        if (!neck) { outer.push([r, foot], [r, h], [r + 0.004, h + 0.004]); inner.push([r - wall, h], [r - wall, foot + 0.002]); }
        else {
          const [nr, nh, sh] = neck;
          for (let k = 0; k <= 12; k++) { const u = k / 12; outer.push([K.lerp(r, nr, K.smooth(u)), sh + (nh - 0.05 - sh) * u]); }
          outer.unshift([r, foot]); outer.push([nr, nh], [nr + 0.006, nh + 0.004]);
          inner.push([nr - wall, nh]); for (let k = 12; k >= 0; k--) { const u = k / 12; inner.push([K.lerp(r, nr, K.smooth(u)) - wall, sh + (nh - 0.05 - sh) * u]); } inner.push([r - wall, foot + 0.002]);
        }
        const shell = new T.Mesh(lathe([...outer, ...inner]), glassShell()); shell.renderOrder = 2; g.add(shell);
        const ft = new T.Mesh(new T.CylinderGeometry(r, r * 0.98, foot, 96), glassSolid()); ft.position.y = foot / 2; g.add(ft);
        g.userData = { r, h, foot, inner: r - wall }; return g;
      }
      function liquid(r, c) {
        const g = new T.Group(), mat = liquidMat(c);
        const body = new T.Mesh(new T.CylinderGeometry(r, r, 1, 96, 1), mat); g.add(body);
        const men = new T.Mesh(lathe([[r * 0.86, 0], [r * 0.95, 0.002], [r * 0.99, 0.006], [r, 0.012], [r, 0]], 96), mat); g.add(men);
        g.userData = { body, men, mat, set(h, y0 = 0) { g.position.y = y0; body.scale.y = Math.max(0.0005, h); body.position.y = h / 2; men.position.y = h; g.visible = h > 0.001; } };
        return g;
      }

      const jar = vessel({ r: 0.2, h: 0.5, foot: 0.045 }); scene.add(jar);
      const JR = jar.userData.inner, FT = jar.userData.foot;
      jar.add(print(0.201, 0.08, 0.36, 1.2, (g, w, h) => {
        g.fillStyle = 'rgba(255,255,255,0.9)'; g.font = `600 ${Math.round(h * 0.045)}px ${SANS}`;
        for (let k = 0; k <= 8; k++) { const y = h - (k / 8) * h * 0.96 - 4; g.fillRect(w * 0.08, y, k % 2 ? w * 0.05 : w * 0.1, 3); if (k % 2 === 0 && k) g.fillText(`${k * 50}`, w * 0.2, y + 8); }
      }));
      jar.add(print(0.201, 0.41, 0.075, 1.6, (g, w, h) => fit(g, JAR, w, h), 256));
      const layers = POURS.map((p) => liquid(JR - 0.001, p.color)); layers.forEach((l) => jar.add(l));
      const LAYER_H = 0.3 / POURS.length;
      const lid = new T.Mesh(new T.CylinderGeometry(0.212, 0.212, 0.04, 96), steel); lid.castShadow = true; scene.add(lid);
      const knob = new T.Mesh(new T.CylinderGeometry(0.03, 0.04, 0.03, 48), steel); knob.position.y = 0.035; lid.add(knob);

      const mkBottle = (c, name, scale = 1) => {
        const b = vessel({ r: 0.085, h: 0.38, neck: [0.024, 0.4, 0.24], foot: 0.03 });
        const liq = liquid(0.078, c); b.add(liq);
        b.add(print(0.0855, 0.17, 0.06, 2.4, (g, w, h) => fit(g, name, w, h), 256));
        b.scale.setScalar(scale); scene.add(b); b.userData.liq = liq; return b;
      };
      const RESTS = [[-0.62, 0.05, -1], [0.62, 0.0, 1], [-0.95, -0.3, -1]];
      const bottles = POURS.map((p, i) => ({ b: mkBottle(p.color, p.label), rest: new T.Vector3(RESTS[i][0], 0, RESTS[i][1]), side: RESTS[i][2], seq: pourSeq(STEPS[i]), p }));
      const vial = FIX ? mkBottle(FIX.color, FIX.label, 0.5) : null;
      const VREST = new T.Vector3(0.42, 0, 0.36);
      if (vial) vial.position.copy(VREST);

      const streamMat = liquidMat(POURS[0].color);
      const stream = new T.Mesh(new T.CylinderGeometry(0.006, 0.0045, 1, 16, 8), streamMat); scene.add(stream);
      const rings = [0, 1, 2].map(() => { const m = new T.Mesh(new T.TorusGeometry(1, 0.06, 6, 64), new T.MeshBasicMaterial({ color: '#ffffff', transparent: true, blending: T.AdditiveBlending, depthWrite: false })); m.rotation.x = Math.PI / 2; scene.add(m); return m; });
      const drops = VIAL ? VIAL.drops.map(() => { const m = new T.Mesh(new T.SphereGeometry(0.015, 20, 14), liquidMat(FIX.color)); scene.add(m); return m; }) : [];

      const lamp = new T.SpotLight('#fff1dc', 90, 0, 0.75, 0.6, 2);
      lamp.castShadow = true; lamp.shadow.mapSize.set(2048, 2048); lamp.shadow.bias = -0.0004; lamp.shadow.normalBias = 0.02;
      scene.add(lamp, lamp.target); lamp.target.position.set(0, 0, 0.5); S.softLight(lamp, 0.25);
      scene.add(new T.HemisphereLight('#a8b8d0', '#050505', 0.07));
      const rimL = new T.DirectionalLight('#ffffff', 0.6); rimL.position.set(-3, 1.2, 0.4); scene.add(rimL);
      const rimR = new T.DirectionalLight('#ffffff', 0.5); rimR.position.set(3, 1.2, 0.2); scene.add(rimR);
      const front = new T.DirectionalLight('#fff4e6', 0.4); front.position.set(0.3, 1.0, 3); scene.add(front);

      const caustic = K.canvas(512, 512, (g, w, h) => {
        const rg = g.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2); rg.addColorStop(0, 'rgba(255,255,255,0.9)'); rg.addColorStop(0.45, 'rgba(255,255,255,0.35)'); rg.addColorStop(1, 'rgba(255,255,255,0)');
        g.fillStyle = rg; g.fillRect(0, 0, w, h);
        const r = K.rng(11); g.globalCompositeOperation = 'lighter';
        for (let k = 0; k < 16; k++) { const rr = w * (0.12 + r() * 0.3), a0 = r() * 6.28, sp = 0.6 + r() * 1.4; g.strokeStyle = `rgba(255,255,255,${0.25 + r() * 0.45})`; g.lineWidth = 1.5 + r() * 3;
          g.beginPath(); for (let s = 0; s <= 40; s++) { const a = a0 + (s / 40) * sp, wob = Math.sin(s * 0.7 + k) * w * 0.02; g.lineTo(w / 2 + Math.cos(a) * (rr + wob), h / 2 + Math.sin(a) * (rr + wob) * 0.8); } g.stroke(); }
      });
      const pool = () => { const m = new T.Mesh(new T.PlaneGeometry(1, 1), new T.MeshBasicMaterial({ map: caustic, transparent: true, blending: T.AdditiveBlending, depthWrite: false })); m.rotation.x = -Math.PI / 2; m.position.y = 0.002; scene.add(m); return m; };
      const jarPool = pool(), bPools = bottles.map(() => pool()), vPool = vial ? pool() : null;
      const lampXZ = new T.Vector2();
      function placePool(p, obj, radius, strength, c) {
        const o = new T.Vector2(obj.position.x, obj.position.z), dir = o.clone().sub(lampXZ).normalize(), cc = o.clone().add(dir.clone().multiplyScalar(radius + 0.22));
        p.position.x = cc.x; p.position.z = cc.y; p.rotation.z = -Math.atan2(dir.y, dir.x) + Math.PI / 2; p.scale.set(radius * 3.2, radius * 4.6, 1);
        p.material.color.set(c).multiplyScalar(strength); p.visible = strength > 0.01;
      }

      const lipLocal = new T.Vector3(0, 0.405, 0), tmpV = new T.Vector3();
      function pourPose(side, angle, lip, H) { const rz = side * angle, n = new T.Vector3(-Math.sin(rz) * H, Math.cos(rz) * H, 0); return { pos: lip.clone().sub(n), rz }; }
      function animBottle(b, rest, side, seq, t, scale = 1, lipY = 0.7) {
        const H = 0.405 * scale, lip = new T.Vector3(side * 0.05, lipY, 0.0);
        const up = K.seg(t, seq.lift[0], seq.lift[1]), dn = K.seg(t, seq.back[0], seq.back[1]);
        const tip = K.lerp(1.72, 2.1, K.smooth(K.seg(t, seq.pour[0], seq.pour[1])));
        const k = K.ease(up) * (1 - K.ease(dn)), pose = pourPose(side, tip, lip, H), a = K.ease(K.seg(k, 0.25, 1));
        b.position.copy(rest).lerp(pose.pos, K.ease(k)); b.position.y += Math.sin(Math.PI * k) * 0.1; b.position.z = K.lerp(rest.z, 0, K.ease(k));
        b.rotation.z = pose.rz * a; return k;
      }
      const fillOf = (i, t) => K.smooth(K.seg(t, bottles[i].seq.pour[0] + 0.12, bottles[i].seq.pour[1]));
      let topY = FT;

      return function update(t) {
        const sw = Math.sin(t * 0.38 + 0.4) * 0.9; lamp.position.set(sw, 2.3, -1.7); lampXZ.set(sw, -1.7);
        const mix = LID ? K.smooth(K.seg(t, LID.shake[0] + 0.15, LID.shake[1] - 0.15)) : 0;
        const clear = CLEAR ? K.smooth(K.seg(t, CLEAR[0], CLEAR[1])) : 0;

        // shaking: lid on, jar lifted and shaken hard, set down
        let lidIn = 0;
        if (LID) {
          const sk = K.seg(t, LID.shake[0], LID.shake[1]), on = sk > 0 && sk < 1 ? 1 : 0;
          jar.position.set(Math.sin(t * 38) * 0.025 * Math.sqrt(Math.sin(Math.PI * sk)) * on, 0.09 * Math.sin(Math.PI * sk) * on, 0);
          jar.rotation.z = Math.sin(t * 31 + 1) * 0.07 * on * Math.sqrt(Math.sin(Math.PI * sk)); jar.rotation.x = Math.sin(t * 27) * 0.03 * on;
          lidIn = K.ease(K.seg(t, LID.down[0], LID.down[1])) * (1 - K.ease(K.seg(t, LID.up[0], LID.up[1])));
        }
        lid.visible = lidIn > 0.001; jar.updateMatrixWorld();
        tmpV.set(0, 0.52 + (1 - lidIn) * 0.35, 0); jar.localToWorld(tmpV); lid.position.copy(tmpV); lid.rotation.copy(jar.rotation); lid.position.x += (1 - lidIn) * 0.35;

        // layers: sharp boundaries, then one milky colour when shaken, then clear to the final colour
        const mixed = POURS.reduce((c, p) => c.add(new T.Color(p.color)), new T.Color(0, 0, 0)).multiplyScalar(1 / POURS.length).lerp(new T.Color('#ffffff'), 0.45);
        let y = FT;
        layers.forEach((L, i) => {
          const h = LAYER_H * fillOf(i, t); L.userData.set(h, y); y += h;
          const c = new T.Color(POURS[i].color).lerp(mixed, mix).lerp(new T.Color(FINAL), clear);
          const m = L.userData.mat; m.attenuationColor.copy(c); m.color.copy(c).lerp(new T.Color('#ffffff'), 0.55 - 0.25 * mix * (1 - clear));
          m.transmission = 0.9 - 0.5 * mix * (1 - clear); m.roughness = 0.03 + 0.35 * mix * (1 - clear); m.attenuationDistance = 0.4 + 0.3 * mix * (1 - clear);
          L.userData.men.visible = i === layers.length - 1 || LAYER_H * fillOf(i + 1, t) < 0.002;
        });
        topY = jar.position.y + y;

        // bottles pour in turn
        let land = null, active = null;
        bottles.forEach((B, i) => {
          const k = animBottle(B.b, B.rest, B.side, B.seq, t);
          const f = fillOf(i, t), L = B.b.userData.liq, h = K.lerp(0.2, 0.05, f), tilt = K.smooth(K.clamp(Math.abs(B.b.rotation.z) / 1.6));
          L.userData.set(h, 0.03 + tilt * Math.max(0, 0.2 - h) * 0.6);
          placePool(bPools[i], B.b, 0.085, 1.4 * (1 - f * 0.6) * (1 - k), B.p.color);
          if (t > B.seq.pour[0] && t < B.seq.pour[1]) active = B;
        });
        stream.visible = !!active;
        if (active) {
          active.b.updateMatrixWorld(); const lip = active.b.localToWorld(lipLocal.clone()), y1 = topY + 0.004, len = Math.max(0.01, lip.y - y1);
          stream.position.set(lip.x + Math.sin(t * 9) * 0.002, y1 + len / 2, lip.z); stream.scale.set(1, len, 1);
          streamMat.attenuationColor.set(active.p.color); streamMat.color.set(active.p.color).lerp(new T.Color('#ffffff'), 0.4);
          land = { x: lip.x, z: lip.z, y: y1, t0: active.seq.pour[0] };
        }
        if (vial) {
          const k = animBottle(vial, VREST, 1, { lift: VIAL.lift, pour: [VIAL.lift[1], VIAL.back[0]], back: VIAL.back }, t, 0.5, 0.515);
          placePool(vPool, vial, 0.045, 1.0 * (1 - k), FIX.color);
          vial.updateMatrixWorld(); const lip = vial.localToWorld(lipLocal.clone());
          drops.forEach((d, i) => { const dt = t - VIAL.drops[i], yy = lip.y - 4.9 * dt * dt; d.visible = dt > 0 && yy > topY; d.position.set(lip.x, yy, lip.z);
            if (dt > 0 && yy <= topY && dt < 0.9) land = { x: lip.x, z: lip.z, y: topY + 0.003, t0: VIAL.drops[i] + Math.sqrt(Math.max(0, lip.y - topY) / 4.9) }; });
        }
        rings.forEach((rg, k) => {
          if (!land) { rg.visible = false; return; }
          const ph = ((t - land.t0) * 1.6 + k / 3) % 1; rg.visible = t > land.t0;
          rg.position.set(K.clamp(land.x, -JR * 0.5, JR * 0.5) + jar.position.x, land.y, land.z); const s = 0.012 + ph * 0.13; rg.scale.set(s, s, 0.06); rg.material.opacity = (1 - ph) * 0.35;
        });
        const top = layers[layers.length - 1].userData.mat.attenuationColor;
        placePool(jarPool, jar, 0.2, 0.3 + 5 * (topY - jar.position.y - FT) * (1 + 0.6 * clear) * (1 - 0.5 * mix * (1 - clear)), top);

        const u = K.ease(K.seg(t, 0.2, D)), drift = Math.sin(t * 0.3) * 0.04;
        S.cam.pos.set(K.lerp(0.0, 0.16, u) + drift, K.lerp(0.62, 0.46, u), K.lerp(2.75, 1.22, u));
        S.cam.target.set(K.lerp(0, 0.02, u), K.lerp(0.33, 0.27, u), 0);
        S.cam.focus = new T.Vector3(0, 0.25, 0.1); S.cam.fov = 30; S.cam.aperture = K.lerp(0.012, 0.02, u);
      };
    },

    sound(k) {
      k.bed('room', 0, D, { gain: 0.8 }); k.bed('pad', 0.2, D, { gain: 1, notes: ['D3', 'A3', 'F#4'] });
      STEPS.filter((s) => s.kind === 'pour').forEach((s, i) => { const q = pourSeq(s), pan = i % 2 ? 0.5 : -0.5;
        k.play('clink', q.lift[0] + 0.05, { gain: 0.5, f: ['E7', 'G7', 'B6'][i], pan }); k.play('pour', q.pour[0] + 0.1, { gain: 0.8, dur: q.pour[1] - q.pour[0] - 0.1 }); k.play('clink', q.back[1] - 0.05, { gain: 0.6, f: 'C7', pan }); });
      if (LID) { k.play('clank', LID.down[1], { gain: 0.9 }); k.play('slosh', LID.shake[0] + 0.1, { gain: 0.9, dur: LID.shake[1] - LID.shake[0] - 0.2, rate: 10 }); k.play('clink', LID.shake[1] + 0.05, { gain: 0.8, f: 'A6' }); k.play('clank', LID.up[0] + 0.05, { gain: 0.5, f: 700 }); }
      if (VIAL) { k.play('clink', VIAL.lift[0] + 0.05, { gain: 0.4, f: 'B7', pan: 0.4 }); VIAL.drops.forEach((t, i) => k.play('drop', t + 0.16, { gain: 0.9, f: 1700 + i * 200 })); }
      if (CLEAR) k.play('chime', CLEAR[1] - 0.2, { gain: 0.5, f: 'D7' });
    },
  };
})();
