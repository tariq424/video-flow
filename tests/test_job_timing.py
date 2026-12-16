"""Job timing report (Grok Bot's speed spec 2026-12-16, item 1). Nothing real runs: rungs are fakes."""
import json
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import job_timing as jt     # noqa: E402
import topic_video as tv    # noqa: E402
import visual_ladder as vl  # noqa: E402


def test_calls_are_booked_to_the_current_beat_and_unwrapped_after(tmp_path):
    mod = types.SimpleNamespace(stock=lambda x: x, judge=lambda x: (x, "why"))
    cur = {"n": 3}
    rec = jt.Recorder(tmp_path, lambda: cur["n"], job="J")
    orig = mod.stock
    rec.wrap(mod, "stock", "stock video")
    rec.wrap(mod, "judge", "judge", hit=lambda r: r[0])
    mod.stock(True), mod.judge(False), mod.judge(True)
    cur["n"] = None
    mod.stock(False)
    rec.unwrap()
    assert mod.stock is orig
    assert [(c["beat"], c["rung"], c["hit"]) for c in rec.calls] == [
        (3, "stock video", True), (3, "judge", False), (3, "judge", True), (None, "stock video", False)]


def test_a_rung_that_raises_is_a_timed_miss(tmp_path):
    def boom():
        time.sleep(0.02)
        raise RuntimeError("x")
    mod = types.SimpleNamespace(cf=boom)
    rec = jt.Recorder(tmp_path, lambda: 1)
    rec.wrap(mod, "cf", "cloudflare", hit=lambda r: True)
    try:
        mod.cf()
    except RuntimeError:
        pass
    assert rec.calls[0]["hit"] is False and rec.calls[0]["secs"] >= 0.02


def test_report_has_rungs_beats_slow_beats_and_later_stages(tmp_path):
    rec = jt.Recorder(tmp_path, lambda: None, job="J1")
    for beat, rung, secs, hit in [(1, "stock video", 12, True), (1, "judge", 3, True), (2, "stock video", 30, False),
                                  (2, "bing", 70, True), (2, "judge", 4, True), (None, "imagebot batch", 55, True)]:
        rec.add(rung, secs, hit, beat=beat)
    with rec.phase("candidate fetch"):
        pass
    rec.save({"1": {"fired": "stock"}, "2": {"fired": "bing"}}, extra={"plan_started": rec.t0 - 60})
    jt.add_stage(tmp_path, "blender_s", 120, scenes=2)
    jt.add_stage(tmp_path, "qc_s", 34, checks=2)
    md = (tmp_path / "timing_report.md").read_text(encoding="utf-8")
    rungs, beats, slow = jt.summarize(jt.load(tmp_path))
    assert rungs["stock video"] == {"tries": 2, "hits": 1, "median_s": 21.0, "total_s": 42.0}
    assert beats[2]["judge_calls"] == 1 and list(slow) == [2]
    for want in ("| 2 | bing | n/a | 104.0 | 1 |", "beat 2: 104.0 s - bing 70.0s", "blender: 2.0 min", "qc: 0.6 min",
                 "| (batch) |", "candidate fetch", "wall time so far"):
        assert want in md, want
    assert (tmp_path / "timing_history" / "J1.json").is_file()


def test_add_stage_without_a_job_does_nothing(tmp_path):
    assert jt.add_stage(tmp_path, "blender_s", 5) is None and not (tmp_path / "timing.json").exists()


def test_visuals_writes_the_report_even_when_it_crashes(tmp_path, monkeypatch):
    jt.write(tmp_path, {"job": "J2", "started": time.time(), "visuals_s": 0, "phases": {}, "calls": [], "fired": {},
                        "stages": {"plan_started": time.time()}})
    orig_check = vl.check
    monkeypatch.setattr(tv, "log", lambda m: None)

    def fake_visuals(target):
        lad = {7: {"tried": []}}
        tv.TIMING["ladder"] = lad
        vl.TRACE = lad[7]["tried"]
        vl.check("x.jpg", "line")          # wrapped: booked to beat 7 as a judge call
        raise SystemExit("1 scene(s) still have no picture")

    monkeypatch.setattr(vl, "check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(tv, "_visuals", fake_visuals)
    try:
        tv.cmd_visuals(tmp_path)
    except SystemExit:
        pass
    d = jt.load(tmp_path)
    assert d["job"] == "J2" and d["calls"][0]["beat"] == 7 and d["calls"][0]["rung"] == "judge"
    assert not getattr(vl.check, "_timed", False)   # unwrapped after the stage
    vl.check = orig_check


def test_blender_and_qc_add_their_time():
    assert 'add_stage(os.path.dirname(os.path.abspath(timeline_out)), "blender_s"' in Path(
        "blender_motion.py").read_text(encoding="utf-8")
    assert 'add_stage(job["t"], "qc_s"' in Path("video_qc.py").read_text(encoding="utf-8")


def test_a_call_is_booked_to_the_beat_it_started_for_and_threads_to_prefetch(tmp_path):
    import threading
    cur = {"n": 4}

    def slow():
        cur["n"] = 9          # another beat's trail becomes current while this call runs
        return True
    mod = types.SimpleNamespace(stock=slow, pre=lambda: True)
    rec = jt.Recorder(tmp_path, lambda: cur["n"])
    rec.wrap(mod, "stock", "stock video")
    rec.wrap(mod, "pre", "prefetch")
    mod.stock()
    th = threading.Thread(target=mod.pre)
    th.start(), th.join()
    assert [(c["beat"], c["rung"]) for c in rec.calls] == [(4, "stock video"), (jt.PREFETCH, "prefetch")]
    rec.save({})
    assert "| (prefetch) | - | n/a |" in (tmp_path / "timing_report.md").read_text(encoding="utf-8")
