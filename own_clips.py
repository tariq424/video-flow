"""own_clips.py - the owner's own footage in a topic video ("Your clips" on the topic page; owner, 2026-12-13).

The idea comes from Video Studio's "Provide clips"; this is the factory's own code (nothing is imported from Video Studio).

A clip set is a folder <target>/own_clips/<set>/ with the uploaded files (clip01.mp4, clip02.mov ...) and clips.json:
    {"note": "<the owner's note>", "clips": [{"n": 1, "file": "clip01.mp4", "name": "<uploaded name>",
                                             "dur": 12.4, "w": 1920, "h": 1080, "desc": "<one sentence>"}]}

    describe(set_dir)      every clip is probed (length, size) and looked at once by the local vision model (a 2x2 sheet
                           of four frames -> one sentence), unless the owner's note already says what it shows. Cached.
    brief(set_dir)         the footage list for the script writer, so scenes are written around what the owner filmed.
    match(set_dir, shots)  which shots the clips cover:
                             - a structured note ("clip 1 = scene 3, clip 2 = scenes 5-6") is taken literally;
                             - otherwise DeepSeek reads the shots, the clip descriptions and the note and assigns clips
                               to the shots they really show (a clip may cover several shots in a row);
                             - without DeepSeek: word overlap between clip descriptions and narration.
                           -> {shot n: {"clip": n, "start": s, "len": s}} - successive parts of a clip for successive shots.
    cut(src, start, len, out)   that part as a 1920x1080 clip without sound (a portrait clip sits on a blurred copy of
                           itself instead of being cropped to a strip).

Shots the clips do not cover go down the usual picture ladder. Owner footage is never judged or credited.
"""
import base64
import json
import re
import subprocess
from pathlib import Path

VIDEO_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".m2ts")
HINT_RX = re.compile(r"clip\s*#?\s*(\d+)\s*(?:=|->|:|→|goes (?:to|in|with)|for|on|is (?:for|in))\s*"
                     r"((?:scenes?|shots?|beats?|s)?\s*#?\s*\d+(?:\s*(?:,|and|&|-|to)\s*(?:scenes?|shots?|beats?|s)?\s*#?\s*\d+)*)",
                     re.I)
STOP = {"this", "that", "with", "from", "they", "have", "were", "their", "there", "which", "about", "into", "shows",
        "clip", "video", "footage", "camera", "shot", "scene", "while", "where", "being", "some", "over", "them"}


def log(msg):
    print(msg, flush=True)


def _load(set_dir):
    p = Path(set_dir) / "clips.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"note": "", "clips": []}


def _save(set_dir, data):
    (Path(set_dir) / "clips.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def probe(path):
    """-> (seconds, width, height); (0, 0, 0) when ffprobe cannot read it."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height:format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=60)
        j = json.loads(r.stdout or "{}")
        st = (j.get("streams") or [{}])[0]
        return float((j.get("format") or {}).get("duration") or 0), int(st.get("width") or 0), int(st.get("height") or 0)
    except Exception:
        return 0.0, 0, 0


def _sheet(path, dur, out):
    """Four frames of the clip in a 2x2 sheet (what the vision model looks at)."""
    pts = [dur * f for f in (0.12, 0.37, 0.62, 0.87)] if dur > 1 else [0, 0, 0, 0]
    tmp = []
    for i, at in enumerate(pts):
        f = Path(out).with_name(f"{Path(out).stem}_{i}.jpg")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2",
                        str(f)], capture_output=True)
        if f.is_file():
            tmp.append(f)
    if len(tmp) < 4:
        for f in tmp:
            f.unlink(missing_ok=True)
        return False
    subprocess.run(["ffmpeg", "-y", "-v", "error"] + sum((["-i", str(f)] for f in tmp), []) +
                   ["-filter_complex", "[0][1]hstack[a];[2][3]hstack[b];[a][b]vstack", str(out)], capture_output=True)
    for f in tmp:
        f.unlink(missing_ok=True)
    return Path(out).is_file()


LOOK = ("These are four frames, in order, from ONE video clip (2x2 grid, read left to right, top to bottom). "
        "In one plain sentence of at most 35 words, say what the clip shows: the place, the people (no names), "
        "what happens and the camera's view. Reply with the sentence only.")


def _vision(sheet):
    import requests
    import interlock
    import visual_ladder as vl
    b64 = base64.b64encode(Path(sheet).read_bytes()).decode()
    with interlock.gpu("vision: own clip " + Path(sheet).stem):
        r = requests.post(vl.OLLAMA + "/api/chat", timeout=240, json={
            "model": vl.VISION_MODEL, "stream": False, "keep_alive": 0,
            "messages": [{"role": "user", "content": LOOK, "images": [b64]}],
            "options": {"temperature": 0.1, "num_predict": 90}})
    return " ".join(str(r.json()["message"]["content"]).split()).strip().strip('"')[:300]


def _hint_for(note, n):
    """The note's own words about clip n ('clip 2 is the office at night'), if any."""
    for part in re.split(r"[.;\n]|,\s*(?=clip\s*#?\s*\d)", note or ""):
        m = re.match(r"\s*clip\s*#?\s*(\d+)\s*(?:is|=|:|-|shows)\s+(.{6,})", part, re.I)
        if not m or int(m.group(1)) != n:
            continue
        txt = m.group(2).strip()
        if re.match(r"(?:for|in|on|goes|to)?\s*(?:scenes?|shots?|beats?)\b|[\d\s,\-&]+$", txt, re.I):
            continue   # "clip 1 = scene 3" says where it goes, not what it shows
        return txt
    return ""


def describe(set_dir, use_vision=True):
    d = Path(set_dir)
    data = _load(d)
    changed = False
    for c in data["clips"]:
        p = d / c["file"]
        if not c.get("dur"):
            c["dur"], c["w"], c["h"] = probe(p)
            changed = True
        if c.get("desc"):
            continue
        hint = _hint_for(data.get("note", ""), c["n"])
        if hint:
            c["desc"], c["desc_from"] = hint, "note"
        elif use_vision and c["dur"]:
            sheet = d / f"sheet_{c['n']:02d}.jpg"
            try:
                if _sheet(p, c["dur"], sheet):
                    c["desc"], c["desc_from"] = _vision(sheet), "vision"
            except Exception as e:
                log(f"  clip {c['n']}: could not be looked at ({str(e)[:80]})")
        if not c.get("desc"):
            c["desc"], c["desc_from"] = re.sub(r"[_\-.]+", " ", Path(c.get("name") or c["file"]).stem), "file name"
        changed = True
        log(f"  clip {c['n']} ({c['dur']:.1f} s, {c['w']}x{c['h']}): {c['desc']}  [{c['desc_from']}]")
    if changed:
        _save(d, data)
    return data


def brief(set_dir):
    """The footage list for the script writer."""
    data = _load(set_dir)
    if not data["clips"]:
        return ""
    lines = [f"clip {c['n']} ({c.get('dur', 0):.0f} s): {c.get('desc', '')}" for c in data["clips"]]
    note = (data.get("note") or "").strip()
    return ("THE OWNER'S OWN FOOTAGE (it WILL be used in the video, so write scenes whose narration fits what these clips "
            "show, where the topic allows; one clip may carry several scenes in a row):\n" + "\n".join(lines)
            + (f"\nThe owner's note on the clips: {note}" if note else ""))


def _nums(spec):
    out = []
    for a, b in re.findall(r"(\d+)\s*(?:(?:-|to)\s*(\d+))?", spec):
        a = int(a)
        out += list(range(a, int(b) + 1)) if b and int(b) >= a else [a]
    return out


def parse_structured(note, n_clips, shot_ns):
    """'clip 1 = scene 3, clip 2 = scenes 5-6' -> {clip: [shots]}; {} when the note says nothing of the kind."""
    res = {}
    for m in HINT_RX.finditer(note or ""):
        k = int(m.group(1))
        ns = [n for n in _nums(m.group(2)) if n in shot_ns]
        if 1 <= k <= n_clips and ns:
            res.setdefault(k, [])
            res[k] += [n for n in ns if n not in res[k]]
    return res


MATCH = """A narrated documentary video is made of numbered shots. The owner filmed some clips of their own and wants
them used wherever they show what a shot is about.

SHOTS (number: narration | what the picture should show):
{shots}

THE OWNER'S CLIPS (number, length: what it shows):
{clips}
{note}
Assign clips to shots:
- A clip goes to a shot only when it really shows what that shot's narration is about (the same place, thing, person
  or action), or the owner's note says it goes there. Do not force a clip onto an unrelated shot.
- Use every clip somewhere if any shot fits it reasonably - the owner wants their footage in the video.
- A clip may cover several shots in a row (its successive parts play one after the other); each shot gets at most one clip.
- A clip's shots together should not need much more than its length (a shot lasts about {sec} seconds per 10 words).
Reply with JSON only: {{"assign": [{{"clip": 1, "shots": [3, 4], "why": "a few words"}}]}}"""


def _words(t):
    return {w for w in re.findall(r"[a-z]{4,}", (t or "").lower())} - STOP


def _overlap(clips, shots):
    res = {}
    for c in clips:
        cw = _words(c.get("desc"))
        best = max(shots, key=lambda s: len(cw & _words(s["narration"] + " " + s.get("visual", ""))), default=None)
        if best and len(cw & _words(best["narration"] + " " + best.get("visual", ""))) >= 2:
            res.setdefault(c["n"], []).append(best["n"])
    return res


def match(set_dir, shots, ask=None, wpm=150):
    """shots: [{"n", "narration", "visual"}] in order -> {shot n: {"clip", "start", "len", "file"}}."""
    d = Path(set_dir)
    data = describe(d)
    clips = [c for c in data["clips"] if c.get("dur")]
    if not clips or not shots:
        return {}
    ns = [s["n"] for s in shots]
    by_n = {s["n"]: s for s in shots}
    assign = parse_structured(data.get("note", ""), len(data["clips"]), ns)   # the note's placements are taken literally
    how = "your note" if assign else ""
    fixed = {n for v in assign.values() for n in v}
    rest = [c for c in clips if c["n"] not in assign]   # clips the note does not place: DeepSeek places them
    if rest and ask:
        how = (how + " + " if how else "") + "DeepSeek"
        prompt = MATCH.format(
            shots="\n".join(f"{s['n']}: {s['narration'][:300]} | {s.get('visual', '')[:220]}" for s in shots
                            if s["n"] not in fixed),
            clips="\n".join(f"{c['n']} ({c['dur']:.0f} s): {c['desc']}" for c in rest),
            note=(f"\nThe owner's note on the clips: {data['note']}\n" if (data.get("note") or "").strip() else ""),
            sec=round(600 / wpm, 1))
        for _ in range(2):
            try:
                reply = ask(prompt, max_tokens=8000 + 400 * len(shots))
                j = json.loads(reply[reply.find("{"):reply.rfind("}") + 1])
                for a in j.get("assign") or []:
                    k = int(a.get("clip") or 0)
                    if any(c["n"] == k for c in rest):
                        assign[k] = [int(x) for x in a.get("shots") or [] if int(x) in by_n and int(x) not in fixed]
                        if a.get("why"):
                            log(f"  clip {k} -> shot(s) {assign[k]}: {str(a['why'])[:90]}")
                break
            except Exception as e:
                log(f"  clip matching: reply not usable ({str(e)[:80]})")
    if rest and not any(assign.get(c["n"]) for c in rest):   # no DeepSeek answer: plain word overlap
        how = (how + " + " if how else "") + "word overlap"
        for k, v in _overlap(rest, [s for s in shots if s["n"] not in fixed]).items():
            assign[k] = v
    out, taken = {}, set()
    for c in clips:
        mine = sorted(n for n in dict.fromkeys(assign.get(c["n"]) or []) if n not in taken)
        if not mine:
            continue
        need = [max(2.0, len(by_n[n]["narration"].split()) * 60.0 / wpm) for n in mine]
        scale = min(1.0, c["dur"] / sum(need))   # a short clip is shared out in proportion; the build holds its last frame
        at = 0.0
        for n, sec in zip(mine, need):
            ln = max(1.5, min(sec * scale + 1.0, c["dur"] - at))
            if c["dur"] - at < 1.0:
                break
            out[n] = {"clip": c["n"], "file": str(d / c["file"]), "start": round(at, 2), "len": round(ln, 2)}
            taken.add(n)
            at += sec * scale
    log(f"own clips: {len(clips)} clip(s) cover {len(out)} shot(s) (matched by {how})"
        + "".join(f"\n  shot {n:02d} <- clip {v['clip']} from {v['start']:.1f} s for {v['len']:.1f} s" for n, v in sorted(out.items())))
    return out


def cut(src, start, length, out):
    """Part of a clip as a 1920x1080, 30 fps H.264 clip without sound."""
    _, w, h = probe(src)
    if w and h and w / h < 1.4:   # portrait or square: the clip over a blurred, filled copy of itself
        vf = ("[0:v]split[a][b];[a]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,boxblur=30:3,"
              "eq=brightness=-0.08[bg];[b]scale=1920:1080:force_original_aspect_ratio=decrease[fg];"
              "[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=30,format=yuv420p[v]")
        mapv = ["-filter_complex", vf, "-map", "[v]"]
    else:
        mapv = ["-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps=30,format=yuv420p"]
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", str(src), "-t", f"{length:.2f}"] + mapv +
                       ["-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18", str(out)], capture_output=True, text=True)
    if r.returncode or not Path(out).is_file() or Path(out).stat().st_size < 10000:
        raise RuntimeError("ffmpeg could not cut the clip: " + (r.stderr or "")[-200:])
    return out


def make_set(root, files, note=""):
    """files: [(uploaded name, save_fn(path))] -> the new set folder. Used by the factory's upload endpoint."""
    import time
    d = Path(root) / time.strftime("%Y%m%d_%H%M%S")
    d.mkdir(parents=True, exist_ok=False)
    clips = []
    for i, (name, save) in enumerate(files, 1):
        ext = Path(name).suffix.lower()
        if ext not in VIDEO_EXT:
            continue
        f = f"clip{len(clips) + 1:02d}{ext}"
        save(str(d / f))
        clips.append({"n": len(clips) + 1, "file": f, "name": Path(name).name})
    _save(d, {"note": (note or "").strip()[:2000], "clips": clips})
    return d
