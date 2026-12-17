"""Grok Bot's #53 review: the late Koda wait only while a beat could still be upgraded; cancel files for requests we
no longer need (a beat locked, the job ended). git is mocked; nothing is pushed."""
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import koda_exchange as kx  # noqa: E402
import topic_video as tv    # noqa: E402


class _Th:
    def __init__(self, alive=True):
        self.alive = alive

    def is_alive(self):
        return self.alive


def test_no_upgradeable_beat_means_no_wait_at_all():
    stop, naps = threading.Event(), []
    assert tv.koda_wait([_Th()], {}, set(), 90, stop, nap=naps.append) == "none"
    assert stop.is_set() and naps == []


def test_the_wait_ends_as_soon_as_every_upgradeable_beat_has_an_answer():
    clock, got, stop = [0.0], {}, threading.Event()

    def nap(s):
        clock[0] += s
        if clock[0] >= 6:
            got[3] = ("k3.mp4", {})   # the last upgradeable beat's answer lands at 6 s
    assert tv.koda_wait([_Th()], got, {3}, 90, stop, now=lambda: clock[0], nap=nap) == "all"
    assert clock[0] < 10 and stop.is_set()
    clock[0], stop = 0.0, threading.Event()
    assert tv.koda_wait([_Th()], {}, {5}, 20, stop, now=lambda: clock[0], nap=lambda s: clock.__setitem__(0, clock[0] + s)) == "grace"
    assert tv.koda_wait([_Th(False)], {}, {5}, 20, threading.Event(), nap=lambda s: None) == "done"


def _repo(tmp_path, monkeypatch):
    repo = tmp_path / "ex"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(kx, "REPO", repo)
    calls = []
    monkeypatch.setattr(kx, "_git", lambda *a, **k: calls.append(a) or SimpleNamespace(returncode=0, stderr=""))
    return repo, calls


def test_cancel_writes_one_file_per_open_request_in_one_commit(tmp_path, monkeypatch):
    repo, calls = _repo(tmp_path, monkeypatch)
    (repo / "stock_results").mkdir()
    (repo / "stock_results" / "factory_v_s02.json").write_text("{}", encoding="utf-8")   # already answered
    assert kx.cancel(["factory_v_s01", "factory_v_s02", "factory_v_s01", ""], "the beat locked in pass 1") == 1
    f = repo / "stock_requests" / "cancel_factory_v_s01.json"
    assert json.loads(f.read_text(encoding="utf-8"))["request_id"] == "factory_v_s01"
    assert not (repo / "stock_requests" / "cancel_factory_v_s02.json").exists()
    assert sum(1 for c in calls if c[0] == "commit") == 1 and sum(1 for c in calls if c[0] == "push") == 1
    assert kx.cancel(["factory_v_s01"], "again") == 0   # already cancelled: nothing new


def test_requests_are_cancelled_when_a_beat_locks_in_any_pass_and_when_the_job_ends():
    src = Path(tv.__file__).read_text(encoding="utf-8")
    for k in (1, 2, 3):
        assert f'"the beat locked in pass {k}")' in src
    assert 'koda_cancel(None, "the job\'s pictures are done")' in src
    fin = src[src.index("def cmd_visuals("):src.index("def _visuals(")]
    assert '_k2.cancel(list(TIMING["koda_rid"].values()), "the job ended")' in fin   # also on a crash (finally)


def test_the_log_lines_say_what_happened():
    import video_qc as vqc
    assert "batches of up to 4" in Path(vqc.__file__).read_text(encoding="utf-8")
    assert "picture ask(s)" in Path(kx.__file__).read_text(encoding="utf-8")


def test_a_beat_locked_on_an_ai_picture_keeps_its_koda_request_until_the_pictures_are_done():
    """Grok Bot's #54 review: it can still be upgraded by Koda's answer."""
    rows = [{"n": n, "asset": f"scene_{n:02d}.jpg"} for n in (1, 2, 3, 4)]
    meta = {"scene_01.jpg": {"source": "stock"}, "scene_02.jpg": {"source": "cloudflare"},
            "scene_03.jpg": {"source": "person photo"}, "scene_04.jpg": {"source": "card"}}
    assert tv.real_locks([1, 2, 3, 4], rows, meta) == [1, 3]
    src = Path(tv.__file__).read_text(encoding="utf-8")
    for k in (1, 2, 3):
        i = src.index(f'"the beat locked in pass {k}")')
        assert "real_locks(mark_passes(" in src[i - 300:i]
