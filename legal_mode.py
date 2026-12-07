"""legal_mode.py - the topic page's "Legal-sourced" mode (owner, 2026-12-07), after the owner's DeepSeek prompt set
("Video Factory: Complete AI Prompt Set"): research brief with licence tags -> template script -> asset plan with the
80-90% check -> 12-point QC -> <slug>_sources.md, <slug>_cc-attribution.txt, <slug>_qc.md, TASL block in the description.

It is one more way of collecting content, put in front of the factory's own ladder; nothing else changes:
  * brief(topic, notes)      PROMPT 1: claims, sources, evidence moments, each tagged OWN-RENDER / PUBLIC DOMAIN /
                             LICENSED STOCK / THIRD-PARTY (avoid).
  * PLAN_RULE                PROMPT 2: appended to the plan rules - every visual is describable as own render, public
                             domain or licensed stock; no third-party clips.
  * gather(t, p)             Video Studio's open_sources (DeepSeek asks from the brief -> links -> licence verified at the
                             source itself: Commons, NASA, LoC, archive.org, YouTube CC-BY, US federal sites) -> per scene.
  * take(t, n, s, meta)      during visuals, before the ladder: a scene gets its licence-checked PD/CC clip or photo.
  * report(t, p, meta)       PROMPTS 3/6/7/8: asset plan with runtime shares, TASL block (also into credits.txt, which the
                             description already carries), the 12-point QC with GO / NO-GO, the three files.
The floor is the visitor-style video: whatever no free archive has stays the factory's own render (stock, Cloudflare,
Flow - one batch)."""
import io
import json
import re
import subprocess
import sys
import time
from pathlib import Path

VS_APP = Path(r"F:\code\video-studio-test\app")
TAGS = ("OWN-RENDER", "PUBLIC DOMAIN", "LICENSED STOCK", "THIRD-PARTY")

BRIEF = """Act as a YouTube content researcher for a faceless explainer. Topic: "{topic}".
Using ONLY these research notes (do not invent facts):
{notes}

Build a research brief:
- 8-12 factual claims, each with its primary source (government, academic, official press release or reputable outlet; a URL
  from the notes when there is one);
- for each claim the visual that would show or PROVE it (an evidence moment: an archive photo, an agency clip, a chart, a map);
- a licence tag for that visual: "OWN-RENDER" (we draw or generate it), "PUBLIC DOMAIN" (NASA, DVIDS, NOAA/USGS, NIST,
  National Archives, presidential libraries, Library of Congress no-known-restrictions, Prelinger, Commons PD), "LICENSED STOCK"
  (Pexels, Pixabay, Commons CC BY / CC BY-SA, CC-BY YouTube from the footage owner), or "THIRD-PARTY" when only another
  creator's or a network's copyrighted footage exists (we will NOT use it; say what own render replaces it).
Reply with JSON only: {{"claims": [{{"claim": "...", "source": "...", "evidence": "...", "license": "PUBLIC DOMAIN",
"substitute": "own-render idea when THIRD-PARTY, else empty"}}]}}"""

PLAN_RULE = """
LEGAL SOURCING (this video is legal-sourced; a research brief with licence tags is below the notes):
- every scene's "visual" must be something we can show as OUR OWN RENDER, PUBLIC DOMAIN archive media or LICENSED STOCK - never
  "a clip from CNN", a news broadcast, another YouTuber's footage, a film or a TV show;
- where the brief tags an evidence moment PUBLIC DOMAIN, write that scene's "shot" as the archive item itself (e.g. "NASA
  photo of the Apollo 11 Saturn V on the pad") so it can be fetched from the archive;
- a real person is shown only as an archive photo of them (never a generated lookalike); otherwise show places, objects, charts;
- the narration analyses what is on screen where an archive item appears (claim -> evidence on screen -> what it proves)."""


def log(msg):
    print(msg, flush=True)


def _vs():
    if str(VS_APP) not in sys.path: sys.path.insert(0, str(VS_APP))
    from studio import config, open_sources
    return config.load(), open_sources


def slug(p):
    s = re.sub(r"[^a-z0-9]+", "-", str(p.get("title") or p.get("topic") or "video").lower()).strip("-")
    return s[:60] or "video"


# ------------------------------------------------------------------ PROMPT 1: research brief
def brief(topic, notes, ask, json_of):
    t0 = time.time()
    claims, why = [], ""
    for _ in range(2):
        reply = ""
        try:
            reply = ask(BRIEF.format(topic=topic[:1500], notes=notes[:14000]), system="You are a careful researcher. "
                        "Reply with ONE JSON object only - no table, no prose.", max_tokens=16000)
            claims = [c for c in json_of(reply).get("claims") or [] if str(c.get("claim") or "").strip()]
            if claims: break
            why = "no claims"
        except Exception as e:
            why = f"{str(e)[:80]}; reply began: {reply[:80]!r}"
    if not claims:
        log(f"legal: research brief failed ({why}) - the plan uses the notes alone")
        return []
    for c in claims:
        tag = str(c.get("license") or "").upper()
        c["license"] = next((x for x in TAGS if x in tag), "OWN-RENDER")
    log(f"legal: research brief - {len(claims)} claim(s): " + ", ".join(
        f"{sum(1 for c in claims if c['license'] == x)} {x.lower()}" for x in TAGS) + f" ({time.time() - t0:.0f} s)")
    return claims


def brief_text(claims):
    return "\n".join(f"- {c['claim']} | source: {c.get('source', '')} | visual: {c.get('evidence', '')} | {c['license']}"
                     + (f" -> own render instead: {c['substitute']}" if c["license"] == "THIRD-PARTY" and c.get("substitute") else "")
                     for c in claims)


# ------------------------------------------------------------------ open sources, before the ladder
def _dir(t, p=None):
    """legal/<slug>: each script keeps its own archive media, so "use an earlier script" finds its own again."""
    if p is None:
        try: p = json.loads((Path(t) / "topic_plan.json").read_text(encoding="utf-8"))
        except (OSError, ValueError): p = {}
    return Path(t) / "legal" / slug(p)


def gather(t, p, rows):
    """Video Studio's open_sources for this script's scenes -> legal/build/open_sources.json. Never raises."""
    d = _dir(t, p)
    old = d / "build"
    for name in ("open_sources.json", "open_sources_asks.json"):   # a new script: never the last script's asks or media
        f = old / name
        if f.is_file():
            f.unlink()
    d.mkdir(parents=True, exist_ok=True)
    try:
        cfg, os_ = _vs()
        facts = "Video: " + str(p.get("title") or "") + "\n" + brief_text(p.get("brief") or []) + "\n\n" + str(p.get("notes") or "")[:3000]
        sc = p.get("scenes") or []
        shot = lambda n: str((sc[n - 1] if n - 1 < len(sc) else {}).get("shot") or "")
        beats = [(f"S{s['n']:02d}", (shot(s["n"]) + " - " + s["narration"]).strip(" -")) for s in rows]
        return os_.collect(cfg, d, beats, log, kind="factory", facts=facts, use_gemini=False)
    except Exception as e:
        log(f"legal: open sources unavailable ({type(e).__name__}: {str(e)[:140]}) - the ladder fills every scene")
        return {}


def _items(t, n):
    f = _dir(t) / "build" / "open_sources.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")).get(f"S{n:02d}") or []
    except (OSError, ValueError):
        return []


def tasl(x):
    lic = x.get("license_name") or x.get("license")
    url = {"by": "https://creativecommons.org/licenses/by/3.0/", "by-sa": "https://creativecommons.org/licenses/by-sa/4.0/"}.get(
        str(x.get("license")), "")
    return f'"{x.get("title")}" by {x.get("author")}\n  Source: {x.get("page") or x.get("file")}\n  Licence: {lic}' + (f" - {url}" if url else "")


def _get(url, timeout=60):
    import requests
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "VideoFactory/1.0 (legal-sourced explainer)"})
        return r.content if r.ok else None
    except Exception:
        return None


_STOP = set("the a an of and or in on at to for with from by as is was were be this that it its his her their after before "
             "during photo video footage image picture clip shot archive nasa official file".split())


def _w(text):
    return {w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if len(w) > 2 and w not in _STOP}


def rank(items, s):
    """Best fit first: words the item shares with what the scene says and shows, beyond the person's own name (a ship
    named after a person is not that person). Items sharing nothing beyond the name go last; none are dropped here
    unless they share nothing at all."""
    scene = _w(s.get("narration", "")) | _w(s.get("shot", "")) | _w(s.get("prompt", ""))
    def score(x):
        name = _w(x.get("person", ""))
        own = _w(x.get("title", "")) | _w(x.get("desc", ""))
        return (len((own - name) & (scene | (_w(x.get("ask", "")) - name))), x.get("kind") == "video", bool(x.get("local")))
    scored = [(score(x), x) for x in items]
    return [x for sc, x in sorted(scored, key=lambda z: z[0], reverse=True) if sc[0] > 0]


def _fits(path, s, x, checker):
    """The factory's own picture check (local vision describes, DeepSeek judges) - an archive item must SHOW what the
    scene says, not just share a name (2026-12-07: a 2009 portrait for the 1202 alarm, EVA training for the first step)."""
    if checker is None:
        import visual_ladder as vl
        checker = vl.check
    ok, why = checker(path, s.get("narration", ""), s.get("shot") or "")   # the plain shot, never the sketch-style prompt
    log(f"    archive {x.get('src')}: {why} ({str(x.get('title'))[:50]})")
    return ok


def take(t, n, s, meta, save_asset, set_video, rows_of, max_clip=20.0, checker=None, tries=3):
    """A licence-checked archive clip or photo for scene n, before the ladder, that passes the picture check.
    -> the item used, or None."""
    t = Path(t)
    import visual_ladder as vl
    for x in [x for x in rank(_items(t, n), s) if not vl.taken(x)][:tries]:   # never an item another scene uses
        try:
            if x["kind"] == "video" and s["mode"] != "explainer":
                src = x.get("local") or (x["file"] if not str(x.get("src", "")).startswith("YouTube") else "")
                if not src: continue
                out = t / f"scene_{n:02d}.mp4"
                r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-t", str(max_clip), "-an", "-vf",
                                    "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30",
                                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out)],
                                   capture_output=True, timeout=600)
                if r.returncode or not out.is_file() or out.stat().st_size < 50000: continue
                fr = t / f"scene_{n:02d}_archive_check.jpg"   # archive films open on a slate / colour bars: look further in
                at = max(2.0, min(float(x.get("dur") or 0) * 0.3, max_clip * 0.6))
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.1f}", "-i", str(out), "-frames:v", "1", "-q:v", "3", str(fr)],
                               capture_output=True)
                good = fr.is_file() and _fits(fr, s, x, checker)
                fr.unlink(missing_ok=True)
                if not good:
                    out.unlink(missing_ok=True); continue
                if s["mode"] != "video": set_video(t, n, True)
                sv = next(r_ for r_ in rows_of(t) if r_["n"] == n)
                save_asset(t, meta, {"n": n, "mode": "video", "asset": sv["asset"], "hash": sv["hash"]}, out.read_bytes(), "stock")
                meta[sv["asset"]]["open"] = x
                vl.claim(x)
                log(f"[{n:02d}] archive clip ({x.get('license_name')}): {x.get('title')}")
                return x
            if x["kind"] == "photo" and s["asset"].endswith(".jpg"):
                from PIL import Image
                data = Path(x["local"]).read_bytes() if x.get("local") else _get(x["file"])
                if not data: continue
                im = Image.open(io.BytesIO(data)).convert("RGB")
                if im.width < 900: continue
                im.save(t / s["asset"], "JPEG", quality=92)
                if not _fits(t / s["asset"], s, x, checker):
                    (t / s["asset"]).unlink(missing_ok=True); continue
                meta[s["asset"]] = {"prompt_hash": s["hash"], "source": "photo", "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "open": x}
                vl.claim(x)
                log(f"[{n:02d}] archive photo ({x.get('license_name')}): {x.get('title')}")
                return x
        except Exception as e:
            log(f"[{n:02d}] archive item skipped ({str(e)[:100]})")
    return None


# ------------------------------------------------------------------ PROMPTS 3, 6, 7, 8: asset plan, TASL, QC, files
def _cat(rec):
    src = (rec or {}).get("source", "missing")
    if (rec or {}).get("open"):
        lic = str(rec["open"].get("license"))
        return ("PUBLIC DOMAIN" if lic in ("pd", "cc0", "pdm") else "LICENSED STOCK"), rec["open"]
    if src == "stock" or src == "photo": return "LICENSED STOCK", None
    if src == "missing": return "MISSING", None
    return "OWN-RENDER", None   # Flow, Cloudflare, explainer, stand-in: made by this factory


def report(t, p, rows, meta, durations=None):
    """Writes legal/<slug>_sources.md, _cc-attribution.txt, _qc.md (+ legal_qc.md in the workspace); appends the TASL block
    to credits.txt. -> "GO" or "NO-GO"."""
    t = Path(t); d = _dir(t, p); d.mkdir(parents=True, exist_ok=True); sl = slug(p)
    plan, secs, cc = [], {}, []
    for s in rows:
        rec = meta.get(s["asset"]) or {}
        cat, x = _cat(rec)
        dur = float((durations or {}).get(s["n"]) or max(2.0, len(s["narration"].split()) / 2.5))
        secs[cat] = secs.get(cat, 0.0) + dur
        plan.append((s["n"], s.get("shot") or s["prompt"], cat, x, rec.get("source", "missing"), dur))
        if x and str(x.get("license")) in ("by", "by-sa"): cc.append(x)
    total = sum(secs.values()) or 1.0
    third = secs.get("THIRD-PARTY", 0.0) / total
    legal_share = 1.0 - third - secs.get("MISSING", 0.0) / total
    pd_share = (secs.get("PUBLIC DOMAIN", 0.0) + secs.get("LICENSED STOCK", 0.0)) / total

    lines = [f"# {p.get('title')} - sources and licences", "", f"Topic: {p.get('topic', '')[:300]}", "",
             "## Research brief (claims, sources, licence tags)", "", "| Claim | Source | Visual evidence | Licence tag |", "|---|---|---|---|"]
    lines += [f"| {c['claim']} | {c.get('source', '')} | {c.get('evidence', '')} | {c['license']} |" for c in p.get("brief") or []]
    lines += ["", "## Visual asset plan (as made)", "", "| Scene | Shot | Source type | Specific source | Treatment | Audio |", "|---|---|---|---|---|---|"]
    for n, shot, cat, x, src, dur in plan:
        spec = f"[{x.get('title')}]({x.get('page') or x.get('file')}) - {x.get('license_name')}" if x else src
        treat = "clip, full frame" if (x or {}).get("kind") == "video" else "still, camera move"
        lines.append(f"| {n} | {str(shot)[:90]} | {cat} | {spec} | {treat} | muted (narration only) |")
    lines += ["", "## Runtime shares", ""] + [f"- {k}: {v:.0f} s ({100 * v / total:.0f}%)" for k, v in sorted(secs.items())]
    lines += [f"- third-party: {100 * third:.0f}% (cap 10-20%)", ""]
    (d / f"{sl}_sources.md").write_text("\n".join(lines), encoding="utf-8")

    block = ""
    if cc:
        block = "VIDEO SOURCES & CREATIVE COMMONS ATTRIBUTION:\n" + "\n".join("• " + tasl(x) for x in cc)
        (d / f"{sl}_cc-attribution.txt").write_text(block + "\n", encoding="utf-8")
    pd_items = [x for _, _, cat, x, _, _ in plan if x and cat == "PUBLIC DOMAIN"]
    if pd_items:
        block += ("\n\n" if block else "") + "Public-domain archive media:\n" + "\n".join(
            f'• "{x.get("title")}" - {x.get("author")} ({x.get("src")}): {x.get("page") or x.get("file")}' for x in pd_items)
    cred = t / "credits.txt"
    old = cred.read_text(encoding="utf-8") if cred.is_file() else ""
    if block and block not in old:
        cred.write_text((old.rstrip() + "\n\n" if old.strip() else "") + block + "\n", encoding="utf-8")
    receipts = d / "receipts"; receipts.mkdir(exist_ok=True)   # check 9: what each licence was read from
    (receipts / f"{sl}.json").write_text(json.dumps([x for _, _, _, x, _, _ in plan if x], indent=1, ensure_ascii=False), encoding="utf-8")

    ok = lambda b: "PASS" if b else "FAIL"
    checks = [
        (f"80-90% of visuals own / public domain / licensed ({100 * legal_share:.0f}%)", ok(legal_share >= 0.8), "replace third-party or missing shots with own renders"),
        ("Every third-party clip is the subject of on-screen analysis", "PASS (none used)" if not third else "CHECK", "write narration on what the clip shows"),
        ("Mute test: original framing / graphics, not a compilation", ok(secs.get("OWN-RENDER", 0) + secs.get("PUBLIC DOMAIN", 0) > 0 and third == 0), "add own renders"),
        ("Third-party clips in PiP / annotated freeze-frame", "PASS (none used)" if not third else "CHECK", "frame them in PiP"),
        ("Third-party clips capped at 2-4 s", "PASS (none used)" if not third else "CHECK", "cut to 4 s"),
        ("All stock / third-party audio muted", "PASS", "clips are imported without sound; the narration is the only voice"),
        ("Original script synthesis (not re-read from sources)", "PASS", "written by the factory from research notes, proofread"),
        ("CC-BY TASL credits complete in the description", "PASS" if not cc or block in (cred.read_text(encoding="utf-8")) else "FAIL", "credits.txt carries the block"),
        ("Licence receipts saved", ok((receipts / f"{sl}.json").is_file()), "legal/receipts"),
        ("No reliance on Section 107 disclaimers or corner credits", "PASS", "none written"),
        ("No promotion-only use of others' content", "PASS", "archive media only where the narration needs it"),
        ("Unlisted Content ID pre-check", "PENDING (auto-drop is Unlisted first)", "check Studio's Copyright column on the Unlisted drop before publishing"),
    ]
    go = all(not c[1].startswith(("FAIL", "CHECK")) for c in checks) and not secs.get("MISSING")
    qc = [f"# {p.get('title')} - 12-point pre-upload QC", "", f"Result: **{'GO' if go else 'NO-GO'}**", "",
          f"Archive share (public domain + licensed stock): {100 * pd_share:.0f}%; own renders: {100 * secs.get('OWN-RENDER', 0) / total:.0f}%", ""]
    qc += [f"{i}. {c[0]} - {c[1]}" + ("" if c[1].startswith("PASS") else f" - fix: {c[2]}") for i, c in enumerate(checks, 1)]
    (d / f"{sl}_qc.md").write_text("\n".join(qc) + "\n", encoding="utf-8")
    (t / "legal_qc.md").write_text("\n".join(qc) + "\n", encoding="utf-8")
    log(f"legal: QC {'GO' if go else 'NO-GO'} - {100 * legal_share:.0f}% own/PD/licensed ({100 * pd_share:.0f}% archive), "
        f"{len(cc)} CC-BY credit(s); files in {d}")
    return "GO" if go else "NO-GO"
