"""topic_video.py - make a narrated video from a topic (the factory's "New video from a topic" page).

    python topic_video.py plan  <topic.txt> <minutes> [--no-video] [--legal] [--target DIR]
        --legal: the Legal-sourced mode (legal_mode.py) - research brief with licence tags, public-domain / CC archive
        media gathered in the plan and used before the ladder, asset plan + 12-point QC + TASL credits after the visuals.
        research (DeepSeek web search) -> scenes sized to the length (+ reference sheets for anything that recurs)
        -> the factory script (flow_prompts.txt, Section 2 template), topic_plan.json, storyboard manifest, narration.
    python topic_video.py visuals [--target DIR]
        Every scene's picture, using Google Flow as little as possible (owner, 2026-11-22):
          - scenes WITHOUT a recurring character/place go down the factory's own ladder (visual_ladder.py):
            stock footage -> real CC photos -> Cloudflare FLUX still, each checked by the local vision model;
          - only scenes WITH a recurring character/place, Veo moments that no stock footage covered (while today's
            allowance lasts), and anything the ladder could not fill go to Flow - in BATCHES on our own Flow profile:
            ONE Agent message with the reference sheets, then the scenes in as few messages as possible. Never
            prompt by prompt. Flow's items are mapped to scenes by the "S03" title Flow is asked to give them, else
            DeepSeek matches Flow's own titles to the prompts;
          - whatever is still missing gets an unchecked Cloudflare still, so the video never stalls.
        Writes credits.txt (photo/footage credits for the YouTube description).

Veo clips: only while today's allowance lasts (veo_ledger.json; topic_config.json "veo_daily"). The build afterwards
is the factory's own (build_video.py --parallax): stills become Blender camera moves, clips play as they are.
"""
import datetime
import json
import contextlib
import shutil
import statistics
import os
import re
import sys
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flow_automation as fa      # noqa: E402
import flow_generate as fg        # noqa: E402
import visual_ladder as vl        # noqa: E402
import legal_mode as lm           # noqa: E402
import own_clips as oc            # noqa: E402
import stage_scene as stg         # noqa: E402
import reference_looks as rl      # noqa: E402
import video_qc as vqc            # noqa: E402
import job_timing as jt           # noqa: E402

DEFAULT_TARGET = Path(os.environ.get("FLOW_TARGET_DIR") or r"F:\videos\google-flow-videos")
DEFAULTS = {"veo_daily": 3, "words_per_minute": 150, "scene_words": [20, 40], "scenes_per_message": 20,
            "max_references": 6, "wait_minutes_per_message": 25, "cloudflare_account_id": "",
            "max_explainers": None,   # owner 2026-12-14: no cap on 3D scenes (None = every scene that fits; 0 = off)
            "imagebot_enabled": True, "imagebot_max": None, "imagebot_batch": True,   # owner 2026-12-16: no count caps (None = no cap)
            "video_qc_mode": "shadow", "video_qc_timeout_s": 720,   # Koda video inspector: off | shadow | enforce
            "video_qc_enforce_timeout_s": 180}   # Grok Bot 2026-12-16: Koda took ~9.5 min (D561); shadow waits, enforce must not
REF_PREFIX = "REF "


def log(msg):
    print(msg, flush=True)


def cfg(target):
    c = dict(DEFAULTS)
    try:
        c.update(json.loads((Path(target) / "topic_config.json").read_text(encoding="utf-8")))
    except Exception:
        pass
    return c


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------ Veo ledger
def _ledger_path(target):
    return Path(target) / "veo_ledger.json"


def veo_today(target):
    """(used today, daily allowance)."""
    try:
        led = json.loads(_ledger_path(target).read_text(encoding="utf-8"))
    except Exception:
        led = {}
    return int(led.get(datetime.date.today().isoformat(), 0)), int(cfg(target)["veo_daily"])


def veo_add(target, n):
    if n <= 0:
        return
    p = _ledger_path(target)
    try:
        led = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        led = {}
    day = datetime.date.today().isoformat()
    led[day] = int(led.get(day, 0)) + n
    p.write_text(json.dumps(led, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ DeepSeek
FAST_MODEL = "deepseek-chat"   # non-thinking: shot splitting in ~2 s instead of ~40 s (2026-12-15)


def ask(prompt, system=None, search=False, max_tokens=4000, model=None):
    from deepseek_client import ask as _ask
    return _ask(prompt, system=system, search=search, max_tokens=max_tokens, model=model)


def _json_of(text):
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1)
    a, b = t.find("{"), t.rfind("}")
    if a == -1 or b == -1:
        raise ValueError("no JSON object in the reply")
    try:
        return json.loads(t[a:b + 1])
    except json.JSONDecodeError:
        fixed = _json_repair(t[a:b + 1])   # Grok Bot's review 2026-12-15: a missing comma cost a whole 2-minute retry
        if fixed is None:
            raise
        return fixed


def _json_repair(t):
    """The small slips a long model answer makes - a missing comma between items, a trailing comma - fixed without
    asking again. -> the parsed object, or None when it still does not parse."""
    u = re.sub(r",\s*([}\]])", r"\1", t)                              # trailing commas
    u = re.sub(r"([}\]\"])(\s*\n\s*)([{\"\[])", r"\1,\2\3", u)        # a missing comma at a line break
    u = re.sub(r"}(\s*){", r"},\1{", u)                                 # ... or between two objects on one line
    try:
        return json.loads(u)
    except json.JSONDecodeError:
        return None


PLAN_RULES = """You write narrated, photorealistic documentary-style videos. Each scene is shown with ONE visual: real stock
footage, a real photo, or an AI image. Plan ONE video and answer with ONE JSON object only, no prose:

{
 "title": "short title",
 "references": [ {"name": "Short Name", "kind": "character|place|object",
                  "sheet": "a precise visual description used to draw ONE reference image of it"} ],
 "scenes": [ {"visual": "ONE shot, described for an image model", "narration": "the voice-over for this shot",
              "refs": ["Short Name"], "stock": "2-6 word stock search: subject + action (+ setting)", "photo": "real-photo search or empty",
              "people": ["Full Name"], "motion": 0, "explainer": ""} ]
}

Rules:
- references: ONLY invented characters (or a specific invented place/object) that appear in more than one scene and
  must look the same each time - at most {max_refs}; [] when the story has none (most documentaries need none). A
  character sheet: one person, full figure, clear face, plain neutral studio background, natural light; give age,
  build, hair, skin, clothing. Never a real, identifiable private person.
- scenes: {n_scenes} scenes (allowed {n_min}-{n_max}). Each narration is {w_lo}-{w_hi} words; all narration together is
  about {words} words (that is the video's length). Spoken English, vivid, accurate, no headings or lists; one story
  from a strong opening hook to a satisfying end.
- visual: ONE shot, 25-60 words. START with the named place or subject when there is one ("Vaduz Castle,
  Liechtenstein, ..."), then the concrete things in frame, light, camera angle and mood; END with "16:9,
  photorealistic". No text, captions, logos or signs with writing. If the shot shows a reference, use its exact name
  and list it in "refs".
- narration style (the owner's house style): write every number in words as it is spoken ("three point five per
  million", "forty-five billionaires", "nineteen nineteen"), so the voice reads it naturally; open with a hook that
  makes the viewer want the rest (a surprise, a flip of expectations); for a ranking count DOWN ("Number ten, ..." to
  "And number one, ..."); name the main data source once in the narration ("using Forbes 2025 data"); end with a
  clear takeaway ("The lesson is clear: ...").
- stock: a short generic search that stock-footage sites (Pexels, Pixabay) would match for this shot, e.g. "harbor
  fog boats dawn", "old factory smokestacks". Empty when the shot needs a reference character.
- photo: when the shot shows a REAL specific subject that photo archives hold (a named building, ship, event, city,
  historic photo), a search for it, e.g. "Boston North End 1919". Otherwise "".
- Faceless ("headless") video: no host and no presenter. Never write "I", "welcome to my channel", "in this video",
  a channel name or the owner's name; the narration speaks about the subject only.
- Keep pictures safe for an image model: no gore, no weapons aimed at people, never children together with violence.
- people: the REAL, named people the shot itself shows (e.g. ["James Earl Jones"]); [] when it shows nobody real.
  Real public photos or footage of them are used when they exist; otherwise they are drawn as an artist's rendition.
  Put their name in "photo" as well (e.g. "James Earl Jones 1987").
- Never make a copyrighted character or a film/TV still the picture (Darth Vader, a cartoon lion, a superhero): show
  a symbolic real-world scene instead (a recording booth, a real lion at dawn).
- motion: 0-3, how much the moment needs real movement (3 = it only works as moving video). Most scenes are 0 or 1.
- Facts must be correct. Use the research notes; do not invent statistics, dates or quotes.
{explainer_rule}"""

EXPLAINER_RULE = """- explainer: "" for most scenes. For {max_exp} whose narration explains HOW something works
  - a mechanism, a process in steps, how parts combine or flow (never a person, a place, a date or an event) - set it to
  {choices} and that scene is shown as a short 3D explainer animation instead of a photo. {hints} Still write that
  scene's "visual" as a normal photo prompt (it is the fallback). Use it only where an animation explains better
  than a photo; none at all is fine."""
EXPLAINER_OFF = '- explainer: always "".'


def research(topic):
    log("research: DeepSeek web search ...")
    t0 = time.time()
    q = ("Research this video topic and write compact, factual notes a scriptwriter can rely on: key facts, dates,"
         " numbers, names, places, what things looked like, and 3-6 surprising details. Cite the main sources (URLs)"
         " at the end. Topic:\n\n" + topic)
    notes = ""
    for _ in range(2):   # the search model spends much of its budget searching and reading pages before it writes
        notes = ask(q, search=True, max_tokens=12000)
        if len(notes.split()) >= 80:
            break
        log("research: the notes came back empty - asking again")
    log(f"research: {len(notes.split())} words of notes in {time.time() - t0:.0f} s")
    return notes


def _exp_cap(c):
    """The 3D explainer cap: None = no cap (owner 2026-12-14: "remove the at most 2 3D scene cap"), else a number (0 = off)."""
    v = c.get("max_explainers")
    return None if v is None or str(v).strip().lower() in ("", "none", "all") else max(0, int(v))


def explainer_rule(explainer, c):
    """The plan rule for 3D explainer scenes: explainer = "off", "auto" (DeepSeek picks the style) or a style name."""
    import explainer as ex
    names = list(ex.STYLES) if explainer == "auto" else [ex.normalize(explainer)] if ex.normalize(explainer) else []
    cap = _exp_cap(c)
    if explainer == "off" or not names or cap == 0:
        return EXPLAINER_OFF
    hints = " ".join(f'"{k}" = {ex.STYLES[k]["use"]}.' for k in names)
    return (EXPLAINER_RULE.replace("{max_exp}", "every scene" if cap is None else f"AT MOST {cap} scene(s)")
            .replace("{choices}", " or ".join(f'"{k}"' for k in names)).replace("{hints}", hints))


PART_MINUTES = 4   # owner, 2026-12-13 ("it could be as long as 20 minutes"): a 6-minute part's answer came back cut off
                   # or malformed about half the time (tested), so a video over 6 minutes is outlined first and written
                   # in parts of about 4 minutes (~20 scenes) each

OUTLINE = """Plan the structure of ONE narrated documentary video of about {minutes} minutes on the topic below, using only
the research notes. Split it into {n} consecutive parts of roughly equal length that tell one story from a strong opening
hook to a satisfying end (no repeats between parts). Reply with ONLY JSON:
{{"title": "short video title", "parts": [{{"title": "part title", "covers": "40-80 words: exactly which facts, events and
moments this part tells, in order"}}]}} - exactly {n} parts."""

PART_NOTE = """THIS ANSWER IS PART {k} OF {n} of one longer video titled "{title}". The whole outline:
{outline}
Write ONLY part {k} ("{part}"): {covers}
{position}Do not retell what other parts cover. Keep the same "title" in your answer."""


def _rules(c, explainer, n_scenes, words):
    w_lo, w_hi = c["scene_words"]
    return (PLAN_RULES.replace("{explainer_rule}", explainer_rule(explainer, c))
            .replace("{max_refs}", str(c["max_references"])).replace("{n_scenes}", str(n_scenes))
            .replace("{n_min}", str(max(3, int(n_scenes * 0.85)))).replace("{n_max}", str(int(n_scenes * 1.15) + 1))
            .replace("{w_lo}", str(w_lo)).replace("{w_hi}", str(w_hi)).replace("{words}", str(words)))


def plan(topic, minutes, target, explainer="off", legal=False, footage=""):
    c = cfg(target)
    words = int(round(float(minutes) * c["words_per_minute"]))
    w_lo, w_hi = c["scene_words"]
    n_scenes = max(3, round(words / ((w_lo + w_hi) / 2)))
    notes = research(topic)
    rules = _rules(c, explainer, n_scenes, words)
    ask_text = f"TOPIC (from the owner):\n{topic}\n\nRESEARCH NOTES:\n{notes}\n\nTarget length: {minutes} minutes."
    if footage:   # the owner's own clips (own_clips.py): scenes are written around what they filmed
        ask_text += "\n\n" + footage
    claims = []
    if legal:   # the owner's DeepSeek prompt set, PROMPTS 1-2: a brief with licence tags, then the script built on it
        claims = lm.brief(topic, notes, ask, _json_of)
        rules += lm.PLAN_RULE
        if claims:
            ask_text += "\n\nRESEARCH BRIEF (claim | source | visual | licence tag):\n" + lm.brief_text(claims)
    n_parts = int(-(-float(minutes) // PART_MINUTES)) if float(minutes) > PART_MINUTES + 2 else 1
    if n_parts == 1:
        p = _plan_once(ask_text, rules, n_scenes, words)
    else:
        p = _plan_parts(ask_text, c, explainer, topic, notes, float(minutes), n_parts, words, rules)
    p["notes"], p["minutes"], p["topic"] = notes, float(minutes), topic
    if legal:
        p["legal"], p["brief"] = True, claims
    return p


def _plan_once(ask_text, rules, n_scenes, words, label=""):
    last = None
    for attempt in range(2):
        log(f"plan{label}: writing {n_scenes} scenes (~{words} narration words) ..." + (" (retry)" if attempt else ""))
        t0 = time.time()
        reply = ask(ask_text if not last else ask_text + f"\n\nYour previous answer was not usable ({last}). "
                    "Answer with the JSON object only.", system=rules, max_tokens=16000)
        try:
            p = _json_of(reply)
            scenes = [s for s in p.get("scenes", []) if str(s.get("visual", "")).strip() and str(s.get("narration", "")).strip()]
            if len(scenes) < 3:
                raise ValueError(f"only {len(scenes)} usable scene(s)")
            p["scenes"] = scenes
            log(f"plan{label}: {len(scenes)} scenes, {len(p.get('references') or [])} reference sheet(s) in {time.time() - t0:.0f} s")
            return p
        except Exception as e:
            last = str(e)[:160]
            log(f"plan{label}: reply not usable - {last}")
    raise SystemExit("plan failed: DeepSeek did not return a usable plan twice")


def _plan_parts(ask_text, c, explainer, topic, notes, minutes, n_parts, words, rules_all):
    """A long video: an outline of n_parts parts, then each part written with the same rules as a short video. Recurring
    references are shared: a later part reuses the earlier parts' names; the explainer cap counts over the whole video."""
    log(f"plan: {minutes:g} minutes is long - outlining {n_parts} parts, then writing them side by side")
    o = None
    for attempt in range(2):
        try:
            o = _json_of(ask(OUTLINE.format(minutes=f"{minutes:g}", n=n_parts) + f"\n\nTOPIC:\n{topic}\n\nRESEARCH NOTES:\n{notes}",
                             max_tokens=12000))
            if len(o.get("parts") or []) >= 2:
                break
        except Exception as e:
            log(f"plan: outline not usable - {str(e)[:120]}")
        o = None
    if not o:
        raise SystemExit("plan failed: DeepSeek did not return a usable outline twice")
    parts = o["parts"]
    title = str(o.get("title") or topic)[:120]
    outline = "\n".join(f"{i + 1}. {str(x.get('title') or '')}: {str(x.get('covers') or '')}" for i, x in enumerate(parts))
    w_lo, w_hi = c["scene_words"]
    pw = int(round(words / len(parts)))
    ns = max(3, round(pw / ((w_lo + w_hi) / 2)))
    out = {"title": title, "references": [], "scenes": []}

    def write(k, part):
        """Part k, written on its own: Grok Bot's review 2026-12-15 - the parts were written one after another (~11 of
        a 40-minute plan); now they are written side by side. A part knows its neighbours from the outline."""
        if k == 1:
            pos = "This part OPENS the video: it starts with the hook.\n"
        else:
            prev = parts[k - 2]
            pos = (f"This part continues straight on from part {k - 1} (\"{str(prev.get('title') or '')}\": "
                   f"{str(prev.get('covers') or '')[:300]}) - no new opening hook, no greeting, no recap. ")
            pos += "This part ENDS the video with a satisfying close.\n" if k == len(parts) else "It does not end the video.\n"
        if k < len(parts):   # 2026-12-15 live test: parts written apart each closed on "The lesson is clear: ..."
            nxt = parts[k]
            pos += (f"End this part on a line that leads into part {k + 1} (\"{str(nxt.get('title') or '')}\") - never a "
                    "summary, moral or \"the lesson is clear\" line.\n")
        pos += ("Recurring characters, places and objects: name each one exactly as the outline and the research notes "
                "do (full proper name), so other parts written at the same time use the same name.\n")
        note = PART_NOTE.format(k=k, n=len(parts), title=title, outline=outline, part=str(part.get("title") or ""),
                                covers=str(part.get("covers") or ""), position=pos)
        p = _plan_once(ask_text + "\n\n" + note, _rules(c, explainer, ns, pw), ns, pw, label=f" part {k}/{len(parts)}")
        if len(p["scenes"]) < 0.7 * ns:   # 2026-12-14: part 2 of 3 came back with 6 of 16 scenes and the video ran 2 min short
            log(f"plan part {k}/{len(parts)}: only {len(p['scenes'])} of {ns} scenes - asking again for the whole part")
            try:
                p2 = _plan_once(ask_text + "\n\n" + note + f"\nYour last answer had only {len(p['scenes'])} scenes: write "
                                f"all {ns} scenes (~{pw} narration words) for this part.", _rules(c, explainer, ns, pw), ns, pw,
                                label=f" part {k}/{len(parts)} (again)")
                if len(p2["scenes"]) > len(p["scenes"]):
                    p = p2
            except SystemExit:
                pass   # the shorter part stands
        return p

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, min(len(parts), int(c.get("plan_workers", 4))))) as ex:
        futs = [ex.submit(write, k, part) for k, part in enumerate(parts, 1)]
        written = []
        for k, f in enumerate(futs, 1):
            try:
                written.append(f.result())
            except (Exception, SystemExit) as e:   # Grok Bot's review: redo only the part that failed, once, alone
                log(f"plan part {k}/{len(parts)}: failed ({str(e)[:120]}) - writing it again on its own")
                written.append(write(k, parts[k - 1]))   # a second failure stops the plan, as before
    log(f"plan: {len(parts)} parts written side by side in {time.time() - t0:.0f} s")
    for p in written:
        have = {str(r.get("name", "")).lower() for r in out["references"]}
        out["references"] += [r for r in p.get("references") or [] if str(r.get("name", "")).lower() not in have]
        out["scenes"] += p["scenes"]
    out["references"] = out["references"][:int(c["max_references"])]
    keep = {str(r.get("name", "")) for r in out["references"]}
    for sc in out["scenes"]:
        sc["refs"] = [r for r in sc.get("refs") or [] if r in keep]
    log(f"plan: {len(out['scenes'])} scenes in {len(parts)} parts, {len(out['references'])} reference sheet(s)")
    return out


# ------------------------------------------------------------------ hook, repeats, proofreading
# Modelled on Video Studio's writer (its rules, our own code): the opening sentence must be a real HOOK, it must not say
# what a later line says (it teases, never repeats), and the narration is proofread before the voice records it.
HOOK_CHECK = """The first sentence of a video:
"{first}"
Video title: "{title}"
Is that first sentence a HOOK - a surprising claim, a striking number, a sharp question or high stakes that makes a viewer
need to keep watching? It is NOT a hook if it is a credit or attribution ("X says", "using X data" first), a recap, a
greeting, an introduction of the host or channel, plain framing ("Today we look at ..."), or simply the first item of a
list ("Number ten, ...").
If it is not, write ONE hook sentence of 8-25 words to go BEFORE it, using only facts from the narration below (no number
or claim that is not in it), numbers written in words as spoken, never naming the channel owner or any host.
Narration (facts only):
{body}
Reply with JSON: {{"is_hook": true or false, "why": "a few words", "hook": "... or empty"}}"""

FRESH_HOOK = """This is the first sentence of a video, its cold-open hook:
"{hook}"
It repeats this line that the narration says later:
"{later}"
Rewrite ONLY the hook: one sentence of 8-25 words that makes the viewer need to keep watching - the stakes, a sharp
question or a surprising consequence - drawn from the video's subject ("{title}") but worded so it repeats NO later
sentence. No recap, no "In this video", no host introduction, no number or claim that is not in the narration below.
Numbers in words as spoken.
Narration (facts only):
{body}
Reply with JSON: {{"hook": "..."}}"""

PROOF = """Proofread this video narration before it is recorded. Find ONLY: misspellings, two words run together, a word split
in two, doubled words ("the the"), wrong homophones (its/it's, their/there), and broken punctuation that would make a
narrator read it wrongly. Do NOT reword, shorten, restyle or fact-check anything.
For each problem give the exact wrong text as it appears (a few words, copied exactly) and the corrected text.
Narration, one numbered part per line:
{parts}
Reply with JSON: {{"fixes": [{{"part": 1, "from": "exact wrong text", "to": "corrected text"}}]}} (empty list when clean)"""

_STOP = {"the", "a", "an", "to", "of", "and", "or", "in", "on", "with", "for", "is", "are", "be", "could", "would", "that",
         "this", "it", "its", "by", "as", "at", "from", "first", "every", "into", "was", "were", "has", "had"}


def _sentences(t):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(t).strip()) if s.strip()]


def _content(s):
    return {w for w in re.findall(r"[a-z0-9']+", s.lower()) if w not in _STOP and len(w) > 2}


def _nw(s):
    return len(str(s).split())


def _hook_repeat(scenes):
    """-> (hook, the later sentence it repeats) or None (half or more of the hook's content words shared)."""
    ss = _sentences(scenes[0]["narration"])
    if not ss:
        return None
    hook, hw = ss[0], _content(ss[0])
    if len(hw) < 3:
        return None
    later = ss[1:] + [x for s in scenes[1:] for x in _sentences(s["narration"])]
    best = max(later, key=lambda x: len(hw & _content(x)) / len(hw), default=None)
    return (hook, best) if best and len(hw & _content(best)) / len(hw) >= 0.5 else None


_NUMW = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million "
         "billion trillion half quarter").split()


def _numbers(s):
    """The numbers a sentence states - digits and spelled-out number words. A lone "one" is a word, not a figure
    ("Jews are one people", "one of the founders"; owner, 2026-12-13): it counts only inside a bigger number
    ("one hundred", "twenty-one") or before "percent"."""
    t = s.lower()
    ws = re.findall(r"[a-z]+", t)
    out = set(re.findall(r"\d[\d.,]*", t))
    for i, w in enumerate(ws):
        if w not in _NUMW:
            continue
        if w == "one":
            near = {ws[i - 1] if i else "", ws[i + 1] if i + 1 < len(ws) else ""}
            if not (near & (set(_NUMW) - {"one"}) or "percent" in near):
                continue
        out.add(w)
    return out


def _bad_numbers(hook, rest):
    """Numbers in the hook that the rest of the narration never states (a hook may only use the video's own facts)."""
    return _numbers(hook) - _numbers(rest)


def polish(p):
    """Hook check -> fresh hook if it repeats a later line -> proofread. Each step is skipped (logged) if it fails."""
    scenes, title = p["scenes"], str(p.get("title") or "")
    body = " ".join(s["narration"] for s in scenes)[:12000].replace('"', "'")
    ss0 = _sentences(scenes[0]["narration"])
    first = (ss0 or [""])[0]
    rest_text = " ".join(ss0[1:] + [s["narration"] for s in scenes[1:]])
    # 2026-11-22: the planner's own opener said "Two meters separate fifth place from history" while the narration says
    # zero point nine metres - an opener with a number the narration never states is dropped and replaced
    bad = _bad_numbers(first, rest_text)
    if bad and len(ss0) > 1:
        scenes[0]["narration"] = " ".join(ss0[1:])
        log(f"opening line dropped - it states numbers the narration never does ({', '.join(sorted(bad))}): {first}")
        first = ss0[1]
    try:
        j = _json_of(ask(HOOK_CHECK.format(first=first.replace('"', "'"), title=title.replace('"', "'"), body=body),
                         system="You judge and write cold-open hooks for videos. Reply with JSON only.", max_tokens=12000))
        h = str(j.get("hook") or "").strip()
        if j.get("is_hook") is True:
            log(f"hook check: the opening is a hook ({str(j.get('why') or '')[:60]})")
        elif 6 <= _nw(h) <= 30 and not re.search(r"tariq|hasnain", h, re.I) and not _bad_numbers(h, body):
            scenes[0]["narration"] = h + " " + scenes[0]["narration"]
            log(f"hook added ({str(j.get('why') or '')[:50]}): {h}")
        elif h:
            log(f"hook proposal refused (numbers not in the narration: {sorted(_bad_numbers(h, body))}): {h}")
    except Exception as e:
        log(f"hook check skipped ({str(e)[:100]})")
    rep = _hook_repeat(scenes)
    if rep:
        try:
            j = _json_of(ask(FRESH_HOOK.format(hook=rep[0].replace('"', "'"), later=rep[1].replace('"', "'"),
                                               title=title.replace('"', "'"), body=body),
                             system="You write cold-open hooks for video essays. Reply with JSON only.", max_tokens=12000))
            h = str(j.get("hook") or "").strip()
            rest = _sentences(scenes[0]["narration"])[1:]
            if 6 <= _nw(h) <= 30 and not _hook_repeat([dict(scenes[0], narration=" ".join([h] + rest))] + scenes[1:]):
                scenes[0]["narration"] = " ".join([h] + rest)
                log(f"hook repeated a later line - rewritten: {h}")
            else:
                log("hook repeats a later line and no fresh one passed - kept")
        except Exception as e:
            log(f"fresh hook skipped ({str(e)[:100]})")
    try:
        import difflib
        parts = "\n".join(f"{i + 1}. {s['narration']}" for i, s in enumerate(scenes))
        j = _json_of(ask(PROOF.format(parts=parts[:60000]), system="You are a meticulous proofreader. Reply with JSON only.",
                         max_tokens=16000))
        done = []
        for f in j.get("fixes") or []:
            try:
                i, a, b = int(f.get("part")) - 1, str(f.get("from") or ""), str(f.get("to") or "")
            except (TypeError, ValueError):
                continue
            n = scenes[i]["narration"] if 0 <= i < len(scenes) else ""
            if not a or a == b or n.count(a) != 1 or len(a) > 60 or abs(len(a) - len(b)) > 12 \
                    or difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() < 0.6:
                continue   # only small exact fixes; anything that rewords is refused
            scenes[i]["narration"] = n.replace(a, b, 1)
            done.append(f"{a} -> {b}")
        log(f"proofread: {len(done)} fix(es)" + (": " + "; ".join(done)[:300] if done else " (clean)"))
    except Exception as e:
        log(f"proofread skipped ({str(e)[:100]})")
    return p


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "topic"


def _refs_of(p, i):
    names = {r["name"] for r in p.get("references") or []}
    return [n for n in (p["scenes"][i].get("refs") or []) if n in names]


_PHOTO_WORDS = re.compile(r"(?i)\b(a |an )?(real )?(archival |faded |vintage )?(photograph|photo|film still|still)( of)?\b|"
                          r",?\s*16:9,?\s*photorealistic\.?|photorealistic,?|sepia tone,?")


# owner, 2026-12-13 ("the media is as good as the input prompt ... think what the other side may misinterpret and cast a
# wider net"; Video Studio's conveyor planner does the same, our own code): the planner knows the story, the stock
# libraries and picture makers do not. Each shot gets a long, context-rich description (its own subject first), three
# stock searches (specific first, then broader) and an avoid list (added to the Flow prompt as "Not: ..." and held
# against every picture by the judge).
SPLIT = """You plan the pictures of a documentary video, "{title}". One scene is cut into SHOTS, one picture each, so the
picture changes with what the narration is about at that moment.
THE WHOLE SCENE'S NARRATION (context): "{scene}"
THE SCENE'S FIRST PICTURE IDEA (mood and place only): "{visual}"
PEOPLE NAMED IN THE SCENE: {people}
{looks}The shots' narration, in order:
{lines}
For EACH shot, in the same order:
- "visual": the picture for this shot as ONE photorealistic 16:9 shot, 60-100 words of flowing description, because the
  picture maker knows nothing of this story and you do: the subject and its exact look (for a real person: man or
  woman, age at that moment, hair, build, clothes of the era), what it is doing, the place and era it belongs to, time
  of day, light, camera angle and lens, mood. Spell out anything a maker could misread (a construction crane, not the
  bird; a 1970s newsroom with typewriters, not a modern office). FIRST it must show what THIS shot's narration says -
  its concrete subject (a line about a pianist's fame -> that pianist at the piano on a concert stage, not a mood
  picture). Only then keep the scene flowing: the same era and light where the lines share them. No text, captions,
  letters or logos in the picture.
  Violence against real people (a shooting, a murder, an attack, abuse) is NEVER shown happening: no weapon aimed at
  people, no victims, no bodies or blood, and the attacker is not shown in the act. Show the place as it stands (the
  building's exterior, the empty street), a memorial with candles or flowers, or a sober archive mood instead; the
  narration carries the facts. The searches follow the same rule.
- "queries": three free stock footage searches, most specific first, then two broader phrasings or synonyms that still
  show the same thing (a stock library matches words). Each is the SUBJECT plus its main ACTION, plus the SETTING when
  it matters: ["pianist playing grand piano stage", "pianist playing piano concert hall", "classical piano concert"],
  ["hummingbird hovering feeder", "hummingbird drinking flower", "hummingbird flying"]; 2-6 words each; never a style,
  camera or mood word (cinematic, close-up, dramatic), never a pose or mood on its own, never a person's name. The
  subject is the LINE'S MAIN SUBJECT, named first - never an example or contrast the line uses ("darts in brief bursts
  like a kestrel" -> hummingbird, not kestrel; "unlike bees", "as big as a dime" are never the subject). The same holds
  for the "visual": it shows the main subject, never the thing it is compared with.
- "avoid": what a search or a picture maker could wrongly show for this shot, a few words ("modern cars, smartphones,
  a cartoon"), or "".
- "photo": a real person's full name, or an event and year, to find an archive photo; "" if none.
- "people": the real people this shot shows (full names as in the narration), or [].
Reply with ONLY JSON: {{"shots": [{{"visual": "...", "queries": ["...", "...", "..."], "avoid": "...", "photo": "...",
"people": []}}]}} - exactly {k} items."""


def _norm_words(t):
    return " ".join(str(t).split())


def _chunks(narration, lo, hi):
    """The narration cut into shots of about lo-hi words, word for word: at sentence ends, and a long sentence also at a
    comma / semicolon / dash. A tail shorter than `lo` joins the shot before it."""
    parts = []
    for sent in re.split(r"(?<=[.!?])\s+", _norm_words(narration)):
        if len(sent.split()) <= hi:
            parts.append(sent)
            continue
        cur = ""
        for piece in re.split(r"(?<=[,;:])\s+|\s+(?=-\s)", sent):
            if cur and len((cur + " " + piece).split()) > hi:
                parts.append(cur)
                cur = piece
            else:
                cur = (cur + " " + piece).strip()
        if cur:
            parts.append(cur)
    shots = []
    for x in parts:
        if shots and (len(shots[-1].split()) < lo or len(x.split()) < lo) and len((shots[-1] + " " + x).split()) <= hi + 8:
            shots[-1] += " " + x
        else:
            shots.append(x)
    if len(shots) > 1 and len(shots[-1].split()) < lo:
        tail = shots.pop()      # pop first: `shots[-2] += shots.pop()` stores to [-2] AFTER the pop (IndexError at 2)
        shots[-1] += " " + tail
    return shots


def _clean_queries(v, fallback=""):
    """speed spec item 7: subject + action (+ setting); style / camera words out, mood-or-pose-only queries dropped."""
    qs = vl.queries_of({"queries": v if isinstance(v, list) else [v]})
    return qs or vl.queries_of({"stock": fallback})


SPLIT_WORKERS = 8
KODA_GRACE_S = 90   # after the AI rungs and Flow: how long Koda's late answers may still take

# --- the four-pass walk (Grok Bot's speed spec, item 4) -----------------------------------------------------------------
# pass 1, ready sweep: what is on disk - the beat's asset, the owner's clips, prefetched candidates (judged, one cached
#         call each); nothing searched or downloaded. A beat with nothing on disk is pending, not failed.
# pass 2: the fast rungs cheapest first - person photo, stock, real photos (now fetching more), Koda asked, then FLUX.
# pass 3, revisit: only what arrived since (Koda deliveries), for the beats still open. Nothing waits.
# pass 4: the remaining rungs quickest first by measured median (timing_history), each with a hard deadline, then Flow,
#         then the last nets; the lit card is the floor. A beat spends at most BEAT_BUDGET_S of its OWN time in passes
#         1-3 (batch time is shared and not counted), then goes to pass 4.
BEAT_BUDGET_S = 90
PASS1_TOP_BUSY = 3
AI_STEPS = ("cloudflare", "bing", "grok", "imagebot", "stage")
PASS4_STEPS = ("bing", "grok", "imagebot", "stage")
PASS4_DEFAULT_S = {"bing": 40.0, "grok": 55.0, "imagebot": 75.0, "stage": 110.0, "cloudflare": 30.0}   # no record yet
# a call that ran this long hit its rung's own timeout: it says nothing about the rung's speed (Grok Bot's #53 note)
RUNG_TIMEOUT_S = {"bing": 300, "grok": 150, "imagebot": vl.IMAGEBOT_WAIT_S}
DEFAULT_MED_S = 30.0   # Grok Bot's #52 note: a rung with no record and no default of its own (never the floor by accident)
PASS4_RUNGS = {"bing": ("bing",), "grok": ("grok",), "imagebot": ("imagebot", "imagebot batch"), "stage": ("stage", "stylized"),
               "cloudflare": ("cloudflare",)}
STEP_MIN_S, STEP_MAX_S = 60, 600   # Grok Bot's #52 review: a step's deadline = open beats x its median x 1.5, in these


def step_deadline(step, n_open, med):
    """A step's hard deadline in seconds, scaled to its work."""
    return max(STEP_MIN_S, min(STEP_MAX_S, n_open * float(med.get(step, PASS4_DEFAULT_S.get(step, DEFAULT_MED_S))) * 1.5))


def pass4_order(t, calls=(), keep=10, job=None, sources=None):
    """Pass 4's steps quickest first: each step's median seconds per FINISHED call - a picture made or a clean miss
    (Grok Bot's #53 note: a miss took real time); a call that raised or ran into its rung's timeout is left out - across the last `keep` jobs' timing_history, updated with this job's own calls; a
    step with no record takes its default. -> (order, {step: seconds}); `sources` (a dict) gets each value's origin:
    "history", "this job", "history + this job" or "default"."""
    secs = {k: [] for k in PASS4_RUNGS}
    origin = {k: set() for k in PASS4_RUNGS}
    files = sorted((Path(t) / "timing_history").glob("*.json"), key=lambda f: f.stat().st_mtime)
    hist = []
    for f in [f for f in files if f.stem != job][-keep:]:
        try:
            hist += json.loads(f.read_text(encoding="utf-8-sig")).get("calls") or []
        except (OSError, ValueError):
            continue
    for where, cs in (("history", hist), ("this job", list(calls))):
        for c in cs:
            if c.get("error") or c.get("secs") is None:
                continue
            if not c.get("hit") and float(c["secs"]) >= RUNG_TIMEOUT_S.get(c.get("rung"), float("inf")) - 5:
                continue   # ran into its timeout
            for step, labels in PASS4_RUNGS.items():
                if c.get("rung") in labels:
                    secs[step].append(float(c["secs"]))
                    origin[step].add(where)
    med = {k: (round(statistics.median(v), 1) if v else PASS4_DEFAULT_S.get(k, DEFAULT_MED_S)) for k, v in secs.items()}
    if sources is not None:
        sources.update({k: (" + ".join(x for x in ("history", "this job") if x in origin[k]) or "default") for k in secs})
    return sorted(PASS4_STEPS, key=lambda k: (med[k], PASS4_STEPS.index(k))), med


def run_steps(steps, left, do_step, step_s, now=time.time):
    """Pass 4's walk: each step in order gets only the beats still open and its own hard deadline; a beat that fired
    is gone from `left` and never reaches a later step. -> the beats no step fired for."""
    for step in steps:
        if not left:
            break
        secs = step_s(step, len(left)) if callable(step_s) else step_s
        left = do_step(step, list(left), now() + secs)
    return left


def pass3_arrivals(got, pending, done=()):
    """Pass 3: the deliveries that arrived (so far - nothing waits) for beats still open and not judged yet."""
    open_n = {x[0] for x in pending}
    return {n: v for n, v in dict(got).items() if n in open_n and n not in set(done)}


KODA_EARLY = "koda_early.json"


def _shot_pair(p, s):
    i = s["n"] - 1
    sc = dict(p["scenes"][i]) if i < len(p["scenes"]) else {}
    sc.update(narration=s["narration"], visual=s["prompt"])
    return sc, (dict(sc, visual=sc["shot"]) if sc.get("shot") else sc)


def koda_plan_asks(t, p, rows, job=None):
    """Grok Bot's #52 review: Koda is asked at the PLAN step, before pass 1, for every picture beat (not explainers,
    not recurring characters for Flow), so passes 1 and 2 give her time to deliver for pass 3. -> the batch or None."""
    t = Path(t)
    (t / KODA_EARLY).unlink(missing_ok=True)   # never a batch from an earlier job
    if p.get("legal") or int(cfg(t).get("koda_wait_min", 8)) <= 0:
        return None
    import koda_exchange as kx
    needs = []
    for s in rows:
        if s["mode"] == "explainer" or _refs_of(p, s["n"] - 1):
            continue
        _, real = _shot_pair(p, s)
        needs.append({"n": s["n"], "query": (real.get("photo") if real.get("people") else "") or (vl.queries_of(real) or [""])[0],
                      "shot": real.get("visual", ""), "person": (real.get("people") or [""])[0]})
    b = kx.send(time.strftime("%Y%m%d_%H%M%S"), needs, t / "topic_tmp" / "koda") if needs else None
    if b:
        b["job"] = job
        (t / KODA_EARLY).write_text(json.dumps(b, indent=1), encoding="utf-8")
        log(f"Koda: asked at the plan step for {len(b['requests'])} beat(s) - answers are picked up in pass 3")
    return b


def koda_early(t, job):
    """The plan step's Koda batch for THIS job, or None."""
    try:
        b = json.loads((Path(t) / KODA_EARLY).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return b if b.get("job") == job and b.get("requests") else None


def koda_wait(ths, got, only, grace_s, stop, now=time.time, nap=lambda s: time.sleep(s)):
    """Grok Bot's #53 review: the late Koda answers are waited for only while one could still upgrade a beat (`only`:
    the beats with an AI-made or last-net picture), and no longer than every such beat having an answer.
    -> "none" (nothing to upgrade: no wait), "all" (every upgradeable beat answered), "done" (collectors finished)
    or "grace" (the grace ran out)."""
    if not only:
        stop.set()
        return "none"
    end = now() + grace_s
    while True:
        if set(only) <= set(got):
            why = "all"
            break
        if not any(th.is_alive() for th in ths):
            why = "done"
            break
        if now() >= end:
            why = "grace"
            break
        nap(min(2.0, max(0.0, end - now())))
    stop.set()
    return why


def real_locks(beats, rows, meta):
    """Of the beats that just locked, those on a REAL picture (stock, photo, person photo, own clip, archive): their
    Koda requests can go. A beat on an AI-made or last-net picture can still be upgraded by Koda's answer, so its
    request stays open until the pictures are done (Grok Bot's #54 review)."""
    real = vqc.REAL_SOURCES | {"person photo"}
    by_n = {r["n"]: r for r in rows}
    return [n for n in beats or [] if n in by_n and (meta.get(by_n[n]["asset"]) or {}).get("source") in real]


def mark_passes(rows, have, passes, k, ladder, why=lambda n: ""):
    """After pass k: every beat with a picture now and no pass yet locked in pass k; the others pending (nothing judged
    yet) or failed (judged and rejected, with the last reason). -> the beats that locked now."""
    now_locked = []
    for s in rows:
        n = s["n"]
        e = ladder.setdefault(n, {"tried": []})
        if n in passes:
            continue
        if have(s):
            passes[n] = k
            e.update(state="locked", locked_pass=k, asset=s["asset"])
            now_locked.append(n)
        else:
            w = why(n)
            e.update(state="failed" if w else "pending", reason=w)
    return now_locked


REJECT_LINE = re.compile(r"does not fit|veto:|mostly text|overlay|garbled|not the person|wrong person", re.I)


def last_reject(trail):
    """The beat's last judged-and-rejected line, '' when nothing was judged (pending, not failed)."""
    for x in reversed(list(trail or [])):
        x = str(x)
        if REJECT_LINE.search(x) and "skipped" not in x:
            return x[:200]
    return ""


def split_shots(p, wpm=150, lo=10, hi=28):
    """owner, 2026-12-12 ("sometimes all you do is zoom and pan on an image ... sometimes there is no match to narration"):
    one picture per SENTENCE-SIZED shot, not per scene. A scene longer than `hi` words is cut (in code, word for word) into
    shots of about lo-hi words. Every shot - a short scene is one shot - then gets its picture from DeepSeek (SPLIT: a long
    description, three searches, an avoid list, named people). Scenes with reference sheets or an explainer stay whole."""
    def one(sc):   # one scene -> its shots (a DeepSeek call; scenes are independent, so they run side by side)
        res = []
        words = len(str(sc.get("narration", "")).split())
        if sc.get("explainer") or sc.get("refs"):
            return [sc]
        parts = _chunks(sc.get("narration", ""), lo, hi) if words > hi else []
        if len(parts) < 2:
            parts = [_norm_words(sc.get("narration", ""))]
        assert _norm_words(" ".join(parts)) == _norm_words(sc["narration"])
        pics = None
        for attempt in range(3):   # the fast model first; the thinking model only when its answer is unusable
            try:
                reply = ask(SPLIT.format(title=str(p.get("title") or "").replace('"', "'"),
                                         scene=_norm_words(sc.get("narration", "")).replace('"', "'")[:1500],
                                         visual=str(sc.get("shot") or sc.get("visual") or "").replace('"', "'")[:400],
                                         people=", ".join(sc.get("people") or []) or "none", k=len(parts),
                                         looks=rl.block(p.get("looks")),
                                         lines="\n".join(f"{i + 1}. {x}" for i, x in enumerate(parts))),
                            # a thinking model's thinking shares this budget; deepseek-chat stops at 8192
                            max_tokens=8000 if attempt == 0 else 8000 + 1500 * len(parts),
                            model=FAST_MODEL if attempt == 0 else None)
                got = _json_of(reply).get("shots") or []
                if len(got) == len(parts):
                    pics = got
                    break
            except Exception as e:
                log(f"  split: {str(e)[:80]}")
        if not pics:   # no pictures from DeepSeek: the scene as it was (one picture)
            log(f"  split: kept as one scene ({words} words): {sc['narration'][:60]}...")
            return [sc]
        for k, (x, pic) in enumerate(zip(parts, pics)):
            vis = " ".join(str(pic.get("visual") or "").split())
            qs = _clean_queries(pic.get("queries"), str(sc.get("stock") or ""))
            res.append({"visual": vis[:900] if len(vis.split()) >= 6 else str(sc.get("visual")), "narration": x, "refs": [],
                        "stock": qs[0] if qs else "", "queries": qs,
                        "avoid": " ".join(str(pic.get("avoid") or "").split())[:100],
                        "photo": str(pic.get("photo") or ""),
                        "people": [str(n) for n in (pic.get("people") or []) if str(n).strip()],
                        "motion": int(sc.get("motion") or 0) if k == 0 else min(1, int(sc.get("motion") or 0)),
                        "explainer": ""})
        if len(parts) > 1:
            log(f"  split: {words} words -> {len(parts)} shots ({', '.join(str(len(x.split())) for x in parts)} words)")
        return res

    # owner 2026-12-14 ("why is it so slow getting script"): 38 thinking-model calls one after another took ~13 min;
    # SPLIT_WORKERS at a time keeps the order and cuts that to a few minutes
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=SPLIT_WORKERS) as ex:
        out = [shot for shots in ex.map(one, p.get("scenes") or []) for shot in shots]
    log(f"shots: {len(p.get('scenes') or [])} scenes -> {len(out)} shots in {time.time() - t0:.0f} s")
    p["scenes"] = out
    return p


def apply_people(p):
    """owner, 2026-11-23: a scene showing a REAL, named person keeps its own shot description for judging real photos and
    footage ("shot"); its picture prompt becomes an artist's rendition (courtroom-sketch style) of that person's look,
    read from a public photo of them - used only when no real photo or footage fits."""
    for sc in p.get("scenes") or []:
        people = [str(x).strip() for x in sc.get("people") or [] if str(x).strip()]
        if not people or "courtroom-sketch" in str(sc.get("visual")):
            continue
        sc["shot"] = sc["visual"]
        scene = _PHOTO_WORDS.sub(" ", str(sc["visual"]))
        for name in people:
            scene = re.sub(re.escape(name) + r"('s)?", "the person", scene)
        sc["visual"] = vl.sketch_visual(people, " ".join(scene.split()).strip(" ,.") + ".")
    return p


def _explainer_of(s, allowed, used):
    """The scene's explainer style when the plan asked for one, the owner's option allows it and the cap is not hit."""
    import explainer as ex
    k = ex.normalize(s.get("explainer"))
    return k if k and k in allowed and len(used) < allowed[k] else None


def script_from_plan(p, veo_slots, explainer="off", max_explainers=None):
    """The factory script (Section 2 template). The top `veo_slots` scenes by motion (>= 2) get [VIDEO]; scenes the
    plan marked as explainers (within the owner's option and the cap) get [STYLE:<name>]."""
    import explainer as ex
    names = [] if explainer == "off" else list(ex.STYLES) if explainer == "auto" else [ex.normalize(explainer)] if ex.normalize(explainer) else []
    allowed, styled = {k: (10 ** 6 if max_explainers is None else max_explainers) for k in names}, {}
    for i, s in enumerate(p["scenes"]):
        k = _explainer_of(s, allowed, styled)
        if k:
            styled[i] = k
    ranked = sorted((i for i in range(len(p["scenes"])) if i not in styled), key=lambda i: -int(p["scenes"][i].get("motion") or 0))
    video = {i for i in ranked[:veo_slots] if int(p["scenes"][i].get("motion") or 0) >= 2}
    paras = []
    for i, s in enumerate(p["scenes"]):
        visual = " ".join(str(s["visual"]).split())
        used = _refs_of(p, i)
        if used:
            visual += " (Same " + ", ".join(f"{n} as the reference image '{REF_PREFIX}{n}'" for n in used) + ".)"
        if "courtroom-sketch" in visual:
            visual += " 16:9."   # an artist's rendition stays a drawing
        elif "16:9" not in visual:
            visual += " Cinematic, photorealistic, 16:9."
        if s.get("avoid"):   # what a maker could wrongly show (owner, 2026-12-13)
            visual += f" Not: {s['avoid'].strip(' .')}."
        tag = "[VIDEO] " if i in video else f"[STYLE:{styled[i]}] " if i in styled else ""
        paras.append(f"{tag}{visual}\nNARRATION: {' '.join(str(s['narration']).split())}")
    return "\n\n".join(paras) + "\n", sorted(video)


def write_storyboard(text, target):
    """The files the factory's import writes too: the manifest the build reads and the TTS lines."""
    items = fg.parse_prompts_text(text)
    rows = fg.scene_plan(items)
    scenes = [{"n": s["n"], "prompt_hash": s["hash"], "narration": s["narration"], "mode": s["mode"], "style": s.get("style"),
               "extras": [{"asset": e["asset"], "prompt_hash": e["hash"]} for e in s.get("extras") or []]} for s in rows]
    t = Path(target)
    (t / "storyboard_manifest.json").write_text(json.dumps({"scene_count": len(scenes), "scenes": scenes, "ts": now()}),
                                                encoding="utf-8")
    (t / "narration_script.txt").write_text("\n".join(fg.tts_lines(items)), encoding="utf-8")
    return rows


CHECKPOINT_HOURS = 48


def _checkpoint_path(target):
    return Path(target) / "topic_tmp" / "plan_checkpoint.json"


def _checkpoint_save(target, key, p, final=None):
    """owner, 2026-12-14 ("resume if possible rather than do the whole run again"): the researched, written and
    proofread script is kept until the plan step finishes, so a crash after it costs nothing on the re-run."""
    f = _checkpoint_path(target)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part")
    tmp.write_text(json.dumps({"key": key, "ts": time.time(), "plan": p, "final": final}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)


def _rendered_since(target, key, ts):
    """A render of this topic and length was recorded after `ts` (renders/<id>/topic_plan.json): that run finished."""
    for d in (Path(target) / "renders").glob("*/topic_plan.json"):
        try:
            if d.stat().st_mtime > ts:
                r = json.loads(d.read_text(encoding="utf-8"))
                if str(r.get("topic") or "").strip() == key["topic"] and float(r.get("minutes") or 0) == key["minutes"]:
                    return True
        except (OSError, ValueError, TypeError):
            continue
    return False


def _checkpoint_load(target, key):
    """The saved state of a stopped run for the SAME topic, length and options (under 48 h old, no render of it since),
    else None: {"plan": the written script before shots, "final": {"plan", "text", "video"} once the shots were made}."""
    f = _checkpoint_path(target)
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ts = float(d.get("ts") or 0)
    if d.get("key") != key or time.time() - ts > CHECKPOINT_HOURS * 3600 or not (d.get("plan") or {}).get("scenes"):
        return None
    if _rendered_since(target, key, ts):
        return None
    if not d.get("final"):
        log(f"resume: reusing the script written {(time.time() - ts) / 60:.0f} min ago ({len(d['plan']['scenes'])} scenes)"
            " - no new research or writing")
    return d


def _clip_tags(target, text):
    """The picture step tags a shot [VIDEO] once it picks a clip for it (stock, Koda, STAGE, Flow). A resumed script
    gets those tags back from the clips already in the workspace for the same prompt - without them the build showed
    39 stock clips as their last frame (2026-12-14)."""
    t = Path(target)
    meta = fg._load_meta(t)
    rows = fg.scene_plan(fg.parse_prompts_text(text))
    paras = re.split(r"\n\s*\n", text.strip())
    if len(paras) != len(rows):
        return text
    back = 0
    for i, r in enumerate(rows):
        rec = meta.get(f"scene_{r['n']:02d}.mp4") or {}
        if (r["mode"] not in ("video", "explainer") and not paras[i].lstrip().startswith("[") and rec.get("prompt_hash") == r["hash"]
                and (t / f"scene_{r['n']:02d}.mp4").is_file()):
            paras[i] = "[VIDEO] " + paras[i].lstrip()
            back += 1
    if back:
        log(f"resume: {back} shot(s) keep the clip the stopped run chose for them")
    return "\n\n".join(paras) + "\n"


def _untagged(text):
    """The script's paragraphs without their leading render tags ([VIDEO], [STYLE:x], [STILL], [3D_ORBIT])."""
    return [re.sub(r"^(\s*\[[A-Z0-9_]+(:[^\]]*)?\]\s*)+", "", para.strip())
            for para in re.split(r"\n\s*\n", text.strip()) if para.strip()]


def cmd_plan(topic_file, minutes, target, allow_video=True, explainer="off", legal=False, clips=None):
    topic = Path(topic_file).read_text(encoding="utf-8").strip()
    if not topic:
        raise SystemExit("empty topic")
    used, daily = veo_today(target)
    slots = max(0, daily - used) if allow_video else 0
    log(f"Veo clips today: {used} of {daily} used - this video may use up to {slots}")
    log(f"3D explainer scenes: {explainer}" + ("" if explainer == "off" else (" (no cap)" if _exp_cap(cfg(target)) is None else f" (at most {_exp_cap(cfg(target))})")))
    if legal:
        log("Legal-sourced: research brief with licence tags; public-domain / CC archive media gathered before any picture")
    footage = ""
    if clips:   # owner, 2026-12-13: their own footage - looked at now, so the script is written around it
        log(f"your clips: looking at them ({clips})")
        oc.describe(clips)
        footage = oc.brief(clips)
    key = {"topic": topic, "minutes": float(minutes), "explainer": explainer, "legal": bool(legal), "clips": str(clips or "")}
    ck = _checkpoint_load(target, key)
    if ck and ck.get("final"):   # the stopped run had finished its script: the SAME shots and prompts, so every picture,
        fin = ck["final"]        # clip and voice-over it made is still a match and is kept (owner, 2026-12-14)
        p, text, video = fin["plan"], fin["text"], fin["video"]
        text = _clip_tags(target, text)   # the clips the stopped run chose stay clips
        log(f"resume: the stopped run's finished script and shot prompts are reused ({len(p['scenes'])} shots) - "
            "pictures, clips and narration it already made are kept")
    else:
        p = ck["plan"] if ck else None
        if p is None:
            p = polish(plan(topic, minutes, target, explainer, legal, footage))
            if cfg(target).get("reference_looks", True):   # owner, 2026-12-13: shot prompts describe the real things from their photos
                p["looks"] = rl.gather(p, ask)
            _checkpoint_save(target, key, p)
        p = apply_people(split_shots(p, cfg(target)["words_per_minute"]))
        if clips:
            p["own_clips"] = str(Path(clips).resolve())
        text, video = script_from_plan(p, slots, explainer, _exp_cap(cfg(target)))
        p["veo_scenes"] = [i + 1 for i in video]
        p["explainer"] = explainer
        p["explainer_scenes"] = [i + 1 for i, para in enumerate(text.strip().split("\n\n")) if para.startswith("[STYLE:")]
    if p.get("explainer_scenes"):
        log(f"3D explainer scene(s): {', '.join(map(str, p['explainer_scenes']))}")
    t = Path(target)
    slug = _slug(p.get("title") or topic)
    (t / f"episode_{slug}.txt").write_text(text, encoding="utf-8")
    (t / "flow_prompts.txt").write_text(text, encoding="utf-8")
    (t / "topic_plan.json").write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding="utf-8")
    rows = write_storyboard(text, t)
    if not (ck and ck.get("final")):   # kept until a render of this topic exists, so a crash in pictures, voice-over or
        _checkpoint_save(t, key, (ck or {}).get("plan") or p,   # build re-runs into the same script and keeps its media
                         final={"plan": p, "text": text, "video": list(video)})
    words = sum(len(s["narration"].split()) for s in rows)
    log(f"script: {len(rows)} scenes, {words} narration words (~{words / cfg(t)['words_per_minute']:.1f} min), "
        f"{len(video)} Veo candidate(s), {len(p.get('references') or [])} reference sheet(s) -> episode_{slug}.txt")
    for r in p.get("references") or []:
        log(f"  reference: {r['name']} ({r.get('kind', '?')})")
    if p.get("legal"):   # the planner gathers the archive media now; the visuals step only takes them
        lm.gather(t, p, rows)
    elif (t / "legal_qc.md").is_file():   # an ordinary script: no legal QC from an earlier video rides along with its render
        (t / "legal_qc.md").unlink()
    try:
        koda_plan_asks(t, p, rows, jt.load(t).get("job"))
    except Exception as e:   # Koda never stops a plan
        log(f"Koda: plan-step asks not sent ({type(e).__name__}: {str(e)[:100]})")
    log("__PLAN_DONE__")


# ------------------------------------------------------------------ script edits
def _set_video_tag(target, n, on):
    t = Path(target)
    paras = re.split(r"\n\s*\n", (t / "flow_prompts.txt").read_text(encoding="utf-8").strip())
    if 0 < n <= len(paras):
        para = re.sub(r"\[VIDEO\]\s*", "", paras[n - 1], count=1)
        paras[n - 1] = ("[VIDEO] " + para) if on else para
    text = "\n\n".join(paras) + "\n"
    (t / "flow_prompts.txt").write_text(text, encoding="utf-8")
    return text


def _drop_style_tag(target, n):
    """Scene n loses its [STYLE:...] tag (its explainer could not be made): it becomes an ordinary photo scene."""
    t = Path(target)
    paras = re.split(r"\n\s*\n", (t / "flow_prompts.txt").read_text(encoding="utf-8").strip())
    if 0 < n <= len(paras):
        paras[n - 1] = re.sub(r"\[STYLE:[^\]]*\]\s*", "", paras[n - 1], count=1)
    text = "\n\n".join(paras) + "\n"
    (t / "flow_prompts.txt").write_text(text, encoding="utf-8")
    return text


def _rows(target):
    text = (Path(target) / "flow_prompts.txt").read_text(encoding="utf-8")
    return text, fg.scene_plan(fg.parse_prompts_text(text))


# ------------------------------------------------------------------ Flow batches
REF_PREAMBLE = """Create reference images for a film. Generate exactly ONE separate image for each reference below, in order.
- Each is a clean reference used later to keep that character, place or object looking the same in every scene.
- Characters: one person, full figure, clear face, plain neutral studio background, natural soft light.
- Photorealistic, 16:9 landscape. No text, captions, letters, logos or watermarks. No collages, grids or panels.
- Use Nano Banana for every image. Save each as a separate project asset.
- Title each image with its reference title exactly as given (for example "REF Anna").
- When done, list each reference with done or failed."""

SCENE_PREAMBLE = """Generate exactly ONE separate image for each scene below, in order.
- This project may contain reference images titled "REF <name>". Whenever a scene says "the reference image
  'REF <name>'", use that image as an ingredient so the person, place or object looks the same.
- Each scene is an independent 16:9, photorealistic, cinematic shot - except a scene that asks for a courtroom-sketch
  illustration: draw that one exactly as described, as a hand-drawn sketch. NARRATION lines are context only, never text
  in the picture. No text, captions, letters, logos or watermarks. No collages.
- Use Nano Banana for every still image. Save each as a separate project asset.
- Title each generated item with its scene label first, exactly as given, e.g. "S03 harbour at dawn".
- When done, list each scene with done or failed."""

VIDEO_NOTE = """- Exception: scenes labelled (VIDEO CLIP) - for each of those use Veo to generate ONE 5-second 16:9 video clip
  instead of an image (cinematic, no text). Approve those clips."""


def _scene_lines(chunk):
    out = []
    for s in chunk:
        label = f"Scene {s['n']} (VIDEO CLIP)" if s["mode"] == "video" else f"Scene {s['n']}"
        line = f"{label}, title \"S{s['n']:02d}\": {s['prompt']}"
        if s.get("narration"):
            line += f"\nNARRATION: {s['narration']}"
        out.append(line)
        for e in s.get("extras") or []:
            out.append(f"Scene {s['n']}{e['suffix']} (STILL, same scene as {s['n']}), title \"S{s['n']:02d}{e['suffix']}\": "
                       f"{e['prompt']}")
    return "\n\n".join(out)


def _new_project(page):
    fa.goto(page, fa.FLOW_HOME)
    page.wait_for_timeout(6000)
    if "/about" in page.url:
        b = page.get_by_role("button", name=re.compile("create with google flow", re.I)).first
        if b.count():
            b.click()
            page.wait_for_timeout(6000)
    if not fa.run_gate(page):
        raise fa.Blocker("Flow sign-in not confirmed - sign in on the Flow profile window and run again")
    fa.close_news(page)
    np_ = page.get_by_role("button", name=re.compile("new project", re.I)).first
    if not np_.count():
        np_ = fa.new_project_button(page)   # 2026-12-15: Flow moved it into the Projects view
    if np_ is None or not np_.count():
        raise fa.Blocker("no 'New project' button on Flow's home page or its Projects view")
    np_.click()
    page.wait_for_timeout(9000)
    if "/project/" not in page.url:
        raise fa.Blocker(f"New project did not open a project (at {page.url})")
    fa.close_news(page)
    return page.url


def _agent_box(page):
    tog = page.get_by_role("button", name=re.compile(r"^flow agent$", re.I)).first
    try:
        if tog.count() and tog.get_attribute("aria-pressed") != "true":
            tog.click()
            page.wait_for_timeout(3000)
    except Exception:
        pass
    boxes = page.locator("textarea, [contenteditable='true'], [role='textbox']").filter(visible=True)
    best, best_x = None, -1
    for i in range(boxes.count()):
        b = boxes.nth(i)
        try:
            if re.search("describe your goal", (b.get_attribute("aria-label") or ""), re.I):
                return b
            x = b.bounding_box()["x"]
            if x > best_x:
                best, best_x = b, x
        except Exception:
            continue
    if best is None:
        raise fa.Blocker("Flow's Agent message box was not found")
    return best


def _send(page, text):
    box = _agent_box(page)
    box.click()
    page.keyboard.insert_text(text)          # one paste-like insert, not keystroke by keystroke
    page.wait_for_timeout(1200)
    page.keyboard.press("Enter")
    page.wait_for_timeout(3000)
    for _ in range(6):
        if len((fa._composer_text(box) or "").strip()) < 40:
            return
        for sel in fa.SEND_BUTTON_SELECTORS:
            try:
                b = page.locator(sel).last
                if b.is_visible(timeout=600) and b.is_enabled():
                    b.click(timeout=4000)
                    break
            except Exception:
                continue
        page.wait_for_timeout(2500)
    if len((fa._composer_text(box) or "").strip()) >= 40:
        raise fa.Blocker("the batch was typed into Flow but not sent")


def _tiles(page):
    """Every media tile in the project: [{key, label, video}]. key = the tile's own image src (stable)."""
    return page.evaluate("""() => [...document.querySelectorAll('flow-grid-tile-container')].map(t => {
        const im = t.querySelector('img'); const v = t.querySelector('video');
        return {key: im ? (im.currentSrc || im.src) : (v ? (v.currentSrc || v.src || v.poster) : ''),
                label: t.getAttribute('aria-label') || '',
                video: !!v || (im && /video/i.test(im.alt || ''))};
    }).filter(x => x.key)""")


def quote_ok(text, max_credits=0):
    """A Flow approval quote -> (ok, why). Owner policy (review VF-001, 2026-12-14): the factory never spends credits on
    its own - it approves only a quote it can READ as costing at most `max_credits` (0 by default). An unreadable quote,
    or one with any positive number of credits, is declined; the scene then becomes a still."""
    t = " ".join(str(text or "").split())
    if not t:
        return False, "no quote text could be read"
    if re.search(r"\b(free|no credits?|0 credits?)\b", t, re.I) and not re.search(r"\b[1-9][\d,]*\s*credits?\b", t, re.I):
        return True, "costs no credits"
    nums = [int(x.replace(",", "")) for x in re.findall(r"(\d[\d,]*)\s*credits?\b", t, re.I)]
    if not nums:
        return False, "the quote shows no credit amount"
    if max(nums) <= max_credits:
        return True, f"{max(nums)} credit(s), within the allowed {max_credits}"
    return False, f"it costs {max(nums)} credit(s) (allowed: {max_credits})"


def _approve_once(page, allowed, max_credits=0):
    """A credit quote for the batch's Veo clips: plain 'Approve' once (never 'Always approve') - and only when the
    quote is read and costs nothing (quote_ok). -> True once the quote was handled (approved or declined)."""
    if not allowed:
        return False
    for b in page.get_by_role("button", name=re.compile(r"^approve$", re.I)).all():
        try:
            if not b.is_visible():
                continue
            text = b.evaluate("el => { let e = el; for (let i = 0; i < 8 && e; i++) { if (/credit/i.test(e.innerText || ''))"
                              " return e.innerText; e = e.parentElement; } return ''; }")
            ok, why = quote_ok(text, max_credits)
            if ok:
                b.click()
                log(f"  Flow asked to approve the Veo clips - approved once ({why})")
            else:
                log(f"  Flow asked to approve the Veo clips - NOT approved: {why}; those scenes become stills")
            return True
        except Exception:
            continue
    return False


def _wait_for(page, before_keys, expected, minutes, sent_text, video_ok, max_credits=0):
    """Poll until `expected` new tiles have media and the count holds steady, or time runs out."""
    t0, last, steady, approved = time.time(), -1, 0, False
    while time.time() - t0 < minutes * 60:
        page.wait_for_timeout(20000)
        fa._session_refusal(page, sent_text)            # raises AutomationFlagged on a rate/unusual-activity notice
        if not approved:
            approved = _approve_once(page, video_ok, max_credits)
        new = [t for t in _tiles(page) if t["key"] not in before_keys]
        steady = steady + 1 if len(new) == last else 0
        last = len(new)
        log(f"  {time.time() - t0:4.0f} s: {len(new)} of {expected} new item(s)")
        if len(new) >= expected and steady >= 1:
            return new
        if len(new) and steady >= 6 and time.time() - t0 > 600:   # nothing new for 2 min after 10 min: take what came
            log("  no new items for 2 minutes - continuing with what Flow made")
            return new
    return [t for t in _tiles(page) if t["key"] not in before_keys]


def _video_src(page, key):
    """A video tile shows only a thumbnail; its clip URL appears after hovering it."""
    tile = page.locator("flow-grid-tile-container").filter(has=page.locator(f"img[src='{key}']")).first
    try:
        tile.hover()
        page.wait_for_timeout(1500)
        return tile.evaluate("t => { const v = t.querySelector('video'); return v ? (v.currentSrc || v.src) : '' }") or None
    except Exception:
        return None


def _match(rows, tiles):
    """rows: todo items [{asset, n, extra, mode, prompt}]; tiles: new tiles -> {asset: tile}.
    First the 'S03' / 'S03b' title Flow was asked to give; the rest by DeepSeek over Flow's own titles."""
    out, used = {}, set()
    for t in tiles:
        m = re.match(r"\s*S\s*0*(\d+)\s*([b-d])?\b", t["label"], re.I)
        if not m:
            continue
        n, suf = int(m.group(1)), (m.group(2) or "").lower()
        for r in rows:
            if r["n"] == n and (r.get("extra") or "") == suf and r["asset"] not in out \
                    and (r["mode"] == "video") == bool(t["video"]):
                out[r["asset"]] = t
                used.add(t["key"])
                break
    left_rows = [r for r in rows if r["asset"] not in out]
    left_tiles = [t for t in tiles if t["key"] not in used]
    if left_rows and left_tiles:
        log(f"  matching {len(left_tiles)} item(s) to {len(left_rows)} scene(s) by Flow's titles (DeepSeek) ...")
        listing = "\n".join(f"T{i}: {'VIDEO' if t['video'] else 'IMAGE'} titled \"{t['label']}\"" for i, t in enumerate(left_tiles))
        scenes = "\n".join(f"{r['asset']}: {'VIDEO' if r['mode'] == 'video' else 'IMAGE'} - {r['prompt'][:220]}" for r in left_rows)
        try:
            reply = ask("Match generated items to the scenes they were made for. Each item has a short title the image tool"
                        " gave it. Only match an IMAGE to an IMAGE scene and a VIDEO to a VIDEO scene; leave an item or a"
                        " scene unmatched when nothing fits. Answer with a JSON object {\"scene_asset\": \"T<number>\"}.\n\n"
                        f"ITEMS:\n{listing}\n\nSCENES:\n{scenes}", max_tokens=16000)
            for asset, tid in _json_of(reply).items():
                m = re.match(r"T(\d+)$", str(tid).strip())
                if m and int(m.group(1)) < len(left_tiles) and asset in {r["asset"] for r in left_rows}:
                    t = left_tiles[int(m.group(1))]
                    if t["key"] not in used:
                        out[asset] = t
                        used.add(t["key"])
        except Exception as e:
            log(f"  title matching failed ({str(e)[:100]})")
    return out


def _collect(t, todo, tiles, ctx, page, meta):
    """Match Flow tiles to the todo scenes and save each matched picture or clip. -> Veo clips saved."""
    matched = _match(todo, tiles)
    made_video = 0
    for r in todo:
        tile = matched.get(r["asset"])
        if not tile:
            continue
        src = _video_src(page, tile["key"]) if r["mode"] == "video" else tile["key"]
        data = fa._download(src, ctx, page, "video" if r["mode"] == "video" else "image") if src else None
        if fg._save_asset(t, meta, r, data, "flow") and r["mode"] == "video":
            made_video += 1
    return made_video


def reuse_last_project(t, p, rows, meta):
    """owner, 2026-11-23: a run that stopped after Flow had already made the pictures must not pay for them twice. The
    last project (topic_flow.json, same day) is opened and its items are matched to the scenes still missing.
    -> Veo clips saved (pictures are saved into meta)."""
    rec = json.loads((t / "topic_flow.json").read_text(encoding="utf-8")) if (t / "topic_flow.json").exists() else {}
    if not rec.get("project") or not str(rec.get("ts", "")).startswith(time.strftime("%Y-%m-%d"))             or rec.get("title") != p.get("title"):   # only this same video's project
        return 0
    todo = fg.todo_records(rows)
    by_n = {s["n"]: s for s in rows}
    for r in todo:
        r["prompt"] = by_n[r["n"]]["prompt"]
    pw, ctx, page = fa.attach_or_launch(onscreen=False)
    try:
        log(f"Flow: first taking what the last project already made ({rec['project']})")
        fa.goto(page, rec["project"])
        page.wait_for_timeout(8000)
        tiles = [x for x in _tiles(page) if not str(x.get("label", "")).startswith(REF_PREFIX)]
        log(f"  {len(tiles)} item(s) in that project")
        return _collect(t, todo, tiles, ctx, page, meta) if tiles else 0
    finally:
        try:
            ctx.browser.new_browser_cdp_session().send("Browser.close")
        except Exception:
            pass
        try:   # a second Playwright session in this process (run_flow next) needs this one stopped
            pw.stop()
        except Exception:
            pass
        for _ in range(30):   # and the browser fully closed, or the next connection catches it shutting down
            if not fa.cdp_alive(timeout_s=1):
                break
            time.sleep(1)


def run_flow(t, p, rows, meta):
    """Flow for just these scene rows: reference sheets (only those the rows use) in one message, then the scenes
    in as few messages as possible. Saves what it gets into meta; returns the number of Veo clips made."""
    c = cfg(t)
    todo = fg.todo_records(rows)
    by_n = {s["n"]: s for s in rows}
    for r in todo:
        s = by_n[r["n"]]
        r["prompt"] = next((e["prompt"] for e in s["extras"] if e["suffix"] == r.get("extra")), s["prompt"]) \
            if r.get("extra") else s["prompt"]
    needed = {n for s in rows for n in _refs_of(p, s["n"] - 1)}
    refs = [r for r in p.get("references") or [] if r["name"] in needed]
    video_ok = any(s["mode"] == "video" for s in rows)

    pw, ctx, page = fa.attach_or_launch(onscreen=False)      # our Flow profile, off-screen
    try:
        project = _new_project(page)
        log(f"Flow project: {project}")
        (t / "topic_flow.json").write_text(json.dumps({"project": project, "ts": now(), "title": p.get("title")}),
                                           encoding="utf-8")
        if refs:
            msg = REF_PREAMBLE + "\n\n" + "\n\n".join(
                f"Reference {i}, title \"{REF_PREFIX}{r['name']}\" ({r.get('kind', 'character')}): {r['sheet']}"
                for i, r in enumerate(refs, 1))
            before = {x["key"] for x in _tiles(page)}
            log(f"Flow message 1: {len(refs)} reference sheet(s)")
            _send(page, msg)
            got = _wait_for(page, before, len(refs), c["wait_minutes_per_message"], msg, False)
            log(f"reference sheets: {len(got)} of {len(refs)} made")
            (t / "topic_refs").mkdir(exist_ok=True)
            for x in got:
                data = fa._download(x["key"], ctx, page, "image")
                if data:
                    (t / "topic_refs" / (_slug(x["label"] or "ref") + ".jpg")).write_bytes(data)
        baseline = {x["key"] for x in _tiles(page)}
        chunks, cur = [], []
        for s in rows:
            if cur and sum(1 + len(x["extras"]) for x in cur) + 1 + len(s["extras"]) > c["scenes_per_message"]:
                chunks.append(cur)
                cur = []
            cur.append(s)
        if cur:
            chunks.append(cur)
        for k, chunk in enumerate(chunks, 1):
            expect = sum(1 + len(s["extras"]) for s in chunk)
            has_video = any(s["mode"] == "video" for s in chunk)
            msg = SCENE_PREAMBLE + ("\n" + VIDEO_NOTE if has_video else "") + "\n\n" + _scene_lines(chunk)
            before = {x["key"] for x in _tiles(page)}
            log(f"Flow scene message {k} of {len(chunks)}: {len(chunk)} scene(s), {expect} item(s)")
            _send(page, msg)
            got = _wait_for(page, before, expect, c["wait_minutes_per_message"], msg, video_ok and has_video,
                            int(c.get("veo_max_credits", 0)))
            log(f"Flow scene message {k}: {len(got)} of {expect} item(s) made")
        new = [x for x in _tiles(page) if x["key"] not in baseline]
        return _collect(t, todo, new, ctx, page, meta)
    finally:
        try:   # leave nothing on screen: close the Flow window this run used
            ctx.browser.new_browser_cdp_session().send("Browser.close")
        except Exception:
            pass


# ------------------------------------------------------------------ visuals: ladder first, Flow last
def swap_pool(t, srow, ladder, meta, left_now, pool):
    """Grok Bot's review 2026-12-15: a batch picture the judge rejected for its own shot may be another batch
    shot's picture (ImageBot answered out of order) - it is tried for the batch's other rejected shots before it
    is thrown away. -> the shots still without a picture."""
    spare = {n: f for n, f in pool.items() if n in {x[0] for x in left_now}}
    still = []
    with vl.vision_session("imagebot swap"):
        for it in left_now:
            n, sc, _ = it
            placed = False
            for owner, f in list(spare.items()):
                if owner == n or not Path(f).is_file():
                    continue
                dest = t / srow[n]["asset"]
                shutil.copyfile(f, dest)
                vl.TRACE = ladder[n]["tried"]
                if vl.ai_check(sc, dest, f"imagebot (the picture made for shot {owner})"):
                    meta[srow[n]["asset"]] = {"prompt_hash": srow[n]["hash"], "source": "imagebot", "ts": now()}
                    spare.pop(owner)
                    placed = True
                    break
            if not placed:
                still.append(it)
    for f in pool.values():
        Path(f).unlink(missing_ok=True)
    return still


YT_LINK = re.compile(r"(?:https?://)?(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^\s#]*?&)?v=|shorts/|live/|embed/)|"
                     r"youtu\.be/)([A-Za-z0-9_-]{11})")


def _oembed(url):
    """YouTube's public oEmbed -> {"title", "author_name"} or {}; no key, nothing personal sent."""
    import urllib.parse
    import urllib.request
    try:
        q = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
        with urllib.request.urlopen(urllib.request.Request(q, headers={"User-Agent": "video-factory"}), timeout=4) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return {}


def source_video_credits(text, fetch=_oembed):
    """Grok Bot's ruling 2026-12-16 (Tariq's credit issue): a topic or script that links a YouTube video is BASED on
    it, so the description credits it: 'Based on "<title>" by <channel> - <link>'. One line per video, in order."""
    out = []
    for vid in dict.fromkeys(YT_LINK.findall(str(text or ""))):
        url = f"https://www.youtube.com/watch?v={vid}"
        o = fetch(url) or {}
        title, who = str(o.get("title") or "").strip(), str(o.get("author_name") or "").strip()
        out.append(f'Based on "{title}" by {who} - {url}' if title and who
                   else f'Based on "{title}" - {url}' if title else f"Based on this video - {url}")
    return out


def _qc_info(shot_of, rows, n):
    """(avoid, named people) of beat n, from the plan - for the video inspector."""
    s = next((r for r in rows if r["n"] == n), None)
    if not s:
        return "", []
    _, real = shot_of(s)
    return real.get("avoid", ""), [x for x in (real.get("people") or []) if str(x).strip()]


def video_qc_enforce(t, p, meta, ladder, job_id, shot_of, ai_batch, climbed, inspector=None):
    """Enforce mode only (owner via Grok Bot, 2026-12-16): Koda checks each beat's clip, one at a time, before the
    last nets; a REJECT drops the clip and the beat climbs the AI still rungs (it never waits or holds). No verdict
    = the beat keeps its clip. -> the set of beats checked here (the end-of-run pass skips them)."""
    c = cfg(t)
    if vqc.mode_of(c) != "enforce":
        return set()
    text, rows = _rows(t)
    items = [x for x in vqc.targets(rows, meta, t, lambda n: _qc_info(shot_of, rows, n),
                                     trail=lambda n: (ladder.get(n) or {}).get("tried") or [], clips_only=True) if x["check"]]
    if not items:
        return set()
    insp = inspector or vqc.Inspector(job_id, "enforce", c.get("video_qc_enforce_timeout_s", 180), log=log)
    log(f"video QC (enforce): {len(items)} clip(s), one at a time")
    rejected = []
    import koda_exchange as kx
    for i in range(0, len(items), kx.QC_BATCH_MAX):   # up to 4 clips per message (speed spec item 2)
        for rec in insp.check_batch(items[i:i + kx.QC_BATCH_MAX]):
            ladder.setdefault(rec["n"], {"tried": []})["tried"].append(vqc.trail_line(rec))
            if rec["verdict"] == "REJECT":
                rejected.append(rec["n"])
    vqc.save(t, insp.records)
    if rejected:
        for n in rejected:   # the clip and its last frame go; the beat is a still beat that climbs the AI rungs
            s = next(r for r in rows if r["n"] == n)
            meta.pop(s["asset"], None)
            still = f"scene_{n:02d}.jpg"
            meta.pop(still, None)
            (Path(t) / still).unlink(missing_ok=True)
            _set_video_tag(t, n, False)
        fg._save_meta(t, meta)
        text, rows = _rows(t)
        items = []
        for s in rows:
            if s["n"] in rejected:
                sc, real = shot_of(s)
                items.append((s["n"], sc, real))
                climbed.add(s["n"])
        log(f"video QC (enforce): {len(rejected)} clip(s) rejected -> the AI still rungs: {rejected}")
        ai_batch(items)
        fg._save_meta(t, meta)
    return {r["n"] for r in insp.records}


def imagebot_turns(shots, cap, used):
    """Which of these shots may ask ImageBot -> {shot: True/False}. The cap (imagebot_max) counts over the whole
    video: ai_batch runs once for the AI rungs and again for shots Flow did not deliver, and a shot is never counted
    twice (the caller adds 1 to `used` only for a shot it really sends)."""
    if cap is None:   # owner 2026-12-16: no count caps on pictures or clips (only Koda's image generation has one)
        return {n: True for n in shots}
    room = max(0, int(cap) - int(used))
    out = {}
    for n in shots:
        if n not in out:
            out[n] = room > 0
            room -= out[n]
    return out


def _have(meta, t, s):
    """The scene has its picture or clip for this prompt - real stock footage included (flow_generate's own check
    counts "stock" as a placeholder still; here stock footage is a real, checked clip)."""
    if fg._is_fresh(meta, t, s["asset"], s["hash"]):
        return True
    rec = meta.get(s["asset"]) or {}
    return (Path(t) / s["asset"]).is_file() and rec.get("source") == "stock" and rec.get("prompt_hash") == s["hash"]


def _stage(t, p, s, sc, meta):
    """A STAGE scene (stage_scene.py) for shot s, saved as its [VIDEO] clip. -> True when it was made."""
    n = s["n"]
    if not cfg(t).get("stage_on", True):
        return False
    secs = len(s["narration"].split()) * 60.0 / float(cfg(t)["words_per_minute"])
    out = t / f"scene_{n:02d}.mp4"
    log(f"[{n:02d}] STAGE: a 3D scene made in code ...")
    if not stg.scene_clip(sc.get("shot") or sc.get("visual") or s["prompt"], s["narration"], secs, out, t / "topic_tmp",
                          title=p.get("title", ""), ask=ask, samples=int(cfg(t).get("stage_samples", 24))):
        return False
    return _stage_take(t, s, out, meta)


def _stage_take(t, s, clip, meta):
    """A rendered STAGE clip becomes shot s's [VIDEO] clip."""
    n = s["n"]
    if s["mode"] != "video":
        _set_video_tag(t, n, True)
    _, rows_now = _rows(t)
    sv = next(r for r in rows_now if r["n"] == n)
    ok = fg._save_asset(t, meta, {"n": n, "mode": "video", "asset": sv["asset"], "hash": sv["hash"]}, Path(clip).read_bytes(), "stage")
    if ok:
        meta[sv["asset"]]["fit"] = stage_fit(t, s, clip)
    return ok


UNCHECKED = {"cloudflare-unchecked": "a stand-in no judge passed", "stage": "a 3D scene, not checked for fit",
             "card": "every picture rung failed - a plain lit card"}


def review_reason(rec):
    """A scene's meta record -> why its picture needs the owner's review, or None (review VF-R03).
    A STAGE clip is ALWAYS listed: it stands in for a shot written for another medium (a photoreal scene), and the
    owner's beat-QC spec (2026-12-15) says a substitution needs approval - "do not mark photoreal fidelity satisfied by
    a diagram". stage_fit's verdict only says how well it fits, so the review can start with the worst ones."""
    src = rec.get("source")
    if src not in UNCHECKED:
        return None
    fit = rec.get("fit") if src == "stage" else None
    if fit:
        if not fit.get("ok"):
            return f"a 3D scene in place of the shot; the judge did not pass it: {fit.get('why', '')}"[:220]
        if fit.get("weak"):
            return f"a 3D scene in place of the shot; a weak pass (names nothing of the line): {fit.get('why', '')}"[:220]
        return f"a 3D scene in place of the shot (medium changed); the judge found it related: {fit.get('why', '')}"[:220]
    return UNCHECKED[src]


def stage_fit(t, s, clip):
    """Grok Bot's review 2026-12-15: a STAGE scene was listed for review only as 'not checked for fit'. Its clip is now
    looked at like a stock clip (4-frame sheet, vision model + judge). The clip is KEPT either way - it is already the
    last good medium for this shot - but the verdict decides whether it still needs the owner's review.
    -> {"ok": bool, "why": str}"""
    sheet = Path(t) / "topic_tmp" / f"stage_fit_{s['n']:02d}.jpg"
    try:
        sheet.parent.mkdir(parents=True, exist_ok=True)
        if not vl.clip_sheet(clip, vl.clip_duration(clip), sheet):
            return {"ok": False, "why": "no frames could be read"}
        ok, why = vl.check(sheet, s["narration"], s.get("prompt", ""), clip=True, labels_ok=True,   # labels are by design
                           ai_made=True)
    except Exception as e:
        ok, why = False, f"check failed ({type(e).__name__}: {str(e)[:80]})"
    vl.log(f"    stage fit: {why}")
    fit = {"ok": bool(ok), "why": str(why)[:200]}
    if ok and not _shares_a_noun(s.get("narration", "") + " " + s.get("prompt", ""), why):
        fit["weak"] = True   # Grok Bot's review: a pass that names nothing of the beat may be the judge being lenient
    return fit


_STOP = set("""about after again against also among another around because been before being between both cannot could
during each every first from further have having here into itself just like made make many more most much must only other
over same shot should shows since some such than that their them then there these they this those through under until very
were what when where which while with would your scene video picture image frames frame clip""".split())


def _shares_a_noun(beat, seen):
    """Does the judge's description name at least one content word (5+ letters) of the beat?"""
    words = lambda x: {w for w in re.findall(r"[a-z]{5,}", x.lower()) if w not in _STOP}
    a, b = words(beat), words(seen)
    return bool(a & b) or any(x[:5] == y[:5] for x in a for y in b)


def _stage_ahead(t, p, flow_rows, meta):
    """owner 2026-12-14 ("if flow fails to deliver, do local render ... with .js like stage or three.js. don't pend"):
    while Flow works, a background thread draws a STAGE clip (three.js, stage_scene) for each shot sent to Flow, into
    topic_tmp/stage_ahead. A shot Flow delivers first is skipped. -> the state for _stage_ahead_take."""
    st = {"dir": Path(t) / "topic_tmp" / "stage_ahead", "made": {}, "th": None}
    if not cfg(t).get("stage_on", True) or not flow_rows:
        return st
    st["dir"].mkdir(parents=True, exist_ok=True)
    rows = [s for s in flow_rows if s["mode"] != "explainer"]

    def run():
        for s in rows:
            if _have(meta, t, s):
                continue
            sc = dict(p["scenes"][s["n"] - 1]) if s["n"] - 1 < len(p["scenes"]) else {}
            secs = len(s["narration"].split()) * 60.0 / float(cfg(t)["words_per_minute"])
            out = st["dir"] / f"scene_{s['n']:02d}.mp4"
            try:
                if stg.scene_clip(sc.get("shot") or sc.get("visual") or s["prompt"], s["narration"], secs, out,
                                  Path(t) / "topic_tmp", title=p.get("title", ""), ask=ask,
                                  samples=int(cfg(t).get("stage_samples", 24))):
                    st["made"][s["n"]] = out
                    log(f"[{s['n']:02d}] STAGE clip drawn while Flow works (stand-in if Flow does not deliver)")
            except Exception as e:
                log(f"[{s['n']:02d}] STAGE ahead failed: {str(e)[:100]}")
    st["th"] = threading.Thread(target=run, name="stage-ahead", daemon=True)
    st["th"].start()
    log(f"STAGE: drawing {len(rows)} local stand-in clip(s) beside Flow")
    return st


def _stage_ahead_take(t, st, meta):
    """After Flow: every shot it did not deliver takes its STAGE clip (the thread finishes only the ones still needed)."""
    if not st.get("th"):
        return
    text, rows = _rows(t)
    need = {s["n"] for s in rows if not _have(meta, t, s)}
    if need - set(st["made"]):
        st["th"].join()   # what it still draws is exactly the stand-ins this video needs
    used = 0
    for n, clip in sorted(st["made"].items()):
        text, rows = _rows(t)
        s = next((r for r in rows if r["n"] == n), None)
        if s and not _have(meta, t, s) and Path(clip).is_file() and _stage_take(t, s, clip, meta):
            used += 1
            log(f"[{n:02d}] Flow did not deliver - its local STAGE clip is used")
    fg._save_meta(t, meta)
    if st["made"]:
        log(f"STAGE: {used} of {len(st['made'])} stand-in clip(s) used")


def _card_still(out, n):
    """The very last net for an empty shot: a lit, never-black gradient frame (cards.py), so the run always finishes."""
    import cards
    cards._lift(cards._lit_gradient(seed=n)).convert("RGB").save(out, "JPEG", quality=90)


def _stylized(t, s, sc, real, meta):
    """The court-artist / stylized fallback (visual_ladder.stylized_still) for shot s. -> True when it passed."""
    if not cfg(t).get("stylized_on", True):
        return False
    scene = dict(sc, people=real.get("people"), avoid=real.get("avoid", ""))
    log(f"[{s['n']:02d}] stylized picture (sketch / woodcut / illustration) ...")
    if vl.stylized_still(scene, t / s["asset"], cfg(t).get("cloudflare_account_id")):
        meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "stylized", "ts": now()}
        vl.TRACE.append("stylized: sketch / woodcut / illustration")
        return True
    return False


def _early_tts(t):
    """Owner 2026-12-14 ("do not pend if something holds you"): the voice-over needs no picture and no GPU, so it is
    voiced now, beside the picture search. tts.py records the lines it voiced, and the build's own TTS step then keeps
    this mp3 instead of voicing it again. -> the thread, or None when there is nothing to voice."""
    script, mp3 = t / "narration_script.txt", t / "narration.mp3"
    if not script.is_file():
        return None
    import tts
    if tts.up_to_date(script.read_text(encoding="utf-8").splitlines(), str(mp3)):
        return None   # voiced from exactly these lines with the same voice (review VF-006: text AND voice, not file times)

    def run():
        t0 = time.time()
        try:
            r = subprocess.run([sys.executable, str(Path(__file__).with_name("tts.py")), str(script), str(mp3)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
            if r.returncode == 0:
                log(f"narration: voiced beside the pictures in {time.time() - t0:.0f} s")
            else:
                log("narration: the early voice-over failed (" + " ".join((r.stdout + r.stderr).split()[-20:])[:200]
                    + ") - the build voices it")
        except Exception as e:
            log(f"narration: the early voice-over failed ({str(e)[:120]}) - the build voices it")

    th = threading.Thread(target=run, name="early-tts")   # not a daemon: the run waits for it before it ends
    th.start()
    log("narration: voicing it now, beside the picture search (no GPU needed)")
    return th


def _ahead(t, p, empty, used, daily, acct, busy, koda_asked=False):
    """Owner 2026-12-14: never stand in a queue when other work can go on. `empty` = (n, sc, real) of the shots whose
    search found NO candidate at all - they will surely need Koda or the AI rungs, so those start now, while the
    pictures of the other shots are checked (or while the GPU is someone else's):
      - named people: Koda is asked at once (its answers take minutes);
      - the rest: a Cloudflare still is made ahead (and a Bing still too while the GPU is busy - there is time).
    Pictures made ahead are still checked like any other, in their turn. -> {"thread", "dir", "trail", "koda"}."""
    out = {"thread": None, "dir": t / "topic_tmp" / "premade", "trail": {}, "koda": None, "closed": False}
    if not empty:
        return out
    c = cfg(t)
    koda_on = not p.get("legal") and int(c.get("koda_wait_min", 8)) > 0 and not koda_asked   # asked at the plan step
    people = [x for x in empty if x[2].get("people") and not (x[1].get("mode") == "video" and used < daily)]
    if koda_on and people:
        import koda_exchange as kx
        needs = [{"n": n, "query": real.get("photo") or (vl.queries_of(real) or [""])[0],
                  "shot": real.get("visual", ""), "person": real["people"][0]} for n, _, real in people]
        b = kx.send(time.strftime("%Y%m%d_%H%M%S"), needs, t / "topic_tmp" / "koda")
        if b:
            out["koda"] = b
            log(f"Koda: asked now for {len(b['requests'])} named-people shot(s) no search could fill")
    items = [(n, sc) for n, sc, real in empty if not real.get("people") and not (sc.get("mode") == "video" and used < daily)]
    if not items or p.get("legal"):
        return out
    d = out["dir"]
    d.mkdir(parents=True, exist_ok=True)

    def one(it):
        n, sc = it
        buf = out["trail"].setdefault(n, [])
        vl._TL.buf = buf
        part = d / f"scene_{n:02d}_cf.part.jpg"   # staged; only a whole picture gets its final name (VF-003)
        try:
            if vl.cloud_make(sc, part, acct) and not out["closed"]:
                os.replace(part, d / f"scene_{n:02d}_cf.jpg")
                return True
            return False
        except Exception as e:
            vl.log(f"    cloudflare (made ahead): {str(e)[:100]}")
            return False
        finally:
            vl._TL.buf = None

    def run():
        if acct and not vl.CF_EXHAUSTED:
            vl._parallel(one, items, workers=4, budget=600)
        if busy and not vl.BING_OFF:
            for n, sc in items:
                if out["closed"]:   # the run stopped waiting for these: leave Bing's browser to it
                    break
                vl._TL.buf = out["trail"].setdefault(n, [])
                part = d / f"scene_{n:02d}_bing.part.jpg"
                try:
                    if vl.bing_make(sc, part) and not out["closed"]:
                        os.replace(part, d / f"scene_{n:02d}_bing.jpg")
                finally:
                    vl._TL.buf = None
        made = sum(1 for _ in d.glob("scene_*.jpg"))
        log(f"AI stills made ahead: {made} for {len(items)} shot(s) with no search result")

    log(f"AI stills: making them ahead for {len(items)} shot(s) no search could fill"
        + (" (Cloudflare and Bing - the GPU is busy)" if busy else " (Cloudflare)"))
    out["thread"] = threading.Thread(target=run, name="ai-ahead", daemon=True)
    out["thread"].start()
    return out


# Grok Bot's speed spec 2026-12-16, item 1: every rung call is timed and booked to its beat (job_timing.py)
TIMING = {"rec": None, "ladder": None}


def _beat_now():
    """The beat whose ladder trail is current (visual_ladder.TRACE), or None (a batch / a prefetch thread)."""
    tr = vl.TRACE
    for n, v in list((TIMING["ladder"] or {}).items()):
        if (v or {}).get("tried") is tr:
            return n
    return None


def _phase(name):
    r = TIMING["rec"]
    return r.phase(name) if r else contextlib.nullcontext()


TIMED = [("person_photo", "person photo", bool), ("real_photo", "real photo", bool), ("stock_video", "stock video", bool),
         ("cloudflare_still", "cloudflare", lambda r: True), ("bing_make", "bing", bool), ("grok_make", "grok", bool),
         ("imagebot_make", "imagebot", bool), ("imagebot_batch_make", "imagebot batch", lambda r: any((r or {}).values())),
         ("stylized_still", "stylized", bool), ("check", "judge", lambda r: bool(r and r[0])),
         ("prefetch", "prefetch", bool)]


def cmd_visuals(target):
    """The pictures stage, timed: job_timing's report (timing_report.md) is written when it ends, also on a crash."""
    t = Path(target)
    rec = jt.Recorder(t, _beat_now, job=jt.load(t).get("job"))
    vl.reset_judge()   # speed spec item 3: one judgement per candidate per job
    vl.reset_spin()    # speed spec item 5: rungs switched off last job are back on
    import koda_exchange as _kx
    _kx.reset_job()    # speed spec item 6: a kind of Koda ask switched off last job is back on
    TIMING.update(rec=rec, ladder=None, passes={}, koda_rid={})
    for name, label, hit in TIMED:
        rec.wrap(vl, name, label, hit)
    import interlock
    interlock.ON_WAIT.append(rec.add_wait)
    me = sys.modules[__name__]
    for name, label in (("_stage", "stage"), ("run_flow", "flow"), ("reuse_last_project", "flow reuse")):
        rec.wrap(me, name, label, bool)
    try:
        _visuals(target)
    finally:
        rec.unwrap()
        if rec.add_wait in interlock.ON_WAIT:
            interlock.ON_WAIT.remove(rec.add_wait)
        if TIMING.get("koda_rid"):   # the job ended or failed: every request still open is cancelled (Grok's #53 review)
            try:
                import koda_exchange as _k2
                _k2.cancel(list(TIMING["koda_rid"].values()), "the job ended")
                TIMING["koda_rid"].clear()
            except Exception:
                pass
        try:
            lad = TIMING["ladder"]
            if lad is None:
                lad = json.loads((t / "ladder.json").read_text(encoding="utf-8")) if (t / "ladder.json").is_file() else {}
            d = rec.save(lad, judge=vl.judge_stats(), passes=TIMING.get("passes"),
                         trips=list(vl.SPIN["trips"]) + [{"rung": f"koda {k}", "why": w} for k, w in _kx.OFF.items()])
            rungs, _, slow = jt.summarize(d)
            log(f"timing: pictures {d['visuals_s'] / 60:.1f} min; " + ", ".join(
                f"{k} {v['tries']}x/{v['total_s']:.0f}s" for k, v in sorted(rungs.items(), key=lambda x: -x[1]["total_s"])[:6])
                + (f"; {len(slow)} beat(s) over {jt.SLOW_BEAT_S} s" if slow else "") + " (timing_report.md)")
        except Exception as e:   # the report never stops a job
            log(f"timing: report not written ({type(e).__name__}: {str(e)[:100]})")
        TIMING.update(rec=None, ladder=None)


def _visuals(target):
    t = Path(target)
    p = json.loads((t / "topic_plan.json").read_text(encoding="utf-8"))
    acct = cfg(t).get("cloudflare_account_id")
    text, rows = _rows(t)
    meta = fg._load_meta(t)
    credits, flow_n = [], []
    ai_climbed = set()   # shots that already went down the AI still rungs before Flow (ai_batch)
    tmp = t / "topic_tmp"
    tmp.mkdir(exist_ok=True)
    used, daily = veo_today(t)
    vl.HD_LATER = True   # a stock winner's HD file is fetched after the checks, with no GPU held (VF-002)
    log(f"visuals: {len(rows)} scenes; Veo today {used} of {daily}")
    _early_tts(t)   # owner 2026-12-14: the voice-over needs no GPU and no picture - it runs beside everything below
    pending = []  # scenes no real picture fitted: Koda, then the AI rungs
    ladder = {}   # per beat: what each rung tried and which one fired (the review page shows it above the scrubber)
    TIMING["ladder"] = ladder
    # the judge holds pictures to the story's own era; no source is used twice (pictures kept from an earlier run count)
    vl.ERA = vl.story_era(" ".join([str(p.get("topic") or ""), str(p.get("title") or ""), str(p.get("brief") or "")]
                                   + [str(r["narration"]) for r in rows]))
    vl.USED = set()
    for s in rows:
        if _have(meta, t, s):
            rec = meta.get(s["asset"]) or {}
            for c in (rec, rec.get("open") or {}):
                vl.claim(c)
    if vl.ERA:
        log(f"visuals: pictures must look like {vl.ERA}")
    own = {}   # the owner's own clips (own_clips.py): the shots they cover take them before any search
    if p.get("own_clips") and Path(p["own_clips"]).is_dir():
        shots = []
        for s in rows:
            if s["mode"] == "explainer" or _refs_of(p, s["n"] - 1):
                continue
            sc = p["scenes"][s["n"] - 1] if s["n"] - 1 < len(p["scenes"]) else {}
            shots.append({"n": s["n"], "narration": s["narration"], "visual": sc.get("shot") or s["prompt"]})
        try:
            own = oc.match(p["own_clips"], shots, ask, int(cfg(t)["words_per_minute"]))
        except Exception as e:
            log(f"own clips: could not be matched ({str(e)[:140]}) - the usual sources fill every shot")
    def shot_of(s):
        i = s["n"] - 1
        sc = dict(p["scenes"][i]) if i < len(p["scenes"]) else {}
        sc.update(narration=s["narration"], visual=s["prompt"])
        return sc, (dict(sc, visual=sc["shot"]) if sc.get("shot") else sc)   # stock and real photos: the shot as written

    # Grok Bot's #52 review: Koda was asked at the plan step; her answers are collected from now on (pass 3 takes them)
    koda = {"got": {}, "stop": threading.Event(), "ths": [], "asked": [], "done": set(), "rid": {}}
    TIMING["koda_rid"] = koda["rid"]   # the job's open Koda requests: cancelled at its end, also on a crash

    def koda_cancel(beats, why):
        """Cancel the Koda requests of `beats` (None: every one still unanswered) - Grok Bot's #53 review."""
        import koda_exchange as kx
        ns = list(koda["rid"]) if beats is None else [n for n in beats if n in koda["rid"]]
        rids = [koda["rid"].pop(n) for n in ns]
        kx.cancel([r for n, r in zip(ns, rids) if n not in koda["got"]], why)   # an answered one needs no cancel

    def koda_collect(batch, t_sent):
        import koda_exchange as kx
        th = threading.Thread(target=kx.collect, name="koda-collect", daemon=True,
                              args=(batch, max(60, int(int(cfg(t).get("koda_wait_min", 8)) * 60 - (time.time() - t_sent)))),
                              kwargs={"got": koda["got"], "stop": koda["stop"]})
        th.start()
        koda["ths"].append(th)
        have_n = {x[0] for x in koda["asked"]}
        by_n = {r["n"]: r for r in rows}
        koda["asked"] += [(int(k), *shot_of(by_n[int(k)])) for k in batch["requests"] if int(k) in by_n and int(k) not in have_n]
        for k, e in batch["requests"].items():
            if e.get("request_id"):
                koda["rid"][int(k)] = e["request_id"]

    early_b = None if p.get("legal") else koda_early(t, jt.load(t).get("job"))
    if early_b:
        koda_collect(early_b, early_b.get("at", time.time()))
        log(f"Koda: {len(early_b['requests'])} plan-step ask(s) out since {time.time() - early_b.get('at', time.time()):.0f} s - collecting")

    # owner, 2026-12-13: "collect all the assets which did not require GPU first". Every shot that will search is
    # searched, ranked and downloaded now (stock previews, CC photos, named people's photos) - in parallel, no GPU -
    # and only then are they all looked at, in one GPU session with the vision model kept loaded.
    empty = []
    if not p.get("legal"):
        todo_rows = [s for s in rows if s["mode"] != "explainer" and not _have(meta, t, s)
                     and s["n"] not in own and not _refs_of(p, s["n"] - 1)]
        todo = [shot_of(s)[1] for s in todo_rows]
        if todo:
            t0 = time.time()
            log(f"pictures: fetching candidates for {len(todo)} shot(s) first (searches + downloads, no GPU) ...")
            with _phase("candidate fetch"):
                found = vl._parallel(lambda r: vl.prefetch(r, tmp / "pre"), todo, workers=3, budget=1800)
            log(f"pictures: {sum(x or 0 for x in found)} candidate(s) ready in {time.time() - t0:.0f} s - now checking them")
            empty = [(s["n"], dict(shot_of(s)[0], mode=s["mode"]), shot_of(s)[1]) for s, f in zip(todo_rows, found) if f == 0]
    # owner 2026-12-14 ("do not pend if something holds you; decide the quickest path"): if the GPU is someone
    # else's, everything that needs no GPU goes first - the voice-over (above), Koda, the AI stills made ahead - and
    # only the picture checks wait for it. The STAGE rung draws on the CPU instead (stage_scene).
    import interlock
    busy = None if p.get("legal") else interlock.gpu_busy()
    if busy:
        log(f"GPU busy: {interlock.describe(busy)} - the work that needs no GPU goes on; the picture checks run when it is free")
    ahead = _ahead(t, p, empty, used, daily, acct, bool(busy), koda_asked=bool(early_b))
    # Grok Bot, trial 2: while someone else holds the GPU, pass 1 judges only each beat's best PASS1_TOP_BUSY candidates
    # (the ranking made with no GPU); the rest wait for pass 2 - an order to judge in, never a pass
    vl.PASS1_TOP[0] = PASS1_TOP_BUSY if busy else None
    if busy:
        log(f"pass 1: the GPU is held - each beat's best {PASS1_TOP_BUSY} candidate(s) are judged first, the rest in pass 2")
    new_gpu = lambda: vl.vision_session("picture checks") if not p.get("legal") else contextlib.nullcontext()
    gpu = new_gpu()
    gpu.__enter__()
    # review VF-002 (2026-12-14): the shots that need no look go first (already made, the owner's clips, recurring
    # characters for Flow), explainers (they take the GPU themselves) last - so a busy GPU holds up only the checks.
    # The session takes the GPU lazily, at its first real look (visual_ladder.vision_session).
    def no_look(s):
        return _have(meta, t, s) or s["n"] in own or bool(_refs_of(p, s["n"] - 1))
    walk = sorted(rows, key=lambda s: 0 if no_look(s) else 2 if s["mode"] == "explainer" else 1)
    passes = TIMING["passes"] = {}   # beat -> the pass it locked in (the timing report's pass column)
    spent = {}   # beat -> seconds of its OWN work in passes 1-3 (BEAT_BUDGET_S)
    open1 = []   # the beats pass 1 left open

    def koda_use(got, only=None):
        """Judge Koda's deliveries in `got` (only the beats in `only`, when given) and put a fitting one in place."""
        import koda_exchange as kx
        with vl.vision_session("Koda clips"):
            for n, sc, real in koda["asked"]:
                if n not in got or (only is not None and n not in only) or n in koda["done"]:
                    continue
                koda["done"].add(n)   # one judgement per delivery: pass 3 and the late take never both judge it
                path, res = got[n]
                kind = res.get("kind") or "video"   # video / still / made (speed spec item 6; made = AI-made)
                fr = tmp / "koda_check.jpg"
                person = (real.get("people") or [""])[0]
                vl.TRACE = ladder[n]["tried"]
                if kind == "made" and person:
                    ok, why = False, "a made image never stands in for a named person"
                elif kind != "video":
                    ok, why = vl.check(path, sc["narration"], real.get("visual", ""), person=person,
                                       avoid=real.get("avoid", ""), ai_made=kind == "made")
                elif person:
                    ok, why = (vl._frame(path, 1.5, fr) and vl.check(fr, sc["narration"], real.get("visual", ""), person=person, avoid=real.get("avoid", ""))) or (False, "no frame")
                else:
                    dur = vl.clip_duration(path)
                    ok, why = (vl.clip_sheet(path, dur, fr) and vl.check(fr, sc["narration"], real.get("visual", ""), avoid=real.get("avoid", ""), clip=True)) or (False, "no frame")
                log(f"[{n:02d}] Koda's {'clip' if kind == 'video' else 'made image' if kind == 'made' else 'still'}: {why}")
                if not ok:
                    continue
                text = _set_video_tag(t, n, kind == "video")
                text, rows_now = _rows(t)
                sv = next(r for r in rows_now if r["n"] == n)
                if not fg._save_asset(t, meta, {"n": n, "mode": sv["mode"], "asset": sv["asset"], "hash": sv["hash"]},
                                      Path(path).read_bytes(), "koda made" if kind == "made" else "stock"):
                    continue
                meta[sv["asset"]]["credit"] = kx.credit(res, kind)
                meta[sv["asset"]]["via"] = "koda"
                meta[sv["asset"]]["origin"] = "made" if kind == "made" else "found"
                credits.append(kx.credit(res, kind))
                log(f"[{n:02d}] Koda's {kind} " + ("locks the beat" if n not in passes else "replaces the AI picture"))
        fg._save_meta(t, meta)

    def real_rungs(s, n, sc, real, ready):
        """The free real-picture rungs for one beat, cheapest first -> "locked" / "flow" / "open". ready (pass 1): only
        candidates already on disk are judged - nothing is searched or downloaded (visual_ladder.READY_ONLY)."""
        log(f"[{n:02d}] {s['narration'][:70]}..." + (" (pass 1: ready on disk only)" if ready else " (pass 2)"))
        if real.get("people") and not p.get("legal"):   # a real, named person: a free photo of THEM first (owner, 2026-12-12)
            cand = t / f"scene_{n:02d}_person.jpg"
            c = vl.person_photo(real, cand)
            if c and cand.is_file():
                if s["mode"] == "video":
                    text = _set_video_tag(t, n, False)
                    text, rows_now = _rows(t)
                    s = next(r for r in rows_now if r["n"] == n)
                os.replace(cand, t / s["asset"])
                meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "person photo", "ts": now(), "credit": c["credit"]}
                credits.append(c["credit"])
                return "locked"
        photo_tried = False
        if p.get("legal"):   # owner 2026-12-07 eve: in Legal Mode the archives (NASA etc. above, then Openverse / Wikimedia
            photo_tried = True   # CC and public-domain photos) always go before stock; with Legal Mode off stock stays first
            cand = t / f"scene_{n:02d}_archive_photo.jpg"
            c = vl.real_photo(real, cand, ask)
            if c and cand.is_file():
                if s["mode"] == "video":
                    text = _set_video_tag(t, n, False)
                    text, rows_now = _rows(t)
                    s = next(r for r in rows_now if r["n"] == n)
                os.replace(cand, t / s["asset"])
                meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "photo", "ts": now(), "credit": c["credit"]}
                credits.append(c["credit"])
                return "locked"
            if cand.is_file(): cand.unlink()
        c = None
        if not cfg(t).get("own_stock_search", False):
            # Tariq 2026-12-21: ALL stock requests go to Koda (asked at the plan step); the stock rung takes her delivery,
            # never a keyword search of our own (its picks rarely matched the narration). Rung order unchanged.
            if n in koda["got"] and n not in koda["done"]:
                koda_use(koda["got"], {n})
                if _have(meta, t, next(r for r in _rows(t)[1] if r["n"] == n)):
                    return "locked"
            ladder.setdefault(n, {"tried": []})["tried"].append("stock: Koda only - " + (
                "her clip did not fit" if n in koda["done"] else "no Koda clip yet"))
        else:
            c = vl.stock_video(real, t / f"scene_{n:02d}.mp4", ask, tmp)
        if c:
            if s["mode"] != "video":
                text = _set_video_tag(t, n, True)
            text, rows_now = _rows(t)
            sv = next(r for r in rows_now if r["n"] == n)
            data = (t / f"scene_{n:02d}.mp4").read_bytes()
            fg._save_asset(t, meta, {"n": n, "mode": "video", "asset": sv["asset"], "hash": sv["hash"]}, data, "stock")
            meta[sv["asset"]]["credit"] = c["credit"]   # kept with the scene: a later rebuild still credits it
            credits.append(c["credit"])
            return "locked"
        if ready and s["mode"] == "video":
            return "open"   # pass 1: a clip scene's Veo / still decision waits for pass 2's full stock search
        if s["mode"] == "video" and used < daily:
            log(f"[{n:02d}] no stock footage -> Veo clip in Flow")
            flow_n.append(n)
            return "flow"
        if s["mode"] == "video":
            text = _set_video_tag(t, n, False)
            text, rows_now = _rows(t)
            s = next(r for r in rows_now if r["n"] == n)
        c = None if photo_tried else vl.real_photo(real, t / s["asset"], ask)
        if c:
            meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "photo", "ts": now(), "credit": c["credit"]}
            credits.append(c["credit"])
            return "locked"
        return "open"

    try:
        for s in walk:
            n, i = s["n"], s["n"] - 1
            vl.TRACE = []                 # a fresh list per beat; visual_ladder.log appends to the current one
            ladder[n] = {"tried": vl.TRACE}
            sc, real = shot_of(s)
            vl.replay(real)
            if s["mode"] == "explainer":   # [STYLE:<name>]: a 3D explainer made in code - no picture search, no Flow
                import explainer as ex
                if ex.have(t, meta, s):
                    log(f"[{n:02d}] already has its {s.get('style')} explainer")
                    continue
                gpu.__exit__(None, None, None)   # the explainer render takes the GPU lock itself
                try:
                    ex.prepare(t, s, p.get("title", ""), meta, log=log)   # the beat's "fired" source shows as "explainer"
                    fg._save_meta(t, meta)
                    continue
                except Exception as e:
                    log(f"[{n:02d}] explainer failed ({str(e)[:140]}) - the scene gets a photo instead")
                    text = _drop_style_tag(t, n)
                    text, rows_now = _rows(t)
                    s = next(r for r in rows_now if r["n"] == n)
                finally:
                    gpu = new_gpu()
                    gpu.__enter__()
            if _have(meta, t, s):
                log(f"[{n:02d}] already has its picture ({(meta.get(s['asset']) or {}).get('source')})")
                continue
            if n in own:   # the owner's own footage
                o = own[n]
                try:
                    oc.cut(o["file"], o["start"], o["len"], t / f"scene_{n:02d}.mp4")
                    if s["mode"] != "video":
                        text = _set_video_tag(t, n, True)
                    text, rows_now = _rows(t)
                    sv = next(r for r in rows_now if r["n"] == n)
                    data = (t / f"scene_{n:02d}.mp4").read_bytes()
                    if fg._save_asset(t, meta, {"n": n, "mode": "video", "asset": sv["asset"], "hash": sv["hash"]}, data, "own clip"):
                        meta[sv["asset"]]["clip"] = {"clip": o["clip"], "start": o["start"], "len": o["len"]}
                        vl.TRACE.append(f"own clip {o['clip']}: {o['start']:.1f}-{o['start'] + o['len']:.1f} s")
                        continue
                except Exception as e:
                    log(f"[{n:02d}] your clip {o['clip']} could not be cut ({str(e)[:120]}) - the usual sources instead")
            if p.get("legal") and lm.take(t, n, dict(s, shot=real.get("visual")), meta, fg._save_asset, _set_video_tag, lambda t_: _rows(t_)[1]):
                continue   # a licence-checked public-domain / CC archive clip or photo
            if _refs_of(p, i):
                log(f"[{n:02d}] recurring character/place -> Flow")
                flow_n.append(n)
                continue
            t_beat, w0 = time.time(), interlock.WAITED[0]
            vl.READY_ONLY[0] = True
            try:
                r = real_rungs(s, n, sc, real, True)
            finally:
                vl.READY_ONLY[0] = False   # the beat's OWN time: a wait for someone else's GPU is not counted
                spent[n] = spent.get(n, 0.0) + time.time() - t_beat - (interlock.WAITED[0] - w0)
            if r == "open":
                open1.append((n, sc, real))
        rows_now = _rows(t)[1]
        koda_cancel(real_locks(mark_passes(rows_now, lambda r: _have(meta, t, r), passes, 1, ladder,
                                           lambda n: last_reject(ladder[n]["tried"])), rows_now, meta),
                    "the beat locked in pass 1")
        log(f"pass 1 (ready sweep): {len(passes)} beat(s) locked, {len(open1)} open")
        for n, sc, real in open1:   # pass 2: the same rungs, now searching and downloading more, cheapest first
            if spent.get(n, 0.0) >= BEAT_BUDGET_S:
                log(f"[{n:02d}] over its {BEAT_BUDGET_S} s budget ({spent[n]:.0f} s) - straight to pass 4")
                ladder[n]["tried"].append(f"budget: {spent[n]:.0f} s spent in passes 1-2 - pass 4 next")
                pending.append((n, sc, real))
                continue
            s = next(r for r in _rows(t)[1] if r["n"] == n)
            vl.TRACE = ladder[n]["tried"]
            t_beat, w0 = time.time(), interlock.WAITED[0]
            try:
                r = real_rungs(s, n, sc, real, False)
            finally:
                spent[n] = spent.get(n, 0.0) + time.time() - t_beat - (interlock.WAITED[0] - w0)
            if r == "open":
                pending.append((n, sc, real))   # no real picture yet: Koda is asked, then FLUX, pass 3, pass 4
    finally:
        gpu.__exit__(None, None, None)   # unloads the model and frees the GPU, also on an error (VF-R02)
    hd_th = threading.Thread(target=vl.hd_fetch, name="hd-fetch", daemon=True)   # stock winners' HD files, no GPU
    hd_th.start()
    vl.clear_prefetch()   # a prefetch finishing late is dropped, not stored (VF-003)
    shutil.rmtree(tmp / "pre", ignore_errors=True)
    fg._save_meta(t, meta)

    ib_used = [0]   # ImageBot pictures asked for in this video (imagebot_max)

    def ai_batch(items, steps=AI_STEPS, to_flow=True, med=None, src=None):
        """The AI rungs for several scenes in the order `steps` (speed spec item 4: pass 2 runs Cloudflare alone, pass 4
        the rest in measured order), each step with a hard deadline; what is left goes to Flow (to_flow) -> what is left.
        Owner, 2026-12-13 ("collect all the assets which did not require GPU first"): every scene's picture is MADE
        first (Cloudflare in parallel, Bing one after another - no GPU), then they are all checked in one GPU session."""
        if not items:
            return []
        srow = {r["n"]: r for r in _rows(t)[1]}
        left = list(items)
        th = ahead["thread"]
        if th and th.is_alive():
            log("AI stills: waiting for the ones made ahead ...")
            th.join(900)
            ahead["closed"] = th.is_alive()   # still busy: nothing it makes from now on is used (VF-003)

        def premade(n, kind):
            """A still made ahead for shot n (once) -> True when it was put in place."""
            f = ahead["dir"] / f"scene_{n:02d}_{kind}.jpg"
            if not f.is_file():
                return False
            ladder[n]["tried"].extend(ahead["trail"].pop(n, []))
            ladder[n]["tried"].append(f"{'cloudflare' if kind == 'cf' else 'bing creator'}: made ahead, while other work ran")
            os.replace(f, t / srow[n]["asset"])
            return True

        stage = tmp / "ai_stage"
        stage.mkdir(exist_ok=True)

        def cf_make(it, k=1):
            """One Cloudflare still on its OWN staging path -> that path, or None. A task slower than the budget may
            still finish later; its file is never promoted, so it cannot replace a picture already checked (VF-003)."""
            n = it[0]
            if k == 0 and premade(n, "cf"):
                return t / srow[n]["asset"]
            vl._TL.buf = ladder[n]["tried"]
            part = stage / f"scene_{n:02d}_try{k}_{os.urandom(4).hex()}.jpg"
            try:
                return part if vl.cloud_make(it[1], part, acct) else None
            except Exception as e:
                vl.log(f"    cloudflare: {str(e)[:100]}")
                return None
            finally:
                vl._TL.buf = None

        def promote(it, path):
            """The coordinator alone puts a staged picture in place -> True when it did."""
            if not path:
                return False
            dest = t / srow[it[0]]["asset"]
            if Path(path) != dest:
                os.replace(path, dest)
            return True

        def check_all(made, label, source):
            nxt = []
            if any(made):
                with vl.vision_session("AI stills"):
                    for it, ok in zip(left, made):
                        n, sc, _ = it
                        vl.TRACE = ladder[n]["tried"]
                        if ok and vl.ai_check(sc, t / srow[n]["asset"], label):
                            meta[srow[n]["asset"]] = {"prompt_hash": srow[n]["hash"], "source": source, "ts": now()}
                        else:
                            nxt.append(it)
                return nxt
            return list(left)

        def skipped(rung, why):
            """Grok Bot's review 2026-12-15: a rung that is off is written into each shot's trail too, so ladder.json
            shows the whole order (a rung that runs logs its own attempt)."""
            if why:
                for n, _, _ in left:
                    ladder[n]["tried"].append(f"{rung}: skipped - {why}")

        if med is None:   # every batch has a hard deadline, scaled to its work (open beats x median x 1.5)
            src = {}
            med = pass4_order(t, (TIMING.get("rec").calls if TIMING.get("rec") else ()), job=jt.load(t).get("job"), sources=src)[1]

        def step_s(step, n_open):
            d = step_deadline(step, n_open, med)
            log(f"AI step {step}: deadline {d:.0f} s ({n_open} beat(s) x {med.get(step)} s median ({(src or {}).get(step, 'default')}) x 1.5)")
            return d

        def do_step(step, items, dl):
            nonlocal left
            left = items
            if step == "cloudflare":
                if left and vl.CF_EXHAUSTED:
                    skipped("cloudflare", "today's free allowance is used up")
                for k in range(1):   # speed spec item 5: no second call with the same prompt (it was two tries)
                    if not left or vl.CF_EXHAUSTED or vl.spin_off("cloudflare"):
                        break
                    log(f"AI stills: Cloudflare try {k + 1} for {len(left)} scene(s) ...")
                    res = vl._parallel(lambda it, k=k: cf_make(it, k), left, workers=4, budget=max(30, min(300, dl - time.time())))
                    left = check_all([promote(it, r) for it, r in zip(left, res)], f"cloudflare (try {k + 1})", "cloudflare")

            elif step == "bing":
                if left and vl.BING_OFF:
                    skipped("bing creator", f"off for this run ({str(vl.BING_OFF)[:100]})")
                if left and not vl.BING_OFF:   # Bing Image Creator (owner, 2026-12-12): one browser, one picture at a time
                    log(f"AI stills: Bing Image Creator for {len(left)} scene(s) ...")
                    if th and th.is_alive():
                        th.join()   # it stops after its current picture (closed): one browser, one picture at a time
                    made = []
                    for n, sc, _ in left:
                        vl.TRACE = ladder[n]["tried"]
                        made.append(False if time.time() > dl else (premade(n, "bing") or vl.bing_make(sc, t / srow[n]["asset"])))
                    left = check_all(made, "bing creator", "bing")

            elif step == "grok":
                if left and (not cfg(t).get("grok_on", True) or vl.GROK_OFF):
                    skipped("grok", "turned off in the settings (grok_on)" if not cfg(t).get("grok_on", True)
                            else f"off for this run ({str(vl.GROK_OFF)[:100]})")
                if left and cfg(t).get("grok_on", True) and not vl.GROK_OFF:   # Grok (owner 2026-12-14): its own signed-in
                    log(f"AI stills: Grok for {len(left)} scene(s) ...")   # profile, one picture at a time (~50 s each)
                    made = []
                    for n, sc, _ in left:
                        vl.TRACE = ladder[n]["tried"]
                        part = stage / f"scene_{n:02d}_grok.jpg"
                        made.append(False if time.time() > dl else promote((n, sc, None), part if vl.grok_make(sc, part) else None))
                    left = check_all(made, "grok", "grok")

            elif step == "imagebot":
                c = cfg(t)
                cap = None if c.get("imagebot_max") is None else int(c.get("imagebot_max"))   # None: no cap (owner 2026-12-16)
                if left and (not c.get("imagebot_enabled", True) or vl.IMAGEBOT_OFF or (cap is not None and ib_used[0] >= cap)):
                    skipped("imagebot", "turned off in the settings (imagebot_enabled)" if not c.get("imagebot_enabled", True)
                            else f"off for this run ({str(vl.IMAGEBOT_OFF)[:100]})" if vl.IMAGEBOT_OFF
                            else f"this video's cap of {cap} ImageBot picture(s) is used")
                elif left:
                    # ImageBot (owner 2026-12-15): Grok Bot's ImageBot through the local bridge - one at a time (one app window),
                    # at most imagebot_max shots per video, each cut at ~3 min; a miss climbs on like any other rung
                    turns = imagebot_turns([x[0] for x in left], cap, ib_used[0])   # the cap is per VIDEO
                    log(f"AI stills: ImageBot for {sum(turns.values())} of {len(left)} scene(s) ...")
                    asks = [(n, sc, stage / f"scene_{n:02d}_imagebot.jpg") for n, sc, _ in left if turns[n]]
                    for n, sc, _ in left:
                        if not turns[n]:
                            ladder[n]["tried"].append(f"imagebot: skipped - this video's cap of {cap} ImageBot picture(s) is used")
                    got, pool = {}, {}
                    if c.get("imagebot_batch", True) and len(asks) > 1:
                        # Grok Bot's review 2026-12-15: up to 8 shots in ONE ImageBot message instead of one message (~70 s) each
                        for i in range(0, len(asks), vl.IMAGEBOT_BATCH_MAX):
                            chunk = asks[i:i + vl.IMAGEBOT_BATCH_MAX]
                            if vl.IMAGEBOT_OFF or time.time() > dl:   # off, or the step's deadline passed: next rung
                                for n, _, _ in chunk:
                                    ladder[n]["tried"].append("imagebot: skipped - " + (f"off for this run ({str(vl.IMAGEBOT_OFF)[:100]})" if vl.IMAGEBOT_OFF else "the step's deadline passed"))
                                continue
                            vl.TRACE = trail = []
                            ib_used[0] += len(chunk)
                            got.update(vl.imagebot_batch_make(chunk))
                            if vl.IMAGEBOT_BUSY[0]:   # owner 2026-12-16: a busy lock (Studio has ImageBot) is not a miss and not counted
                                ib_used[0] -= len(chunk)
                            for n, _, part in chunk:   # the batch's lines go into every shot's trail it covered
                                ladder[n]["tried"].extend(trail)
                                if got.get(n):   # a copy, in case the judge says it fits ANOTHER shot of the batch
                                    pool[n] = stage / f"scene_{n:02d}_imagebot_pool.jpg"
                                    shutil.copyfile(part, pool[n])
                    else:
                        for n, sc, part in asks:
                            vl.TRACE = ladder[n]["tried"]
                            if vl.IMAGEBOT_OFF or time.time() > dl:
                                vl.TRACE.append("imagebot: skipped - " + (f"off for this run ({str(vl.IMAGEBOT_OFF)[:100]})" if vl.IMAGEBOT_OFF else "the step's deadline passed"))
                                continue
                            ib_used[0] += 1
                            got[n] = vl.imagebot_make(sc, part)
                            if vl.IMAGEBOT_BUSY[0]:   # a busy lock is not a miss and not counted
                                ib_used[0] -= 1
                    made = []
                    for n, sc, _ in left:
                        vl.TRACE = ladder[n]["tried"]
                        part = stage / f"scene_{n:02d}_imagebot.jpg"
                        made.append(promote((n, sc, None), part if got.get(n) else None))
                    left = check_all(made, "imagebot", "imagebot")
                    if pool:
                        left = swap_pool(t, srow, ladder, meta, left, pool)

            elif step == "stage":
                nxt = []
                for n, sc, real in left:
                    if time.time() > dl:   # the step's deadline passed: the rest go on
                        nxt.append((n, sc, real))
                        continue
                    s = srow[n]
                    vl.TRACE = ladder[n]["tried"]
                    # owner 2026-12-14: other mediums before giving up - the STAGE 3D scene (every scene, no cap; not for people) and a
                    # stylized picture (woodcut / courtroom sketch / editorial illustration); a historical scene tries the woodcut first
                    sty_first = vl.historical(dict(sc, **{k: real.get(k) for k in ("visual",) if real.get(k)}))
                    if sty_first and _stylized(t, s, sc, real, meta):
                        continue
                    if not real.get("people") and _stage(t, p, s, sc, meta):   # a 3D scene made in code (STAGE kit; owner, 2026-12-13)
                        vl.TRACE.append("stage: 3D scene made in code")
                        continue
                    if not sty_first and _stylized(t, s, sc, real, meta):
                        continue
                    nxt.append((n, sc, real))
                left = nxt
            return left

        left = run_steps(steps, left, do_step, step_s)
        if to_flow:
            for n, sc, real in left:
                log(f"[{n:02d}] no rung passed -> Flow")
                ai_climbed.add(n)
                flow_n.append(n)
        return left

    # owner, 2026-12-12: Koda (the Gemini desktop agent, via the claude-exchange repo) is asked for the scenes no free
    # search could fill - mostly footage of the named people, a few others - and the factory waits for its answers once.
    # 2026-12-13 ("speed up"): the scenes NOT sent to Koda go down the AI rungs WHILE Koda works, and only 2 scenes
    # without people are sent (its clips for those were rejected in every run so far).
    if pending and not p.get("legal") and int(cfg(t).get("koda_wait_min", 8)) > 0:
        import koda_exchange as kx
        people_n = [x for x in pending if x[2].get("people")]
        others = [x for x in pending if not x[2].get("people")]   # owner 2026-12-16: no limit on Koda's stock asks
        asked = people_n + others
        early = early_b or ahead["koda"] or {"requests": {}, "at": time.time()}   # asked already (plan step / search)
        needs = [{"n": n, "query": (r.get("photo") if r.get("people") else "") or (vl.queries_of(r) or [""])[0],
                  "shot": r.get("visual", ""), "person": (r.get("people") or [""])[0]} for n, _, r in asked
                 if str(n) not in early["requests"]]
        vid = time.strftime("%Y%m%d_%H%M%S")
        t_sent = time.time()
        late = kx.send(vid, needs, t / "topic_tmp" / "koda") if needs else None
        pend_n = {n for n, _, _ in pending}
        slots = {r["n"] for r in _rows(t)[1]}   # speed spec item 6: only beats that still have a picture slot
        # the plan-step batch is already being collected: only what is new needs a collector of its own
        new = {} if early_b else dict(early["requests"])
        new.update((late or {}).get("requests") or {})
        reqs = {k: v for k, v in new.items() if int(k) in pend_n and int(k) in slots}
        batch = {"video": (late or early).get("video", vid), "requests": reqs} if reqs else None
        if early["requests"] and not late:
            t_sent = early.get("at", t_sent)   # only the early batch: its own clock
        if batch:
            (t / "koda_batch.json").write_text(json.dumps(batch, indent=1), encoding="utf-8")
            # owner 2026-12-14 ("for media don't pend if unsuccessful, try the next rung"): nothing waits for Koda -
            # a fitting answer is taken in pass 3, or replaces an AI picture before assembly
            koda_collect(batch, t_sent)
            log(f"Koda: asked for {len(batch['requests'])} more shot(s) - not waiting")


    def koda_take():   # the Koda answers that came while the rest ran (a short grace, never the full wait)
        if not koda["ths"]:
            return
        # every beat was asked at the plan step: a late answer upgrades only an AI or last-net picture, never a real one
        real = vqc.REAL_SOURCES | {"person photo"}
        rows_now = {r["n"]: r for r in _rows(t)[1]}
        only = {n for n, _, _ in koda["asked"] if n in rows_now and n not in koda["done"]
                and (meta.get(rows_now[n]["asset"]) or {}).get("source") not in real}
        why = koda_wait(koda["ths"], koda["got"], only, KODA_GRACE_S, koda["stop"])
        for th in koda["ths"]:
            th.join(5 if why == "none" else 30)
        koda_cancel(None, "the job no longer waits")
        if why == "none":
            log("Koda: no AI-made picture to upgrade - not waiting")
            return
        got = {k: v for k, v in dict(koda["got"]).items() if k not in koda["done"] and k in only}
        if not got:
            log("Koda: no new answer for an AI-made picture in time - the pictures stand")
            return
        koda_use(got, only)

    # pass 2 ends with FLUX (Cloudflare), for every beat still open; nothing goes to Flow yet
    pending = ai_batch(pending, steps=("cloudflare",), to_flow=False)
    fg._save_meta(t, meta)
    rows_now = _rows(t)[1]
    koda_cancel(real_locks(mark_passes(rows_now, lambda r: _have(meta, t, r), passes, 2, ladder,
                                       lambda n: last_reject(ladder[n]["tried"])), rows_now, meta),
                "the beat locked in pass 2")
    # pass 3, revisit: only what arrived since pass 1 - Koda's deliveries so far, for the beats still open (no wait)
    if koda.get("asked") and pending:
        arrived = pass3_arrivals(koda["got"], pending, koda.get("done", ()))
        if arrived:
            log(f"pass 3: {len(arrived)} Koda delivery(ies) arrived for open beats - judging them")
            koda_use(arrived, set(arrived))
    rows_now = _rows(t)[1]
    pending = [x for x in pending if not _have(meta, t, next(r for r in rows_now if r["n"] == x[0]))]
    koda_cancel(real_locks(mark_passes(rows_now, lambda r: _have(meta, t, r), passes, 3, ladder,
                                       lambda n: last_reject(ladder[n]["tried"])), rows_now, meta),
                "the beat locked in pass 3")
    # pass 4: the remaining rungs quickest first by measured median, each with a hard deadline; then Flow
    p4_t0 = time.time()   # owner 2026-12-21: each scene's time is shown beside its picture ("took N secs")
    src4 = {}
    order, med = pass4_order(t, (TIMING.get("rec").calls if TIMING.get("rec") else ()), job=jt.load(t).get("job"), sources=src4)
    if pending:
        log(f"pass 4: {len(pending)} beat(s); order by measured median: " + ", ".join(f"{k} {med[k]} s ({src4[k]})" for k in order))
    ai_batch(pending, steps=order, med=med, src=src4)
    fg._save_meta(t, meta)

    made_video = 0
    if flow_n and os.environ.get("TOPIC_NO_FLOW"):
        log(f"Flow: {len(flow_n)} scene(s) would go to Flow - skipped (TOPIC_NO_FLOW set)")
    elif flow_n:
        text, rows = _rows(t)
        flow_rows = [s for s in rows if s["n"] in flow_n]
        log(f"Flow: {len(flow_rows)} scene(s) of {len(rows)} ({sum(1 for s in flow_rows if s['mode'] == 'video')} Veo)")
        ahead_stage = _stage_ahead(t, p, flow_rows, meta)   # owner 2026-12-14: drawn locally WHILE Flow works
        flow_why, sent_rows = "", list(flow_rows)
        try:
            made_video = reuse_last_project(t, p, flow_rows, meta)
            fg._save_meta(t, meta)   # keep what was taken even if the next step fails
            flow_rows = [s for s in flow_rows if not _have(meta, t, s)]
            if flow_rows:
                made_video += run_flow(t, p, flow_rows, meta)
        except fa.AutomationFlagged as e:
            log("FLOW STOPPED - " + str(e))
            flow_why = f"stopped - {str(e)[:120]}"
        except fa.Blocker as e:
            log("FLOW STOPPED - " + str(e))
            flow_why = f"stopped - {str(e)[:120]}"
        except Exception as e:   # any other Flow failure: the local STAGE clips stand in, the run goes on
            log(f"FLOW FAILED - {type(e).__name__}: {str(e)[:160]} - local STAGE clips stand in")
            flow_why = f"failed - {type(e).__name__}: {str(e)[:120]}"
        for s in sent_rows:   # every shot sent to Flow says what came of it (ladder.json)
            ladder.setdefault(s["n"], {"tried": []})["tried"].append(
                "flow: delivered" if _have(meta, t, s) else f"flow: {flow_why}" if flow_why else "flow: not delivered")
        veo_add(t, made_video)
        fg._save_meta(t, meta)
        _stage_ahead_take(t, ahead_stage, meta)
    else:
        log("Flow: not needed for this video")

    with _phase("koda late answers"):
        koda_take()
    qc_job = time.strftime("%Y%m%d_%H%M%S")
    qc_done = video_qc_enforce(t, p, meta, ladder, qc_job, shot_of, ai_batch, ai_climbed)
    # anything still missing: a [VIDEO] scene without a clip becomes a still; every missing still gets Cloudflare
    text, rows = _rows(t)
    for s in rows:
        if s["mode"] == "video" and not _have(meta, t, s):
            log(f"[{s['n']:02d}] no clip - becomes a still scene")
            text = _set_video_tag(t, s["n"], False)
    text, rows = _rows(t)
    for s in rows:   # a scene whose Veo clip never came: its own second still (scene_NNb.jpg) from Flow stands in
        extra = t / f"scene_{s['n']:02d}b.jpg"
        if s["mode"] != "video" and not _have(meta, t, s) and extra.is_file() and s["asset"].endswith(".jpg"):
            shutil.copyfile(extra, t / s["asset"])
            meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "flow", "ts": now()}
            log(f"[{s['n']:02d}] uses its second Flow still in place of the clip")
    # owner 2026-12-15 ("flow is not the only tool in our arsenal. use fallback on rungs if flow fails"): a shot that
    # went straight to Flow (a recurring character, a Veo moment) and did not come back climbs the AI still rungs -
    # Cloudflare, Bing, Grok, ImageBot, STAGE, stylized - like any other shot, before the last nets below
    missed = [s for s in rows if s["n"] in flow_n and s["n"] not in ai_climbed and s["mode"] != "explainer"
              and not _have(meta, t, s) and s["asset"].endswith(".jpg")]
    if missed:
        log(f"Flow fallback: {len(missed)} shot(s) Flow did not deliver -> the AI still rungs")
        items = []
        for s in missed:
            ladder.setdefault(s["n"], {"tried": []})["tried"].append("flow: not delivered - AI still rungs instead")
            sc, real = shot_of(s)
            items.append((s["n"], sc, real))
            ai_climbed.add(s["n"])
        ai_batch(items)
        fg._save_meta(t, meta)
        text, rows = _rows(t)
    for s in rows:   # the last net: a STAGE scene for any shot still empty (people as abstract figures), then FLUX unchecked
        if not _have(meta, t, s) and s["mode"] != "explainer":
            sc = dict(p["scenes"][s["n"] - 1]) if s["n"] - 1 < len(p["scenes"]) else {}
            sc.update(narration=s["narration"], visual=s["prompt"])
            if _stage(t, p, s, sc, meta):
                text, rows = _rows(t)
    for s in rows:   # owner 2026-12-14: one more medium before the unchecked stand-in - a stylized picture
        if not _have(meta, t, s) and s["mode"] != "explainer" and s["asset"].endswith(".jpg"):
            sc = dict(p["scenes"][s["n"] - 1]) if s["n"] - 1 < len(p["scenes"]) else {}
            sc.update(narration=s["narration"], visual=s["prompt"])
            vl.TRACE = ladder.setdefault(s["n"], {"tried": []})["tried"]
            _stylized(t, s, sc, sc, meta)
    # speed spec item 5 (no retries of the same call with the same input; nothing waits): the last nets run ONCE -
    # an unchecked Cloudflare stand-in, then the lit card below, so a shot is never left empty and the run never stops.
    # (Was three rounds 20 s apart, 2026-12-14, repeating the same prompts.)
    for s in [s for s in rows if not _have(meta, t, s)]:
        if vl.CF_EXHAUSTED or vl.spin_off("cloudflare"):
            break
        try:
            vl.cloudflare_still(s["prompt"], t / s["asset"], acct)
            meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "cloudflare-unchecked", "ts": now()}
            log(f"[{s['n']:02d}] stand-in Cloudflare still (unchecked)")
        except Exception as e:
            log(f"[{s['n']:02d}] stand-in failed: {str(e)[:100]}")
    for s in rows:
        if not _have(meta, t, s) and s["asset"].endswith(".jpg"):
            _card_still(t / s["asset"], s["n"])
            meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "card", "ts": now()}
            log(f"[{s['n']:02d}] every rung failed - a lit card stands in (listed for review)")
    fg._save_meta(t, meta)
    hd_th.join(900)
    for s in rows:   # a clip whose last frame never came out (the build needs it as scene_NN.jpg): pull it again now
        still = t / f"scene_{s['n']:02d}.jpg"
        if s["asset"].endswith(".mp4") and (t / s["asset"]).is_file() and not still.is_file():
            ok = fg._last_frame(t / s["asset"], still)
            if ok:
                meta[still.name] = {"prompt_hash": s["hash"], "source": "video-frame", "ts": now()}
            log(f"[{s['n']:02d}] last frame of the clip " + ("pulled again" if ok else "still not readable"))
    fg._save_meta(t, meta)
    rows = write_storyboard(text, t)
    pend4 = {x[0] for x in pending}
    for s in rows:   # which rung fired for each beat (Flow and the stand-in included)
        src = (meta.get(s["asset"]) or {}).get("source", "missing")
        ladder.setdefault(s["n"], {"tried": []})["fired"] = src
        # owner 2026-12-21 ("the popup should also show ... the time it took"): the beat's own work in passes 1-3 (a wait
        # for someone else's GPU not counted), plus, for a beat finished in pass 4, the time from pass 4's start to its lock
        took = spent.get(s["n"], 0.0)
        if s["n"] in pend4:
            try:
                lock = time.mktime(time.strptime((meta.get(s["asset"]) or {}).get("ts") or "", "%Y-%m-%d %H:%M:%S"))
                took += max(0.0, lock - p4_t0)
            except (ValueError, OverflowError):
                pass
        if took > 0:
            ladder[s["n"]]["secs"] = round(took, 1)
    # pass 4 ends here: every beat is locked now - or at the lit card, the floor (speed spec item 4)
    mark_passes(rows, lambda r: _have(meta, t, r), passes, 4, ladder)
    koda_cancel(None, "the job's pictures are done")
    for s in rows:
        if (meta.get(s["asset"]) or {}).get("source") == "card":
            ladder[s["n"]]["state"] = "card"
    (t / "ladder.json").write_text(json.dumps({str(k): v for k, v in sorted(ladder.items())}, indent=1), encoding="utf-8")
    # every scene IN this video is credited, also those picked by an earlier run (2026-12-07: a rebuild lost them)
    credits = [(meta.get(s["asset"]) or {}).get("credit") for s in rows if (meta.get(s["asset"]) or {}).get("credit")] + credits
    based = source_video_credits(p.get("topic"))   # a video the script was written from is credited first
    if based:
        log("credit: " + "; ".join(based))
    credits = based + credits
    (t / "credits.txt").write_text("\n".join(dict.fromkeys(credits)) + ("\n" if credits else ""), encoding="utf-8")
    by_src = {}
    for s in rows:
        src = (meta.get(s["asset"]) or {}).get("source", "missing")
        by_src[src] = by_src.get(src, 0) + 1
    log(f"visuals by source: {by_src}; Veo clips made: {made_video} (today {veo_today(t)[0]} of {daily})")
    # review VF-R03 (2026-12-14): a picture no judge passed is never silently "done" - the unchecked stand-in, and a
    # STAGE scene (it is checked for drawing something, not for showing the right thing), are listed for review
    review = [{"scene": s["n"], "source": (meta.get(s["asset"]) or {}).get("source"), "why": review_reason(meta.get(s["asset"]) or {})}
              for s in rows if review_reason(meta.get(s["asset"]) or {})]
    (t / "review_needed.json").write_text(json.dumps(review, indent=1), encoding="utf-8")
    for r in review:
        ladder.setdefault(r["scene"], {"tried": []})["review"] = r["why"]
    if review:
        (t / "ladder.json").write_text(json.dumps({str(k): v for k, v in sorted(ladder.items())}, indent=1), encoding="utf-8")
        log(f"REVIEW NEEDED: {len(review)} scene(s) have a picture no judge passed: "
            + ", ".join(f"{r['scene']:02d} ({r['source']})" for r in review))
    missing = [s["asset"] for s in rows if not _have(meta, t, s)]
    if missing:
        raise SystemExit(f"{len(missing)} scene(s) still have no picture: {missing}")
    if p.get("legal"):
        sc = p.get("scenes") or []
        lm.report(t, p, [dict(s, shot=(sc[s["n"] - 1] if s["n"] - 1 < len(sc) else {}).get("shot")) for s in rows], meta)
    c = cfg(t)
    if vqc.mode_of(c) != "off":   # shadow (and enforce's late clips): checked in the background, the job goes on
        items = [x for x in vqc.targets(rows, meta, t, lambda n: _qc_info(shot_of, rows, n), [r["scene"] for r in review],
                                        trail=lambda n: (ladder.get(n) or {}).get("tried") or [])
                 if x["n"] not in qc_done]
        try:
            vqc.start_shadow(t, qc_job, items, c.get("video_qc_timeout_s", 720), log=log)
        except Exception as e:   # the inspector never stops a job
            log(f"video QC: not started ({type(e).__name__}: {str(e)[:120]})")
    log("__VISUALS_DONE__")


def main():
    a = sys.argv[1:]
    target = DEFAULT_TARGET
    if "--target" in a:
        i = a.index("--target")
        target = Path(a[i + 1])
        del a[i:i + 2]
    no_video = "--no-video" in a
    legal = "--legal" in a
    a = [x for x in a if x not in ("--no-video", "--legal")]
    clips = None
    if "--clips" in a:   # a folder made by own_clips.make_set (the topic page's "Your clips")
        i = a.index("--clips")
        clips = a[i + 1]
        del a[i:i + 2]
    explainer = "off"
    if "--explainer" in a:   # off | auto | paper-popup | glass-and-light
        i = a.index("--explainer")
        explainer = a[i + 1]
        del a[i:i + 2]
    if a[:1] == ["plan"] and len(a) >= 3:
        t0 = time.time()   # a new job: its timing report starts here (job_timing)
        try:
            jt.write(target, {"job": time.strftime("%Y%m%d_%H%M%S"), "started": t0, "visuals_s": 0, "phases": {},
                              "calls": [], "fired": {}, "stages": {"plan_started": t0}})
        except OSError:
            pass
        cmd_plan(a[1], a[2], target, allow_video=not no_video, explainer=explainer, legal=legal, clips=clips)
        jt.add_stage(target, "plan_s", time.time() - t0)
    elif a[:1] == ["visuals"]:
        cmd_visuals(target)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
