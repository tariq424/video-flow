"""
video_qc.py - the Koda video inspector (owner via Grok Bot, 2026-12-16: "Koda checks clips with ChatGPT").

Koda opens each clip, asks ChatGPT whether it matches its beat prompt, and answers PASS or REJECT with a reason
(koda_exchange.qc_ask). The factory never calls ChatGPT or the OpenAI API itself: no key, nothing paid.

What is checked: the final CLIP of each beat (stock, Koda, Veo, STAGE), flagged beats first. Stills keep the local
vision check.

Modes (settings video_qc_mode, video_qc_timeout_s):
    off      - nothing is sent.
    shadow   - the default. Every verdict is logged next to the pipeline's pick and nothing changes. The checks run
               in a separate hidden process after the pictures are picked, so the job never waits for them.
    enforce  - after Tariq has read the shadow log. A REJECT sends the beat to the next rungs (the AI stills), and
               it never holds or stalls the beat.
Rules: one check at a time; a timeout or failure is "no verdict" and the beat keeps its clip; three failures in a
row turn the inspector off for the rest of the job (logged); no count cap on checks. Every verdict goes to
<workspace>/video_qc.json (this run), <workspace>/video_qc_log.jsonl (every run) and the beat's ladder.json trail.

    python video_qc.py run <job.json>      (started by start_shadow; not for hand use)
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODES = ("off", "shadow", "enforce")
FAILS_OFF = 3
# licensed real footage: the people a beat names may appear. Everything else (Flow/Veo, STAGE, ImageBot, Grok, Bing,
# Cloudflare, stylized, unknown) counts as AI-made: no recognisable real person at all.
REAL_SOURCES = {"stock", "photo", "own clip", "archive", "legal", "public-domain"}
FACTORY = "http://127.0.0.1:42078"


# Koda's helper has copied ChatGPT's page around the answer (D561): the prompt's placeholder and UI text, not a reason
CHROME = ("show more", "copy message", "share prompt", "edit message", "chatgpt can make mistakes", "latest response",
          "add files and more", "ask chatgpt", "visualizing video frames")
PLACEHOLDER = re.compile(r"<\s*one-line reason\s*>\.?", re.I)
BARE = re.compile(r"\b(verdict|pass(ed)?|reject(ed)?|green)\b", re.I)


def clean_reason(raw):
    """Koda's raw reason -> (cleaned, reason_missing). The text is cut at the first ChatGPT page phrase and the
    template placeholder is dropped; nothing real left = reason_missing (its verdict is not trusted yet)."""
    s = " ".join(str(raw or "").split())
    low = s.lower()
    cut = min([low.find(p) for p in CHROME if low.find(p) >= 0] or [len(s)])
    s = PLACEHOLDER.sub("", s[:cut]).strip(" .-:;,")
    if not BARE.sub("", s).strip(" .-:;,!"):   # only "PASS" / "REJECT" (Studio's fix, Grok Bot 2026-12-16)
        return "(no reason given)", True
    return (s, False) if len(s) >= 3 else ("(no reason given)", True)


# Tariq's ruling 2026-12-16: licence-free real footage of a known person is GREEN. A REJECT on a real clip whose
# reason is only that someone is recognisable / famous is overridden to PASS (Koda does this too; this is the backstop).
RECOG = re.compile(r"recogni[sz]|known (real )?person|famous|celebrit|public figure|real person|likeness|identifiable", re.I)
WRONG = re.compile(r"\bwrong\b|\bnot (the|a|an)\b|instead of|different (person|man|woman|subject|object)|missing|"
                   r"none of|absent|does not show|doesn'?t show|no sign|not visible|not shown|unrelated|avoid", re.I)


def recognisability_only(reason):
    r = str(reason or "")
    return bool(RECOG.search(r)) and not WRONG.search(r)


def is_real(source):
    return str(source or "").strip().lower() in REAL_SOURCES


def mode_of(c):
    m = str((c or {}).get("video_qc_mode") or "off").strip().lower()
    return m if m in MODES else "off"


LAST_NET = {"card", "cloudflare-unchecked"}   # stand-ins no judge passed


def select(item):
    """Grok Bot's speed spec, item 2: which final beats Koda checks -> (check, why).
    Checked: AI-made pictures and clips; last-net stand-ins (lit card, unchecked FLUX); a judge pass that was only
    "related" (2 of 3); real media that shows a named person. Skipped: real media that fully fits and shows no one."""
    src = str(item.get("source") or "").lower()
    if src in LAST_NET:
        return True, "a last-net stand-in"
    if not item.get("real"):
        return True, "AI-made"
    if item.get("people"):
        return True, "real media showing a named person"
    if item.get("partial"):
        return True, "the judge passed it as related only (2 of 3)"
    return False, "real media, full fit, no person"


def targets(rows, meta, t, info, flagged=(), trail=lambda n: [], clips_only=False):
    """The beats' final pictures and clips, each with select()'s answer -> [{n, clip, prompt, narration, avoid,
    people, source, real, partial, flagged, check, why}], flagged first. info(n) -> (avoid, people);
    trail(n) -> the beat's ladder lines (a "(related)" pass marks it partial)."""
    out = []
    for s in rows:
        clip = Path(t) / s["asset"]
        if not clip.is_file() or (clips_only and not s["asset"].endswith(".mp4")):
            continue
        avoid, people = info(s["n"])
        src = (meta.get(s["asset"]) or {}).get("source", "?")
        oks = [x for x in trail(s["n"]) if ": ok (" in str(x)]
        x = {"n": s["n"], "clip": str(clip), "prompt": s.get("prompt", ""), "narration": s.get("narration", ""),
             "avoid": avoid or "", "people": list(people or []), "source": src, "flagged": s["n"] in set(flagged),
             "real": is_real(src), "partial": bool(oks) and "(related)" in str(oks[-1])}
        x["check"], x["why"] = select(x)
        out.append(x)
    out.sort(key=lambda x: (not x["flagged"], x["n"]))
    return out


def skipped_record(job_id, x, mode):
    return {"job": job_id, "n": x["n"], "source": x.get("source"), "flagged": x.get("flagged", False), "mode": mode,
            "clip": x["clip"], "clip_kind": "real" if x.get("real") else "ai", "verdict": None, "skipped": True,
            "reason": f"skipped - {x.get('why', '')}", "secs": 0.0, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}


class Inspector:
    """One message at a time. By default up to 4 clips per message (ask_batch, koda_exchange.qc_batch_ask:
    (rid, items, timeout_s=, stop=) -> ({beat_id: (verdict, reason)}, raw, secs, why)). With `ask` (one clip per
    message: (rid, clip, prompt, narration, avoid, people, timeout_s=) -> (verdict|None, why, secs)) it checks singly."""

    def __init__(self, job_id, mode="shadow", timeout_s=180, ask=None, log=print, stop=None, ask_batch=None):
        if ask is None and ask_batch is None:
            import koda_exchange as kx
            ask_batch = kx.qc_batch_ask
        self.job_id, self.mode, self.timeout_s, self.ask, self.log = job_id, mode, int(timeout_s), ask, log
        self.ask_batch = ask_batch
        self.single = None   # why batches were given up for this job (Koda does not answer them yet)
        self.stop = stop   # anything with is_set(): the background run's stop file
        self.fails, self.off, self.records, self.batches = 0, None, [], []

    def check_batch(self, items):
        """Up to 4 items in one message -> their records (also kept in self.records). A batch with no parsed verdict
        counts as one failure towards the off switch; a clip without a parsed line is "(no reason given)"."""
        if self.ask_batch is None or self.single:
            return [self.check(x) for x in items]
        import koda_exchange as kx
        items = items[:kx.QC_BATCH_MAX]
        k = len(self.batches) + 1
        base = {"job": self.job_id, "mode": self.mode, "batch": k, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        recs = [dict(base, n=x["n"], source=x.get("source"), flagged=x.get("flagged", False), clip=x["clip"],
                     clip_kind="real" if x.get("real") else "ai", why_checked=x.get("why", ""), verdict=None,
                     reason="", secs=0.0) for x in items]
        if self.off:
            for r in recs:
                r["reason"] = f"inspector off for this job: {self.off}"
        else:
            try:
                kw = {"timeout_s": self.timeout_s}
                if self.stop is not None:
                    kw["stop"] = self.stop
                got, raw, secs, why = self.ask_batch(f"qc_{self.job_id}_b{k:02d}", items, **kw)
            except Exception as e:
                got, raw, secs, why = {}, "", 0.0, f"{type(e).__name__}: {str(e)[:120]}"
            self.batches.append({"batch": k, "clips": len(items), "secs": secs, "parsed": len(got), "why": why})
            for x, r in zip(items, recs):
                r.update(secs=secs, batch_secs=secs, raw=str(raw)[:2000])
                hit = got.get(kx.beat_id(x["n"]))
                if hit:
                    v, reason = hit
                    clean, missing = clean_reason(reason)
                    r.update(verdict=v, reason=clean[:300], reason_missing=missing)
                    if v == "REJECT" and x.get("real") and recognisability_only(clean):
                        self.log(f"[{x['n']:02d}] video QC: REJECT flipped to PASS (real footage, recognisability only): {clean[:160]}")
                        r.update(verdict="PASS", overridden="REJECT", reason_original=clean[:300],
                                 reason=f"GREEN - a known person in licensed real footage is cleared (Tariq, 2026-12-16): {clean}"[:300])
                elif got:
                    r.update(verdict=None, reason="(no reason given)", reason_missing=True)
                else:
                    r["reason"] = str(why)[:300]
            if not got and len(self.batches) == 1 and self.ask is None:
                # Grok Bot 2026-12-16: Koda may not know batches yet - the FIRST batch giving nothing switches this
                # job to single video_qc asks (the next job tries batches again); its clips are asked singly now
                import koda_exchange as kx2
                self.single = f"the first batch gave no verdict ({str(why)[:100]})"
                self.log(f"VIDEO QC: BATCHES OFF FOR THIS JOB - {self.single}; one clip per message from here on")
                self.ask = kx2.qc_ask
                return [self.check(x) for x in items]
            if got:
                self.fails = 0
            else:
                self.fails += 1
                if self.fails >= FAILS_OFF:
                    self.off = f"{FAILS_OFF} batches in a row gave no verdict (last: {str(why)[:100]})"
                    self.log(f"video QC: off for the rest of this job - {self.off}")
        for r in recs:
            self.records.append(r)
            self.log(f"[{r['n']:02d}] video QC ({self.mode}, batch {k}): {r['verdict'] or 'no verdict'} - "
                     f"{r['reason'][:140]} ({r['secs']} s)")
        return recs

    def check(self, item):
        """-> the verdict record (also kept in self.records)."""
        rec = {"job": self.job_id, "n": item["n"], "source": item.get("source"), "flagged": item.get("flagged", False),
               "mode": self.mode, "clip": item["clip"], "clip_kind": "real" if item.get("real") else "ai",
               "verdict": None, "reason": "", "secs": 0.0,
               "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if self.off:
            rec["reason"] = f"inspector off for this job: {self.off}"
        else:
            rid = f"qc_{self.job_id}_s{int(item['n']):02d}"
            try:
                kw = {"timeout_s": self.timeout_s, "real": bool(item.get("real"))}
                if self.stop is not None:
                    kw["stop"] = self.stop
                got = self.ask(rid, item["clip"], item.get("prompt", ""), item.get("narration", ""),
                               item.get("avoid", ""), item.get("people", ()), **kw)
                v, why, secs = got[:3]
                extra = got[3] if len(got) > 3 and isinstance(got[3], dict) else {}
            except Exception as e:   # the ask never raises, but a check must never stop a job
                v, why, secs, extra = None, f"{type(e).__name__}: {str(e)[:120]}", 0.0, {}
            clean, missing = clean_reason(why) if v else (str(why), False)
            rec.update(verdict=v, reason=clean[:300], secs=secs, raw=str(why)[:2000], reason_missing=missing)
            if extra.get("notes"):   # ChatGPT's own verdict and reason (Koda's verdict is the final one)
                rec["koda_notes"] = extra["notes"]
            if v == "REJECT" and item.get("real") and recognisability_only(clean):
                log_line = f"[{item['n']:02d}] video QC: REJECT flipped to PASS (real footage, recognisability only): {clean[:160]}"
                self.log(log_line)
                rec.update(verdict="PASS", overridden="REJECT", reason_original=clean[:300],
                           reason=f"GREEN - a known person in licensed real footage is cleared (Tariq, 2026-12-16): {clean}"[:300])
            if v is None:
                self.fails += 1
                if self.fails >= FAILS_OFF:
                    self.off = f"{FAILS_OFF} checks in a row gave no verdict (last: {str(why)[:100]})"
                    self.log(f"video QC: off for the rest of this job - {self.off}")
            else:
                self.fails = 0
        self.records.append(rec)
        self.log(f"[{item['n']:02d}] video QC ({self.mode}): {rec['verdict'] or 'no verdict'} - {rec['reason'][:140]}"
                 f" ({rec['secs']} s)")
        return rec


def trail_line(rec):
    return (f"video qc ({rec['mode']}): {rec['verdict'] or 'no verdict'} - {str(rec['reason'])[:160]} ({rec['secs']} s)"
            + (" -> next rung" if rec["mode"] == "enforce" and rec["verdict"] == "REJECT" else ""))


def save(t, records, ladder_mtime=None):
    """Write this run's verdicts, add them to the running log, and to ladder.json's trails (only while ladder.json
    is still this run's: a later job may have written its own)."""
    t = Path(t)
    if not records:
        return
    cur = t / "video_qc.json"
    old = []
    try:
        old = json.loads(cur.read_text(encoding="utf-8")) if cur.is_file() else []
        old = [r for r in old if r.get("job") == records[0]["job"]]
    except ValueError:
        old = []
    cur.write_text(json.dumps(old + records, indent=1), encoding="utf-8")
    with open(t / "video_qc_log.jsonl", "a", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    lf = t / "ladder.json"
    try:
        if lf.is_file() and (ladder_mtime is None or abs(lf.stat().st_mtime - ladder_mtime) < 1e-3):
            lad = json.loads(lf.read_text(encoding="utf-8"))
            for r in records:
                lad.setdefault(str(r["n"]), {"tried": []}).setdefault("tried", []).append(trail_line(r))
            lf.write_text(json.dumps(lad, indent=1), encoding="utf-8")
    except (OSError, ValueError):
        pass


def summary(records, batches=()):
    """Counts; a verdict without a real reason is counted apart (not trusted for the switch to enforce yet);
    skipped beats and the time per batch are reported too."""
    k = {"PASS": 0, "REJECT": 0, None: 0}
    bare = skipped = noreason = 0
    for r in records:
        if r.get("skipped"):
            skipped += 1
            continue
        if r.get("verdict") and r.get("reason_missing"):
            bare += 1
            continue
        if not r.get("verdict") and r.get("reason") == "(no reason given)":
            noreason += 1
        k[r["verdict"]] = k.get(r["verdict"], 0) + 1
    secs = [b["secs"] for b in batches if b.get("secs")]
    return (f"{len(records) - skipped} checked, {skipped} skipped: {k['PASS']} PASS, {k['REJECT']} REJECT, "
            f"{k[None]} no verdict ({noreason} '(no reason given)')"
            + (f", {bare} verdict(s) without a reason (not counted)" if bare else "")
            + (f"; {len(secs)} batch(es), {sum(secs) / len(secs):.0f} s each on average, longest {max(secs):.0f} s"
               if secs else ""))


class StopFile:
    """is_set() once <dir>/STOP exists (another process asks this run to stop)."""

    def __init__(self, d):
        self.f = Path(d) / "STOP"

    def is_set(self):
        return self.f.is_file()

    def set(self, why=""):
        self.f.write_text(str(why), encoding="utf-8")


def factory_job():
    """The factory job running now -> (id, None), or (None, None) when it cannot be read."""
    try:
        import urllib.request
        with urllib.request.urlopen(FACTORY + "/queue", timeout=5) as r:
            q = json.loads(r.read().decode("utf-8"))
        run = q.get("running")
        return (run.get("id") if isinstance(run, dict) else run), q
    except Exception:
        return None, None


def job_ended_badly(job_id):
    """True when the factory says this job was cancelled or failed (so its checks stop with it)."""
    if not job_id:
        return False
    _, q = factory_job()
    st = next((j.get("status") for j in (q or {}).get("jobs") or [] if j.get("id") == job_id), None)
    return st in ("cancelled", "failed")


def stop_running(t, why="a newer run started", log=print):
    """Ask the background run started earlier (if any) to stop: checks never pile up when Koda is slow."""
    rf = Path(t) / "video_qc" / "running.json"
    try:
        old = json.loads(rf.read_text(encoding="utf-8"))
        d = Path(old["dir"])
        if d.is_dir() and not (d / "DONE").is_file():
            StopFile(d).set(why)
            log(f"video QC: the earlier background run ({old.get('job')}) is asked to stop - {why}")
    except (OSError, ValueError, KeyError):
        pass


def start_shadow(t, job_id, items, timeout_s=180, log=print):
    """Copy the clips (the workspace is reused by the next job) and check them in a hidden process of their own, so
    the job goes on at once. -> the job file, or None when there is nothing to check. Any earlier background run is
    stopped first; this one stops by itself when its factory job is cancelled or fails, or at its deadline."""
    if not items:
        return None
    t = Path(t)
    stop_running(t, log=log)
    d = t / "video_qc" / job_id
    d.mkdir(parents=True, exist_ok=True)
    keep = []
    for x in items:
        if x.get("check") is False:   # skipped beats are only logged: nothing to copy
            keep.append(x)
            continue
        dst = d / f"scene_{int(x['n']):02d}{Path(x['clip']).suffix}"
        try:
            shutil.copyfile(x["clip"], dst)
        except OSError as e:
            log(f"[{x['n']:02d}] video QC: clip not copied ({e}) - not checked")
            continue
        keep.append(dict(x, clip=str(dst)))
    lf = t / "ladder.json"
    job = {"t": str(t), "job": job_id, "timeout_s": int(timeout_s), "items": keep,
           "ladder_mtime": lf.stat().st_mtime if lf.is_file() else None, "factory_job": factory_job()[0],
           "started": time.time(), "deadline": time.time() + len(keep) * (int(timeout_s) + 30) + 300}
    jf = d / "job.json"
    jf.write_text(json.dumps(job, indent=1), encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) \
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with open(d / "qc.log", "a", encoding="utf-8") as out:
        pr = subprocess.Popen([sys.executable, str(HERE / "video_qc.py"), "run", str(jf)], cwd=str(HERE), stdout=out,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    (t / "video_qc" / "running.json").write_text(json.dumps({"job": job_id, "dir": str(d), "pid": pr.pid}),
                                                 encoding="utf-8")
    checked = sum(1 for x in keep if x.get("check") is not False)
    log(f"video QC (shadow): {checked} clip(s) checked by Koda (batches of up to 4), {len(keep) - checked} skipped - "
        f"in the background, the job does not wait (verdicts: video_qc.json)")
    return jf


def wait_turn(stop, deadline, log=print, pending=None, every=30, sleep=time.sleep):
    """Video checks wait behind Koda's open stock asks (a running job's media comes first). -> True when it is our
    turn, False when stopped or past the deadline while waiting. `deadline` may be a callable (read on each turn)."""
    if pending is None:
        import koda_exchange as kx
        pending = kx.stock_open
    said = False
    while True:
        open_ = pending()
        if not open_:
            return True
        if stop.is_set() or time.time() > (deadline() if callable(deadline) else deadline):
            return False
        if not said:
            log(f"video QC: waiting behind {len(open_)} open stock ask(s) to Koda")
            said = True
        sleep(every)


def run_job(jf, ask=None, log=print, ended=job_ended_badly, pending=lambda: [], sleep=time.sleep):
    jf = Path(jf)
    job = json.loads(jf.read_text(encoding="utf-8"))
    stop = StopFile(jf.parent)
    insp = Inspector(job["job"], "shadow", job.get("timeout_s", 180), ask=ask, log=log, stop=stop)
    def why_stop():
        return ("asked to stop: " + stop.f.read_text(encoding="utf-8")[:100] if stop.is_set()
                else "past its deadline" if time.time() > job.get("deadline", float("inf"))
                else "its factory job was cancelled or failed" if ended(job.get("factory_job")) else "")

    skip = [x for x in job["items"] if x.get("check") is False]
    if skip:   # checked against skipped, in the log
        save(job["t"], [skipped_record(job["job"], x, "shadow") for x in skip])
    todo = [x for x in job["items"] if x.get("check") is not False]
    import koda_exchange as kx
    size = kx.QC_BATCH_MAX if insp.ask_batch else 1   # single-clip asks: one clip per message
    chunks = [todo[i:i + size] for i in range(0, len(todo), size)]
    for chunk in chunks:
        x = chunk[0]
        # Grok Bot 2026-12-16: time spent behind stock asks does not count - the deadline moves on by it; only a
        # hard cap (3x the planned time) ends a wait that never clears
        t_w = time.time()
        base = job.get("deadline", float("inf"))
        cap = base + 2 * max(0.0, base - job.get("started", base))
        turn = wait_turn(stop, lambda: min(cap, base + (time.time() - t_w)), log, pending, sleep=sleep)
        job["deadline"] = min(cap, base + (time.time() - t_w))
        why = why_stop() or ("" if turn else why_stop() or "it waited behind stock asks past its longest allowed time")
        if why:   # the scenes left are recorded as not checked, so a gap in video_qc.json says why
            log(f"video QC (shadow): stopped before scene {x['n']:02d} - {why}")
            rest = [y for c in chunks[chunks.index(chunk):] for y in c]
            save(job["t"], [{"job": job["job"], "n": y["n"], "source": y.get("source"), "flagged": y.get("flagged", False),
                             "mode": "shadow", "clip": y["clip"], "verdict": None, "reason": f"not checked - {why}",
                             "secs": 0.0, "at": time.strftime("%Y-%m-%dT%H:%M:%S")} for y in rest])
            break
        recs = insp.check_batch(chunk)
        save(job["t"], recs, job.get("ladder_mtime"))
        if job.get("ladder_mtime") is not None:   # our own write moved it: follow it, not a later job's
            lf = Path(job["t"]) / "ladder.json"
            job["ladder_mtime"] = lf.stat().st_mtime if lf.is_file() else None
    every = insp.records + [skipped_record(job["job"], x, "shadow") for x in skip]
    log(f"video QC (shadow) done: {summary(every, insp.batches)}")
    try:   # the QC time goes into the job's timing report (job_timing)
        import job_timing
        if job_timing.load(job["t"]):
            job_timing.add_stage(job["t"], "qc_s", sum(float(b.get("secs") or 0) for b in insp.batches),
                                 checks=len(insp.records), skipped=len(skip), batches=len(insp.batches),
                                 summary=summary(every, insp.batches))
    except Exception:
        pass
    (jf.parent / "DONE").write_text(summary(every, insp.batches), encoding="utf-8")
    return insp.records


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["run"] and len(a) == 2:
        sys.path.insert(0, str(HERE))
        import koda_exchange as kx
        run_job(a[1], log=lambda m: print(m, flush=True), pending=kx.stock_open)
    else:
        raise SystemExit(__doc__)
