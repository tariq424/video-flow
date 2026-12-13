# explainer: 3D explainer clips made in code

Our own kit for short 3D explainer animations. It uses three.js in headless Chrome, renders to MP4 with ffmpeg,
and needs no npm packages, models, textures or sound files. The Video Factory uses it for `[STYLE:<name>]` scenes,
through `../explainer.py`.

| Path | What it is |
|---|---|
| `lib/stage.js` | Rendering kit. It averages many passes per frame for depth of field, motion blur, soft shadows and anti-aliasing, then applies a filmic finish. It also has card and texture helpers and a 2D caption overlay. |
| `lib/sound.js` | Synthesised sound kit with paper, glass, liquid and metal sounds, beds and a pad. It plays live or renders a WAV offline. Voice-over mode makes effects quieter and drops music. |
| `styles/tpl-paper-popup.js` | Paper Pop-Up, filled from data: 1-3 spreads, each with 1-3 labelled pieces and an optional bridge carrying packets. |
| `styles/tpl-glass.js` | Glass and Light, filled from data: 1-3 labelled bottles pour into a labelled jar, with an optional mix and an optional fix. |
| `styles/paper-popup.js`, `glass-and-light.js`, `blender-mcp.js` | Hand-built examples ("From bean to cup", "How Blender MCP works"). |
| `player.html?style=<name>` | Live player. It needs an http server; the renderer runs its own. |
| `tools/render.mjs` | Headless render to stills or an MP4. |

```
node tools/render.mjs --style tpl-glass --data scene.json --duration 12.4 --stills 9 --still poster.jpg
node tools/render.mjs --style tpl-glass --data scene.json --duration 12.4 --vo --video clip.mp4 --silent --sfx fx.wav
```

Each style file's header documents its data format. A new look means one new style file. Add it to `STYLES` and
`RULES` in `../explainer.py` so the factory can use it.

About 0.1 s per frame at 32 samples on the RTX 5060 Ti. A rendered clip holds the shared GPU lock while it renders.
