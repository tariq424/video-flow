"""visual_ladder.py - the factory's own visual ladder (modelled on Video Studio's rungs, written fresh for this
project; no Video Studio code is imported). Goal: use Google Flow as little as possible.

For each scene that does not need a recurring character, cheapest first:
  1. stock footage  - Pexels + Pixabay videos (keys: Windows Credential Manager, service "VideoFactory",
                      users "pexels_api_key" / "pixabay_api_key"; skipped when missing)       -> scene_NN.mp4 ([VIDEO])
  2. real photos    - Openverse, then Wikimedia Commons (no key; CC0 / PD / CC BY / CC BY-SA)  -> scene_NN.jpg (+ credit)
  3. cloud still    - Cloudflare Workers AI FLUX.1-schnell (account id: topic_config.json,
                      token: Credential Manager "ExplainerStudio" / "cloudflare_api_token")    -> scene_NN.jpg
  (4. Google Flow   - only scenes with recurring characters/places, Veo moments while the daily allowance lasts,
                      and anything the rungs above could not fill - in batches, see topic_video.py)
  (5. motion        - the factory build turns every still into Blender camera moves)
Every candidate is checked by the local vision model (Ollama qwen2.5vl:7b) before it is used: it must show what the
narration says and carry no readable text, logos or watermarks. A rung whose candidates all fail falls to the next.

Wide net, fast checks (owner, 2026-12-13: "cast a wide net, just like video studio" + "speed up"):
  * every one of a shot's three searches runs (Pexels for the first two, Pixabay for all), plus Internet Archive
    public-domain films for the first; the results are interleaved and ranked by meaning before any download;
  * real photos search the shot's archive phrase AND its stock phrases (Openverse + Commons);
  * the judge accepts a related scene of the same kind or a fitting mood ("partly"), not only the exact shot;
    wrong era, a different event, violence, overlays and the shot's "avoid" list still reject;
  * a clip is judged on 4 frames (a 2x2 sheet), and one that cuts to another scene is rejected;
  * candidates download in parallel, the vision model stays loaded for a scene's looks (GPU lock held only then),
    and the judge/ranker use DeepSeek's fast non-thinking model (about 1 s instead of about 25 s).
"""
import base64
import contextlib
import functools
import hashlib
import concurrent.futures as cf
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import requests

# Wikimedia's User-Agent policy wants a tool name and a contact URL; without it, downloads get an error page instead
UA = {"User-Agent": "VideoFactory/1.0 (https://github.com/tariq424/video-flow; personal narrated-video tool) python-requests",
      "Api-User-Agent": "VideoFactory/1.0 (https://github.com/tariq424/video-flow)"}
OLLAMA = "http://127.0.0.1:11434"
VISION_MODEL = "qwen2.5vl:7b"
OK_LIC = {"cc0": 0, "pdm": 0, "by": 1, "by-sa": 2}
LIC_NAME = {"cc0": "CC0", "pdm": "Public domain", "by": "CC BY", "by-sa": "CC BY-SA"}
STOCK_MIN_W = 960   # stock clips (was 1280): the build upscales to 1080p
MIN_W = 640   # Grok Bot 2026-12-16 (speed spec item 3): quality is never a reason - small media is upscaled
FAST_MODEL = "deepseek-chat"   # judge + ranking: a short yes/no answer needs no thinking (0.6 s vs 26 s, 2026-12-13)
TOP = 6                        # candidates per shot that get ranked and may be looked at
PRE_TOP = 3                    # Grok Bot's review 2026-12-15: of those, only the best 3 are downloaded up front. Job
                               # 20261215_011838 downloaded 735 candidates in 615 s and looked at 153; 62 of 66 stock
                               # winners were in the top 3. The rest are fetched only for a shot whose first 3 all fail.
MORE = {}                      # (rung, shot key) -> (candidates not downloaded yet, folder, next index)


def _later(kind, scene, rest, d, start):
    """Keep the ranked candidates that were not downloaded up front, for _batches."""
    if rest:
        MORE[(kind, _skey(scene))] = (rest, d, start)


READY_ONLY = [False]   # speed spec item 4, pass 1: judge only what is already on disk - no search, no download
PASS1_TOP = [None]     # while the GPU is held: pass 1 judges only the best N ranked candidates (the rest in pass 2)


def _batches(kind, scene, first, getter):
    """The downloaded candidates, then - only if none of them was taken - the rest, downloaded now (never in pass 1:
    the rest waits for pass 2)."""
    if READY_ONLY[0]:
        yield (first or [])[:PASS1_TOP[0]] if PASS1_TOP[0] else (first or [])
        return
    yield first or []
    m = MORE.pop((kind, _skey(scene)), None)
    if m:
        rest = [c for c in m[0] if not taken(c[1] if kind == "person" else c)]
        if rest:
            log(f"    {kind}: none of the first {m[2]} fit - fetching {len(rest)} more")
            yield getter(rest, m[1], m[2])


TRACE = []   # every rung attempt of the current scene ("photo commons: does not fit ..."), read by topic_video


_TL = threading.local()   # a prefetch thread collects its trail lines here (replayed into the right beat later)


def log(msg):
    print(msg, flush=True)
    if msg.startswith("    "):
        buf = getattr(_TL, "buf", None)
        (buf if buf is not None else TRACE).append(msg.strip())


# --- anti-spin (Grok Bot's speed spec, item 5) -------------------------------------------------------------------------
# - a rung that fails the same way twice in a job is off for the rest of that job;
# - a search rung trips a breaker after SEARCH_BREAKER SHOTS in a row found nothing on it (Grok Bot's #50 review: per
#   shot, as Video Studio counts - one miss when every phrasing for a shot came back empty); a hit resets it;
# - no call is repeated with the same input: a search's answer is kept for the job and handed back;
# - every trip is logged loudly. reset_spin() at the start of every job turns everything back on.
# A refusal of one prompt (content policy) and a judge's reject are about that shot, not the rung: never counted.
SEARCH_BREAKER = 6
_SPIN_LOCK = threading.Lock()
SPIN = {"fails": {}, "off": {}, "miss": {}, "seen": {}, "trips": []}


def reset_spin():
    with _SPIN_LOCK:
        for v in SPIN.values():
            v.clear()


def spin_off(rung):
    """-> why the rung is off for this job, or None."""
    return SPIN["off"].get(rung)


def _trip(rung, why):
    if rung not in SPIN["off"]:
        SPIN["off"][rung] = why
        SPIN["trips"].append({"rung": rung, "why": why})
        print(f"RUNG OFF FOR THIS JOB: {rung} - {why}", flush=True)


def _sig(why):
    """The 'way' a call failed: the message without its numbers, ids and links."""
    w = re.sub(r"https?://\S+", "<url>", str(why or "").lower())
    return re.sub(r"\d+", "#", w).strip()[:100]


def spin_fail(rung, why):
    """A rung failed (an error, not a refusal or a reject). The same way twice -> off for the job. -> off?"""
    k = _sig(why)
    with _SPIN_LOCK:
        n = SPIN["fails"].setdefault(rung, {}).get(k, 0) + 1
        SPIN["fails"][rung][k] = n
        if n >= 2:
            _trip(rung, f"failed the same way twice ({str(why)[:100]})")
    return rung in SPIN["off"]


def _search_result(rung, hit):
    with _SPIN_LOCK:
        if hit:
            SPIN["miss"][rung] = 0
            return
        SPIN["miss"][rung] = SPIN["miss"].get(rung, 0) + 1
        if SPIN["miss"][rung] >= SEARCH_BREAKER:
            _trip(rung, f"breaker: {SEARCH_BREAKER} shots in a row found nothing")


class _Shot:
    def __init__(self):
        self.hit = {}   # search rung -> did any phrasing for this shot find something


@contextlib.contextmanager
def shot_searches():
    """The searches made inside are one shot's: when it ends, each search rung used counts ONE miss (nothing found for
    any phrasing) or a hit. Nested uses join the outer shot; _parallel carries it into its worker threads."""
    cur = getattr(_TL, "shot", None)
    if cur is not None:
        yield cur
        return
    sh = _TL.shot = _Shot()
    try:
        yield sh
    finally:
        _TL.shot = None
        with _SPIN_LOCK:
            done = dict(sh.hit)
        for rung, hit in done.items():
            _search_result(rung, hit)


def _one_shot(fn):
    @functools.wraps(fn)
    def w(*a, **k):
        with shot_searches():
            return fn(*a, **k)
    return w


def _searched(rung):
    """A search rung: off -> []; the same input again -> the answer it got before (never asked twice). Inside a shot
    (shot_searches) the answers are pooled per shot for the breaker; outside one, each call counts."""
    def deco(fn):
        @functools.wraps(fn)
        def w(*a, **k):
            key = (rung, json.dumps([a, k], sort_keys=True, default=str).lower())
            sh = getattr(_TL, "shot", None)
            with _SPIN_LOCK:
                if rung in SPIN["off"]:
                    return []
                cached = SPIN["seen"].get(key)
            if cached is not None:
                out = list(cached)
            else:
                out = fn(*a, **k) or []
                with _SPIN_LOCK:
                    SPIN["seen"][key] = list(out)
            if sh is not None and cached is None:   # a kept answer was counted when it was asked
                with _SPIN_LOCK:
                    sh.hit[rung] = sh.hit.get(rung, False) or bool(out)
            elif cached is None:
                _search_result(rung, bool(out))
            return out
        w.spin_rung = rung
        return w
    return deco


def _key(name):
    try:
        import keyring
        return keyring.get_password("VideoFactory", name) or ""
    except Exception:
        return ""


# ------------------------------------------------------------------ vision check
# Two steps (2026-11-22): the small local vision model is good at SAYING what a picture shows and at spotting text and
# distortion, but poor at judging fit (it rejected a molasses tank among brick buildings for "a tank looms over the
# North End"). So it only describes and flags; DeepSeek judges whether that description fits the shot.
DESCRIBE = """Look at this picture and reply with ONLY JSON:
{"thing": "max 6 words: the physical thing photographed (e.g. 'a street scene', 'a green sign with text', 'a map')",
 "text_share": "none", "little" or "lots" - how much of the picture is readable text,
 "seen": "max 25 words: what it shows - subject, setting, era/period cues (clothes, vehicles, technology), mood.
  Describe what you SEE; never repeat words you read in the picture",
 "overlay": true or false - is there text, a caption, a watermark, a logo or screen UI laid OVER the picture, or big
  readable lettering that dominates it? Small signs that belong in the scene (shop signs, street signs) do NOT count,
  nor do the thin black crosshair marks printed on old space and survey photographs,
 "garbled": true or false - obviously melted or deformed objects, warped faces, extra limbs, impossible geometry?}"""

# a stock clip is looked at as 4 frames in order (a 2x2 sheet: top-left, top-right, bottom-left, bottom-right), as
# Video Studio does - one frame can miss a cut to a title card or to something unrelated
DESCRIBE_CLIP = """These are 4 frames, in order, from one short video clip, laid out as a 2x2 grid (read left to right,
top to bottom). Describe the CLIP, not the grid. Reply with ONLY JSON:
{"thing": "max 6 words: the physical thing filmed (e.g. 'a street scene', 'a printing press', 'a sign with text')",
 "text_share": "none", "little" or "lots" - how much of the frames is readable text,
 "seen": "max 25 words: what the clip shows - subject, action, setting, era/period cues (clothes, vehicles,
  technology), mood. Describe what you SEE; never repeat words you read in the frames",
 "overlay": true or false - text, a caption, a title card, a watermark, a channel logo or screen UI laid OVER the video?
  Signs that belong in the scene do NOT count,
 "same_scene": true or false - do all 4 frames come from the same continuous scene (no hard cut to something unrelated)?,
 "garbled": true or false - glitchy, melted or deformed images, warped faces?}"""

# Grok Bot's speed spec 2026-12-16, item 3 (his rulings of 18:11): three points, a pass at 2 of 3 - near enough is
# fine, quality is never a reason - and a short list of vetoes that reject whatever the score.
JUDGE = """A documentary video needs a picture for this shot.
SHOT (the ideal picture): "{shot}"
NARRATION over it: "{narration}"
{era}A candidate picture shows: "{seen}"
Score it on three points, 1 = yes, 0 = no. Near enough is fine - it does not have to be the exact shot, and picture
quality (soft, small, plain) never matters:
- "subject": it shows the main subject of the shot or narration, or the same kind of thing (the same kind of place,
  object, activity or people);
- "line": a viewer would find it a sensible illustration of the NARRATION (a related scene or a fitting mood counts);
- "no_conflict": nothing in it contradicts the narration - not a clearly different event or moment of the story (a
  launch is not a splashdown), not a recognisable place or landmark other than the one the narration is about, not the
  wrong era (ships, aircraft, vehicles, equipment, clothing or technology newer than the time of the narration), not
  the wrong mood.
"veto" is one word, or "" for none. Set it ONLY when:
- "stand_in": its main subject is one person who would be taken to BE someone the narration names (a stranger must not
  stand in for a real person); crowds, hands, places and objects are fine;
- "violence": it shows violence being done to people (a weapon aimed at or firing on people, victims falling, bodies,
  blood) - a documentary never shows a real attack happening;
{vetoes}Reply with ONLY JSON: {{"subject": 0 or 1, "line": 0 or 1, "no_conflict": 0 or 1, "veto": "", "why": "max 12 words"}}"""
VETO_AVOID = """- "avoid": its main focus is something this shot must NOT show: {avoid};
"""
VETO_AI = """- "real_person": this picture is AI-made, and it shows a recognisable real, known person (a public figure's face or
  likeness) - an AI likeness of a real person is never allowed (a described, unnamed type of person is fine);
"""
VETO_ERA = """- "era": the narration names its own date or period ({when}), and the picture is clearly from another era;
"""
# a line that names its own date or period, or a beat meant to look real / be evidence: a wrong era is a veto there
DATED = re.compile(r"\b(1[5-9]\d\d|20\d\d)s?\b|\b(1[5-9]|20)\d0s\b|\b\d{1,2}(st|nd|rd|th) century\b|"
                   r"\b(eighteen|nineteen|twenty)[- ](hundred|oh|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)", re.I)
EVIDENCE = re.compile(r"\b(archival|archive footage|evidence|exhibit|actual (photo|footage)|real (photo|footage)|"
                      r"historical photo(graph)?)\b", re.I)
# a shot that ASKS for a document or sign keeps it (Grok Bot: an evidence beat showing a letter)
WANTS_TEXT = re.compile(r"\b(sign|plaque|poster|document|page|map|newspaper|screenshot|diagram|chart|book|letter|"
                        r"certificate|diploma|memo|note|headline|contract|report|form|ledger|telegram)s?\b", re.I)

# owner, 2026-12-12 ("very few matching renditions"): a photo taken from a file or article NAMED after the person the line
# is about IS that person - the vision model cannot know faces, so it is never asked who it is, only whether the picture
# can stand for them (a portrait at any age is fine; a grave, a building, a signature or a document is not).
JUDGE_PERSON = """A documentary video needs a picture of {person} while the narration says: "{narration}"
The candidate comes from a public-domain / Creative Commons file named after {person}, so it shows {person}.
The vision model describes it as: "{seen}"
Is it a usable picture of {person} for this line? A portrait or photo of them at any age, at work or in public, is
fine. Reject it only when the main subject is NOT a person (a grave, a building, a plaque, a signature, an object, a
document) or the person is tiny / unrecognisable in a crowd.
Reply with ONLY JSON: {{"fits": "yes" or "no", "why": "max 12 words"}}"""

# 2026-12-07, the Gemini judge on the Apollo render: a 2009 orbital photo stood in for the 1969 docking and a modern
# capsule and warship for the splashdown. The judge now knows the story's era (ERA, set per video from its own years)
# and the moment, and no source - a stock clip, a photo, an archive item - is used for two scenes of one video (USED).
ERA = ""
USED = set()


def story_era(text, now_year=None):
    """'1969' / '1961-1972' when every year the story names is at least 15 years ago; '' otherwise (a present-day
    story, or no years at all - the judge then has no era to hold pictures to)."""
    import time as _t
    ys = sorted({int(y) for y in re.findall(r"\b(1[5-9]\d\d|20\d\d)\b", str(text or ""))})
    if not ys or ys[-1] > (now_year or int(_t.strftime("%Y"))) - 15:
        return ""
    return str(ys[0]) if ys[0] == ys[-1] else f"{ys[0]}-{ys[-1]}"


def source_key(c):
    """One id per source: the page URL in its credit, else its page / file / download URL (query dropped)."""
    urls = re.findall(r"https?://[^)\s]+", str((c or {}).get("credit") or ""))   # the last link in a credit line
    k = urls[-1] if urls else str((c or {}).get("page") or (c or {}).get("url") or (c or {}).get("file") or "")
    return k.split("?")[0].rstrip("/").lower()


def taken(c):
    k = source_key(c)
    return bool(k) and k in USED


def claim(c):
    k = source_key(c)
    if k:
        USED.add(k)


def _yes(v):
    return str(v).strip().lower() in ("true", "yes", "1")


class _VSState(threading.local):
    depth = 0       # > 0 inside a vision session of THIS thread
    lock = None     # the GPU interlock context, entered at the session's first real look (lazy)


_VS = _VSState()   # review VF-R01 (2026-12-14): per thread - another thread's session never counts as this one's


def _unload_vision():
    try:
        requests.post(OLLAMA + "/api/generate", timeout=60, json={"model": VISION_MODEL, "keep_alive": 0})
    except Exception:
        pass


@contextlib.contextmanager
def vision_session(desc):
    """Several looks in a row with the vision model kept loaded (a cold load is ~15 s, a warm look ~2 s). Nests.
    Review VF-002 (2026-12-14): the shared GPU lock (Video Studio's) is NOT taken on entry - only at the session's first
    real look - so a session whose shots are already made, cut from the owner's clips or routed to Flow never waits for
    a busy GPU. Once taken it is held until the session ends; the model is unloaded before it is released, also when
    the session ends by an exception (VF-R02)."""
    if _VS.depth:
        _VS.depth += 1
        try:
            yield
        finally:
            _VS.depth -= 1
        return
    _VS.depth, _VS.lock = 1, None
    _VS.desc = desc
    try:
        yield
    finally:
        lk, _VS.lock, _VS.depth = _VS.lock, None, 0
        if lk is not None:
            lk.__exit__(None, None, None)   # runs _unload_vision, then releases the lock


def _session_gpu():
    """Inside a session: take the GPU lock now, at the first look that needs it (waits if someone else has it)."""
    if _VS.lock is None:
        import interlock
        lk = interlock.gpu("vision checks (%s)" % getattr(_VS, "desc", "pictures"), log=log, after=_unload_vision)
        lk.__enter__()
        _VS.lock = lk


def _look(b64, prompt, name):
    body = {"model": VISION_MODEL, "stream": False, "messages": [{"role": "user", "content": prompt, "images": [b64]}],
            "options": {"temperature": 0.1, "num_predict": 200}}
    if _VS.depth:   # inside a session: the lock is held and the model stays loaded until the session ends
        _session_gpu()
        return requests.post(OLLAMA + "/api/chat", timeout=240, json=dict(body, keep_alive="5m"))
    # GPU interlock (owner, 2026-11-23): outside a session the shared GPU lock is held only for this one look, and
    # keep_alive 0 makes Ollama unload the model as soon as it answers - the VRAM is free again when the lock is.
    import interlock
    with interlock.gpu("vision check (%s)" % name):
        return requests.post(OLLAMA + "/api/chat", timeout=240, json=dict(body, keep_alive=0))


def fast_ask(prompt, max_tokens=800):
    """DeepSeek's fast non-thinking model for short judgements; the default model if it fails."""
    from deepseek_client import ask
    try:
        r = ask(prompt, max_tokens=max_tokens, model=FAST_MODEL)
        if r and r.strip():
            return r
    except Exception:
        pass
    return ask(prompt, max_tokens=2000)


def clip_duration(mp4):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)],
                           capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip() or 0) or 6.0
    except Exception:
        return 6.0


def clip_sheet(mp4, dur, out):
    """4 frames of a clip (at 15/38/62/85 %) as one 2x2 sheet -> True when made."""
    out = Path(out)
    parts = []
    for i, f in enumerate((0.15, 0.38, 0.62, 0.85)):
        p = out.with_name(f"{out.stem}_{i}.jpg")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, (dur or 4) * f):.2f}", "-i", str(mp4),
                        "-frames:v", "1", "-vf", "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2",
                        "-q:v", "3", str(p)], capture_output=True)
        if not p.is_file():
            return False
        parts.append(p)
    subprocess.run(["ffmpeg", "-y", "-v", "error", *sum((["-i", str(p)] for p in parts), []), "-filter_complex",
                    "[0][1][2][3]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0", "-q:v", "3", str(out)], capture_output=True)
    for p in parts:
        p.unlink(missing_ok=True)
    return out.is_file()


JUDGE_VERSION = hashlib.sha1("|".join([DESCRIBE, DESCRIBE_CLIP, JUDGE, JUDGE_PERSON, VETO_AVOID, VETO_AI, VETO_ERA])
                             .encode("utf-8")).hexdigest()[:12]
JUDGE_CACHE = {}   # per job (reset_judge): nothing is judged twice
JUDGE_LOG = []     # per job: one entry per real judgement (score, missed flags, veto) for the timing report


def reset_judge():
    JUDGE_CACHE.clear()
    JUDGE_LOG.clear()


def judge_stats():
    """-> counts for the timing report: passes at 3/3 and 2/3, rejects by missed flag and by veto, cache hits."""
    out = {"judged": 0, "pass_3": 0, "pass_2": 0, "rejected": 0, "missed": {}, "vetoes": {}, "cached": 0}
    for e in JUDGE_LOG:
        if e.get("cached"):
            out["cached"] += 1
            continue
        out["judged"] += 1
        if e.get("ok"):
            out["pass_3" if e.get("score") == 3 else "pass_2"] += 1
            continue
        out["rejected"] += 1
        if e.get("veto"):
            out["vetoes"][e["veto"]] = out["vetoes"].get(e["veto"], 0) + 1
        for f in e.get("missed") or []:
            out["missed"][f] = out["missed"].get(f, 0) + 1
    return out


def _judge_key(image_path, *parts):
    try:
        h = hashlib.sha1(Path(image_path).read_bytes()).hexdigest()
    except OSError:
        return None
    return (h, JUDGE_VERSION) + tuple(str(x) for x in parts)


def check(image_path, narration, shot="", era=None, person="", avoid="", clip=False, labels_ok=False, ai_made=False):
    """-> (ok, reason). Fails closed: a picture that cannot be described or judged is not used.
    clip=True: image_path is a 2x2 sheet of 4 frames from one clip (clip_sheet).
    labels_ok=True: a picture made in code (a STAGE scene) labels its objects on purpose - the text / sign / document
    and overlay rules (meant for stock and photos) are skipped; it is judged on what it shows.
    ai_made=True: an AI picture - a recognisable real person in it is a veto (Tariq's people rule).
    Item 3 of the speed spec: pass at 2 of 3 (subject, line, no_conflict) unless a veto; one judgement per candidate
    per job (JUDGE_CACHE, keyed on the file's bytes, the question and the judge's version)."""
    era = ERA if era is None else era
    key = _judge_key(image_path, narration, shot, era, person, avoid, clip, labels_ok, ai_made)
    if key and key in JUDGE_CACHE:
        ok, why = JUDGE_CACHE[key]
        JUDGE_LOG.append({"cached": True})
        return ok, why + " (cached)"
    ok, why, entry = _judge(image_path, narration, shot, era, person, avoid, clip, labels_ok, ai_made)
    JUDGE_LOG.append(dict(entry, ok=ok))
    if key and not why.startswith(("check unavailable", "judge unavailable")):   # an outage is not a verdict
        JUDGE_CACHE[key] = (ok, why)
    return ok, why


def _judge(image_path, narration, shot, era, person, avoid, clip, labels_ok, ai_made):
    """-> (ok, reason, log entry)."""
    try:
        b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
        r = _look(b64, DESCRIBE_CLIP if clip else DESCRIBE, Path(image_path).name)
        txt = r.json()["message"]["content"]
        j = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
    except Exception as e:
        return False, f"check unavailable ({str(e)[:60]})", {"veto": "unavailable"}
    if clip and str(j.get("same_scene", "true")).strip().lower() in ("false", "no", "0"):
        return False, f"cuts to another scene ({str(j.get('seen', ''))[:70]})", {"veto": "cuts"}
    seen = str(j.get("seen", ""))[:160]
    thing = str(j.get("thing", "")).lower()
    # 2026-11-22: a historical plaque (a green sign full of text) passed as "the Molasses Flood" because the model read
    # its words back as the description. Text-heavy pictures and signs/documents are not scene pictures - unless the
    # shot itself asks for a document or sign (Grok Bot, 2026-12-16).
    wants_text = bool(WANTS_TEXT.search(f"{shot} {narration}"))
    if not labels_ok and not wants_text and (str(j.get("text_share", "")).strip().lower() == "lots" or re.search(
            r"\b(sign|plaque|poster|document|page|map|newspaper|text|screenshot|diagram|chart|book|letter)\b", thing)):
        return False, f"mostly text / a sign or document ({thing or seen[:60]})", {"veto": "text"}
    seen = f"{thing}: {seen}" if thing else seen
    if _yes(j.get("overlay")) and not labels_ok:
        return False, f"text/watermark over the picture (shows {seen[:80]})", {"veto": "overlay"}
    if _yes(j.get("garbled")):   # a content defect (melted objects, warped faces), not a quality one: a veto
        return False, f"garbled (shows {seen[:80]})", {"veto": "garbled"}
    v, err = None, ""
    for _ in range(2):   # DeepSeek now and then returns an empty answer: ask ONCE more (never a second opinion)
        try:
            if person:
                prompt = JUDGE_PERSON.format(person=person, narration=narration[:400].replace('"', "'"), seen=seen.replace('"', "'"))
            else:
                when = DATED.search(narration or "") or EVIDENCE.search(f"{shot} {narration}")
                vetoes = ((VETO_AVOID.format(avoid=str(avoid).replace('"', "'")) if avoid else "")
                          + (VETO_AI if ai_made else "")
                          + (VETO_ERA.format(when=when.group(0)) if when else ""))
                prompt = JUDGE.format(shot=re.sub(r"\(Same .*?\)|\bNot: [^.]*\.", "", shot or narration)[:900].replace('"', "'"),
                                      narration=narration[:400].replace('"', "'"), seen=seen.replace('"', "'"),
                                      era=f"The story happens in {era}.\n" if era else "", vetoes=vetoes)
            reply = fast_ask(prompt)
            v = json.loads(reply[reply.find("{"):reply.rfind("}") + 1])
            break
        except Exception as e:
            err = str(e)[:60]
    if v is None:
        return False, f"judge unavailable ({err})", {"veto": "unavailable"}
    if person:   # a named person's own photo: yes / no, as before
        if not _yes(str(v.get("fits", "")).strip().lower()):
            return False, f"does not fit: {str(v.get('why', ''))[:70]} (shows {seen[:70]})", {"missed": ["person"]}
        return True, f"ok - {seen[:90]}", {"score": 3}
    veto = str(v.get("veto") or "").strip().lower().strip('"')
    if veto and veto not in ("none", "no", "false", "0", "-"):
        return False, f"veto: {veto} - {str(v.get('why', ''))[:70]} (shows {seen[:70]})", {"veto": veto}
    flags = {f: _one(v.get(f)) for f in ("subject", "line", "no_conflict")}
    score = sum(flags.values())
    missed = [f for f, x in flags.items() if not x]
    if score >= 2:
        if score == 3:
            return True, f"ok [3/3] - {seen[:90]}", {"score": 3}
        return True, f"ok (related) [2/3, missed {missed[0]}] - {seen[:85]}", {"score": 2, "missed": missed}
    return False, (f"does not fit [{score}/3, missed {', '.join(missed)}]: {str(v.get('why', ''))[:70]} "
                   f"(shows {seen[:70]})"), {"score": score, "missed": missed}


def _one(x):
    """A 0/1 flag from the judge's JSON (1, "1", true, "yes")."""
    return 1 if str(x).strip().lower() in ("1", "true", "yes", "1.0") else 0


def _frame(mp4, at, out):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(mp4), "-frames:v", "1", "-q:v", "3", str(out)],
                   capture_output=True)
    return Path(out).is_file()


# ------------------------------------------------------------------ rung 1: stock footage
@_searched("pexels")
def _pexels(q, n=8):
    k = _key("pexels_api_key")
    if not k:
        return []
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={**UA, "Authorization": k}, timeout=30,
                         params={"query": q, "orientation": "landscape", "per_page": n, "size": "medium"})
        out = []
        for v in r.json().get("videos", []):
            files = sorted([f for f in v.get("video_files", []) if (f.get("width") or 0) >= STOCK_MIN_W and f.get("file_type") == "video/mp4"],
                           key=lambda f: abs((f.get("width") or 0) - 1920))
            if files and 4 <= (v.get("duration") or 0) <= 60:
                slug = re.sub(r"[-\d]+$", "", (v.get("url") or "").rstrip("/").split("/")[-1]).replace("-", " ")
                small = sorted([f for f in v.get("video_files", []) if (f.get("width") or 0) >= 600 and f.get("file_type") == "video/mp4"],
                               key=lambda f: f.get("width") or 0)
                out.append({"src": "pexels", "url": files[0]["link"], "preview": small[0]["link"] if small else files[0]["link"],
                            "desc": slug, "dur": v["duration"],
                            "credit": f"Video: {v.get('user', {}).get('name', 'Pexels')} on Pexels ({v.get('url')})"})
        return out
    except Exception as e:
        log(f"    pexels: {str(e)[:80]}")
        spin_fail("pexels", f"{type(e).__name__}: {e}")
        return []


@_searched("pixabay")
def _pixabay(q, n=8):
    k = _key("pixabay_api_key")
    if not k:
        return []
    try:
        r = requests.get("https://pixabay.com/api/videos/", headers=UA, timeout=30,
                         params={"key": k, "q": q[:100], "per_page": max(3, n), "safesearch": "true"})
        out = []
        for v in r.json().get("hits", []):
            f = (v.get("videos") or {}).get("large") or (v.get("videos") or {}).get("medium") or {}
            sm = (v.get("videos") or {}).get("tiny") or (v.get("videos") or {}).get("small") or {}
            if f.get("url") and (f.get("width") or 0) >= STOCK_MIN_W and 4 <= (v.get("duration") or 0) <= 60:
                out.append({"src": "pixabay", "url": f["url"], "preview": sm.get("url") or f["url"], "desc": v.get("tags", ""), "dur": v["duration"],
                            "credit": f"Video: {v.get('user', 'Pixabay')} on Pixabay ({v.get('pageURL')})"})
        return out
    except Exception as e:
        log(f"    pixabay: {str(e)[:80]}")
        spin_fail("pixabay", f"{type(e).__name__}: {e}")
        return []


IA_UA = {"User-Agent": "VideoFactory/1.0 (https://github.com/tariq424/video-flow; personal narrated-video tool)"}


def _ia_licence(url):
    """Only public domain: CC0 or the Public Domain Mark (anything else - no licence, NC/ND, BY - is skipped)."""
    u = (url or "").lower()
    return "cc0" if "publicdomain/zero" in u else "pdm" if "creativecommons.org/publicdomain/" in u else None


def _ia_txt(v):
    if isinstance(v, list):
        v = " ".join(map(str, v))
    return re.sub(r"<[^>]+>", " ", str(v or "")).strip()


_STOP = {"the", "a", "an", "of", "in", "on", "at", "with", "and", "for", "to", "from", "by", "into", "over"}


# --- queries (Grok Bot's speed spec, item 7) ----------------------------------------------------------------------------
# A search is the subject plus its main action, plus the setting when it matters ("hummingbird hovering feeder"): never
# the full beat prompt, never style / camera words, and never a pose or mood word on its own. Koda gets the same queries.
QUERY_MAX_WORDS = 6
STYLE_WORDS = re.compile(
    r"\b(photo-?realistic|realistic|cinematic|film grain|4k|8k|uhd|hd|hdr|high detail|bokeh|shallow depth of field|"
    r"slow[- ]motion|b-?roll|stock|footage|video|clip|photo(graph)?|image|picture|shot|angle|close-?up|extreme|"
    r"wide|medium|establishing|aerial view|lens|lighting|16:9|9:16|landscape orientation)\b", re.I)
MOOD_POSE = {"dramatic", "moody", "emotional", "sad", "happy", "joyful", "mysterious", "serene", "peaceful", "tense",
             "beautiful", "epic", "ominous", "atmosphere", "aesthetic", "somber", "sombre", "nostalgic", "hopeful", "lonely", "calm", "atmospheric",
             "dark", "bright", "warm", "cold", "golden", "soft", "standing", "sitting", "posing", "pose", "looking",
             "portrait", "silhouette", "silhouetted", "thoughtful", "pensive", "smiling", "staring", "gazing", "mood",
             "vibe", "feeling", "concept", "abstract", "background", "scene", "view"}


# Grok Bot's #51 review (a Studio line about hummingbirds "in brief bursts like a kestrel" showed a kestrel): a query
# is the line's main subject, never an example or a contrast from it - everything from the comparison on is cut.
COMPARE = re.compile(r"\b(like|unlike|as \w+ as|compared (to|with)|than|similar to|resembling|the way|just as)\b.*$", re.I)
LEAD_SETTING = re.compile(r"^\s*(in|at|on|inside|outside|under|over|during|across|beside|near|from)\b[^,]{0,80},\s*", re.I)


def clean_query(q):
    """One search phrase -> subject + action (+ setting), at most QUERY_MAX_WORDS content words; '' when nothing but
    style, pose or mood words is left (such a query is dropped). A comparison is cut off; a leading setting clause
    ("In a sunlit garden, ...") is moved behind, so the cap never drops the subject."""
    t = STYLE_WORDS.sub(" ", str(q or ""))
    lead = LEAD_SETTING.match(t)
    if lead:
        t = t[lead.end():] + " " + lead.group(0).rstrip(", ")
    t = COMPARE.sub("", t)
    words = [w for w in re.findall(r"[A-Za-z0-9'-]+", t) if w.lower() not in _STOP and w.strip("-'")]
    if not [w for w in words if w.lower() not in MOOD_POSE]:
        return ""
    return " ".join(words[:QUERY_MAX_WORDS])


def queries_of(scene, k=3):
    """The shot's searches, cleaned and de-duplicated; when it has none, its subject read from the visual (never the
    whole prompt)."""
    out = []
    for q in list(scene.get("queries") or []) + [scene.get("stock") or ""]:
        c = clean_query(q)
        if c and c.lower() not in [x.lower() for x in out]:
            out.append(c)
    if not out:
        c = clean_query(re.sub(r"^\s*(a|an|the)\b", "", str(scene.get("visual") or scene.get("shot") or ""))[:120])
        out = [c] if c else []
    return out[:k]


def short_q(q, k=3):
    """The first k content words of a search phrase - archive and photo libraries match EVERY word, so a 6-word stock
    phrase finds nothing there ("Israeli Supreme Court building Jerusalem exterior" -> 0, "Israeli Supreme Court" -> 11)."""
    return " ".join([w for w in re.findall(r"[A-Za-z0-9'-]+", q or "") if w.lower() not in _STOP][:k])


@_searched("archive")
def _archive_films(q, n=5, budget=40):
    """Internet Archive public-domain films (Prelinger Archives first) - old newsreels and documentaries, the library
    most likely to have real footage of a story's own era. Written for this project after Video Studio's archive.py."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", short_q(q)) if len(w) > 2]
    if not words:
        return []
    t_end = time.time() + budget
    docs = []
    for coll in ("prelinger", None):
        query = f"({' AND '.join(words)}) AND mediatype:(movies) AND licenseurl:*publicdomain*"
        if coll:
            query = f"collection:{coll} AND " + query
        try:
            r = requests.get("https://archive.org/advancedsearch.php", headers=IA_UA, timeout=20, params={
                "q": query, "fl[]": ["identifier", "title", "licenseurl"], "rows": 8, "output": "json"})
            docs += [d for d in r.json().get("response", {}).get("docs", []) if _ia_licence(d.get("licenseurl"))]
        except Exception as e:
            log(f"    archive: search failed ({str(e)[:60]})")
        if len(docs) >= n:
            break
    out, seen = [], set()
    for d in docs:
        if len(out) >= n or time.time() > t_end:
            break
        ident = d["identifier"]
        if ident in seen:
            continue
        seen.add(ident)
        try:
            m = requests.get(f"https://archive.org/metadata/{ident}", headers=IA_UA, timeout=15).json()
        except Exception:
            continue
        md = m.get("metadata") or {}
        if not _ia_licence(md.get("licenseurl")):
            continue   # re-checked on the item itself
        best = None
        for f in m.get("files") or []:
            name = f.get("name", "")
            if not name.lower().endswith(".mp4"):
                continue
            try:
                h, ln = int(float(f.get("height") or 0)), f.get("length") or 0
                ln = sum(float(x) * 60 ** i for i, x in enumerate(reversed(str(ln).split(":")))) if ":" in str(ln) else float(ln)
            except ValueError:
                continue
            if h >= 360 and ln >= 6 and (best is None or h > best[0]):
                best = (h, ln, name)
        if not best:
            continue
        page = f"https://archive.org/details/{ident}"
        title = _ia_txt(md.get("title"))[:90] or ident
        out.append({"src": "archive", "url": f"https://archive.org/download/{ident}/" + requests.utils.quote(best[2]),
                    "dur": best[1], "page": page, "film": True,
                    "desc": (title + ". " + _ia_txt(md.get("subject"))[:100] + ". " + _ia_txt(md.get("description"))[:140]).strip(),
                    "credit": f"Film: {title} ({_ia_txt(md.get('creator'))[:50] or 'Internet Archive'}), public domain, "
                              f"Internet Archive ({page})"})
    return out


def _rank(cands, narration, ask=None, shot=""):
    """DeepSeek orders the candidates by their library title / tags (cheap, no download): literal matches first, then a
    related scene or a fitting mood - as Video Studio ranks them."""
    if len(cands) <= 1:
        return cands
    listing = "\n".join(f"{i}: [{c['src']}] {c['desc'][:120]}" for i, c in enumerate(cands))
    try:
        reply = fast_ask(f"Narration: \"{narration}\"\n" + (f"Ideal shot: \"{shot[:300]}\"\n" if shot else "") +
                         (f"The story happens in {ERA}.\n" if ERA else "") +
                         f"\nCandidate clips/photos (index: [library] title or tags):\n{listing}\n\n"
                         "You are a documentary editor. Which candidates could illustrate this narration? Literal matches "
                         "first, then related scenes of the same kind or a fitting mood. Leave out unrelated subjects, "
                         "clearly modern things in a historical story, people posing for the camera, tutorials and title "
                         "cards. Answer with ONLY a JSON list of indexes, best first. [] if none could fit.", max_tokens=300)
        idx = json.loads(reply[reply.find("["):reply.rfind("]") + 1])
        return [cands[i] for i in idx if isinstance(i, int) and 0 <= i < len(cands)]
    except Exception:
        return cands


def wide_search(queries, want=30):
    """owner, 2026-12-13 ("cast a wide net, just like video studio"): EVERY phrasing runs - Pixabay for all three,
    Pexels for the first two (its 200 searches/hour stay far away), Internet Archive films for the first - and the
    lists are interleaved, so a broad phrasing's good match is not buried under the specific one's near misses."""
    lists = []
    for i, q in enumerate(queries[:3]):
        if i < 2:
            lists.append(_pexels(q))
        lists.append(_pixabay(q))
        if i == 0:
            lists.append(_archive_films(q))
    out, seen = [], set()
    for k in range(max(map(len, lists), default=0)):
        for l in lists:
            if k < len(l) and l[k]["url"] not in seen:
                seen.add(l[k]["url"])
                out.append(l[k])
    return out[:want]


def _fetch_clip(c, dest, preview=True):
    """Download one candidate clip - its small preview file for the check, the HD file for the winner. An archive film is
    cut to a 20 s piece without downloading the whole film (that piece is also what the video uses)."""
    dest = Path(dest)
    if c.get("film"):
        start = 0.0 if c["dur"] < 60 else min(c["dur"] * 0.3, 120.0)
        try:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.1f}", "-t", "20", "-i", c["url"], "-an",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(dest)], capture_output=True, timeout=75)
        except subprocess.TimeoutExpired:
            dest.unlink(missing_ok=True)
            return False
        c["dur"] = min(20.0, max(0.0, c["dur"] - start))
        return dest.is_file() and dest.stat().st_size > 50000
    data = requests.get(c.get("preview") if preview and c.get("preview") else c["url"], headers=UA, timeout=180).content
    if len(data) < 30000:
        return False
    dest.write_bytes(data)
    return True


# ------------------------------------------------------------------ fetch first, look later (owner, 2026-12-13:
# "collect all the assets which did not require GPU first"). prefetch() searches, ranks and downloads every rung's
# candidates for a shot with no GPU at all; topic_video runs it for every shot in parallel BEFORE any vision check, then
# checks them all in one GPU session. A rung called for a shot that was not prefetched fetches live, as before.
PRE = {}


def _skey(scene):
    import hashlib
    return hashlib.sha1((str(scene.get("visual", "")) + "|" + str(scene.get("narration", ""))).encode("utf-8")).hexdigest()[:16]


LATE = []   # futures still running after their _parallel budget (review VF-003): never trusted, only counted


def _parallel(fn, items, workers=4, budget=120):
    """fn(item) for every item in parallel -> results in item order (None for a failure or one slower than budget).
    A task slower than the budget keeps running in the background (Python cannot stop a thread), so fn must never
    write a file another rung may use: write to its own staging path and let the caller promote what it accepts."""
    ex = cf.ThreadPoolExecutor(workers)
    shot = getattr(_TL, "shot", None)   # a shot's searches stay that shot's in the worker threads (anti-spin breaker)

    def run(x):
        _TL.shot = shot
        try:
            return fn(x)
        finally:
            _TL.shot = None
    futs = [ex.submit(run, x) for x in items]
    cf.wait(futs, timeout=budget)
    out = []
    for f in futs:
        try:
            out.append(f.result(timeout=0) if f.done() else None)
        except Exception:
            out.append(None)
    LATE.extend(f for f in futs if not f.done())
    ex.shutdown(wait=False, cancel_futures=True)
    return out


def stock_prefetch(scene, d):
    """No GPU: search every phrasing, rank, download the top candidates' small previews + 4-frame sheets."""
    qs = queries_of(scene)
    if not qs:
        return []
    pool = wide_search(qs)
    cands = [c for c in _rank(pool, scene["narration"], shot=scene.get("visual", "")) if not taken(c)][:TOP]
    if not cands:
        log(f"    stock: nothing that could fit among {len(pool)} result(s)")
        return []
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    _later("stock", scene, cands[PRE_TOP:], d, PRE_TOP)
    return _stock_get(cands[:PRE_TOP], d, 0)


def _stock_get(cands, d, start):
    """Download stock candidates (preview + 4-frame sheet) -> [(c, mp4, sheet)]."""
    def prep(ic):
        i, c = ic
        mp4, sheet = d / f"stock_{i}.mp4", d / f"stock_{i}.jpg"
        return (c, mp4, sheet) if _fetch_clip(c, mp4) and clip_sheet(mp4, c["dur"], sheet) else None

    got = _parallel(prep, list(enumerate(cands, start)), workers=3, budget=150)
    for c, g in zip(cands, got):
        if not g:
            log(f"    stock {c['src']}: could not be downloaded in time")
    return [g for g in got if g]


HD_LATER = False   # topic_video sets it: a winner's HD file is fetched after the checks (hd_fetch), not inside them
_HD = {"todo": []}


def hd_fetch(budget=600):
    """The HD files of the stock winners picked with HD_LATER, fetched in parallel with no GPU held. Each lands on a
    staging path and replaces the preview copy atomically; its last frame (the scene's still) is taken again.
    A download that fails or is late leaves the preview in place. -> how many were upgraded."""
    todo, _HD["todo"] = _HD["todo"], []
    if not todo:
        return 0

    def one(it):
        c, out = it
        part = out.with_name(out.stem + ".hd_part.mp4")
        try:
            if not _fetch_clip(dict(c), part, preview=False):
                return False
            return part
        except Exception:
            return False

    got = _parallel(one, todo, workers=3, budget=budget)
    n = 0
    for (c, out), part in zip(todo, got):
        if not part:
            continue
        try:
            os.replace(part, out)
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-sseof", "-0.1", "-i", str(out), "-frames:v", "1", "-q:v", "2",
                            str(out.with_suffix(".jpg"))], capture_output=True, timeout=60)
            n += 1
        except OSError:
            Path(part).unlink(missing_ok=True)
    log(f"stock: HD files for {n} of {len(todo)} clip(s) (the rest keep their preview)")
    return n


@_one_shot
def stock_video(scene, out_mp4, ask, tmp):
    k = _skey(scene)
    items = PRE[k].get("stock") if k in PRE and "stock" in PRE[k] else [] if READY_ONLY[0] else stock_prefetch(scene, Path(tmp) / "stock_live")
    if not items and ("stock", k) not in MORE:
        return None
    with vision_session("stock clips"):
        for c, mp4, sheet in (x for b in _batches("stock", scene, items, _stock_get) for x in b):
            if taken(c) or not Path(sheet).is_file():
                continue
            ok, why = check(sheet, scene["narration"], scene.get("visual", ""), avoid=scene.get("avoid", ""), clip=True)
            log(f"    stock {c['src']}: {why}")
            if not ok:
                continue
            hd = not (c.get("film") or not c.get("preview") or c["preview"] == c["url"])
            if hd and HD_LATER:   # review VF-002: the HD download happens after the GPU session, not inside it
                shutil.copyfile(mp4, out_mp4)
                _HD["todo"].append((c, Path(out_mp4)))
            else:
                try:   # the winner's HD file (the preview stays if that download fails)
                    if not hd or not _fetch_clip(c, out_mp4, preview=False):
                        shutil.copyfile(mp4, out_mp4)
                except Exception:
                    shutil.copyfile(mp4, out_mp4)
            claim(c)
            MORE.pop(("stock", k), None)
            return c
    Path(out_mp4).unlink(missing_ok=True)
    return None


# ------------------------------------------------------------------ rung 2: real photos
@_searched("openverse")
def _openverse(q, n=12):
    try:
        r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=30,
                         params={"q": q, "license": "cc0,pdm,by,by-sa", "page_size": n, "mature": "false"})
        if r.status_code != 200:
            spin_fail("openverse", f"HTTP {r.status_code}")
            return []
        out = []
        for x in r.json().get("results", []):
            if (x.get("width") or 0) >= MIN_W and x.get("license") in OK_LIC and (x.get("width") or 0) >= (x.get("height") or 1):
                out.append({"src": "openverse", "url": x["url"], "desc": x.get("title") or "", "lic": x["license"],
                            "credit": f"Photo: {x.get('title') or 'untitled'} by {x.get('creator') or 'unknown'}, "
                                      f"{LIC_NAME[x['license']]} {x.get('license_version') or ''} ({x.get('foreign_landing_url') or x['url']})"})
        return sorted(out, key=lambda c: OK_LIC[c["lic"]])
    except Exception as e:
        spin_fail("openverse", f"{type(e).__name__}: {e}")
        return []


@_searched("commons")
def _commons(q, n=12):
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:bitmap {q}", "gsrnamespace": 6,
            "gsrlimit": n, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1920})
        out = []
        for pg in (r.json().get("query", {}).get("pages", {}) or {}).values():
            ii = (pg.get("imageinfo") or [{}])[0]
            md = ii.get("extmetadata") or {}
            lic = (md.get("LicenseShortName", {}).get("value") or "").lower()
            key = "cc0" if "cc0" in lic else "pdm" if "public domain" in lic else "by-sa" if "by-sa" in lic else "by" if "cc by" in lic else None
            if key and (ii.get("width") or 0) >= MIN_W and (ii.get("width") or 0) >= (ii.get("height") or 1):
                artist = re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value") or "unknown")[:60]
                out.append({"src": "commons", "url": ii.get("thumburl") or ii["url"], "desc": pg.get("title", ""), "lic": key,
                            "credit": f"Photo: {pg.get('title', '').replace('File:', '')} by {artist}, {md.get('LicenseShortName', {}).get('value')} "
                                      f"({ii.get('descriptionurl')})"})
        return out
    except Exception as e:
        spin_fail("commons", f"{type(e).__name__}: {e}")
        return []


def _to_jpg(data, out):
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = im.size
    if w / h > 16 / 9:
        nw = int(h * 16 / 9)
        im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w * 9 / 16)
        im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im.resize((1920, 1080), Image.LANCZOS).save(out, "JPEG", quality=92)


def _to_jpg_fit(data, out):
    """A picture that is close to 16:9 is cropped to it; an upright or square one (a portrait) is shown WHOLE over its own
    blurred fill, so no head is cut off (the Blender camera keeps a padded still's whole picture in frame)."""
    from PIL import Image, ImageFilter
    im = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = im.size
    if w / h >= 1.45:
        return _to_jpg(data, out)
    bg = im.resize((1920, int(1920 * h / w)), Image.LANCZOS)
    top = (bg.size[1] - 1080) // 2
    bg = bg.crop((0, top, 1920, top + 1080)).filter(ImageFilter.GaussianBlur(40))
    bg = Image.eval(bg, lambda v: int(v * 0.55))
    fg = im.resize((int(1080 * w / h), 1080), Image.LANCZOS)
    bg.paste(fg, ((1920 - fg.size[0]) // 2, 0))
    bg.save(out, "JPEG", quality=92)


def _commons_files(titles):
    """Commons file titles -> [{url, page, credit, lic}] for the free ones (CC / public domain)."""
    if not titles:
        return []
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "titles": "|".join(titles[:20]), "prop": "imageinfo",
            "iiprop": "url|size|extmetadata", "iiurlwidth": 1600})
        out = []
        order = {t.replace("_", " ").lower(): i for i, t in enumerate(titles)}
        pages = sorted((r.json().get("query", {}).get("pages", {}) or {}).values(),
                       key=lambda pg: order.get(pg.get("title", "").lower(), 99))   # the lead image stays first
        for pg in pages:
            ii = (pg.get("imageinfo") or [{}])[0]
            md = ii.get("extmetadata") or {}
            lic = md.get("LicenseShortName", {}).get("value") or ""
            if not ii.get("url") or not re.search(r"(?i)\bcc\b|cc0|cc-by|public domain|pd", lic) or (ii.get("width") or 0) < 300:
                continue
            artist = re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value") or "unknown")[:60].strip()
            out.append({"src": "commons", "url": ii.get("thumburl") or ii["url"], "page": ii.get("descriptionurl"),
                        "desc": pg.get("title", ""), "credit": f"Photo: {pg.get('title', '').replace('File:', '')} by {artist}, "
                                                             f"{lic} ({ii.get('descriptionurl')})"})
        return out
    except Exception:
        return []


@_searched("person search")
def _person_candidates(name):
    """Free photos OF a named person: their Wikipedia article's free lead image first, then Commons files named after
    them (a search hit on the words alone is often someone else). -> [candidate]"""
    titles = []
    try:
        r = requests.get("https://en.wikipedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "titles": name, "redirects": 1, "prop": "pageimages",
            "piprop": "name", "pilicense": "free"})
        for pg in (r.json().get("query", {}).get("pages", {}) or {}).values():
            if pg.get("pageimage"):
                titles.append("File:" + pg["pageimage"])
    except Exception:
        pass
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "list": "search", "srsearch": f"filetype:bitmap {name}",
            "srnamespace": 6, "srlimit": 25})
        for x in r.json().get("query", {}).get("search", []):
            t = x.get("title", "")
            flat = re.sub(r"[\s_\-.,()]+", " ", t.lower())
            if re.search(r"\b" + re.escape(" ".join(name.lower().split())) + r"\b", flat) and t not in titles:   # the full name, in order
                titles.append(t)
    except Exception:
        pass
    skip = re.compile(r"(?i)grave|tomb|signature|autograph|plaque|house|street|stamp|coin|statue|bust|logo|poster|cover")
    return [c for c in _commons_files([t for t in titles if not skip.search(t)]) if c]


def _get_image(c, dest):
    r = requests.get(c["url"], headers=UA, timeout=60)
    if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
        raise RuntimeError(f"download refused (HTTP {r.status_code}, {r.headers.get('content-type', '?')[:30]})")
    _to_jpg_fit(r.content, dest)
    return dest


def person_prefetch(scene, d):
    """No GPU: free photos of each named person (Wikipedia lead image, Commons files named after them), downloaded."""
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    jobs, rest = [], []
    for name in [str(x).strip() for x in scene.get("people") or [] if str(x).strip()]:
        mine = [(name, c, d / f"person_{len(jobs) + len(rest) + i}.jpg")
                for i, c in enumerate([c for c in _person_candidates(name) if not taken(c)][:5])]
        jobs += mine[:PRE_TOP]   # 2026-12-15: 12 of 14 person winners were the first photo, 2 the second
        rest += mine[PRE_TOP:]
    _later("person", scene, rest, d, PRE_TOP)
    return _person_get(jobs)


def _person_get(jobs, d=None, start=0):
    got = _parallel(lambda j: _get_image(j[1], j[2]), jobs, workers=4, budget=90)
    return [(n, c, g) for (n, c, _), g in zip(jobs, got) if g]


@_one_shot
def person_photo(scene, out_jpg):
    """owner, 2026-12-12: a line about a REAL, named person shows a real photo of THAT person when a free one exists
    (before stock footage or any AI picture). -> candidate or None"""
    if not any(str(x).strip() for x in scene.get("people") or []):
        return None
    k = _skey(scene)
    items = PRE[k].get("person") if k in PRE and "person" in PRE[k] else [] if READY_ONLY[0] else person_prefetch(scene, Path(out_jpg).parent / "person_live")
    if items or ("person", k) in MORE:
        with vision_session("person photos"):
            for name, c, jpg in (x for b in _batches("person", scene, items, _person_get) for x in b):
                if taken(c):
                    continue
                ok, why = check(jpg, scene["narration"], person=name)
                log(f"    person photo ({name}): {why}")
                if ok:
                    shutil.copyfile(jpg, out_jpg)
                    claim(c)
                    MORE.pop(("person", k), None)
                    return c
    Path(out_jpg).unlink(missing_ok=True)
    return None


def photo_prefetch(scene, d):
    """No GPU: CC / public-domain photo candidates, ranked and downloaded. Wide net (owner, 2026-12-13): the shot's
    archive phrase (a person, an event and year) AND short forms of its stock phrases - before, a shot without an archive
    phrase got no photo search at all. Openverse for the first two phrases (its anonymous daily allowance), Commons for all."""
    qs = []
    for q in [scene.get("photo") or ""] + [short_q(x) for x in queries_of(scene)]:
        if q and q.lower() not in [x.lower() for x in qs]:
            qs.append(q)
    if not qs:
        return []
    lists = _parallel(lambda j: j[0](j[1]), [(_openverse, q) for q in qs[:2]] + [(_commons, q) for q in qs], workers=4, budget=60)
    pool, seen = [], set()
    lists = [l or [] for l in lists]
    for k in range(max(map(len, lists), default=0)):
        for l in lists:
            if k < len(l) and l[k]["url"] not in seen:
                seen.add(l[k]["url"])
                pool.append(l[k])
    cands = [c for c in _rank(pool[:30], scene["narration"], shot=scene.get("visual", "")) if not taken(c)][:TOP]
    if not cands:
        if pool:
            log(f"    photo: nothing that could fit among {len(pool)} result(s)")
        return []
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    _later("photo", scene, cands[PRE_TOP:], d, PRE_TOP)
    return _photo_get(cands[:PRE_TOP], d, 0)


def _photo_get(cands, d, start):
    got = _parallel(lambda ic: _get_image(ic[1], d / f"photo_{ic[0]}.jpg"), list(enumerate(cands, start)), workers=3, budget=90)
    return [(c, g) for c, g in zip(cands, got) if g]


@_one_shot
def real_photo(scene, out_jpg, ask):
    k = _skey(scene)
    items = PRE[k].get("photo") if k in PRE and "photo" in PRE[k] else [] if READY_ONLY[0] else photo_prefetch(scene, Path(out_jpg).parent / "photo_live")
    if items or ("photo", k) in MORE:
        with vision_session("photos"):
            for c, jpg in (x for b in _batches("photo", scene, items, _photo_get) for x in b):
                if taken(c):
                    continue
                ok, why = check(jpg, scene["narration"], scene.get("visual", ""), avoid=scene.get("avoid", ""))
                log(f"    photo {c['src']}: {why}")
                if ok:
                    shutil.copyfile(jpg, out_jpg)
                    claim(c)
                    MORE.pop(("photo", k), None)
                    return c
    Path(out_jpg).unlink(missing_ok=True)
    return None


PRE_GEN = [0]   # bumped when PRE is cleared: a prefetch from an older generation finishing late is dropped


@_one_shot
def prefetch(scene, d, rungs=("person", "stock", "photo")):
    """Every rung's candidates for one shot, no GPU -> PRE[shot]. Safe to run for many shots at once."""
    gen = PRE_GEN[0]
    k = _skey(scene)
    d = Path(d) / k
    got = {"log": []}
    _TL.buf = got["log"]
    try:
        _prefetch(scene, d, rungs, got)
    finally:
        _TL.buf = None
    if gen != PRE_GEN[0]:
        return 0   # too late: the run has moved on and cleared the cache
    PRE[k] = got
    later = sum(len(MORE[(r, k)][0]) for r in ("person", "stock", "photo") if (r, k) in MORE)   # fetched on demand
    return sum(len(v) for kk, v in got.items() if kk != "log") + later


def clear_prefetch():
    PRE_GEN[0] += 1
    PRE.clear()
    MORE.clear()


def replay(scene):
    """The prefetch's trail lines (searches with nothing usable, failed downloads) into the current beat's trail."""
    k = _skey(scene)
    if k in PRE:
        TRACE.extend(PRE[k].pop("log", []))


def _prefetch(scene, d, rungs, got):
    if "person" in rungs and scene.get("people"):
        got["person"] = person_prefetch(scene, d)
    if "stock" in rungs:
        got["stock"] = stock_prefetch(scene, d)
    if "photo" in rungs:
        got["photo"] = photo_prefetch(scene, d)

# ------------------------------------------------------------------ rung 2b: artist's rendition of a real person
# owner, 2026-11-23 (as Video Studio does it, our own code): a scene that shows a REAL, named person uses real public
# footage or photos first. When none fits, the person is drawn as a courtroom-sketch artist's rendition: a public photo
# of them is described by LOOK only (age, hair, clothing - never who they are), and that look is drawn in the sketch
# style in the scene where the story happens. Only the drawing style is a courtroom's, never the setting.
SKETCH = ("A hand-drawn courtroom-sketch-artist illustration, charcoal and soft pastel on cream paper, loose quick strokes, "
          "visible paper grain, not a photograph. Only the drawing style is a courtroom sketch: the setting is where the "
          "story happens, never a courtroom, judge or trial.")
LOOK_ASK = ('Look at the main person in this picture. Describe only lasting physical features, NOT their clothing, age, '
            'setting or what they are doing. Reply with ONLY JSON: {"person": "yes" or "no", "look": "<under 20 words: '
            'gender, skin tone, build, face shape, hair texture, facial hair>"}')
_LOOKS = {}
ART = re.compile(r"(?i)collection|painting|canvas|museum|gallery|goya|oil on|fresco|engraving of|sculpture|artwork|\bart\b")
_SEX = {}


def person_sex(name):
    """'man' / 'woman' / '' - what DeepSeek knows of a public figure; the vision model's guess from a photo never
    overrules it (the look's gender word is corrected to it)."""
    if name not in _SEX:
        try:
            from deepseek_client import ask
            a = ask(f'Is the public figure "{name}" a man or a woman? Answer with ONE word: man, woman or unknown.',
                    max_tokens=2000).strip().lower()
            _SEX[name] = "woman" if "woman" in a else "man" if re.search(r"\bman\b", a) else ""
        except Exception:
            _SEX[name] = ""
    return _SEX[name]


def _fix_sex(look, name):
    sex = person_sex(name)
    if not sex:
        return look
    word = "male" if sex == "man" else "female"
    look2 = re.sub(r"(?i)\b(fe)?male\b|\b(wo)?man\b", word, look, count=1) if look else ""
    if not re.search(r"(?i)\b(fe)?male\b|\b(wo)?man\b", look2):
        look2 = f"{word}, {look2}".strip(" ,")
    return look2


def _person_photos(name, n=10):
    """Public (CC / public-domain) photos of a named person from Wikimedia Commons - any shape, any size over 300 px."""
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:bitmap {name}",
            "gsrnamespace": 6, "gsrlimit": n, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 800})
        out = []
        for pg in (r.json().get("query", {}).get("pages", {}) or {}).values():
            ii = (pg.get("imageinfo") or [{}])[0]
            lic = ((ii.get("extmetadata") or {}).get("LicenseShortName", {}).get("value") or "").lower()
            title = pg.get("title", "").lower()
            # only a file NAMED after the person (a search hit on the words alone is often someone else)
            if all(w.lower() in title for w in name.split()) and (ii.get("width") or 0) >= 300 and                     ("cc" in lic or "public domain" in lic):
                out.append(ii.get("thumburl") or ii["url"])
        return out
    except Exception:
        return []


def person_look(name):
    """How a real person looks, read from a public photo of them by the local vision model (cached per name). -> '' if
    no usable photo."""
    if name in _LOOKS:
        return _LOOKS[name]
    look = ""
    import interlock
    # 2026-12-13: Michael Steinhardt came out "female" - the only Commons file named after him was a Goya painting of a
    # woman from his art collection. The Wikipedia lead photo / full-name matches go first, and art is never his look.
    urls = [c["url"] for c in _person_candidates(name) if not ART.search(c.get("desc") or "")]
    urls += [u for u in _person_photos(name) if u not in urls and not ART.search(requests.utils.unquote(u))]
    for url in urls[:5]:
        try:
            r = requests.get(url, headers=UA, timeout=60)
            if r.status_code != 200:
                continue
            b64 = base64.b64encode(r.content).decode()
            with interlock.gpu("vision: look of a person"):
                rr = requests.post(OLLAMA + "/api/chat", timeout=240, json={
                    "model": VISION_MODEL, "stream": False, "keep_alive": 0,
                    "messages": [{"role": "user", "content": LOOK_ASK, "images": [b64]}],
                    "options": {"temperature": 0.1, "num_predict": 120}})
            txt = rr.json()["message"]["content"]
            j = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
            if str(j.get("person", "")).lower().startswith("y") and j.get("look"):
                look = str(j["look"]).strip().rstrip(".")
                break
        except Exception:
            continue
    _LOOKS[name] = look
    log(f"    look of {name}: {look or '(no public photo found)'}")
    return look


def sketch_visual(people, scene):
    """The scene's picture as an artist's rendition of the named people (their looks from public photos)."""
    looks = []
    for name in people:
        lk = re.sub(r"(?i)^(the )?(main )?person (appears to be|is)\s*", "", person_look(name)).strip(" .")
        looks.append(_fix_sex(lk, name) or "a person")
    who = " and ".join(looks)
    return f"{SKETCH} The person drawn: {who} (age and clothing as fits the scene's time). Scene: {scene}"


# ------------------------------------------------------------------ rung 3: Cloudflare still
CF_EXHAUSTED = False   # set once Cloudflare says today's free allowance is used: no more calls this run


def cloudflare_still(prompt, out_jpg, account_id, medium="photo"):
    """medium (review VF-008): "photo" gets the photorealistic lead-in; any drawn medium ("drawing" - a woodcut, sketch
    or illustration) never does, so the drawing instruction is not contradicted."""
    global CF_EXHAUSTED
    if CF_EXHAUSTED:
        raise RuntimeError("Cloudflare's free daily allowance is used up (skipped)")
    if spin_off("cloudflare"):
        raise RuntimeError(f"Cloudflare is off for this job ({spin_off('cloudflare')})")
    import keyring
    tok = keyring.get_password("ExplainerStudio", "cloudflare_api_token")
    if not (account_id and tok):
        raise RuntimeError("Cloudflare account id (topic_config.json) or API token (Credential Manager) missing")
    body = re.sub(r"\(Same .*?\)|\bNot: [^.]*\.", "", prompt).strip()   # FLUX draws what a "Not:" names
    drawn = medium != "photo" or "courtroom-sketch" in body   # an artist's rendition stays a drawing
    head = "Wide 16:9 landscape image. " if drawn else "Photorealistic, cinematic wide 16:9 landscape image. "
    p = head + body + " No text, letters, logos or watermarks."
    r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell",
                      headers={"Authorization": f"Bearer {tok}"}, json={"prompt": p[:2000], "steps": 8}, timeout=90)
    if r.status_code == 429:
        CF_EXHAUSTED = True
        raise RuntimeError("Cloudflare's free daily allowance is used up - skipping it for the rest of this run")
    if r.status_code != 200:
        spin_fail("cloudflare", f"HTTP {r.status_code}")
        raise RuntimeError(f"Cloudflare HTTP {r.status_code}: {r.text[:120]}")
    _to_jpg(base64.b64decode(r.json()["result"]["image"]), out_jpg)


def cloud_still(scene, out_jpg, account_id, tries=1):
    with vision_session("cloudflare stills"):
        return _cloud_still(scene, out_jpg, account_id, tries)


def _cloud_still(scene, out_jpg, account_id, tries):
    for k in range(tries):
        try:
            cloudflare_still(scene["visual"], out_jpg, account_id)
        except Exception as e:
            log(f"    cloudflare: {str(e)[:100]}")
            return False
        ok, why = check(out_jpg, scene["narration"], scene.get("visual", ""), avoid=scene.get("avoid", ""), ai_made=True)
        log(f"    cloudflare (try {k + 1}): {why}")
        if ok:
            return True
    Path(out_jpg).unlink(missing_ok=True)
    return False


# ------------------------------------------------------------------ rung 3b: Bing Image Creator
# owner, 2026-12-12: "add bing as a rung" (as Video Studio has it; our own code, bing_creator.py). A free AI still made
# on bing.com/images/create in the factory's own signed-in Chrome profile, after Cloudflare and before Flow. One try per
# scene; a sign-in / bot-check / content-policy stop turns the rung off for the rest of the run.
BING_OFF = None   # why Bing is off for this run (set on the first Blocker)


def bing_make(scene, out_jpg):
    """No GPU: Bing makes the picture; it is checked later with the others. -> True when a picture was made."""
    global BING_OFF
    if BING_OFF or spin_off("bing"):
        return False
    import bing_creator
    try:
        data = bing_creator.generate(scene["visual"])
    except bing_creator.Blocker as e:
        log(f"    bing creator: {e}")
        if "content policy" not in str(e):   # a refused prompt only skips this scene
            BING_OFF = str(e)
        return False
    except Exception as e:
        log(f"    bing creator: {type(e).__name__}: {str(e)[:100]}")
        spin_fail("bing", f"{type(e).__name__}: {e}")
        return False
    _to_jpg(data, out_jpg)
    return True


GROK_OFF = None   # why Grok is off for this run (set on the first Blocker)


def grok_make(scene, out_jpg):
    """No GPU: Grok makes the picture in the factory's signed-in profile (grok_profile.py, owner 2026-12-14); it is
    checked later with the others. -> True when a picture was made."""
    global GROK_OFF
    if GROK_OFF or spin_off("grok"):
        return False
    import grok_profile
    try:
        data = grok_profile.generate(scene["visual"])
    except grok_profile.Blocker as e:
        log(f"    grok: {e}")
        if "content policy" not in str(e):   # a refused prompt only skips this scene
            GROK_OFF = str(e)
        return False
    except Exception as e:
        log(f"    grok: {type(e).__name__}: {str(e)[:100]}")
        spin_fail("grok", f"{type(e).__name__}: {e}")
        return False
    _to_jpg(data, out_jpg)
    return True


# ------------------------------------------------------------------ rung 3d: ImageBot (Grok Bot desktop app)
# owner, 2026-12-15: after grok. ImageBot is a bot in the Grok Bot desktop app: it makes the picture with Grok Imagine and
# attaches it to its reply; tools/imagebot_request.mjs (this repo's own copy, with tools/grok.mjs) saves the attachment to
# F:\ImageBot\<run-id>\ (fully unattended since 2026-12-15: no "Allow once" copy to the PC). Beats never wait: a hard
# timeout, and anything short of a saved picture is a normal climb to the next rung. Two timeouts in a row (or Grok Bot
# not on its debug port) turn the rung off for the rest of the run, so it cannot cost every shot three minutes.
# A shot whose visual description is empty or a placeholder is never sent (it climbs), and the exact prompt is logged.
NODE = os.environ.get("NODE_EXE", r"C:\Program Files\nodejs\node.exe")
IMAGEBOT_CLI = Path(__file__).resolve().parent / "tools" / "imagebot_request.mjs"
IMAGEBOT_WAIT_S = 170   # the CLI's own wait; the whole call is cut at about 180 s plus start-up
IMAGEBOT_OFF = None     # why ImageBot is off for this run
_IMAGEBOT_MISSES = [0]
IMAGEBOT_BUSY = [False]   # the last ImageBot call found the shared lock taken (Studio's turn): not a miss, not counted
IMAGEBOT_MIN_WORDS = 4  # a description shorter than this is a placeholder ("a beat"), not something to draw


def imagebot_prompt(scene, aspect="16:9"):
    named = [str(n) for n in (scene.get("people") or []) if str(n).strip()]
    text = (f"Make one image with Grok Imagine. Aspect ratio {aspect}"
            f" ({'landscape' if aspect == '16:9' else 'portrait'}). Photorealistic, cinematic, unless the description"
            f" says otherwise. No text, captions or watermarks in the picture.\n\n{' '.join(str(scene['visual']).split())}")
    if named:   # never a made-up face standing in for a real, named person
        text += ("\n\nDo not show the face of any real, named person: show them from behind, in silhouette, at a"
                 " distance, or show their hands, workplace or objects instead.")
    return text   # the shared CLI adds "Attach the image to your reply. Do not copy it to the PC."


def imagebot_request(prompt, wait_s=IMAGEBOT_WAIT_S):
    """-> the CLI's JSON {ok, path, reply, reason, secs}; never raises."""
    import tempfile
    fd, pf = tempfile.mkstemp(suffix=".txt", prefix="imagebot_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:   # byte for byte: no \r\n on Windows
            fh.write(prompt)
        r = subprocess.run([NODE, str(IMAGEBOT_CLI), "--prompt-file", pf, "--wait", str(wait_s)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=wait_s + 30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = next((x for x in reversed(r.stdout.splitlines()) if x.strip().startswith("{")), "")
        return json.loads(line) if line else {"ok": False, "reason": (r.stderr or "no output")[-200:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": f"timeout after {wait_s + 30} s"}
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {str(e)[:150]}"}
    finally:
        Path(pf).unlink(missing_ok=True)


def imagebot_make(scene, out_jpg, aspect="16:9"):
    """No GPU: one ImageBot picture, fitted like the grok rung's (cropped near 16:9, otherwise whole over a blurred
    fill - never stretched); it is checked later with the others. -> True when a picture was made."""
    global IMAGEBOT_OFF
    IMAGEBOT_BUSY[0] = False
    if IMAGEBOT_OFF or spin_off("imagebot"):
        return False
    visual = " ".join(str(scene.get("visual") or "").split())
    if len(visual.split()) < IMAGEBOT_MIN_WORDS:
        log(f"    imagebot: skipped - no real visual description ({visual!r})")
        return False
    prompt = imagebot_prompt(scene, aspect)
    log("    imagebot: prompt " + json.dumps(prompt, ensure_ascii=False))
    res = imagebot_request(prompt)
    IMAGEBOT_BUSY[0] = str(res.get("reason") or "").startswith("busy")
    if res.get("sent") and res["sent"] != prompt:
        log("    imagebot: sent " + json.dumps(res["sent"], ensure_ascii=False))
    if not res.get("ok"):
        why = str(res.get("reason") or "no picture")
        log(f"    imagebot: {why[:160]}")
        if "debug port" in why:
            IMAGEBOT_OFF = why
        elif "timeout" in why or "no reply within" in why or "no picture within" in why:
            _IMAGEBOT_MISSES[0] += 1
            if _IMAGEBOT_MISSES[0] >= 2:
                IMAGEBOT_OFF = "two timeouts in a row (ImageBot is not answering with pictures)"
                log(f"    imagebot: off for this run - {IMAGEBOT_OFF}")
        elif not IMAGEBOT_BUSY[0] and "content policy" not in why.lower():   # waiting for the shared lock is no failure
            spin_fail("imagebot", why)
        return False
    _IMAGEBOT_MISSES[0] = 0
    try:
        data = Path(res["path"]).read_bytes()
        _to_jpg_fit(data, out_jpg)
    except Exception as e:
        log(f"    imagebot: {type(e).__name__}: {str(e)[:100]}")
        return False
    log(f"    imagebot: {res['path']} in {res.get('secs', '?')} s")
    return True


IMAGEBOT_BATCH_MAX = 8   # Grok Bot's review 2026-12-15: up to 8 shots in ONE ImageBot message (the CLI's BATCH_MAX)


def imagebot_batch_prompt(items, aspect="16:9"):
    """items [(n, scene)] -> one message asking for one picture per scene, labelled and in order."""
    k = len(items)
    head = (f"Make {k} separate images with Grok Imagine - exactly one for each scene below, in this order. Aspect ratio "
            f"{aspect} ({'landscape' if aspect == '16:9' else 'portrait'}). Photorealistic, cinematic, unless a description "
            "says otherwise. No text, captions or watermarks in any picture.")
    parts = [head]
    for n, sc in items:
        line = f"Scene {n}: {' '.join(str(sc['visual']).split())}"
        if any(str(x).strip() for x in sc.get("people") or []):
            line += (" (Do not show the face of any real, named person: show them from behind, in silhouette, at a"
                     " distance, or show their hands, workplace or objects instead.)")
        parts.append(line)
    return "\n\n".join(parts)   # the CLI adds "Attach every image to your reply, in scene order."


def imagebot_batch(items, wait_s=None):
    """items [(n, scene)] (<= IMAGEBOT_BATCH_MAX) -> the CLI's JSON {ok, scenes: {"n": path}, missing, reason}; never raises."""
    import tempfile
    items = items[:IMAGEBOT_BATCH_MAX]
    wait_s = wait_s or 60 + 45 * len(items)
    fd, bf = tempfile.mkstemp(suffix=".json", prefix="imagebot_batch_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            json.dump({"prompt": imagebot_batch_prompt(items), "scenes": [n for n, _ in items]}, fh, ensure_ascii=False)
        r = subprocess.run([NODE, str(IMAGEBOT_CLI), "--batch-file", bf, "--wait", str(wait_s)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=wait_s + 40,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = next((x for x in reversed(r.stdout.splitlines()) if x.strip().startswith("{")), "")
        return json.loads(line) if line else {"ok": False, "reason": (r.stderr or "no output")[-200:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": f"timeout after {wait_s + 40} s"}
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {str(e)[:150]}"}
    finally:
        Path(bf).unlink(missing_ok=True)


def imagebot_batch_make(items, aspect="16:9"):
    """items [(n, scene, out_jpg)] -> {n: True/False}: up to 8 shots from ONE ImageBot message, each fitted like a single
    picture; every picture is checked later against its OWN scene, so one landing in the wrong place is rejected.
    A shot whose description is a placeholder is not sent. Same off-switches as imagebot_make."""
    global IMAGEBOT_OFF
    out = {n: False for n, _, _ in items}
    send = []
    for n, sc, jpg in items:
        visual = " ".join(str(sc.get("visual") or "").split())
        if len(visual.split()) < IMAGEBOT_MIN_WORDS:
            log(f"    imagebot: [{n:02d}] skipped - no real visual description ({visual!r})")
        else:
            send.append((n, sc, jpg))
    IMAGEBOT_BUSY[0] = False
    if IMAGEBOT_OFF or spin_off("imagebot") or not send:
        return out
    res = imagebot_batch([(n, sc) for n, sc, _ in send])
    IMAGEBOT_BUSY[0] = str(res.get("reason") or "").startswith("busy")
    log(f"    imagebot batch: {len(send)} shot(s) in one message -> "
        + (f"{len(res.get('scenes') or {})} picture(s)" if res.get("ok") else str(res.get("reason") or "no picture")[:160])
        + f" in {res.get('secs', '?')} s")
    why = str(res.get("reason") or "")
    if not res.get("ok"):
        if "debug port" in why:
            IMAGEBOT_OFF = why
        elif "timeout" in why or "within" in why:
            _IMAGEBOT_MISSES[0] += 1
            if _IMAGEBOT_MISSES[0] >= 2:
                IMAGEBOT_OFF = "two timeouts in a row (ImageBot is not answering with pictures)"
                log(f"    imagebot: off for this run - {IMAGEBOT_OFF}")
        elif not IMAGEBOT_BUSY[0] and "content policy" not in why.lower():
            spin_fail("imagebot", why)
        return out
    _IMAGEBOT_MISSES[0] = 0
    got = {int(k): v for k, v in (res.get("scenes") or {}).items()}
    for n, sc, jpg in send:
        if n in got:
            try:
                _to_jpg_fit(Path(got[n]).read_bytes(), jpg)
                out[n] = True
            except Exception as e:
                log(f"    imagebot: [{n:02d}] {type(e).__name__}: {str(e)[:100]}")
    return out


def cloud_make(scene, out_jpg, account_id):
    """No GPU: one Cloudflare FLUX still; checked later. -> True when made (errors logged by the caller)."""
    cloudflare_still(scene["visual"], out_jpg, account_id, medium=scene.get("medium", "photo"))
    return Path(out_jpg).is_file()


def ai_check(scene, out_jpg, label):
    """The usual check of a made AI still; a rejected file is removed."""
    ok, why = check(out_jpg, scene["narration"], scene.get("visual", ""), avoid=scene.get("avoid", ""), ai_made=True)
    log(f"    {label}: {why}")
    if not ok:
        Path(out_jpg).unlink(missing_ok=True)
    return ok


# ------------------------------------------------------------------ rung 3c: the stylized / court-artist fallback
# owner, 2026-12-14: "Do not let it give up just because it can't find a real photo." When stock and the photoreal AI stills
# fail, the same shot is asked for as a STYLIZED picture: a period woodcut / engraving for a historical scene, a courtroom
# sketch for people, an editorial ink-and-wash illustration otherwise. Cloudflare first, Bing when its allowance is gone.
STYLES = {
    "woodcut": ("A hand-carved woodcut print in the manner of a 19th-century newspaper engraving: bold black linework, "
                "cross-hatched shading, aged cream paper, period-accurate clothing, buildings and objects, no modern items"),
    "court": ("A courtroom-artist sketch in pastel and pencil on toned paper: loose confident strokes, faces only loosely "
              "suggested, warm muted colours, the room and the people's gestures clear"),
    "editorial": ("An editorial ink-and-watercolour illustration for a serious news magazine: clean ink lines, muted washes, "
                  "simple strong composition, clearly showing the subject"),
}
HISTORIC = re.compile(
    r"\b(1[0-8]\d\d|19[0-3]\d)s?\b|\b(\d{1,2}(st|nd|rd|th)[- ]century|ancient|medieval|middle ages|renaissance|victorian|"
    r"colonial|emperor|pharaoh|dynasty|kingdom|tsar|czar|sultan|caliph|samurai|shogun|knights?|crusades?|civil war|"
    r"world war|napoleon|roman|romans|viking|pilgrims|founding fathers|bronze age|iron age|stone age|prehistoric|antiquity)\b", re.I)
_PEOPLE = re.compile(r"\b(man|men|woman|women|people|crowd|person|soldiers?|judge|jury|officials?|leaders?|president|workers?|"
                     r"farmers?|children|family|families|politicians?|protesters?|officers?|crew|passengers?)\b", re.I)


def historical(scene):
    text = " ".join(str(scene.get(k) or "") for k in ("visual", "shot", "narration"))
    return bool(HISTORIC.search(text) or (ERA and re.search(r"\b(1[0-8]\d\d|19[0-3]\d)", str(ERA))))


def stylized_scene(scene):
    """-> (the scene with a stylized prompt as its visual, style name)."""
    shot = " ".join(str(scene.get("visual") or scene.get("shot") or scene.get("narration") or "").split())[:700]
    st = "woodcut" if historical(scene) else "court" if (scene.get("people") or _PEOPLE.search(shot)) else "editorial"
    return dict(scene, medium="drawing",
                visual=f"{STYLES[st]}. The picture shows: {shot}. No words, letters, numbers, captions, signs or logos."), st


def stylized_still(scene, out_jpg, account_id):
    """One stylized still of the scene, checked like any AI still. -> True when it passed."""
    sty, st = stylized_scene(scene)
    made = False
    if not CF_EXHAUSTED and account_id:
        try:
            made = cloud_make(sty, out_jpg, account_id)
        except Exception as e:
            log(f"    stylized ({st}) cloudflare: {str(e)[:100]}")
    if not made:
        made = bing_make(sty, out_jpg)
    if not made:
        log(f"    stylized ({st}): no maker made a picture")
        return False
    with vision_session("stylized still"):
        return ai_check(sty, out_jpg, f"stylized {st}")


def bing_still(scene, out_jpg):
    global BING_OFF
    if BING_OFF or spin_off("bing"):
        return False
    import bing_creator
    try:
        data = bing_creator.generate(scene["visual"])
    except bing_creator.Blocker as e:
        log(f"    bing creator: {e}")
        if "content policy" not in str(e):   # a refused prompt only skips this scene
            BING_OFF = str(e)
        return False
    except Exception as e:
        log(f"    bing creator: {type(e).__name__}: {str(e)[:100]}")
        spin_fail("bing", f"{type(e).__name__}: {e}")
        return False
    _to_jpg(data, out_jpg)
    ok, why = check(out_jpg, scene["narration"], scene.get("visual", ""), avoid=scene.get("avoid", ""), ai_made=True)
    log(f"    bing creator: {why}")
    if not ok:
        Path(out_jpg).unlink(missing_ok=True)
    return ok
