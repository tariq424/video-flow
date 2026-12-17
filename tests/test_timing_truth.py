"""Grok Bot after trial 2: nested rung calls are not counted twice per beat; a GPU wait is booked with who held the
GPU and left out of the beat's own time; while the GPU is held pass 1 judges only each beat's best few."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import interlock            # noqa: E402
import job_timing as jt     # noqa: E402
import visual_ladder as vl  # noqa: E402


def test_a_nested_rung_is_not_counted_twice_for_its_beat(tmp_path):
    rec = jt.Recorder(tmp_path, beat_of=lambda: 1, job="J")
    mod = type("M", (), {})
    mod.judge = staticmethod(lambda: (time.sleep(0.05), True)[1])
    mod.stock = staticmethod(lambda: mod.judge() and True)
    rec.wrap(mod, "judge", "judge")
    rec.wrap(mod, "stock", "stock video")
    mod.stock()
    rec.unwrap()
    assert [c.get("nested", False) for c in rec.calls] == [True, False]   # judge (inner) finishes first
    rungs, beats, _ = jt.summarize(rec.data())
    outer = next(c["secs"] for c in rec.calls if c["rung"] == "stock video")
    assert beats[1]["secs"] == round(outer, 1) and rungs["judge"]["tries"] == 1


def test_a_gpu_wait_names_the_holder_and_is_not_the_beats_own_time(tmp_path):
    rec = jt.Recorder(tmp_path, beat_of=lambda: 1, job="J")
    rec.add("stock video", 420.0, True)
    rec.add_wait("vision checks", "card-repair:141425 (pid 71156)", 397.0)
    d = rec.data()
    rungs, beats, slow = jt.summarize(d)
    assert beats[1]["secs"] == 23.0 and beats[1]["gpu_wait"] == 397.0 and not slow
    assert "gpu wait" not in rungs
    md = jt.report(d)
    assert "## GPU waits" in md and "397 s, beat 1 (vision checks): GPU held by card-repair:141425" in md


def test_interlock_reports_each_wait_with_its_holder(monkeypatch):
    got = []
    clock = iter([0.0, 10.0, 10.0, 10.0])
    monkeypatch.setattr(interlock.time, "time", lambda: next(clock, 10.0))

    class _L:
        def __init__(self, name):
            pass

        def acquire(self, who, on_wait=None, wait=True):
            on_wait({"who": "card-repair", "pid": 1})
            return True

        def release(self):
            pass
    monkeypatch.setattr(interlock, "Lock", _L)
    monkeypatch.setattr(interlock, "describe", lambda m: "card-repair (pid 1)")
    w0 = interlock.WAITED[0]
    interlock.ON_WAIT.append(lambda desc, holder, secs: got.append((desc, holder, secs)))
    try:
        with interlock.gpu("vision checks", log=lambda m: None):
            pass
    finally:
        interlock.ON_WAIT.clear()
    assert got == [("vision checks", "card-repair (pid 1)", 10.0)] and interlock.WAITED[0] - w0 == 10.0


def test_while_the_gpu_is_held_pass_1_judges_only_the_best_few():
    first = [1, 2, 3, 4, 5]
    vl.READY_ONLY[0], vl.PASS1_TOP[0] = True, 3
    try:
        assert list(vl._batches("stock", {"narration": "x"}, first, None)) == [[1, 2, 3]]
        vl.PASS1_TOP[0] = None
        assert list(vl._batches("stock", {"narration": "x"}, first, None)) == [first]
    finally:
        vl.READY_ONLY[0], vl.PASS1_TOP[0] = False, None
    src = (Path(vl.__file__).parent / "topic_video.py").read_text(encoding="utf-8")
    assert "vl.PASS1_TOP[0] = PASS1_TOP_BUSY if busy else None" in src


def test_the_no_wait_koda_path_logs_once():
    src = (Path(vl.__file__).parent / "topic_video.py").read_text(encoding="utf-8")
    take = src[src.index("    def koda_take():"):src.index("# pass 2 ends with FLUX")]
    i = take.index('log("Koda: no AI-made picture to upgrade - not waiting")')
    assert take[i:i + 120].split("\n")[1].strip() == "return"
