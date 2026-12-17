"""
job_timing.py - where a factory job's time goes (Grok Bot's speed spec, 2026-12-16, item 1: "we can't cut time we
haven't measured").

Every rung call is timed where all of them pass through - the rung functions themselves (wrap) - and booked to the
beat whose ladder trail is current (visual_ladder.TRACE is set per beat before each rung). A call made for several
beats at once (a batch) is booked to "(batch)". The judge (visual_ladder.check) is counted per beat as well.
Phases (planning, candidate fetch, Flow, Koda, ...) are timed whole. Blender and the background video QC add their
own times when they finish (add_stage), and the report is written again each time.

Files in the workspace:
    timing.json           the raw records of the current job
    timing_report.md      the readable report (per beat, per rung, totals, beats over 90 s)
    timing_history/<job>.json   a copy per job (the workspace is reused by the next one)
"""

import functools
import json
import statistics
import threading
import time
from pathlib import Path

SLOW_BEAT_S = 90   # the spec's per-beat budget before the slow rungs
PREFETCH = "(prefetch)"   # calls made off the main thread: not booked to a beat


class Recorder:
    def __init__(self, t, beat_of=lambda: None, job=None):
        self.t = Path(t)
        self.beat_of = beat_of          # -> the beat the current call is for (int), or None for a batch
        self.calls = []                 # {beat, rung, secs, hit}
        self.phases = {}                # name -> seconds
        self.lock = threading.Lock()
        self.t0 = time.time()
        self.job = job or time.strftime("%Y%m%d_%H%M%S")
        self.wrapped = []
        self._tl = threading.local()

    # --- recording -----------------------------------------------------------------------------------------------
    def add(self, rung, secs, hit, beat="__current__", error=False, nested=False):
        b = self.beat_of() if beat == "__current__" else beat
        with self.lock:
            self.calls.append(dict({"beat": b, "rung": rung, "secs": round(float(secs), 2), "hit": bool(hit)},
                                   **({"error": True} if error else {}), **({"nested": True} if nested else {})))

    def add_wait(self, desc, holder, secs):
        """A wait for the shared GPU lock (interlock.ON_WAIT): booked to the beat it held up, with who held the GPU.
        It is not the beat's own work: per-beat seconds and the 90 s budget leave it out (Grok Bot, trial 2)."""
        b = self.beat_of() if threading.current_thread() is threading.main_thread() else PREFETCH
        with self.lock:
            self.calls.append({"beat": b, "rung": "gpu wait", "secs": round(float(secs), 2), "hit": False, "wait": True,
                               "holder": str(holder)[:120], "for": str(desc)[:80]})

    def wrap(self, module, name, rung=None, hit=bool):
        """Replace module.name with a timed copy (undone by unwrap)."""
        fn = getattr(module, name)
        if getattr(fn, "_timed", False):
            return
        rec, label = self, rung or name

        @functools.wraps(fn)
        def timed(*a, **k):
            # the beat is fixed when the call STARTS (Grok Bot's review): a call from another thread (prefetch,
            # parallel makers) cannot tell whose trail is current, so it is booked to "(prefetch)", never guessed
            beat = rec.beat_of() if threading.current_thread() is threading.main_thread() else PREFETCH
            depth = getattr(rec._tl, "depth", 0)   # a rung inside another (stock video -> judge) is nested: its time
            rec._tl.depth = depth + 1              # is already in the outer call's, so a beat never counts it twice
            t0 = time.time()
            ok, err = False, True
            try:
                out = fn(*a, **k)
                err = False
                try:
                    ok = hit(out)
                except Exception:
                    ok = False
                return out
            finally:
                rec._tl.depth = depth
                rec.add(label, time.time() - t0, ok, beat=beat, error=err, nested=depth > 0)   # error: it raised

        timed._timed = True
        setattr(module, name, timed)
        self.wrapped.append((module, name, fn))

    def unwrap(self):
        for module, name, fn in reversed(self.wrapped):
            setattr(module, name, fn)
        self.wrapped = []

    def phase(self, name):
        rec = self

        class _P:
            def __enter__(self):
                self.t0 = time.time()
                return self

            def __exit__(self, *exc):
                with rec.lock:
                    rec.phases[name] = round(rec.phases.get(name, 0.0) + time.time() - self.t0, 1)
                return False
        return _P()

    # --- report --------------------------------------------------------------------------------------------------
    def data(self, ladder=None, extra=None, judge=None, trips=None, passes=None):
        return {"job": self.job, "started": self.t0, "visuals_s": round(time.time() - self.t0, 1),
                "phases": dict(self.phases), "calls": list(self.calls),
                "fired": {str(k): (v or {}).get("fired") for k, v in (ladder or {}).items()},
                "stages": dict(extra or {}), "judge": dict(judge or {}), "trips": list(trips or []),
                "passes": {str(k): v for k, v in (passes or {}).items()}}

    def save(self, ladder=None, extra=None, judge=None, trips=None, passes=None):
        d = self.data(ladder, extra, judge, trips, passes)
        old = load(self.t)
        if old.get("job") == self.job:   # keep stages another process added (plan time)
            d["stages"] = dict(old.get("stages") or {}, **d["stages"])
            d["started"] = min(d["started"], old.get("started", d["started"]))
        write(self.t, d)
        return d


def load(t):
    try:
        return json.loads((Path(t) / "timing.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def write(t, d):
    t = Path(t)
    (t / "timing.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
    (t / "timing_report.md").write_text(report(d), encoding="utf-8")
    h = t / "timing_history"
    h.mkdir(exist_ok=True)
    (h / f"{d.get('job', 'job')}.json").write_text(json.dumps(d, indent=1), encoding="utf-8")


def add_stage(t, name, secs, **more):
    """A later stage (Blender motion, the background video QC) adds its time to the current job's report."""
    d = load(t)
    if not d:
        return None
    st = d.setdefault("stages", {})
    st[name] = round(float(secs), 1)
    for k, v in more.items():
        st[f"{name}_{k}"] = v
    d["ended"] = time.time()
    write(t, d)
    return d


def _med(xs):
    return round(statistics.median(xs), 1) if xs else 0.0


def summarize(d):
    calls = d.get("calls") or []
    per_rung, per_beat = {}, {}
    for c in calls:
        b = per_beat.setdefault(c["beat"], {"secs": 0.0, "judge": 0, "rungs": {}, "gpu_wait": 0.0})
        if c.get("wait"):   # a GPU wait sits inside an outer call: out of the beat's own seconds, shown on its own
            b["gpu_wait"] += c["secs"]
            b["secs"] -= c["secs"]
            b["rungs"]["gpu wait"] = round(b["rungs"].get("gpu wait", 0.0) + c["secs"], 1)
            continue
        r = per_rung.setdefault(c["rung"], {"tries": 0, "hits": 0, "secs": []})
        r["tries"] += 1
        r["hits"] += int(c["hit"])
        r["secs"].append(c["secs"])
        if c["rung"] == "judge":
            b["judge"] += 1
        if not c.get("nested"):   # Grok Bot, trial 2: nested calls are inside their outer call's seconds already
            b["secs"] += c["secs"]
        b["rungs"][c["rung"]] = round(b["rungs"].get(c["rung"], 0.0) + c["secs"], 1)
    rungs = {k: {"tries": v["tries"], "hits": v["hits"], "median_s": _med(v["secs"]), "total_s": round(sum(v["secs"]), 1)}
             for k, v in per_rung.items()}
    beats = {k: {"secs": round(max(0.0, v["secs"]), 1), "judge_calls": v["judge"], "rungs": v["rungs"],
                 "gpu_wait": round(v["gpu_wait"], 1)} for k, v in per_beat.items()}
    slow = {k: v for k, v in beats.items() if isinstance(k, int) and v["secs"] > SLOW_BEAT_S}
    return rungs, beats, slow


def report(d):
    rungs, beats, slow = summarize(d)
    st = d.get("stages") or {}
    wall = (d.get("ended") or (d.get("started", 0) + d.get("visuals_s", 0))) - st.get("plan_started", d.get("started", 0))
    fired = d.get("fired") or {}
    L = [f"# Job timing - {d.get('job')}", "",
         f"- wall time so far: {wall / 60:.1f} min",
         f"- pictures stage: {d.get('visuals_s', 0) / 60:.1f} min"]
    for k in ("plan_s", "blender_s", "qc_s"):
        if k in st:
            L.append(f"- {k[:-2]}: {st[k] / 60:.1f} min")
    for k, v in sorted(st.items()):
        if k not in ("plan_s", "blender_s", "qc_s", "plan_started"):
            L.append(f"- {k}: {v}")
    if d.get("phases"):
        L += ["", "## Phases", "", "| phase | s |", "|---|---|"]
        L += [f"| {k} | {v} |" for k, v in sorted(d["phases"].items(), key=lambda x: -x[1])]
    L += ["", "## Per rung", "", "| rung | tries | hits | median s | total s |", "|---|---|---|---|---|"]
    L += [f"| {k} | {v['tries']} | {v['hits']} | {v['median_s']} | {v['total_s']} |"
          for k, v in sorted(rungs.items(), key=lambda x: -x[1]["total_s"])]
    passes = d.get("passes") or {}   # the pass each beat locked in (the four-pass walk, spec item 4); n/a before it
    L += ["", "## Per beat", "", "| beat | fired | pass | s | judge calls | where the time went |", "|---|---|---|---|---|---|"]
    keys = sorted({int(k) for k in fired if str(k).lstrip("-").isdigit()} | {k for k in beats if isinstance(k, int)})
    for n in keys:
        b = beats.get(n) or {"secs": 0, "judge_calls": 0, "rungs": {}}
        top = ", ".join(f"{r} {s}s" for r, s in sorted(b["rungs"].items(), key=lambda x: -x[1])[:4])
        L.append(f"| {n} | {fired.get(str(n)) or '-'} | {passes.get(str(n), 'n/a')} | {b['secs']} | {b['judge_calls']} | {top} |")
    for k, name in ((None, "(batch)"), (PREFETCH, PREFETCH)):
        if k in beats:
            L.append(f"| {name} | - | n/a | {beats[k]['secs']} | {beats[k]['judge_calls']} | "
                     + ", ".join(f"{r} {s}s" for r, s in sorted(beats[k]['rungs'].items(), key=lambda x: -x[1])[:4]) + " |")
    j = d.get("judge") or {}
    if j:   # speed spec item 3: where candidates are lost - subject, line or conflict - and which vetoes fire
        L += ["", "## Judge", "",
              f"- judged {j.get('judged', 0)} (cached {j.get('cached', 0)}): passed {j.get('pass_3', 0)} at 3/3 and "
              f"{j.get('pass_2', 0)} at 2/3; rejected {j.get('rejected', 0)}",
              "- missed flag on rejects: " + (", ".join(f"{k} {v}" for k, v in sorted((j.get("missed") or {}).items(),
                                                                                    key=lambda x: -x[1])) or "none"),
              "- vetoes: " + (", ".join(f"{k} {v}" for k, v in sorted((j.get("vetoes") or {}).items(),
                                                                     key=lambda x: -x[1])) or "none")]
    waits = [c for c in d.get("calls") or [] if c.get("wait")]
    if waits:   # who held the shared GPU, and whom it held up (Grok Bot, trial 2)
        L += ["", "## GPU waits", ""] + [f"- {c['secs']:.0f} s, beat {c['beat']} ({c.get('for')}): GPU held by {c.get('holder')}"
                                          for c in waits]
    trips = d.get("trips") or []
    if trips:   # speed spec item 5: every rung (or Koda kind) switched off for the job, and why
        L += ["", "## Switched off for this job", ""] + [f"- {x.get('rung')}: {x.get('why')}" for x in trips]
    L += ["", f"## Beats over {SLOW_BEAT_S} s", ""]
    L += ([f"- beat {n}: {v['secs']} s - " + ", ".join(f"{r} {s}s" for r, s in sorted(v['rungs'].items(), key=lambda x: -x[1]))
           for n, v in sorted(slow.items())] or ["- none"])
    return "\n".join(L) + "\n"
