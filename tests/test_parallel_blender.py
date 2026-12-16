"""Grok Bot's review 2026-12-15: the build's shots are drawn by several Blenders side by side, balanced by frames."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blender_motion as bm  # noqa: E402


def test_shots_split_evenly_by_frames_and_none_lost():
    shots = [{"n": i, "frames": f} for i, f in enumerate([400, 90, 300, 120, 250, 60, 210, 330], 1)]
    bins = bm._split_shots(shots, 3)
    assert len(bins) == 3
    assert sorted(s["n"] for b in bins for s in b) == list(range(1, 9))
    loads = [sum(s["frames"] for s in b) for b in bins]
    assert max(loads) - min(loads) <= 100


def test_never_more_workers_than_shots():
    assert len(bm._split_shots([{"n": 1, "frames": 90}], 3)) == 1
    assert len(bm._split_shots([{"n": 1, "frames": 90}, {"n": 2, "frames": 90}], 1)) == 1
