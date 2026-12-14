/* plate-atlas: one picture (an Asset Bible reference picture) on a flat plane in 3D, filmed by a real camera move.
 * Owner 2026-12-01: "Load the Flow image into Atlas as a flat plane. Use Atlas's standard camera moves (dolly, pan, crane)
 * over it. Do not apply the CPU depth-parallax ... Let the Headless Chrome engine handle the movement."
 * window.STAGE_CONTENT = { src: 'styles/_plates/<key>.jpg', aspect: <picture w/h>, move: 'dolly'|'pan'|'crane'|'orbit'|'overhead',
 *                          duration, width, height }
 * The camera never shows past the picture's edge: every move is framed inside the plane with an overscan margin.
 */
(function () {
  const THREE = window.THREE, K = window.K;
  const C = window.STAGE_CONTENT || {};
  const D = Math.max(2, Math.min(20, Number(C.duration) || 6));
  const W = Number(C.width) || 1920, H = Number(C.height) || 1080, A = W / H;
  const MOVE = ['dolly', 'pan', 'crane', 'orbit', 'pull', 'close', 'overhead'].includes(C.move) ? C.move : 'dolly';
  const IA = Number(C.aspect) > 0 ? Number(C.aspect) : 16 / 9;
  const img = new Image();
  (window.STAGE_PRELOAD = window.STAGE_PRELOAD || []).push(new Promise((ok) => { img.onload = ok; img.onerror = ok; }));
  img.src = C.src;
  // owner 2026-12-03: "take some existing stills and make a photorealistic video out of it" - with C.depth (a greyscale
  // depth map, white = near) the picture is wrapped on a MESH shaped by its depth, so the camera moves through real geometry
  const dimg = C.depth ? new Image() : null;
  if (dimg) { (window.STAGE_PRELOAD = window.STAGE_PRELOAD || []).push(new Promise((ok) => { dimg.onload = ok; dimg.onerror = ok; })); dimg.src = C.depth; }
  const FOV = 30, TAN = Math.tan(FOV * Math.PI / 360), OVER = 1.06;
  const PW = 16, PH = PW / IA;                                   // the plane, in world units
  // the distance at which the frame just fits inside the plane (cover), with a little overscan
  const dFit = Math.min(PW / OVER / A, PH / OVER) / (2 * TAN);

  registerStyle({
    id: C.name || 'plate-atlas', name: 'Plate (' + MOVE + ')', duration: D, fonts: [],
    render: { samples: 1, shutter: 0, tone: 'neutral', exposure: 1.0, bloom: 0, vignette: 0.18, grain: 0.008, fov: FOV, background: '#000000', shadows: false },
    build(S) {
      const T = THREE, scene = S.scene, camera = S.camera;
      const tex = new T.Texture(img); tex.colorSpace = T.SRGBColorSpace; tex.anisotropy = 8; tex.needsUpdate = true;
      let geo = new T.PlaneGeometry(PW, PH);
      const DEEP = !!(dimg && dimg.width);
      if (DEEP) {   // displace a fine grid toward the camera by the depth (relief ~11% of the picture's width)
        const gx = 320, gy = Math.max(2, Math.round(gx / IA)); geo = new T.PlaneGeometry(PW, PH, gx, gy);
        const cv = document.createElement('canvas'); cv.width = gx + 1; cv.height = gy + 1;
        const g = cv.getContext('2d'); g.drawImage(dimg, 0, 0, gx + 1, gy + 1);
        const px = g.getImageData(0, 0, gx + 1, gy + 1).data, pos = geo.attributes.position, RELIEF = PW * 0.15;
        for (let i = 0; i < pos.count; i++) { const ix = i % (gx + 1), iy = Math.floor(i / (gx + 1));
          pos.setZ(i, (px[(iy * (gx + 1) + ix) * 4] / 255 - 0.5) * RELIEF); }
        pos.needsUpdate = true; geo.computeVertexNormals();
      }
      const plane = new T.Mesh(geo, new T.MeshBasicMaterial({ map: tex, toneMapped: false }));
      scene.add(plane);
      const slack = (d) => {                                     // how far the camera may slide at distance d and stay inside
        const vh = 2 * d * TAN, vw = vh * A;
        return [Math.max(0, (PW / OVER - vw) / 2), Math.max(0, (PH / OVER - vh) / 2)];
      };
      const update = (t) => {
        const u = K.ease.inOut(K.seg(t, 0, D));
        let x = 0, y = 0, z = dFit, tx = 0, ty = 0;
        const G = DEEP ? 1.8 : 1;                                // real depth: the camera may travel further (parallax is real)
        if (MOVE === 'dolly') {                                  // push in, drifting a touch toward the upper third
          z = K.lerp(dFit, dFit * (DEEP ? 0.62 : 0.78), u); const s = slack(z); x = s[0] * 0.25 * u; y = s[1] * 0.3 * u; tx = x; ty = y;
        } else if (MOVE === 'pull') {                            // pull back: from close to the whole picture
          z = K.lerp(dFit * (DEEP ? 0.6 : 0.78), dFit, u); const s = slack(z); x = s[0] * 0.2 * (1 - u); y = s[1] * 0.25 * (1 - u); tx = x; ty = y;
        } else if (MOVE === 'close') {                           // a close-up: tight on the upper third, creeping closer
          z = K.lerp(dFit * 0.55, dFit * 0.47, u); const s = slack(z); x = s[0] * 0.15; y = s[1] * 0.45; tx = x; ty = y;
        } else if (MOVE === 'pan') {                             // a lateral track across the picture
          z = dFit * 0.82; const s = slack(z); x = K.lerp(-s[0], s[0], u) * 0.9; tx = x;
        } else if (MOVE === 'crane') {                           // rise up the picture, the aim leading the camera a little
          z = dFit * 0.82; const s = slack(z); y = K.lerp(-0.3 * s[1], s[1], u) * 0.9; ty = K.lerp(-0.3 * s[1], s[1], Math.min(1, u * 1.08)) * 0.9; x = 0; tx = 0;   // starts near the middle: a low start cut faces off
        } else if (MOVE === 'overhead') {                        // owner 2026-12-07: from above, tilting down onto the picture (a vertical arc)
          // owner 2026-12-08 ("no overhead, dolly or orbit"): 13 deg read as a zoom - a real arc from high above down to eye level
          const a = K.lerp(0.26 * G, 0.02, u), d = dFit * K.lerp(0.62, 0.8, u); y = Math.sin(a) * d; z = Math.cos(a) * d; x = 0; tx = 0; ty = K.lerp(-0.06, 0, u) * PH;
        } else {                                                 // orbit: a slow arc, so the plane turns in perspective
          // owner 2026-12-08: +-11 deg read as a pan - a wider arc, closer in, so the picture visibly turns in depth
          const a = K.lerp(-0.2 * G, 0.2 * G, u), d = dFit * 0.66; x = Math.sin(a) * d; z = Math.cos(a) * d; tx = 0;
        }
        // the closest the camera may come: C.maxzoom (from the picture's resolution, stage_rung.render_plate); nearer smears it
        const zmin = dFit / (Number(C.maxzoom) > 1 ? Number(C.maxzoom) : 2.0);
        if (MOVE !== 'orbit' && MOVE !== 'overhead' && z < zmin) { z = zmin; const s = slack(z), cl = (v, m) => Math.max(-m, Math.min(m, v)); x = cl(x, s[0]); y = cl(y, s[1]); tx = cl(tx, s[0]); ty = cl(ty, s[1]); }
        K.look(camera, [x, y, z], [tx, ty, 0], FOV);
        K.focus(camera, [tx, ty, 0], 0);
      };
      return { update };
    },
  });
})();
