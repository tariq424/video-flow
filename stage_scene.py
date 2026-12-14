"""stage_scene.py - the STAGE rung: a 3D scene made in code for a shot no picture source could fill (owner, 2026-12-13).

The kit is stage_kit/ (copied unchanged from prompt-video-cpu: three.js on the Style Atlas runtime, rendered by headless
Chrome + ffmpeg, no npm packages). This module is the factory's own code, modelled on that project's scene beats:

    shot -> DeepSeek designs ONE scene (the story's own things as 3D objects + a LOOK) -> clean() repairs it so the template
         can always draw it -> two stills must not be blank -> the full clip (templates/scene-atlas.js on atlas/player.html)

Looks (lighting and materials only, never objects): glass, paper, clay, neon, model. People are abstract figures, never faces.
Guards: one try per shot (a failure is remembered in <work>/stage/<key>.failed), a hard timeout, the shared GPU lock while
Chrome renders, and a clean None on any error so the ladder goes on.
"""
import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

KIT = Path(__file__).resolve().parent / "stage_kit"

LOOKS = {
    "glass": "back-lit glass on a dark table, cool and tense: technology, signals, aviation, security, science, money moving",
    "paper": "warm cut paper on a wooden desk: history, places, people's stories, everyday things, how something is made",
    "clay": "soft matte clay in daylight: light or funny commentary, simple comparisons, family and consumer topics, food",
    "neon": "glowing tubes in the dark: the internet, rumours, social media, nightlife, crypto, conspiracy talk",
    "model": "a clean white architect's model: cities, buildings, institutions, courts, policy, calm explanation",
}
KINDS = {
    "airliner": "a passenger jet",
    "fragments": 'shards that fly together into a shape: "into": "airliner"|"sphere"|"sheet"|"ring" (or "assemble": false to break apart)',
    "path": 'a line that draws itself with a moving marker: "points": [[x, z, height 0-1], ...] (a route, a descent, a trend)',
    "document": "a report / file / letter",
    "screen": 'a display showing a short code or number: "text": up to 8 characters',
    "globe": "the world, turning",
    "pin": "a map pin (a place)",
    "tower": "a control tower",
    "building": "a block of buildings (a city, a company, an institution)",
    "rain": "rain falling from a low cloud",
    "trees": "a stand of trees (a jungle, a forest, a park)",
    "rack": "a row of server racks with blinking lights (a data center, computing, AI)",
    "person": "an abstract figure (a worker, an official, a passenger); never a face",
    "phone": "a phone (posts, calls, social media)",
    "box": "a box / crate / block", "cylinder": "a drum / tank / column / jar", "sphere": "a ball", "ring": "a turning ring",
    "bars": 'bars that grow: "values": 2-6 numbers the narration says',
    "gauge": 'a dial whose needle sweeps to "value" 0-1 (pressure, risk, speed, heat)',
    "clock": "a clock (time passing, a deadline, waiting)",
    "arrow": 'an arrow; "turn": degrees', "question": "a question mark (unknown)", "check": "a tick (confirmed)",
    "cross": "a cross (denied, ruled out)", "signal": "pulsing rings (a broadcast, an alarm)",
    "extrude": 'YOUR OWN flat shape with thickness: "points": [[x, y], ...] outline (6-20 points), "depth": 0.02-0.2',
    "lathe": 'YOUR OWN turned shape: "profile": [[radius, height], ...] bottom to top (4-16 points) - a bottle, a loaf, a vase, a bell',
}
AIR = re.compile(r"\b(plane|planes|aircraft|airliner|jet|jets|flight|flights|flying|flew|airport|pilot|pilots|cockpit|aviation|"
                 r"airline|airlines|takeoff|take off|landing|runway)\b", re.I)
BREAK = re.compile(r"\b(break|breaks|broke|broken|shatter\w*|explod\w*|explosion|burst\w*|crash\w*|collaps\w*|split\w*|"
                   r"fragment\w*|pieces|debris|assembl\w*|come together|comes together|built from)\b", re.I)
WATER = re.compile(r"\b(ship|ships|vessel|vessels|boat|boats|tanker|freighter|canal|canals|harbou?r|port|river|sea|seas|ocean|"
                   r"oceans|ferry|barge|sail\w*|navy|fleet)\b", re.I)
COLORS = ["amber", "blue", "teal", "red", "green", "violet", "pink", "gold", "cyan", "grey", "white", "orange", "navy", "ink"]
MOTIONS = ["rise", "drop", "fly", "grow", "fade"]
CAMERAS = ["dolly", "orbit", "crane", "track"]
_LAST = {"look": ""}


def log(msg):
    print(msg, flush=True)


SYSTEM = """You design ONE {dur:.0f}-second 3D shot for a documentary video, "{title}". You decide WHAT is on the stage: 3D
objects that stand for the things THIS line and THIS story are about. You also pick the LOOK, which only decides how things
are lit and what they are made of. Reply with ONLY JSON:
{{"look": one of the looks, "kicker": "<2-3 words>", "title": "<max 26 chars>", "line": "<max 52 chars, from the narration>",
  "camera": one of {cameras},
  "objects": [{{"kind": ..., "label": "<1-2 words, max 12 chars, or ''>", "color": one of the colors, "at": [x, z],
               "size": "s"|"m"|"l", "enter": <seconds>, "motion": one of {motions}, ...the kind's own fields}}]}}
Looks (pick by what the STORY is about{prev}):
{looks}
Object kinds:
{kinds}
Colors: {colors}
Rules:
- 2 to 5 objects. Each one is a real thing from the narration or the story (its place, its tools, its documents, its
  signal, its people as abstract figures). NEVER a stand-in prop that is not in the story.
- Show what the line SAYS HAPPENS: things assembling, a route or a fall ("path"), a figure on a "screen", a place ("pin",
  "building"), what is known ("check") against what is not ("question").
- "airliner" ONLY when the line is about aircraft; "fragments" ONLY when something breaks apart or comes together.
- When no listed kind fits a thing, DRAW it yourself with "extrude" (an outline) or "lathe" (a turned profile).
- Violence against real people is never shown: no weapons, victims or blood.
- The stage: x from -1 (left) to 1 (right), z from -1 (back) to 1 (front). Spread the objects out; the main one near [0, 0]
  and "l".
- "enter" times run from 0.3 to {last:.1f}, in the order the narration mentions things.
- Words: only short labels taken from the narration. No sentences on objects, no new facts, no numbers the narration lacks."""


# ------------------------------------------------------------------ numbers the narration says (it spells them out)
_SMALL = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                      "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_SCALE = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000, "trillion": 1_000_000_000_000}


def said_numbers(text):
    """Every number the narration says, as digit strings: digits as written, and spelled numbers ("five hundred",
    "twenty-four", "nineteen ninety-four" as 1994), with their short forms (1.2 million -> 1200000 and 1.2)."""
    out = set(re.findall(r"\d+(?:\.\d+)?", str(text).replace(",", "")))
    words = re.findall(r"[a-z]+", str(text).lower().replace("-", " "))
    i = 0
    while i < len(words):
        run = []
        while i < len(words) and (words[i] in _SMALL or words[i] in _TENS or words[i] in ("hundred", "and") or words[i] in _SCALE):
            run.append(words[i])
            i += 1
        i += 0 if run else 1
        run = [w for w in run if w != "and"]
        if not run:
            continue
        pairs = [w for w in run if w in _SMALL or w in _TENS]
        if len(run) in (2, 3) and len(pairs) == len(run) and (run[0] in _TENS or _SMALL.get(run[0], 0) >= 10):
            hi = _SMALL.get(run[0], _TENS.get(run[0], 0))
            lo = sum(_SMALL.get(w, _TENS.get(w, 0)) for w in run[1:])
            out.add(str(hi * 100 + lo))   # a year: "nineteen ninety four"
        total, cur = 0, 0
        for w in run:
            if w in _SMALL:
                cur += _SMALL[w]
            elif w in _TENS:
                cur += _TENS[w]
            elif w == "hundred":
                cur = max(1, cur) * 100
            elif w in _SCALE:
                out.add(str(max(1, cur)))   # "five billion" also says 5
                total += max(1, cur) * _SCALE[w]
                cur = 0
        out.add(str(total + cur))
    return out


def _txt(v, n):
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    if len(s) <= n:
        return s
    cut = s[:n + 1].rsplit(" ", 1)[0] if " " in s[:n + 1] else s[:n]
    return cut.rstrip(" ,;:-") + "…"


def _num(v, lo, hi, default):
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return default


def _pts(v, dims, lo, hi, n):
    out = []
    for p in (v if isinstance(v, list) else [])[:n]:
        if isinstance(p, (list, tuple)) and len(p) >= dims[0]:
            try:
                out.append([round(min(hi, max(lo, float(x))), 3) for x in list(p)[:dims[1]]])
            except (TypeError, ValueError):
                continue
    return out


def clean(content, duration, narration=""):
    """Repair DeepSeek's scene into one the template can always draw. Raises only when there is nothing to show."""
    c = content if isinstance(content, dict) else {}
    said = said_numbers(narration)
    out = {"look": c.get("look") if c.get("look") in LOOKS else "paper", "kicker": _txt(c.get("kicker"), 28),
           "title": _txt(c.get("title"), 30), "line": _txt(c.get("line"), 96),
           "camera": c.get("camera") if c.get("camera") in CAMERAS else "dolly", "objects": []}
    for i, o in enumerate((c.get("objects") or [])[:6]):
        if not isinstance(o, dict) or o.get("kind") not in KINDS:
            continue   # a thing the template can't draw is dropped, never replaced by a wrong one
        k = o["kind"]
        if k == "airliner" and not AIR.search(narration):
            continue
        if k == "fragments" and (not BREAK.search(narration) or (o.get("into") in ("sphere", "sheet", "ring", None)
                                                                 and o.get("assemble") is not False)):
            continue   # shards assembling into an abstract shape say nothing
        at = o.get("at") if isinstance(o.get("at"), list) and len(o.get("at")) >= 2 else [(-0.8 + i * 0.8), 0]
        row = {"kind": k, "label": _txt(o.get("label"), 14), "color": o.get("color") if o.get("color") in COLORS else "",
               "at": [round(_num(at[0], -1, 1, 0), 2), round(_num(at[1], -1, 1, 0), 2)],
               "size": o.get("size") if o.get("size") in ("s", "m", "l") else "m",
               "enter": round(_num(o.get("enter"), 0.2, max(0.4, duration - 1.6), 0.3 + i * 0.7), 2),
               "motion": o.get("motion") if o.get("motion") in MOTIONS else ""}
        if k == "fragments":
            row["into"] = o.get("into") if o.get("into") in ("airliner", "sphere", "sheet", "ring") else "sphere"
            row["assemble"] = o.get("assemble") is not False
        elif k == "path":
            row["points"] = _pts(o.get("points"), (2, 3), -1, 1, 8)
            if len(row["points"]) < 2:
                continue
        elif k == "screen":
            row["text"] = _txt(o.get("text") or o.get("label"), 8).upper()
            if not row["text"] or any(d not in said for d in re.findall(r"\d+(?:\.\d+)?", row["text"])):
                continue   # a number the narration never says is not shown
        elif k == "bars":
            vals = [float(v) for v in (o.get("values") or []) if isinstance(v, (int, float))][:6]
            if len(vals) < 2 or any(("%g" % v) not in said for v in vals):
                continue
            row["values"] = vals
        elif k == "gauge":
            row["value"] = round(_num(o.get("value"), 0, 1, 0.7), 2)
        elif k == "arrow":
            row["turn"] = round(_num(o.get("turn"), -180, 180, 0))
        elif k == "extrude":
            row["points"] = _pts(o.get("points"), (2, 2), -100, 100, 24)
            row["depth"] = round(_num(o.get("depth"), 0.01, 0.2, 0.04), 3)
            if len(row["points"]) < 3:
                continue
        elif k == "lathe":
            row["profile"] = _pts(o.get("profile"), (2, 2), -100, 100, 24)
            if len(row["profile"]) < 2:
                continue
        out["objects"].append(row)
    if not out["objects"]:
        raise ValueError("no object the scene template can draw")
    seen = set()   # a word is printed once per scene
    for o in out["objects"]:
        lab = o["label"].strip().lower()
        if lab and lab in seen:
            o["label"] = ""
        seen.add(lab)
    if WATER.search(narration) and "water" not in {o["kind"] for o in out["objects"]}:   # ships float, they don't hover
        out["objects"].insert(0, {"kind": "water", "label": "", "color": "", "at": [0.0, 0.0], "size": "m", "enter": 0.0, "motion": "fade"})
    objs = [o for o in out["objects"] if o["kind"] != "water"]
    first = min(o["enter"] for o in objs)
    if first > 0.4:   # something is on screen by 0.4 s, the rest keep their order and spacing
        for o in objs:
            o["enter"] = round(max(0.2, o["enter"] - (first - 0.3)), 2)
    if len(objs) <= 3:   # a sparse scene: everything one size bigger
        for o in objs:
            o["size"] = {"s": "m", "m": "l"}.get(o["size"], o["size"])
    return out


def _json(text):
    t = str(text or "")
    return json.loads(t[t.find("{"):t.rfind("}") + 1])


def _blank(path):
    """True when a still is (nearly) one dark flat colour: a scene that failed to draw."""
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=64:-1,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                            "-f", "null", "-"], capture_output=True, text=True, timeout=60)
        ys = [float(x) for x in re.findall(r"YAVG=([\d.]+)", r.stderr + r.stdout)]
        return bool(ys) and max(ys) < 8
    except Exception:
        return False


def _dur(mp4):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)],
                           capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip() or 0)
    except Exception:
        return 0.0


def scene_clip(shot, narration, duration, out_mp4, work, title="", ask=None, samples=24, timeout=600):
    """-> True when out_mp4 holds a rendered STAGE scene for this shot. Never raises."""
    t0 = time.time()
    out_mp4, work = Path(out_mp4), Path(work)
    gen = failed = None
    try:
        node = shutil.which("node")
        if not node or not (KIT / "tools" / "render.mjs").is_file():
            log("    stage: the kit or Node is missing")
            return False
        duration = round(max(3.0, min(12.0, float(duration or 6.0))), 1)   # the template's own range; the build holds the end
        key = hashlib.sha256(json.dumps([shot, narration, duration], sort_keys=True).encode()).hexdigest()[:12]
        wd = work / "stage"
        wd.mkdir(parents=True, exist_ok=True)
        failed = wd / f"{key}.failed"
        if failed.is_file():
            log(f"    stage: already failed for this shot ({failed.read_text(encoding='utf-8')[:100]})")
            return False
        if ask is None:
            from deepseek_client import ask
        prev = (f'; the previous scene used "{_LAST["look"]}", so prefer another when two fit') if _LAST["look"] else ""
        system = SYSTEM.format(dur=duration, title=str(title).replace('"', "'"), cameras=CAMERAS, motions=MOTIONS, prev=prev,
                               looks="\n".join(f'  "{k}": {v}' for k, v in LOOKS.items()),
                               kinds="\n".join(f'  "{k}": {v}' for k, v in KINDS.items()),
                               colors=", ".join(COLORS), last=max(1.0, duration - 2.0))
        content, err = None, ""
        for _ in range(2):
            try:
                reply = ask(f"Visual idea: {shot[:900]}\nNarration heard over it: {narration[:600]}", system=system, max_tokens=16000)   # its thinking shares the budget
                content = clean(_json(reply), duration, narration)
                break
            except Exception as e:
                err = " ".join(str(e).split())[:120]
        if content is None:
            raise RuntimeError("no scene could be written: " + err)
        _LAST["look"] = content["look"]
        log(f"    stage: {content['look']} look: " + ", ".join(o["kind"] + (f" ({o['label']})" if o.get("label") else "")
                                                       for o in content["objects"]))
        slug = f"_gen_{key}"
        content.update(name=slug, duration=duration, width=1920, height=1080)
        (wd / f"{slug}.json").write_text(json.dumps(content, indent=1, ensure_ascii=False), encoding="utf-8")   # kept for review
        gen = KIT / "atlas" / "styles" / f"{slug}.js"
        gen.write_text("window.STAGE_CONTENT = " + json.dumps(content, ensure_ascii=False) + ";\n"
                       + (KIT / "templates" / "scene-atlas.js").read_text(encoding="utf-8"), encoding="utf-8")
        page = ["--page", "atlas/player.html", "--w", "1920", "--h", "1080", "--style", slug]
        import contextlib
        import interlock
        # owner 2026-12-14: never wait for a busy GPU when the CPU can draw it. Review VF-002: the choice is made by
        # TAKING the lock without waiting (not a probe followed by a separate, blocking take).
        lk = interlock.Lock("gpu")
        on_gpu = lk.acquire("video-factory: STAGE scene " + out_mp4.stem, wait=False)
        if not on_gpu:
            log(f"    stage: the GPU is busy ({interlock.describe(interlock.holder('gpu'))}) - drawn on the CPU instead")
            page = ["--page", "atlas/player.html", "--w", "1280", "--h", "720", "--style", slug, "--cpu"]   # 720p: ~2x faster
            samples = min(samples, 2)
            timeout = max(timeout, int(duration * 90) + 240)

        @contextlib.contextmanager
        def held():
            try:
                yield
            finally:
                lk.release()

        with (held() if on_gpu else contextlib.nullcontext()):
            sd = wd / f"{slug}_stills"   # two stills (mid, end) must draw something before the full render is spent
            r = subprocess.run([node, "tools/render.mjs", *page, "--stills", f"{duration * 0.5:.2f},{duration - 0.3:.2f}",
                                "--out", str(sd)], cwd=str(KIT), capture_output=True, text=True, timeout=180 if on_gpu else 360)
            stills = sorted(sd.glob("*.jpg")) if sd.exists() else []
            if r.returncode != 0 or len(stills) < 2:
                raise RuntimeError("stills failed: " + " ".join(((r.stdout or "") + (r.stderr or "")).split()[-30:])[:240])
            if any(_blank(p) for p in stills):
                raise RuntimeError("the stills are blank")
            left = timeout - (time.time() - t0)
            if left < 60:
                raise subprocess.TimeoutExpired("render.mjs", timeout)
            r = subprocess.run([node, "tools/render.mjs", *page, "--video", str(out_mp4.resolve()), "--samples", str(samples)],
                               cwd=str(KIT), capture_output=True, text=True, timeout=left)
        if r.returncode != 0 or not out_mp4.is_file():
            raise RuntimeError("render failed: " + " ".join(((r.stdout or "") + (r.stderr or "")).split()[-30:])[:240])
        got = _dur(out_mp4)
        if got < duration - 0.5:
            raise RuntimeError(f"the clip is {got:.1f} s, wanted {duration:.1f} s")
        log(f"    stage: rendered {got:.1f} s in {time.time() - t0:.0f} s")
        return True
    except subprocess.TimeoutExpired:
        why = f"timed out after {int(time.time() - t0)} s"
    except Exception as e:
        why = f"{type(e).__name__}: {' '.join(str(e).split())[:240]}"
    finally:
        if gen is not None:
            gen.unlink(missing_ok=True)
    try:
        out_mp4.unlink(missing_ok=True)
        if failed is not None:
            failed.write_text(why, encoding="utf-8")
    except Exception:
        pass
    log(f"    stage: failed ({why})")
    return False
