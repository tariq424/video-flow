"""Grok Bot's review 2026-12-15: only the best 3 candidates per shot are downloaded up front; the rest only when the
first 3 all fail the check."""
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import visual_ladder as vl  # noqa: E402


def _setup(monkeypatch, tmp_path, passes):
    vl.clear_prefetch()
    fetched, looked = [], []
    cands = [{"src": "pexels", "url": f"u{i}", "dur": 8, "preview": f"u{i}"} for i in range(6)]
    monkeypatch.setattr(vl, "wide_search", lambda qs: list(cands))
    monkeypatch.setattr(vl, "_rank", lambda pool, *a, **k: list(pool))
    monkeypatch.setattr(vl, "taken", lambda c: False)
    monkeypatch.setattr(vl, "claim", lambda c: None)

    def fetch(c, mp4, preview=True):
        fetched.append(c["url"])
        Path(mp4).write_bytes(b"x")
        return True

    def sheet(mp4, dur, out):
        Path(out).write_bytes(b"x")
        return True

    def check(sheet_path, *a, **k):
        looked.append(Path(sheet_path).name)
        return (Path(sheet_path).name in passes), "ok" if Path(sheet_path).name in passes else "does not fit"

    monkeypatch.setattr(vl, "_fetch_clip", fetch)
    monkeypatch.setattr(vl, "clip_sheet", sheet)
    monkeypatch.setattr(vl, "check", check)
    monkeypatch.setattr(vl, "vision_session", lambda desc: contextlib.nullcontext())
    monkeypatch.setattr(vl, "HD_LATER", True)
    scene = {"narration": "a ship at sea", "stock": "ship at sea", "visual": "a ship"}
    n = vl.prefetch(scene, tmp_path / "pre", rungs=("stock",))
    return scene, fetched, looked, n


def test_only_the_top_three_are_downloaded_when_one_fits(monkeypatch, tmp_path):
    scene, fetched, looked, n = _setup(monkeypatch, tmp_path, {"stock_1.jpg"})
    assert fetched == ["u0", "u1", "u2"] and n == 6          # 3 now, 3 kept for later (the shot is not "empty")
    c = vl.stock_video(scene, tmp_path / "out.mp4", None, tmp_path)
    assert c["url"] == "u1" and looked == ["stock_0.jpg", "stock_1.jpg"]
    assert fetched == ["u0", "u1", "u2"]                      # the other 3 were never downloaded
    assert not vl.MORE                                        # nothing left behind for this shot


def test_the_rest_are_fetched_only_when_the_first_three_fail(monkeypatch, tmp_path):
    scene, fetched, looked, n = _setup(monkeypatch, tmp_path, {"stock_4.jpg"})
    c = vl.stock_video(scene, tmp_path / "out.mp4", None, tmp_path)
    assert c["url"] == "u4"
    assert looked == ["stock_0.jpg", "stock_1.jpg", "stock_2.jpg", "stock_3.jpg", "stock_4.jpg"]
    assert sorted(fetched) == ["u0", "u1", "u2", "u3", "u4", "u5"]   # file names continue, nothing overwritten


def test_nothing_fits_returns_none(monkeypatch, tmp_path):
    scene, fetched, looked, n = _setup(monkeypatch, tmp_path, set())
    assert vl.stock_video(scene, tmp_path / "out.mp4", None, tmp_path) is None
    assert len(looked) == 6
