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
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODES = ("off", "shadow", "enforce")
FAILS_OFF = 3


def mode_of(c):
    m = str((c or {}).get("video_qc_mode") or "off").strip().lower()
    return m if m in MODES else "off"


def targets(rows, meta, t, info, flagged=()):
    """The clips to check -> [{n, clip, prompt, narration, avoid, people, source, flagged}], flagged beats first.
    rows: the storyboard rows; info(n) -> (avoid, people) from the plan."""
    out = []
    for s in rows:
        clip = Path(t) / s["asset"]
        if not s["asset"].endswith(".mp4") or not clip.is_file():
            continue
        avoid, people = info(s["n"])
        out.append({"n": s["n"], "clip": str(clip), "prompt": s.get("prompt", ""), "narration": s.get("narration", ""),
                    "avoid": avoid or "", "people": list(people or []),
                    "source": (meta.get(s["asset"]) or {}).get("source", "?"), "flagged": s["n"] in set(flagged)})
    out.sort(key=lambda x: (not x["flagged"], x["n"]))
    return out


class Inspector:
    """One check at a time. ask(rid, clip, prompt, narration, avoid, people, timeout_s) -> (verdict|None, why, secs)."""

    def __init__(self, job_id, mode="shadow", timeout_s=180, ask=None, log=print):
        if ask is None:
            import koda_exchange as kx
            ask = kx.qc_ask
        self.job_id, self.mode, self.timeout_s, self.ask, self.log = job_id, mode, int(timeout_s), ask, log
        self.fails, self.off, self.records = 0, None, []

    def check(self, item):
        """-> the verdict record (also kept in self.records)."""
        rec = {"job": self.job_id, "n": item["n"], "source": item.get("source"), "flagged": item.get("flagged", False),
               "mode": self.mode, "clip": item["clip"], "verdict": None, "reason": "", "secs": 0.0,
               "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if self.off:
            rec["reason"] = f"inspector off for this job: {self.off}"
        else:
            rid = f"qc_{self.job_id}_s{int(item['n']):02d}"
            try:
                v, why, secs = self.ask(rid, item["clip"], item.get("prompt", ""), item.get("narration", ""),
                                        item.get("avoid", ""), item.get("people", ()), timeout_s=self.timeout_s)
            except Exception as e:   # the ask never raises, but a check must never stop a job
                v, why, secs = None, f"{type(e).__name__}: {str(e)[:120]}", 0.0
            rec.update(verdict=v, reason=str(why)[:300], secs=secs)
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


def summary(records):
    k = {"PASS": 0, "REJECT": 0, None: 0}
    for r in records:
        k[r["verdict"]] = k.get(r["verdict"], 0) + 1
    return f"{len(records)} clip(s): {k['PASS']} PASS, {k['REJECT']} REJECT, {k[None]} no verdict"


def start_shadow(t, job_id, items, timeout_s=180, log=print):
    """Copy the clips (the workspace is reused by the next job) and check them in a hidden process of their own, so
    the job goes on at once. -> the job file, or None when there is nothing to check."""
    if not items:
        return None
    t = Path(t)
    d = t / "video_qc" / job_id
    d.mkdir(parents=True, exist_ok=True)
    keep = []
    for x in items:
        dst = d / f"scene_{int(x['n']):02d}{Path(x['clip']).suffix}"
        try:
            shutil.copyfile(x["clip"], dst)
        except OSError as e:
            log(f"[{x['n']:02d}] video QC: clip not copied ({e}) - not checked")
            continue
        keep.append(dict(x, clip=str(dst)))
    lf = t / "ladder.json"
    job = {"t": str(t), "job": job_id, "timeout_s": int(timeout_s), "items": keep,
           "ladder_mtime": lf.stat().st_mtime if lf.is_file() else None}
    jf = d / "job.json"
    jf.write_text(json.dumps(job, indent=1), encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) \
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with open(d / "qc.log", "a", encoding="utf-8") as out:
        subprocess.Popen([sys.executable, str(HERE / "video_qc.py"), "run", str(jf)], cwd=str(HERE), stdout=out,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    log(f"video QC (shadow): {len(keep)} clip(s) sent to Koda one at a time, in the background - the job does not wait "
        f"(verdicts: video_qc.json)")
    return jf


def run_job(jf, ask=None, log=print):
    job = json.loads(Path(jf).read_text(encoding="utf-8"))
    insp = Inspector(job["job"], "shadow", job.get("timeout_s", 180), ask=ask, log=log)
    for x in job["items"]:
        rec = insp.check(x)
        save(job["t"], [rec], job.get("ladder_mtime"))
        if job.get("ladder_mtime") is not None:   # our own write moved it: follow it, not a later job's
            lf = Path(job["t"]) / "ladder.json"
            job["ladder_mtime"] = lf.stat().st_mtime if lf.is_file() else None
    log(f"video QC (shadow) done: {summary(insp.records)}")
    return insp.records


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["run"] and len(a) == 2:
        sys.path.insert(0, str(HERE))
        run_job(a[1], log=lambda m: print(m, flush=True))
    else:
        raise SystemExit(__doc__)
