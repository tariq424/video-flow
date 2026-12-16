"""Grok Bot's review 2026-12-15: a STAGE clip is looked at for fit; one the judge passes is not listed for review."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import topic_video as tv  # noqa: E402
import visual_ladder as vl  # noqa: E402

seen_kw = {}


def _fake(monkeypatch, verdict):
    seen = {}
    monkeypatch.setattr(vl, "clip_duration", lambda mp4: 6.0)

    def sheet(mp4, dur, out):
        Path(out).write_bytes(b"x")
        return True

    def check(path, narration, shot="", clip=False, **k):
        seen.update(narration=narration, shot=shot, clip=clip)
        seen_kw.clear()
        seen_kw.update(k)
        return verdict

    monkeypatch.setattr(vl, "clip_sheet", sheet)
    monkeypatch.setattr(vl, "check", check)
    return seen


def test_a_fitting_stage_clip_is_still_listed_as_a_substitution(monkeypatch, tmp_path):
    seen = _fake(monkeypatch, (True, "ok (related) - a glass patent document"))
    fit = tv.stage_fit(tmp_path, {"n": 29, "narration": "Google filed a patent", "prompt": "a patent document"}, tmp_path / "c.mp4")
    assert fit == {"ok": True, "why": "ok (related) - a glass patent document"}
    assert seen == {"narration": "Google filed a patent", "shot": "a patent document", "clip": True}
    assert seen_kw.get("labels_ok") is True                     # STAGE labels its objects on purpose
    assert "medium changed" in tv.review_reason({"source": "stage", "fit": fit})   # a substitution: never silently ok


def test_a_stage_clip_the_judge_rejects_is_kept_but_listed_with_why(monkeypatch, tmp_path):
    _fake(monkeypatch, (False, "does not fit: shows floating boxes"))
    fit = tv.stage_fit(tmp_path, {"n": 32, "narration": "n", "prompt": "p"}, tmp_path / "c.mp4")
    assert not fit["ok"]
    assert tv.review_reason({"source": "stage", "fit": fit}).endswith("does not fit: shows floating boxes")


def test_old_records_and_other_stand_ins_still_listed():
    assert tv.review_reason({"source": "stage"}) == "a 3D scene, not checked for fit"
    assert tv.review_reason({"source": "card"}).startswith("every picture rung failed")
    assert tv.review_reason({"source": "stock"}) is None


def test_a_check_that_crashes_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(vl, "clip_duration", lambda mp4: (_ for _ in ()).throw(OSError("no ffprobe")))
    fit = tv.stage_fit(tmp_path, {"n": 1, "narration": "n", "prompt": "p"}, tmp_path / "c.mp4")
    assert not fit["ok"] and "check failed" in fit["why"]


def test_a_pass_that_names_nothing_of_the_beat_is_weak(monkeypatch, tmp_path):
    _fake(monkeypatch, (True, "ok (related) - floating coloured cubes on a grey floor"))
    fit = tv.stage_fit(tmp_path, {"n": 7, "narration": "Google filed a patent on attention", "prompt": "a patent document"},
                       tmp_path / "c.mp4")
    assert fit["ok"] and fit["weak"]
    assert "weak pass" in tv.review_reason({"source": "stage", "fit": fit})
    _fake(monkeypatch, (True, "ok (related) - google patents attention: a patent document"))
    fit = tv.stage_fit(tmp_path, {"n": 7, "narration": "Google filed a patent on attention", "prompt": "a patent document"},
                       tmp_path / "c.mp4")
    assert "weak" not in fit and "judge found it related" in tv.review_reason({"source": "stage", "fit": fit})
