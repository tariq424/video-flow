"""Regression tests for the 2026-12-14 code review (VF-001 ... VF-008, VF-R01 ... VF-R03). No network, no real GPU lock:
the GPU interlock is replaced by an in-process stand-in or pointed at a private lock file."""
import contextlib
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cards                 # noqa: E402
import interlock             # noqa: E402
import topic_video as tv     # noqa: E402
import tts                   # noqa: E402
import visual_ladder as vl   # noqa: E402


# ---------------------------------------------------------------- VF-001: credits are never spent on their own
@pytest.mark.parametrize("text,ok", [
    ("Generate 3 videos? This will use 60 credits. Approve", False),
    ("This costs 20 credits", False),
    ("Uses 0 credits", True),
    ("Costs 0 credits now, 20 credits after", False),
    ("Approve", False),          # no amount shown: unknown is declined
    ("", False),
])
def test_quote_ok(text, ok):
    assert tv.quote_ok(text)[0] is ok


class _Btn:
    def __init__(self, text):
        self.text, self.clicked = text, False

    def is_visible(self):
        return True

    def evaluate(self, js):
        return self.text

    def click(self):
        self.clicked = True


class _Page:
    def __init__(self, btn):
        self.btn = btn

    def get_by_role(self, role, name=None):
        page = self

        class _L:
            def all(self):
                return [page.btn]
        return _L()


@pytest.mark.parametrize("text,clicked", [("This will use 60 credits", False), ("Uses 0 credits", True), ("Approve", False)])
def test_approve_once_clicks_only_free_quotes(text, clicked):
    b = _Btn(text)
    assert tv._approve_once(_Page(b), True) is True    # the quote was handled either way (asked once)
    assert b.clicked is clicked


def test_approve_once_not_allowed_never_clicks():
    b = _Btn("Uses 0 credits")
    assert tv._approve_once(_Page(b), False) is False and not b.clicked


# ---------------------------------------------------------------- VF-002 / R01 / R02: the vision session
class _FakeGPU:
    """interlock.gpu stand-in: a real threading lock, so a second holder waits; counts takes and releases."""
    def __init__(self):
        self.lock, self.takes, self.releases = threading.Lock(), 0, 0

    def __call__(self, desc, log=print, after=None):
        fake = self

        @contextlib.contextmanager
        def cm():
            fake.lock.acquire()
            fake.takes += 1
            try:
                yield
            finally:
                if after:
                    after()
                fake.releases += 1
                fake.lock.release()
        return cm()


class _Resp:
    def json(self):
        return {"message": {"content": "ok"}}


@pytest.fixture
def gpu(monkeypatch):
    g = _FakeGPU()
    monkeypatch.setattr(interlock, "gpu", g)
    monkeypatch.setattr(vl, "_unload_vision", lambda: None)
    monkeypatch.setattr(vl.requests, "post", lambda *a, **k: _Resp())
    return g


def test_session_without_a_look_never_takes_the_gpu(gpu):
    gpu.lock.acquire()          # someone else (Video Studio) has the GPU
    try:
        with vl.vision_session("nothing to look at"):
            pass                # must not wait
    finally:
        gpu.lock.release()
    assert gpu.takes == 0


def test_session_takes_the_gpu_once_at_the_first_look(gpu):
    with vl.vision_session("two looks"):
        vl._look("b64", "p", "a")
        vl._look("b64", "p", "b")
        with vl.vision_session("nested"):
            vl._look("b64", "p", "c")
    assert (gpu.takes, gpu.releases) == (1, 1)


def test_session_releases_on_an_error(gpu):
    with pytest.raises(RuntimeError):
        with vl.vision_session("fails"):
            vl._look("b64", "p", "a")
            raise RuntimeError("boom")
    assert (gpu.takes, gpu.releases) == (1, 1)
    assert gpu.lock.acquire(blocking=False)
    gpu.lock.release()


def test_another_threads_session_is_not_this_ones(gpu):
    inside, done = threading.Event(), threading.Event()
    order = []

    def a():
        with vl.vision_session("A"):
            vl._look("b64", "p", "a")
            order.append("A looked")
            inside.set()
            done.wait(5)
            order.append("A ends")

    def b():
        inside.wait(5)
        with vl.vision_session("B"):
            vl._look("b64", "p", "b")   # must wait for A's GPU, not ride on A's session
            order.append("B looked")

    ta, tb = threading.Thread(target=a), threading.Thread(target=b)
    ta.start(); tb.start()
    time.sleep(0.3)
    assert "B looked" not in order
    done.set()
    ta.join(5); tb.join(5)
    assert order == ["A looked", "A ends", "B looked"] and gpu.takes == 2 and gpu.releases == 2


# ---------------------------------------------------------------- VF-003: late tasks
def test_parallel_remembers_late_tasks():
    gate = threading.Event()
    vl.LATE.clear()
    out = vl._parallel(lambda x: gate.wait(5) or x, [1], workers=1, budget=0.2)
    assert out == [None] and len(vl.LATE) == 1
    gate.set()


def test_late_prefetch_is_dropped_after_clear(monkeypatch, tmp_path):
    gate = threading.Event()

    def slow(scene, d, rungs, got):
        gate.wait(5)
        got["stock"] = ["x"]
    monkeypatch.setattr(vl, "_prefetch", slow)
    th = threading.Thread(target=vl.prefetch, args=({"visual": "v", "narration": "n"}, tmp_path))
    th.start()
    vl.clear_prefetch()
    gate.set()
    th.join(5)
    assert vl.PRE == {}


# ---------------------------------------------------------------- VF-006: one test of "is the narration current"
def _voiced(tmp_path, lines, voice):
    mp3 = tmp_path / "n.mp3"
    mp3.write_bytes(b"ID3 fake audio")
    meta = {"sha1": hashlib.sha1(mp3.read_bytes()).hexdigest(), "voice": voice, "lines_sha1": tts.lines_sha1(lines)}
    (tmp_path / "n.mp3.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return mp3


def test_tts_up_to_date(tmp_path):
    lines = ["one", "two"]
    mp3 = _voiced(tmp_path, lines, tts.DEFAULT_VOICE)
    assert tts.up_to_date(lines, str(mp3))
    assert not tts.up_to_date(lines + ["three"], str(mp3))
    assert not tts.up_to_date(lines, str(mp3), voice="en-GB-RyanNeural")      # same text, another voice
    mp3.write_bytes(b"ID3 other audio")                                       # the sidecar no longer matches
    assert not tts.up_to_date(lines, str(mp3))
    (tmp_path / "n.mp3.meta.json").write_text("{broken", encoding="utf-8")
    assert not tts.up_to_date(lines, str(mp3))


# ---------------------------------------------------------------- VF-007: a card is never black
@pytest.mark.parametrize("v", [0, 2, 10, 20, 40])
def test_card_floor_holds_for_black(v):
    from PIL import Image, ImageStat
    im = cards._lift(Image.new("RGB", (cards.W, cards.H), (v, v, v)))
    assert ImageStat.Stat(im.convert("L")).mean[0] >= 60


def test_card_without_picture_is_lit():
    from PIL import ImageStat
    assert ImageStat.Stat(cards._bg(None).convert("L")).mean[0] >= 60


# ---------------------------------------------------------------- VF-008: a drawing is not asked to be a photo
def test_stylized_prompt_has_no_photorealism(monkeypatch, tmp_path):
    sent = []

    class R:
        status_code = 200

        def json(self):
            return {"result": {"image": ""}}
    monkeypatch.setattr(vl.requests, "post", lambda url, headers=None, json=None, timeout=None: sent.append(json["prompt"]) or R())
    monkeypatch.setattr(vl, "_to_jpg", lambda data, out: None)
    import keyring
    monkeypatch.setattr(keyring, "get_password", lambda *a: "token")
    monkeypatch.setattr(vl, "CF_EXHAUSTED", False)
    sty, _ = vl.stylized_scene({"visual": "Workers lay rails across a prairie in 1869", "narration": "n"})
    vl.cloud_make(sty, tmp_path / "a.jpg", "acct")
    vl.cloud_make({"visual": "A modern city at night"}, tmp_path / "b.jpg", "acct")
    assert not sent[0].startswith("Photorealistic") and sent[1].startswith("Photorealistic")
