"""
koda_exchange.py - ask Koda (the Gemini desktop agent) for free licensed stock clips, as Video Studio does (our own code).

owner, 2026-12-12: "you can also get koda's help as video studio project does to get stock media."

The portal is the claude-exchange repo (F:/code/claude-exchange, PUBLIC): the factory pushes ONE batch file per video to
stock_requests/<batch>.json (schema stock-request-batch/1); Koda finds a clip whose licence allows commercial use,
downloads it to the request's target_path on this PC (no video goes through git) and pushes stock_results/<request>.json
(schema stock-result/1: delivered / not_found / error). Requests carry only search words, a shot description and the
factory's own ids - never the owner's name, a channel or other personal details. Factory request ids start with
"factory_" so they never collide with Video Studio's.

Library:
    import koda_exchange as kx
    batch = kx.send(video_id, [{"n": 3, "query": "...", "shot": "...", "person": ""}], target_dir)
    got = kx.collect(batch, wait_s=480)   # {n: (path, result)} for verified deliveries
"""

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

REPO = Path(r"F:\code\claude-exchange")
BATCH = "stock-request-batch/1"
RESULT = "stock-result/1"
# owner 2026-12-16 + speed spec item 6: no limit on anything Koda does - stock clips, stills found by any search, and
# images she makes. Each picture beat gets ONE open ask covering all three kinds; she answers with one of them.
KODA_IMAGE_GEN_MAX = 12   # her own note; the factory does not cap it
KINDS = ("video", "still", "made")   # a found clip, a found still, an image she made (made = AI-made)
MADE_ORIGIN = re.compile(r"\b(made|generated|ai|created)\b", re.I)
GEN = re.compile(r"generat|image (creation|maker)|imagen|made image|make an image", re.I)   # a failure of "made" only
RATE = re.compile(r"rate.?limit|too many requests|\b429\b|quota", re.I)
BATCH_SIZE = 6
LICENCE = ("any licence that allows commercial use: free stock licence, public domain, CC0 or CC BY (credit given); "
           "report its exact name and version (e.g. 'CC BY-SA 4.0') - a clip whose licence does not allow changes is shown unchanged")
NONCOMMERCIAL = re.compile(r"\bNC\b|non-?commercial|personal use only|editorial use only", re.I)
STYLE = re.compile(r"\b(16:9|9:16|photorealistic|cinematic( lighting)?|shallow depth of field|bokeh|4k|8k|hdr|"
                   r"high detail|film grain|dramatic lighting|archival|vintage photograph)\b", re.I)


def log(msg):
    print(msg, flush=True)


# --- per-job switch (speed spec item 6) -------------------------------------------------------------------------------
# A kind of Koda request that fails - errors or a rate limit - is off for the rest of the job: those beats go on to the
# next rung and nothing keeps pounding Koda. reset_job() at the start of every job turns every kind back on.
# Grok Bot's review of #49: the switch is split by kind - "video", "still", "made" - so a failure of made images only
# turns off made and keeps found clips and stills. The whole "picture" ask goes off only when all three kinds are off,
# the push fails, or nothing answers at all. ("qc" is the video checks' own kind.)
OFF = {}


def reset_job():
    OFF.clear()


def is_off(kind):
    return kind in OFF


def switch_off(kind, why):
    if kind not in OFF:
        OFF[kind] = why
        log(f"KODA {kind.upper()} ASKS OFF FOR THIS JOB - {why}; those beats go on to the next rung")
    if kind in KINDS and all(k in OFF for k in KINDS):
        switch_off("picture", "video, still and made asks are all off")


def kinds_on(person=False):
    return [k for k in KINDS if k not in OFF and not (person and k == "made")]


def _failed_kind(res, note):
    """Which kind an error / rate limit is about: Koda's own `kind`, else "made" when it is about making images, else
    None (the whole ask)."""
    k = str(res.get("kind") or "").lower().strip()
    return k if k in KINDS else ("made" if GEN.search(note) else None)


def _ask(q, kinds):
    first = {"video": f"Find a free stock video of {q} that allows commercial use.",
             "still": f"Find a still of {q} by any search (Wikimedia Commons or other) under a licence that allows commercial use.",
             "made": f"Make an image of {q}."}
    lines = [first[kinds[0]]] + [("If there is none of those either, " if i > 1 else "If there is none, ")
                                 + first[k][0].lower() + first[k][1:] for i, k in enumerate(kinds[1:], 1)]
    return " ".join(lines) + (f" Send ONE: say its kind ({' / '.join(kinds)}), its source_url, and its licence"
                              + (' (found) or origin "made".' if "made" in kinds else "."))


def _git(*args, timeout=90):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=timeout)


def available():
    return (REPO / ".git").exists()


def _tidy(t):
    return re.sub(r"\s*,(\s*,)+", ",", re.sub(r"\s+", " ", STYLE.sub("", str(t or "")))).strip(" ,.-")


def send(video_id, needs, target_dir):
    """needs: [{n, query, shot, person}] -> the batch record {video, requests: {n: entry}} (saved by the caller), or None.
    Named people first, one search term asked once; no count cap (owner 2026-12-16). One open ask per beat covers a
    clip, a found still or (not for a named person) an image Koda makes. Never raises."""
    try:
        if not available() or not needs:
            return None
        if is_off("picture"):
            log(f"Koda: {len(needs)} picture ask(s) not sent - picture asks are off for this job ({OFF['picture']})")
            return None
        seen, people, rest = set(), [], []
        for x in needs:
            k = re.sub(r"\W+", " ", str(x.get("query") or "").lower()).strip()
            if not k or k in seen:
                continue
            seen.add(k)
            (people if x.get("person") else rest).append(x)
        asked = people + rest
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        entries = {}
        for x in asked:
            rid = f"factory_{video_id}_s{int(x['n']):02d}"
            q = _tidy(x["query"])[:90]
            kinds = kinds_on(bool(x.get("person")))
            if not kinds:
                continue
            e = {"request_id": rid, "beat": f"s{int(x['n']):02d}", "kind": "explainer", "query": q,
                 "shot": _tidy(x.get("shot"))[:300], "orient": "landscape", "min_secs": 5, "min_height": 240,
                 "prefer_height": 1080, "low_res_ok": True, "licence": LICENCE,
                 "kinds": kinds, "ask": _ask(q, kinds),
                 "people_allowed": True,
                 "fallback_used": "planned", "target_path": str(target_dir / f"koda_s{int(x['n']):02d}.mp4"),
                 "target_image_path": str(target_dir / f"koda_s{int(x['n']):02d}.jpg")}
            if x.get("person"):
                p = x["person"]
                what = {"video": (f"a free video of {p} - {q} - that allows commercial use (public domain, CC0 or CC BY; "
                                  f"government / press-pool / archive footage is ideal)"),
                        "still": f"a found photo of {p} under such a licence"}
                e.update(person=p, must_show=p, unmodified=True,
                         ask=(f"Find {' or else '.join(what[k] for k in kinds)}. It must show {p} themself, never a "
                              f"lookalike or an actor, and never a made image. Say its kind ({' / '.join(kinds)}), "
                              f"source_url and licence. It will be used with credit."))
            entries[int(x["n"])] = e
        if not entries:
            return None
        _git("pull", "--rebase", "--autostash")
        stamp, files = time.strftime("%H%M%S"), []
        reqs = list(entries.values())
        for k in range(0, len(reqs), BATCH_SIZE):
            bid = f"factory_{video_id}_{stamp}" + (f"_{k // BATCH_SIZE + 1}" if len(reqs) > BATCH_SIZE else "")
            out = REPO / "stock_requests" / f"{bid}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"schema": BATCH, "batch_id": bid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                       "job_id": f"factory_{video_id}", "requests": reqs[k:k + BATCH_SIZE]}, indent=1),
                           encoding="utf-8")
            _git("add", f"stock_requests/{out.name}")
            files.append(bid)
        _git("commit", "-m", f"stock requests factory_{video_id}: {len(reqs)} scene(s) in {len(files)} batch(es)")
        p = _git("push")
        if p.returncode != 0:
            _git("pull", "--rebase", "--autostash")
            p = _git("push")
        log(f"Koda: {len(reqs)} picture ask(s) in {len(files)} batch(es)"
            + ("" if p.returncode == 0 else f" - push failed ({(p.stderr or '')[:100]}); Koda will not see them"))
        if p.returncode != 0:
            switch_off("picture", "the ask could not be pushed")
            return None
        return {"video": video_id, "batches": files, "at": time.time(), "requests": {str(k): v for k, v in entries.items()}}
    except Exception as e:
        log(f"Koda: batch not sent ({type(e).__name__}: {str(e)[:120]})")
        return None


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _decodes(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True)
    return r.returncode == 0 and "," in r.stdout


def _same(a, b):
    return bool(b) and str(a).lower().replace("/", "\\") == str(b).lower().replace("/", "\\")


def result_kind(e, res):
    """video / still / made: what Koda sent (her `kind`, else `origin`, else the file it went to). Made = AI-made."""
    k = str(res.get("kind") or "").lower().strip()
    if k in KINDS:
        return k
    if MADE_ORIGIN.search(str(res.get("origin") or "")):
        return "made"
    return "still" if _same(res.get("target_path"), e.get("target_image_path")) else "video"


def verify(e, res):
    """A delivered result -> (ok, why): the file is at our target path for its kind, bytes + sha256 match, it decodes,
    the licence allows commercial use (found), no made image for a named person."""
    p = Path(res.get("target_path") or "")
    if res.get("schema") != RESULT:
        return False, "not a stock-result/1 file"
    kind = result_kind(e, res)
    want = e["target_path"] if kind == "video" else e.get("target_image_path")
    if kind not in (e.get("kinds") or ["video"]):
        return False, f"a {kind} was not asked for this beat"
    if not _same(p, want):
        return False, f"delivered to {p}, not {want}"
    if not p.is_file():
        return False, "the file is not at target_path"
    if kind != "made" and NONCOMMERCIAL.search(str(res.get("licence") or res.get("license") or "")):
        return False, f"licence does not allow commercial use ({res.get('licence')})"
    if res.get("bytes") and p.stat().st_size != int(res["bytes"]):
        return False, "byte count differs"
    if res.get("sha256") and _sha256(p) != str(res["sha256"]).lower():
        return False, "sha256 differs"
    if not _decodes(p):
        return False, f"the {'clip' if kind == 'video' else 'image'} does not decode"
    return True, "verified"


def credit(res, kind="video"):
    if kind == "made":
        return "Image: AI-generated"
    src = str(res.get("source") or "stock").strip()
    lic = str(res.get("licence") or res.get("license") or "").strip()
    url = res.get("page_url") or res.get("source_url")
    return f"{'Video' if kind == 'video' else 'Photo'}: {src}" + (f", {lic}" if lic else "") + (f" ({url})" if url else "")


def collect(batch, wait_s=480, every=30, got=None, stop=None):
    """Wait (at most wait_s) for Koda's answers to `batch` -> {n: (path, result)} of verified deliveries. Answers that
    are not_found / error / unverifiable are logged and left out. Never raises. `got` (a dict) is filled as answers come,
    and a set `stop` event ends the wait early - so a caller can run it beside other work and take what has come."""
    got, done = ({} if got is None else got), set()
    if not batch:
        return got
    errors = []   # the kind each error was about (None = the whole ask)
    reqs = {int(k): v for k, v in (batch.get("requests") or {}).items()}
    t0 = time.time()
    while True:
        try:
            _git("pull", "--rebase", "--autostash", timeout=60)
        except Exception:
            pass
        for n, e in reqs.items():
            if n in done:
                continue
            rf = REPO / "stock_results" / f"{e['request_id']}.json"
            if not rf.is_file():
                continue
            done.add(n)
            try:
                res = json.loads(rf.read_text(encoding="utf-8-sig"))   # her files can carry a BOM
            except ValueError:
                log(f"[{n:02d}] Koda: unreadable result")
                errors.append(None)
                continue
            if res.get("status") != "delivered":
                note = str(res.get("notes") or res.get("error") or "")
                log(f"[{n:02d}] Koda: {res.get('status')} ({note[:80]})")
                fk = _failed_kind(res, note)
                if res.get("status") == "rate_limited" or RATE.search(note):
                    switch_off(fk or "picture", f"rate limit ({note[:80]})")
                elif res.get("status") == "error":
                    errors.append(fk)
                    if fk and errors.count(fk) >= 2:   # the same kind failed twice: that kind is off
                        switch_off(fk, f"{fk} failed twice ({note[:80]})")
                continue
            kind = result_kind(e, res)
            ok, why = verify(e, res)
            log(f"[{n:02d}] Koda: {kind} {res.get('source')} {res.get('licence') or res.get('license') or res.get('origin') or ''} - {why}")
            if ok:
                res["kind"] = kind
                got[n] = (Path(res["target_path"]), res)
        if is_off("picture"):
            break
        if len(done) == len(reqs):
            break
        left = wait_s - (time.time() - t0)
        if stop is not None and stop.is_set():
            log(f"Koda: {len(reqs) - len(done)} request(s) still open - the run did not wait for them")
            break
        if left <= 0:
            log(f"Koda: {len(reqs) - len(done)} request(s) still open after {wait_s // 60} min - those scenes go on down the rungs")
            if not done:
                switch_off("picture", f"0 of {len(reqs)} answered in {wait_s // 60} min")
            break
        if stop is not None:
            stop.wait(min(every, left))
        else:
            time.sleep(min(every, left))
    if not got and done and len(done) == len(reqs) and len(errors) == len(done):
        if errors[0] and all(k == errors[0] for k in errors):
            switch_off(errors[0], f"all {len(done)} answer(s) were {errors[0]} errors")
        else:
            switch_off("picture", f"all {len(done)} answer(s) were errors")
    return got


def cancel(rids, why=""):
    """Grok Bot's #53 review: tell Koda to skip requests we no longer need (the beat locked, or the job ended) - one
    stock_requests/cancel_<request_id>.json each, in one commit. A cancel only means "skip it if you have not started";
    an answer that comes anyway is ignored. Requests already answered or cancelled are left alone. -> how many were
    cancelled. Never raises."""
    try:
        if not available():
            return 0
        rids = [r for r in dict.fromkeys(rids or []) if r]
        if not rids:
            return 0
        _git("pull", "--rebase", "--autostash")
        d = REPO / "stock_requests"
        d.mkdir(parents=True, exist_ok=True)
        new = []
        for rid in rids:
            f = d / f"cancel_{rid}.json"
            if f.is_file() or (REPO / "stock_results" / f"{rid}.json").is_file():
                continue
            f.write_text(json.dumps({"schema": "stock-cancel/1", "request_id": rid, "why": str(why)[:120],
                                     "at": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")
            _git("add", f"stock_requests/{f.name}")
            new.append(rid)
        if not new:
            return 0
        _git("commit", "-m", f"cancel {len(new)} request(s): {str(why)[:60]}")
        p = _git("push")
        if p.returncode != 0:
            _git("pull", "--rebase", "--autostash")
            p = _git("push")
        log(f"Koda: {len(new)} request(s) cancelled ({why})" + ("" if p.returncode == 0 else " - push failed"))
        return len(new)
    except Exception as e:
        log(f"Koda: cancel not sent ({type(e).__name__}: {str(e)[:100]})")
        return 0


# --- video inspector (owner via Grok Bot, 2026-12-16: "Koda checks clips with ChatGPT") --------------------------------
# One clip per request, kind "video_qc". Koda opens the clip on this PC, asks ChatGPT (her own session - the factory
# never calls ChatGPT or the OpenAI API) and writes stock-result/1 with status "delivered" and verdict PASS or REJECT
# plus a reason. The request carries the beat's prompt and the clip's path only: nothing personal (public repo).
QC_KIND = "video_qc"
VERDICT = re.compile(r"\b(PASS|REJECT)\b")


def qc_request(rid, clip, prompt, narration="", avoid="", people=(), real=False):
    """The request entry for one clip (no I/O). real: licensed real footage (stock, archive, a person's photo, the
    owner's own clip) - the people the beat names may appear in it. An AI-made clip (Flow, ImageBot, Grok, Cloudflare,
    STAGE ...) may show NO recognisable real person, the named ones included (Grok Bot's ruling, 2026-12-16: an AI
    face standing in for a real named person is what the owner's people rule forbids)."""
    # Tariq's ruling, 2026-12-16 (koda_notes/qc_criteria_override.md): the criterion is PROMPT CORRECTNESS - near
    # enough is a PASS; only a wrong subject or a wrong person is a REJECT. Licence-free real footage of a known
    # person is GREEN. An AI-made clip showing a recognisable real known person stays a REJECT. Koda is the final
    # judge: ChatGPT's verdict is advice, and its raw verdict/reason go in notes.
    who = ", ".join(str(x) for x in people if str(x).strip())
    if real:
        rule = ("This is licensed real footage: a known or famous person in it is fine (GREEN) - never reject for "
                "recognisability alone" + (f"; if the beat names {who}, a different person shown is a wrong person" if who else ""))
    else:
        rule = ("This clip is AI-made: ANY recognisable real, known person is a REJECT"
                + (f", {who} included (an AI likeness of a named person is not allowed)" if who else "")
                + "; a described, unnamed person type is fine")
    ask = ("VIDEO CHECK. Open the clip at clip_path, show it to ChatGPT with the beat prompt below, and judge PROMPT "
           "CORRECTNESS: does the clip fit the prompt? Not strictly - near enough is a PASS. REJECT only for a wrong "
           "subject (the prompt's main subject is missing or something else is shown, e.g. a high-school diploma for a "
           "building certificate), a wrong person (e.g. a different man in the same suit), or an avoid-list item that "
           "is clearly the focus. " + rule + ". You (Koda) are the final judge: ChatGPT's verdict is advice; if the clip "
           "is good enough, give PASS. Write the stock-result/1 JSON with status 'delivered', 'verdict' (your final "
           "PASS or REJECT), 'reason' (2-3 sentences: what the clip shows, what the prompt asked for, the deciding "
           "point) and ChatGPT's own verdict and reason in 'notes'. Do not edit, move or delete the clip.")
    return {"request_id": rid, "kind": QC_KIND, "ask": ask, "clip_path": str(clip), "clip_kind": "real" if real else "ai",
            "prompt": " ".join(str(prompt or "").split())[:900], "narration": " ".join(str(narration or "").split())[:600],
            "avoid": " ".join(str(avoid or "").split())[:300], "people_named": who[:200],
            "deliver": "the stock-result/1 JSON only (verdict + reason)", "target_path": str(clip)}


def qc_verdict(res):
    """A stock-result/1 dict -> ("PASS" | "REJECT" | None, reason). The verdict is Koda's final one (after her
    override of ChatGPT); ChatGPT's own verdict is in res["notes"] (qc_ask passes it on)."""
    if not isinstance(res, dict) or res.get("schema") != RESULT:
        return None, "not a stock-result/1 file"
    if res.get("status") not in ("delivered", "done", "ok"):
        return None, f"{res.get('status')}: {str(res.get('notes') or res.get('error') or '')[:160]}"
    v = str(res.get("verdict") or "").strip().upper()
    if v not in ("PASS", "REJECT"):
        m = VERDICT.search(str(res.get("notes") or "").upper())
        v = m.group(1) if m else ""
    why = str(res.get("reason") or res.get("notes") or "")[:300]
    return (v or None), (why if v else f"no verdict in the answer ({why[:120]})")


# Grok Bot's speed spec 2026-12-16, item 2: up to 4 clips per message, each labelled with its beat id and line, and
# one fixed reply line per clip: "<beat_id> | PASS or REJECT | reason". Only those lines are read.
QC_BATCH_KIND = "video_qc_batch"
QC_BATCH_MAX = 4
QC_LINE = re.compile(r"^\W*(?:beat\s*)?(s?\d{1,3})\s*\|\s*(PASS|REJECT)\s*\|\s*(.*?)\s*$", re.I | re.M)


def beat_id(n):
    return f"s{int(n):02d}"


def qc_batch_request(rid, items):
    """One message for up to QC_BATCH_MAX clips. items: [{n, clip, prompt, narration, avoid, people, real}]."""
    clips = []
    for x in items[:QC_BATCH_MAX]:
        one = qc_request(f"{rid}_{beat_id(x['n'])}", x["clip"], x.get("prompt", ""), x.get("narration", ""),
                         x.get("avoid", ""), x.get("people", ()), bool(x.get("real")))
        clips.append({"beat_id": beat_id(x["n"]), "clip_path": one["clip_path"], "clip_kind": one["clip_kind"],
                      "prompt": one["prompt"], "line": one["narration"], "avoid": one["avoid"],
                      "people_named": one["people_named"], "criteria": one["ask"].split("VIDEO CHECK. ", 1)[-1]})
    ask = (f"VIDEO CHECK, {len(clips)} clip(s) in ONE ChatGPT message. Attach every clip, each labelled with its "
           "beat_id and line, and judge each one against its own prompt by its own criteria (in 'criteria'). You (Koda) "
           "are the final judge. Answer with EXACTLY one line per clip and nothing else, in this form:\n"
           "<beat_id> | PASS or REJECT | <2-3 sentences: what the clip shows, what the prompt asked for, the deciding "
           "point>\nPut those lines in the stock-result/1 JSON's 'reply' (status 'delivered'), and ChatGPT's own "
           "answer in 'notes'. Do not edit, move or delete the clips.")
    return {"request_id": rid, "kind": QC_BATCH_KIND, "ask": ask, "clips": clips,
            "deliver": "the stock-result/1 JSON with 'reply' (one line per clip)", "target_path": clips[0]["clip_path"] if clips else ""}


def parse_qc_lines(text, beats):
    """The fixed reply lines -> {beat_id: (verdict, reason)} for the asked beats only. A clip with no line that parses
    is left out (the caller records it as "(no reason given)"); page chrome never reaches a reason (video_qc cleans)."""
    want, out = set(beats), {}
    for m in QC_LINE.finditer(str(text or "")):
        b = m.group(1).lower()
        b = b if b.startswith("s") else beat_id(int(b))
        if b in want and b not in out:
            out[b] = (m.group(2).upper(), m.group(3))
    return out


def qc_batch_ask(rid, items, timeout_s=720, every=15, stop=None):
    """Ask Koda to check up to 4 clips in one message and wait -> ({beat_id: (verdict, reason)}, raw reply, secs, why).
    An empty dict = no verdicts (timeout, error, nothing parsed): `why` says which. Never raises."""
    t0 = time.time()
    beats = [beat_id(x["n"]) for x in items[:QC_BATCH_MAX]]
    try:
        if not available():
            return {}, "", 0.0, "the claude-exchange repo is not on this PC"
        _git("pull", "--rebase", "--autostash")
        out = REPO / "stock_requests" / f"{rid}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"schema": BATCH, "batch_id": rid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "job_id": rid.rsplit("_b", 1)[0], "requests": [qc_batch_request(rid, items)]},
                                  indent=1), encoding="utf-8")
        _git("add", f"stock_requests/{out.name}")
        _git("commit", "-m", f"video check {rid} ({len(beats)} clip(s))")
        p = _git("push")
        if p.returncode != 0:
            _git("pull", "--rebase", "--autostash")
            p = _git("push")
        if p.returncode != 0:
            return {}, "", round(time.time() - t0, 1), f"push failed ({(p.stderr or '')[:100]})"
        rf = REPO / "stock_results" / f"{rid}.json"
        while time.time() - t0 < timeout_s:
            if stop is not None and stop.is_set():
                return {}, "", round(time.time() - t0, 1), "stopped"
            time.sleep(min(every, max(1, timeout_s - (time.time() - t0))))
            try:
                _git("pull", "--rebase", "--autostash", timeout=60)
            except Exception:
                pass
            if not rf.is_file():
                continue
            try:
                res = json.loads(rf.read_text(encoding="utf-8-sig"))
            except ValueError:
                continue
            if res.get("schema") != RESULT or res.get("status") not in ("delivered", "done", "ok"):
                return {}, str(res.get("notes") or "")[:2000], round(time.time() - t0, 1), \
                    f"{res.get('status')}: {str(res.get('notes') or res.get('error') or '')[:160]}"
            raw = "\n".join(str(res.get(k) or "") for k in ("reply", "reason") if res.get(k))
            got = parse_qc_lines(raw, beats)
            for v in res.get("verdicts") or []:   # a structured answer is read too
                b = str(v.get("beat_id") or "").lower()
                if b in beats and b not in got and str(v.get("verdict") or "").upper() in ("PASS", "REJECT"):
                    got[b] = (str(v["verdict"]).upper(), str(v.get("reason") or ""))
            return got, raw[:4000], round(time.time() - t0, 1), "" if got else "no reply line parsed"
        return {}, "", round(time.time() - t0, 1), f"timeout after {timeout_s} s"
    except Exception as e:
        return {}, "", round(time.time() - t0, 1), f"{type(e).__name__}: {str(e)[:120]}"


def stock_open(max_age_s=1200, now=None):
    """Stock asks (factory or Studio) still waiting for Koda: request ids from stock_requests/ younger than max_age_s
    with no result yet. Video checks wait behind them (Grok Bot 2026-12-16: stock first, QC waits). Never raises."""
    now = now or time.time()
    out = []
    try:
        for f in (REPO / "stock_requests").glob("*.json"):
            if f.name.startswith(("qc_", "info_")) or now - f.stat().st_mtime > max_age_s:
                continue
            try:
                reqs = json.loads(f.read_text(encoding="utf-8-sig")).get("requests") or []
            except ValueError:
                continue
            out += [r["request_id"] for r in reqs if r.get("kind") != QC_KIND and r.get("request_id")
                    and not (REPO / "stock_results" / f"{r['request_id']}.json").is_file()]
    except OSError:
        pass
    return out


def qc_ask(rid, clip, prompt, narration="", avoid="", people=(), timeout_s=180, every=15, stop=None, real=False):
    """Ask Koda to check ONE clip and wait for her verdict -> (verdict | None, reason, secs). None = no verdict
    (not sent, timeout, error); the caller keeps the clip. Never raises."""
    t0 = time.time()
    try:
        if not available():
            return None, "the claude-exchange repo is not on this PC", 0.0
        _git("pull", "--rebase", "--autostash")
        out = REPO / "stock_requests" / f"{rid}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"schema": BATCH, "batch_id": rid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "job_id": rid.rsplit("_s", 1)[0],
                                   "requests": [qc_request(rid, clip, prompt, narration, avoid, people, real)]}, indent=1),
                       encoding="utf-8")
        _git("add", f"stock_requests/{out.name}")
        _git("commit", "-m", f"video check {rid}")
        p = _git("push")
        if p.returncode != 0:
            _git("pull", "--rebase", "--autostash")
            p = _git("push")
        if p.returncode != 0:
            return None, f"push failed ({(p.stderr or '')[:100]})", round(time.time() - t0, 1)
        rf = REPO / "stock_results" / f"{rid}.json"
        while time.time() - t0 < timeout_s:
            if stop is not None and stop.is_set():
                return None, "stopped", round(time.time() - t0, 1)
            time.sleep(min(every, max(1, timeout_s - (time.time() - t0))))
            try:
                _git("pull", "--rebase", "--autostash", timeout=60)
            except Exception:
                pass
            if rf.is_file():
                try:
                    res = json.loads(rf.read_text(encoding="utf-8-sig"))
                except ValueError:
                    continue   # half-written: the next pull has it whole
                v, why = qc_verdict(res)
                return v, why, round(time.time() - t0, 1), {"notes": str(res.get("notes") or "")[:2000],
                                                             "koda_source": res.get("source")}
        return None, f"timeout after {timeout_s} s", round(time.time() - t0, 1)
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:120]}", round(time.time() - t0, 1)
