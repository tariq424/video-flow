# video-flow — script parser, Flow batch/import, TTS and motion renderers

No imports from any other project. Consumed by the NAZA Video Builder GUI
(`F:\videos\google-flow-videos\app.py`) via subprocess and import, and usable
standalone. The workflow and script format are documented in
`F:\videos\google-flow-videos\Video_Factory_Spec.md`.

**Flow generation is manual.** The GUI prepares one batch text; the user
pastes it into Google Flow; this project then imports the results. Scripting
Flow's composer gets the session flagged by Google ("unusual activity") —
the automated runners below stop on that flag and are not the recommended path.

## Components

| File | Role |
|---|---|
| `flow_generate.py` | Script parser (`parse_prompts_text`: scenes, `NARRATION:`, tags `[STILL]`/`[BLENDER]`/`[VIDEO]`/`[3D_ORBIT]`, pasted-back batch text converted back), `scene_plan` (the one scene list: number, prompt as written, hash, narration, mode, asset file), batch text (`--prepare-batch`), import (`--import-batch` from a project URL or `--from-folder`), `tts_lines` (one TTS line per scene). Also the older automated runners (`run_batch`, `--agent-batch`). |
| `flow_automation.py` | Playwright/Chrome helpers for flow.google.com: persistent profile, sign-in gate, media discovery (`frames_imgs`, `frames_videos`), validated downloads (JPEG/PNG, `ftyp` MP4/WebM). Session checks: Google's automation flag raises `AutomationFlagged` (stop, record nothing); real content refusals are reported separately. |
| `tts.py` | Edge-TTS (`en-US-EricNeural`, `FLOW_TTS_VOICE` overrides; never Christopher). One line per scene, each voiced and measured separately (`[SILENCE]` = pause), joined into one mp3; per-scene lengths saved as `segments` in `<out>.meta.json`. |
| `blender_motion.py` | Headless Blender renderer. Per scene by mode: 2.5D shot list over the still (plane = the image, every keyframe clamped so no edge shows; ≤14 s sub-shots with hard cuts), `[VIDEO]` clip splice (trim / hold ≤2 s / continue with shots over the last frame; audio dropped), `[3D_ORBIT]` via `blender_3d.py` with fallback to 2.5D. Logs each shot's real coverage (`blender: framing ...`). |
| `blender_3d.py`, `hunyuan3d_client.py`, `_hy3dgen_run.py` | `[3D_ORBIT]`: still → Hunyuan3D-2mv mesh → eased Blender orbit over the blurred still (see *3D orbit setup*). |
| `explainer.py`, `explainer/` | `[STYLE:paper-popup]` / `[STYLE:glass-and-light]`: a 3D explainer made in code (three.js in headless Chrome). DeepSeek fills the style's template from the narration, a poster becomes `scene_NN.jpg`, and the build renders the clip at the narration's length plus an effects track (see `explainer/README.md`). Never sent to Flow. |
| `publish_meta.py` | Publishing metadata by AI (as Video Studio does): `make_meta` has DeepSeek write the title, description, tags, chapters (checked against YouTube's rules) and a thumbnail headline from the timed narration; `make_thumbnail` draws a 1280x720 thumbnail (the video's own picture, dark fade, headline with one highlighted line). Faceless: no owner or channel name. |
| `interlock.py` | Machine-wide job interlocks (OS byte-range locks in `.locks/`, freed when the holder exits; holder shown in `<name>.lock.json`). `workspace`: one factory job at a time. `flow`: one driver of the Flow browser at a time (taken in `flow_automation.attach_or_launch`). `python interlock.py status` shows the holders. |
| `koda_exchange.py` | Koda (the Gemini desktop agent) as a stock source, as Video Studio does it (own code): one batch of requests per video pushed to the public `claude-exchange` repo (`stock_requests/`, ids `factory_...`, schema `stock-request-batch/1`); Koda downloads licensed clips to this PC and pushes `stock_results/`. Verified (path, bytes, sha256, decodes, commercial licence) and judged before use. Asked only for scenes no free search filled - mostly footage of the named people, at most `koda_other_max` (2) others; the build waits `koda_wait_min` (8) minutes once, and the scenes NOT sent to Koda go down the AI rungs while it works. |
| Shots per sentence | `topic_video.split_shots`: a scene over 28 words is cut word for word (at sentence ends, or a comma in a long sentence) into shots of ~10-28 words, ~5-12 s, each with its own picture, search words and named people (DeepSeek). A shot about a real person first tries a free photo OF them (`visual_ladder.person_photo`: the Wikipedia article's free lead image, then Commons files named after them; upright portraits shown whole over a blurred fill). Ladder: person photo -> stock -> real photos -> Koda -> Cloudflare -> Bing Image Creator -> Flow. |
| Shot prompts (2026-12-13) | Every shot (a short scene is one shot) gets from DeepSeek a 60-100 word description that uses the story (the subject's exact look, action, place, era, light, lens, mood; misreadable things spelled out), three stock searches (`queries`, specific first; `visual_ladder.wide_search` runs all three and interleaves them, see Wide net) and an `avoid` list (added to the Flow prompt as "Not: ...", stripped for FLUX, and any picture showing it is rejected by the judge). A sketched person's gender comes from DeepSeek (`person_sex`), never from a painting or the vision guess; art files are never a person's look. |
| Wide net, fast checks (2026-12-13) | As Video Studio casts its net (own code): `wide_search` runs every phrasing - Pixabay for all three, Pexels for the first two, **Internet Archive public-domain films** (`_archive_films`, Prelinger first, CC0/PDM only, a 20 s piece cut from the film) for the first - interleaved; `real_photo` searches the archive phrase AND the stock phrases (Openverse + Commons). DeepSeek ranks the pool by title/tags (literal first, then related scenes / fitting mood) and the top 6 download in parallel. The judge accepts "partly" - a related scene of the same kind or a fitting mood (trail shows `ok (related)`); wrong era, a different event, another recognisable place, a stranger standing in for a named person, violence, overlays and the `avoid` list still reject. A clip is judged on 4 frames (`clip_sheet`, 2x2) and one that cuts to another scene is rejected. Speed: the judge and ranker use `deepseek-chat` (non-thinking, ~1 s vs ~25 s), and `vision_session` holds the GPU lock for one shot's looks with the vision model loaded (~2 s a look instead of ~16 s), unloading it before the lock is released. |
| Fetch first, GPU last (2026-12-13) | Owner: "collect all the assets which did not require GPU first". `cmd_visuals` first runs `visual_ladder.prefetch` for every shot in parallel - searches, DeepSeek ranking, downloads of small preview files, 4-frame sheets, CC photos and named people's photos, no GPU - and only then walks the ladder inside ONE `vision_session` (the vision model stays loaded; only the winner's HD file is downloaded). Explainer renders step out of that session (they take the GPU lock themselves). The AI rungs likewise make every scene's Cloudflare still (in parallel) and Bing still (one browser) first and check them together; Koda's clips are checked in one session. The Blender build (GPU) runs last, as before. |
| Never stand in a queue (2026-12-14) | Owner: "do not pend if something holds you; decide the quickest path". `interlock.gpu_busy()` says who holds the shared GPU lock without waiting. `cmd_visuals` voices the narration at once, beside the picture search (`_early_tts`; `tts.py` records the lines it voiced and the build's TTS step keeps that mp3). Shots whose search found nothing get their work started right after the search (`_ahead`): Koda is asked at once for named people, and a Cloudflare still is made ahead for the rest (plus a Bing still while the GPU is busy); `ai_batch` uses those first, still checked like any other. If the GPU is someone else's, all of that goes on and only the picture checks wait for it (logged as `GPU busy: ...`). A STAGE scene never waits: with the GPU busy it is drawn on the CPU (`render.mjs --cpu`, software WebGL, 720p, ~2 min for 6 s). |
| Code review fixes (2026-12-14) | **VF-001** Flow's Approve is clicked only for a quote READ as costing at most `veo_max_credits` (topic_config, default 0); a positive, missing or unreadable amount is declined and the scene becomes a still (`quote_ok`). **VF-002** `vision_session` takes the GPU lazily, at its first real look; the shot walk does already-made / own-clip / Flow-reference shots first and explainers last; a stock winner's HD file is fetched after the checks with no GPU held (`HD_LATER`, `hd_fetch`); STAGE picks GPU or CPU by a real non-blocking take of the lock. **VF-003** AI stills are made on their own staging paths and only the coordinator promotes one; a prefetch finishing after `clear_prefetch()` is dropped; stills made ahead are staged and closed off once the run stops waiting. **VF-R01/R02** vision sessions are per thread and always unload and release, also on an error. **VF-006** `tts.up_to_date` (lines, voice and the sidecar's sha1) is the one test, also for the early voice-over. **VF-007** `cards._lift` holds the luma floor for black input (lit gradient, then an even lift). **VF-008** a drawn medium never gets the photorealistic lead-in (`cloudflare_still(medium=)`). **VF-R03** pictures no judge passed (the unchecked stand-in, STAGE) are listed in `review_needed.json`, the ladder and the log. Tests: `tests/test_review_fixes.py`. |
| Resume, never pend (2026-12-14) | **Resume after a crash**: the written script is checkpointed in `topic_tmp/plan_checkpoint.json` (same topic, length and options; 48 h; cleared once a render of the topic exists), and once the shots are made the finished script and shot prompts too - a re-run reuses them, gets back the `[VIDEO]` tags of the clips already chosen (`_clip_tags`), and keeps every picture, clip and the narration. **Faster script**: the per-scene shot calls run `SPLIT_WORKERS` (6) at a time; a part that comes back with under 70% of its scenes is asked for again. **Never pend on media**: Koda is asked but not waited for - every shot gets its AI picture, Koda's answers are collected beside Flow and a fitting clip replaces the picture (`KODA_GRACE_S`); while Flow works a STAGE clip is drawn for each shot sent to it and stands in where Flow does not deliver (`_stage_ahead`); any Flow error is logged and the run goes on; the last rungs go round 3 times, then a lit card (`_card_still`). **Fixes**: `_chunks` IndexError on a 2-shot scene with a short tail; a clip's last frame steps back until one decodes (`fg._last_frame`) and a missing one is pulled again before the build; an explainer render's limit follows its length, its process tree is killed on a timeout, and a whole clip written before a hang is used. |
| Grok rung (2026-12-14) | `grok_profile.py`: the factory's own signed-in Grok profile (`profiles/grok`). `login` opens plain Chrome on screen (Google/X sign-in refuses an automated browser), `status` checks it, and `generate(prompt)` makes one picture in a Private chat (about 50 s, 1792x1008), taking the file from the page's own download. In the AI stills it runs after Bing (`vl.grok_make`, `grok_on` in topic_config); a block (signed out, limit) turns it off for the run, and a refused prompt only skips that scene. |
| ImageBot rung (2026-12-15) | After grok in the AI stills: `vl.imagebot_make` asks ImageBot (a bot in the Grok Bot desktop app) through `tools/imagebot_request.mjs`, which drives the app with `tools/grok.mjs`. Both are this repo's OWN copies of the grok-bridge code; the factory does not use the bridge folder, and Video Studio keeps its own. ImageBot attaches the picture to its reply and the CLI saves it to `F:\ImageBot\<run-id>\` (`G:\ImageBot` when F: is missing), so no "Allow once" click is needed. The prompt goes in a UTF-8 file, byte for byte; the exact text sent is logged; a shot with an empty or placeholder visual is skipped. Grok Bot must already run with `--remote-debugging-port=9333 --remote-debugging-address=127.0.0.1`; the CLI never restarts it. One request at a time (`F:\ImageBot\.imagebot.lock`, shared with Video Studio), about 3 min at most; `imagebot_enabled` (default on) and `imagebot_max` (default 6 per video) in topic_config. A miss climbs on; two timeouts in a row or a closed debug port turn it off for the run. Tests: `node tests/imagebot_cli_test.mjs` (mocked app and page). |
| Long videos (2026-12-13) | Up to 20 minutes from the studio page. Over 6 minutes, `topic_video.plan` outlines the video in ~4-minute parts (`OUTLINE`) and writes each part with the usual rules (`PART_NOTE`: part 1 opens with the hook, later parts continue from the previous last line, the last part closes); recurring references are shared across parts. |
| Your own clips (2026-12-13) | `own_clips.py`. The topic page's "Your own clips" box uploads video files (+ an optional note) to `<factory>/own_clips/<set>/` (`POST /topic_clips`); `topic_video.py plan --clips <set>` has the local vision model describe each clip (4 frames -> one sentence, unless the note says what it shows) and tells the script writer what footage exists, so scenes are written around it. At `visuals`, the note's placements ("clip 2 = scenes 5-6") are taken literally and DeepSeek places the other clips on the shots they really show (word overlap without DeepSeek); a clip can carry several shots in a row. Each covered shot gets its part of the clip (1920x1080, no sound; portrait clips over a blurred fill) as a `[VIDEO]` scene, source "own clip", before any search; the rest go down the ladder. Own footage is not judged or credited. Idea from Video Studio's "Provide clips"; the factory's own code. |
| `reference_looks.py` (2026-12-13) | Real looks for the shot prompts. After the script is written, DeepSeek names the story's concrete subjects (buildings, landmarks, bridges, locks, ships, vehicles, objects, species, natural features; never people, cities, countries or regions); each one's Wikipedia lead image, else a photo from the article, is described by the local vision model (only the subject; a photo mainly of something else is refused). The descriptions go into the SPLIT prompt as REAL LOOKS, so every shot description, stock search and AI prompt carries the real look. Stored as `looks` in the plan; `reference_looks: false` in the topic config turns it off. |
| `stage_scene.py`, `stage_kit/` (2026-12-13) | STAGE: a 3D scene made in code (three.js on the Style Atlas runtime, rendered by headless Chrome via `node stage_kit/tools/render.mjs`; kit copied from the prompt-video-cpu project). DeepSeek writes one scene for the shot (look, objects, motions, camera, on-screen numbers only as said in the narration); two stills are checked, then the clip is rendered at the shot's length (3-12 s). Ladder rung after Bing for shots without people, and a last net before the unchecked Cloudflare stand-in. One try per shot (`<work>/stage/<key>.failed`); `stage_on: false` turns it off. |
| `bing_creator.py` | Bing Image Creator (bing.com/images/create) as a picture rung: a free AI still made in the factory's OWN signed-in Chrome profile (`profiles/bing_creator`, git-ignored; never Video Studio's). Topic ladder order: stock footage -> CC/public-domain photos -> Cloudflare FLUX -> **Bing Image Creator** -> Flow (`visual_ladder.bing_still`, judged like every rung; a sign-in or bot-check stop turns it off for the run, a refused prompt skips only that scene). Also a choice in the beat editor. Sign in once: `python bing_creator.py login` (you sign in yourself); `status` checks it. |
| `stock_stills.py` | Stock stand-in images for the automated runner when Flow fails (reported as stand-ins, never as successes). |
| `render_storyboard.py`, `remotion/` | The older Remotion Ken Burns renderer (`--engine remotion`). |

## Configuration (env vars)

| Var | Default | Meaning |
|---|---|---|
| `FLOW_PROFILE_DIR` | `F:\code\video-flow\profiles\flow` | Chrome profile used for the URL import |
| `FLOW_OUTPUT_DIR` | `F:\code\video-flow\output` | Staging for downloaded assets |
| `FLOW_TARGET_DIR` | `F:\videos\google-flow-videos` | Default `--target` |
| `FLOW_TTS_VOICE` | `en-US-EricNeural` | Edge-TTS voice |
| `FLOW_TTS_GAP_S` | `3` | Seconds of silence for a scene without narration |
| `FLOW_BLENDER` | Blender 5.2 install | Path to `blender.exe` |
| `FLOW_BUSY_MARKERS` | the video-studio project's Flow profile | Chrome command-line markers for the passive busy monitor |

## Usage

```bash
# sign-in / profile check (submits nothing, spends nothing)
python flow_generate.py --check

# batch text for the scenes that need assets -> agent_batch.txt + scenes_todo.json (+ clipboard)
python flow_generate.py episode_01.txt --target "F:\videos\google-flow-videos" --prepare-batch

# import from a Flow project (same Google account as profiles\flow)
python flow_generate.py episode_01.txt --target "F:\videos\google-flow-videos" --import-batch --project-url https://flow.google.com/project/...

# import from a folder of downloads named in scene order (01.jpg, 02.mp4, ...) - any account
python flow_generate.py episode_01.txt --target "F:\videos\google-flow-videos" --import-batch --from-folder D:\downloads\episode_01

# voice a TTS script (one line per scene) -> narration.mp3 + narration.mp3.meta.json
python tts.py narration_script.txt narration.mp3

# render one still with one shot type (smoke test)
python blender_motion.py still.jpg out.mp4 establishing
```

Imports map images to still scenes and clips to `[VIDEO]` scenes; a
shortfall maps nothing, and a folder file of the wrong kind for its position
stops the import. The command-line imports do not write the GUI's storyboard
or voice the narration — the GUI's *Import Flow stills* does.

## 3D orbit setup ([3D_ORBIT] scenes)

A scene tagged `[3D_ORBIT]` goes still → background cutout → Hunyuan3D mesh
(shape only) → Blender orbit over the blurred still. Any failure falls back
to the 2.5D shot list. ~3–5 min per scene on the RTX 5060 Ti (12 GB VRAM
headroom needed: ~5 GB model + Blender).

| Piece | Where |
|---|---|
| `hunyuan3d_client.py` | picks the backend; local is the default when `Hunyuan3D-2/` exists |
| `_hy3dgen_run.py` | runs inside `.venv3d`: rembg cutout + `Hunyuan3D-2mv` shape pipeline |
| `blender_3d.py` | EEVEE orbit (pearl/clay material, eased turn) + ffmpeg composite |
| `Hunyuan3D-2/` | clone of github.com/Tencent-Hunyuan/Hunyuan3D-2 at `f8db630` (gitignored) |
| `.venv3d/` | Python 3.12 venv, exact versions in `requirements-3d.txt` (gitignored) |
| weights | HF cache `tencent/Hunyuan3D-2mv`, subfolder `hunyuan3d-dit-v2-mv` (9 GB) |

Rebuild from scratch:

```
git clone https://github.com/Tencent-Hunyuan/Hunyuan3D-2 && git -C Hunyuan3D-2 checkout f8db630
py -3.12 -m venv .venv3d
.venv3d\Scripts\python -m pip install -r requirements-3d.txt --extra-index-url https://download.pytorch.org/whl/cu128
```

The `-mv` weights are loaded with `Hunyuan3DDiTFlowMatchingPipeline` and a
single `{"front": image}` view. The texture stage is not used (it needs
custom CUDA extensions that don't build here); the mesh gets a material.

| Var | Default | Meaning |
|---|---|---|
| `FLOW_HUNYUAN_HOME` | `./Hunyuan3D-2` | Hunyuan checkout |
| `FLOW_HUNYUAN_PYTHON` | `./.venv3d/Scripts/python.exe` | its interpreter |
| `FLOW_HUNYUAN_URL` | — | hosted endpoint instead of local |
| `FLOW_3D_TIMEOUT` | `1200` | seconds before falling back to 2.5D |
| `FLOW_3D_MATERIAL` | `pearl` | `pearl` or `clay` |
| `FLOW_3D_ORBIT_DPS` | `10` | orbit speed, degrees/second (max 360 total) |
| `FLOW_3D_BG_BLUR` | `18` | background blur sigma |
| `FLOW_3D_STEPS` / `FLOW_3D_OCTREE` | `30` / `256` | mesh quality vs time |

Works best when the still shows **one clear object** (a tower, a statue, a
vehicle) — the cutout keeps the main subject, and busy effects (sparks,
debris) become noisy geometry.

## Profile sign-in

If the gate reports *signed out*:

```
start chrome --user-data-dir="F:\code\video-flow\profiles\flow" "https://flow.google.com/"
```

Sign in, close that window, run again. **Never commit `profiles/`** — it holds
login cookies (gitignored).
