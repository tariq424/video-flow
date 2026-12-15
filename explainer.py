"""explainer.py - 3D explainer scenes for the Video Factory: the [STYLE:<name>] scene tag.

A scene tagged [STYLE:paper-popup] or [STYLE:glass-and-light] is not a photo: it is a short 3D explainer rendered
in code by our own kit (explainer/: three.js in headless Chrome, see explainer/README.md), timed to the scene's
narration like a [VIDEO] clip.

  prepare(target, scene, title, meta)   DeepSeek fills the style's small JSON template from the narration
                                        (explainer_NN.json) and a poster still is rendered as scene_NN.jpg,
                                        recorded in stills_meta with source "explainer"
  render_clip(target, n, duration)      at build time, once the narration length is known: the clip
                                        (explainer_NN.mp4, no audio) plus its effects track (explainer_NN.wav,
                                        voice-over mix: quiet, no music), under the shared GPU lock

The visual prompt of a tagged scene stays an ordinary photo prompt, so a scene whose explainer fails simply loses
its tag and gets a photo like any other scene.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE / "explainer"
RENDER = KIT / "tools" / "render.mjs"

STYLES = {
    "paper-popup": {"tpl": "tpl-paper-popup", "label": "Paper Pop-Up",
                    "use": "a pop-up book: each idea is a spread whose card pieces stand up on the page"},
    "glass-and-light": {"tpl": "tpl-glass", "label": "Glass and Light",
                        "use": "glassware on a dark table: coloured liquids pour into a labelled jar, layer, mix and change colour"},
}
GLASS_COLORS = "amber orange red pink violet blue cyan teal green yellow white"
PAPER_KINDS = "building screen document box person tree gear coin cloud sign cup chart"

RULES = {
    "paper-popup": f"""You design ONE short 3D explainer shot in a pop-up-book style that pictures what this narration explains.
Answer with ONE JSON object only:
{{"kicker": "the video's subject, max 30 characters",
  "steps": [{{"title": "max 24 characters", "line": "max 40 characters",
             "pieces": [{{"kind": "one of: {PAPER_KINDS}", "label": "max 12 characters"}}],
             "link": false, "packet": ""}}]}}
Rules:
- 1 to 3 steps, one per idea, in the order the narration says them. Fewer is better for a short narration.
- title and line are short on-screen captions: KEY WORDS, never the spoken sentence. Plain words a viewer reads at a glance.
- pieces: 1 to 3 per step, the things that idea is about, each drawn as the closest kind from the list; label names it.
- link: true only when something travels from one piece to another in that step; packet (max 8 characters) names it.
- Use only facts and numbers that are in the narration.""",
    "glass-and-light": f"""You design ONE short 3D explainer shot in a glass-and-liquids style that pictures what this narration explains as
a process: ingredients (labelled bottles) pour into a labelled jar in turn, the jar may be shaken so they combine,
and a final small vial may correct the result. Answer with ONE JSON object only:
{{"kicker": "the video's subject, max 30 characters",
  "jar": "what the jar stands for, max 10 characters",
  "pours": [{{"label": "max 12 characters", "color": "one of: {GLASS_COLORS}", "title": "max 24 characters", "line": "max 46 characters"}}],
  "mix": {{"title": "...", "line": "..."}} or null,
  "fix": {{"label": "max 8 characters", "color": "...", "title": "...", "line": "..."}} or null,
  "final_color": "one of the colours"}}
Rules:
- 1 to 3 pours, in the order the narration brings the ingredients in; mix only when the narration combines or processes
  them; fix only when the narration corrects, filters, checks or refines the result.
- titles and lines are short on-screen captions: KEY WORDS, never the spoken sentence.
- Different colours for different pours. Use only facts and numbers that are in the narration.""",
}


def normalize(name):
    """'Glass and Light', 'glass-and-light', 'GLASS_AND_LIGHT' -> 'glass-and-light'; unknown -> None."""
    k = re.sub(r"[^a-z]+", "-", str(name or "").lower()).strip("-")
    k = {"glass": "glass-and-light", "paper": "paper-popup", "pop-up": "paper-popup", "popup": "paper-popup",
         "paper-pop-up": "paper-popup", "glass-light": "glass-and-light"}.get(k, k)
    return k if k in STYLES else None


def data_path(target, n):
    return Path(target) / f"explainer_{n:02d}.json"


def est_duration(narration):
    return max(4.0, len(str(narration).split()) / 2.5)


def _ask_json(prompt, system):
    from deepseek_client import ask
    t = ask(prompt, system=system, max_tokens=8000).strip()   # a small budget can be spent thinking, leaving no reply
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    t = m.group(1) if m else t
    a, b = t.find("{"), t.rfind("}")
    if a == -1 or b == -1:
        raise ValueError("no JSON object in the reply")
    return json.loads(t[a:b + 1])


def _check(style, d):
    """Keep only what the template understands; raise when nothing usable is left."""
    if style == "paper-popup":
        steps = [s for s in (d.get("steps") or []) if isinstance(s, dict) and str(s.get("title", "")).strip()]
        if not steps:
            raise ValueError("no steps")
        d["steps"] = steps[:3]
    else:
        pours = [p for p in (d.get("pours") or []) if isinstance(p, dict) and str(p.get("label", "")).strip()]
        if not pours:
            raise ValueError("no pours")
        d["pours"] = pours[:3]
    return d


def fill(style, narration, visual="", title="", log=print):
    """DeepSeek writes the template data for this scene (twice at most), else a plain fallback."""
    q = (f"VIDEO TITLE: {title}\nNARRATION OF THIS SHOT (about {est_duration(narration):.0f} seconds):\n{narration}\n\n"
         f"What the shot was going to show as a photo (context only): {visual}")
    last = None
    for _ in range(2):
        try:
            return _check(style, _ask_json(q if not last else q + f"\n\nYour previous answer was not usable ({last}).", RULES[style]))
        except Exception as e:
            last = str(e)[:120]
            log(f"explainer: template reply not usable - {last}")
    words = " ".join(str(narration).split()[:4])
    if style == "paper-popup":
        return {"kicker": title[:30], "steps": [{"title": words, "line": "", "pieces": [{"kind": "sign", "label": words[:12]}]}]}
    return {"kicker": title[:30], "jar": "RESULT", "pours": [{"label": "INPUT", "color": "amber", "title": words}], "final_color": "amber"}


def _node(args, timeout):
    """Run the kit's renderer. Output goes to files, not pipes (a hung headless Chrome holding a pipe kept the build
    waiting 30 min, 2026-12-14), and on a timeout the WHOLE process tree is killed."""
    import tempfile
    cmd = ["node", str(RENDER)] + [str(a) for a in args]
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen(cmd, cwd=str(KIT), stdout=out, stderr=subprocess.STDOUT, text=True)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            out.seek(0)
            raise subprocess.TimeoutExpired(cmd, timeout, output=out.read()[-2000:])
        out.seek(0)
        text = out.read()
    tail = text.strip().splitlines()[-6:]
    if proc.returncode != 0 or "RENDER_DONE" not in text:
        raise RuntimeError("explainer render failed: " + " | ".join(tail)[-400:])
    return tail


def _kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30)
        else:
            proc.kill()
        proc.wait(timeout=30)
    except Exception:
        pass


def _clip_secs(mp4):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)],
                           capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip() or 0)
    except Exception:
        return 0.0


def _gpu(desc, log):
    try:
        import interlock
        return interlock.gpu(desc, log=log)
    except Exception:                     # no interlock module: render anyway
        import contextlib
        return contextlib.nullcontext()


def prepare(target, scene, title="", meta=None, log=print):
    """scene: a flow_generate.scene_plan row with mode "explainer" and "style". Writes explainer_NN.json and the
    poster scene_NN.jpg; records the poster in `meta` (stills_meta) under the scene's prompt hash."""
    t, n = Path(target), scene["n"]
    style = normalize(scene.get("style"))
    if not style:
        raise ValueError(f"unknown explainer style {scene.get('style')!r} (known: {', '.join(STYLES)})")
    data = fill(style, scene.get("narration", ""), scene.get("prompt", ""), title, log)
    rec = {"style": style, "prompt_hash": scene["hash"], "narration": scene.get("narration", ""), "data": data,
           "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    p = data_path(t, n)
    p.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    dur = est_duration(scene.get("narration", ""))
    tmp = t / f"explainer_{n:02d}.data.json"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with _gpu(f"explainer poster, scene {n}", log):
        _node(["--style", STYLES[style]["tpl"], "--data", tmp, "--duration", f"{dur:.2f}", "--stills", f"{dur * 0.8:.2f}",
               "--still", t / scene["asset"]], timeout=240)
    if meta is not None:
        meta[scene["asset"]] = {"prompt_hash": scene["hash"], "source": "explainer", "ts": rec["ts"]}
    log(f"[{n:02d}] {STYLES[style]['label']} explainer: {json.dumps(data, ensure_ascii=False)[:160]}")
    return rec


def have(target, meta, scene):
    """The scene's explainer data and poster exist and were made for this prompt."""
    p = data_path(target, scene["n"])
    if not p.is_file() or not (Path(target) / scene["asset"]).is_file():
        return False
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return False
    m = (meta or {}).get(scene["asset"]) or {}
    return (rec.get("prompt_hash") == scene["hash"] and normalize(rec.get("style")) == normalize(scene.get("style"))
            and m.get("source") == "explainer" and m.get("prompt_hash") == scene["hash"])


def render_clip(target, n, duration, log=print):
    """The scene's clip at exactly `duration` seconds -> (explainer_NN.mp4 without audio, explainer_NN.wav effects)."""
    t = Path(target)
    rec = json.loads(data_path(t, n).read_text(encoding="utf-8"))
    style = normalize(rec["style"])
    tmp = t / f"explainer_{n:02d}.data.json"
    tmp.write_text(json.dumps(rec["data"], ensure_ascii=False), encoding="utf-8")
    mp4, wav = t / f"explainer_{n:02d}.mp4", t / f"explainer_{n:02d}.wav"
    t0 = time.time()
    for old in (mp4, wav):
        old.unlink(missing_ok=True)   # a clip left from an earlier run must not pass for this one
    # a clip takes about 5x its length (50-77 s for 12-13 s); 2026-12-14 a hang held the build 30 min, so the limit
    # follows the clip's length, and a clip that WAS written whole before a hang is used
    limit = max(240, int(duration * 20))
    with _gpu(f"explainer clip, scene {n}", log):
        try:
            _node(["--style", STYLES[style]["tpl"], "--data", tmp, "--duration", f"{duration:.3f}", "--vo",
                   "--video", mp4, "--silent", "--sfx", wav], timeout=limit)
        except subprocess.TimeoutExpired:
            if not (mp4.is_file() and _clip_secs(mp4) >= duration - 0.5):
                raise
            log(f"scene {n:02d}: the renderer hung after writing the clip - the clip is whole and is used")
            if not wav.is_file():   # its sound effects never came: silence of the same length
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                                "-t", f"{duration:.3f}", str(wav)], capture_output=True, timeout=60)
    log(f"scene {n:02d}: {STYLES[style]['label']} explainer rendered ({duration:.1f}s) in {time.time() - t0:.0f}s")
    return mp4, wav


if __name__ == "__main__":   # python explainer.py <target> <n> <duration>  - render one scene's clip by hand
    a = sys.argv[1:]
    print(render_clip(a[0], int(a[1]), float(a[2])))
