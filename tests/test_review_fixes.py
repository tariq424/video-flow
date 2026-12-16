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


def test_chunks_short_tail_with_two_shots():
    """2026-12-14 aircraft job: a 2-shot narration with a short tail crashed `_chunks` (IndexError)."""
    import topic_video as tv
    narr = ("Air flows faster over the curved top of the wing than under its flat bottom, and so the pressure "
            "above drops while the pressure below stays high. That lifts it.")
    shots = tv._chunks(narr, 10, 28)
    assert tv._norm_words(" ".join(shots)) == tv._norm_words(narr)
    assert all(len(s.split()) >= 10 for s in shots) or len(shots) == 1


def test_plan_checkpoint_resume(tmp_path):
    import topic_video as tv
    key = {"topic": "t", "minutes": 9.5, "explainer": "auto", "legal": False, "clips": ""}
    assert tv._checkpoint_load(tmp_path, key) is None
    tv._checkpoint_save(tmp_path, key, {"scenes": [{"narration": "a", "visual": "b"}]})
    assert tv._checkpoint_load(tmp_path, key)["plan"]["scenes"][0]["narration"] == "a"
    assert tv._checkpoint_load(tmp_path, dict(key, minutes=5.0)) is None   # another length writes fresh


def test_crash_resume_reuses_script_and_shots(tmp_path, monkeypatch):
    """owner 2026-12-14: a crash keeps the script, prompts and media - the re-run writes nothing new."""
    import json, time, pytest, topic_video as tv
    (tmp_path / "topic.txt").write_text("how planes fly", encoding="utf-8")
    monkeypatch.setattr(tv, "veo_today", lambda t: (0, 0))
    monkeypatch.setattr(tv, "cfg", lambda t: {"words_per_minute": 150, "reference_looks": False, "max_explainers": 0})
    monkeypatch.setattr(tv, "write_storyboard", lambda text, t: [{"narration": x} for x in text.split("\n\n")])
    sc = [{"visual": "A plane wing in a wind tunnel, smoke lines.", "narration": "Air bends around the wing."}] * 3
    calls = {"plan": 0, "split": 0}
    def fake_plan(*a, **k):
        calls["plan"] += 1
        return {"title": "Flight", "scenes": [dict(x) for x in sc]}
    def crash_split(p, wpm):
        calls["split"] += 1
        raise IndexError("boom")
    monkeypatch.setattr(tv, "plan", fake_plan)
    monkeypatch.setattr(tv, "polish", lambda p: p)
    monkeypatch.setattr(tv, "split_shots", crash_split)
    with pytest.raises(IndexError):
        tv.cmd_plan(tmp_path / "topic.txt", 1, tmp_path)
    monkeypatch.setattr(tv, "split_shots", lambda p, wpm: (calls.__setitem__("split", calls["split"] + 1), p)[1])
    tv.cmd_plan(tmp_path / "topic.txt", 1, tmp_path)            # resumes: no new research or writing
    assert calls == {"plan": 1, "split": 2}
    first = (tmp_path / "flow_prompts.txt").read_text(encoding="utf-8")
    tv.cmd_plan(tmp_path / "topic.txt", 1, tmp_path)            # a crash after the plan: same shots, nothing redone
    assert calls == {"plan": 1, "split": 2}
    assert (tmp_path / "flow_prompts.txt").read_text(encoding="utf-8") == first
    r = tmp_path / "renders" / "x"; r.mkdir(parents=True)     # once a render of it exists, a new run starts fresh
    time.sleep(0.05)
    (r / "topic_plan.json").write_text(json.dumps({"topic": "how planes fly", "minutes": 1}), encoding="utf-8")
    tv.cmd_plan(tmp_path / "topic.txt", 1, tmp_path)
    assert calls["plan"] == 2


def test_koda_collect_stops_when_told(monkeypatch, tmp_path):
    """owner 2026-12-14 ("don't pend"): the Koda wait runs beside other work and ends as soon as the run moves on."""
    import threading, time, koda_exchange as kx
    monkeypatch.setattr(kx, "_git", lambda *a, **k: None)
    monkeypatch.setattr(kx, "REPO", tmp_path)
    stop, got = threading.Event(), {}
    th = threading.Thread(target=kx.collect, args=({"requests": {"3": {"request_id": "r3", "target_path": "x"}}}, 600),
                          kwargs={"got": got, "stop": stop, "every": 30})
    t0 = time.time(); th.start(); time.sleep(0.3); stop.set(); th.join(5)
    assert not th.is_alive() and time.time() - t0 < 3 and got == {}


def test_card_still_is_lit(tmp_path):
    import topic_video as tv
    from PIL import Image, ImageStat
    out = tmp_path / "scene_01.jpg"
    tv._card_still(out, 1)
    assert ImageStat.Stat(Image.open(out).convert("L")).mean[0] >= 55


def test_stage_ahead_stands_in_where_flow_fails(tmp_path, monkeypatch):
    """owner 2026-12-14: STAGE clips are drawn while Flow works; a shot Flow did not deliver takes its clip."""
    import topic_video as tv
    rows = [{"n": 1, "mode": "video", "narration": "a b c", "prompt": "p1", "asset": "scene_01.mp4", "hash": "h1"},
            {"n": 2, "mode": "still", "narration": "d e f", "prompt": "p2", "asset": "scene_02.jpg", "hash": "h2"}]
    have = set()
    monkeypatch.setattr(tv, "cfg", lambda t: {"stage_on": True, "words_per_minute": 150, "stage_samples": 2})
    monkeypatch.setattr(tv, "_rows", lambda t: ("", rows))
    monkeypatch.setattr(tv, "_have", lambda meta, t, s: s["n"] in have)
    monkeypatch.setattr(tv.fg, "_save_meta", lambda t, m: None)
    def clip(shot, narr, secs, out, work, **k):
        out.write_bytes(b"mp4"); return True
    monkeypatch.setattr(tv.stg, "scene_clip", clip)
    took = []
    monkeypatch.setattr(tv, "_stage_take", lambda t, s, c, m: (took.append(s["n"]), have.add(s["n"]), True)[2])
    st = tv._stage_ahead(tmp_path, {"scenes": [{}, {}]}, rows, {})
    st["th"].join(5)
    have.add(1)                      # Flow delivered shot 1, not shot 2
    tv._stage_ahead_take(tmp_path, st, {})
    assert took == [2]


def test_explainer_node_timeout_kills_fast(tmp_path, monkeypatch):
    """2026-12-14: a hung renderer held the build 30 min - a timeout now ends it at once (files, not pipes)."""
    import time, subprocess, pytest, explainer as ex
    js = tmp_path / "hang.mjs"
    js.write_text("setTimeout(() => {}, 60000); console.log('working');", encoding="utf-8")
    monkeypatch.setattr(ex, "RENDER", js)
    t0 = time.time()
    with pytest.raises(subprocess.TimeoutExpired):
        ex._node([], timeout=2)
    assert time.time() - t0 < 15


def test_grok_rung_blocker_turns_it_off(tmp_path, monkeypatch):
    """owner 2026-12-14: Grok is a picture rung; a block (signed out, limit) turns it off for the run, a refused prompt
    only skips that scene."""
    import visual_ladder as vl, grok_profile as gp
    monkeypatch.setattr(vl, "GROK_OFF", None)
    monkeypatch.setattr(gp, "generate", lambda p: (_ for _ in ()).throw(gp.Blocker("Grok: content policy - refused")))
    assert vl.grok_make({"visual": "x"}, tmp_path / "a.jpg") is False and vl.GROK_OFF is None
    monkeypatch.setattr(gp, "generate", lambda p: (_ for _ in ()).throw(gp.Blocker("Grok is signed out")))
    assert vl.grok_make({"visual": "x"}, tmp_path / "a.jpg") is False and vl.GROK_OFF
    from PIL import Image
    import io
    buf = io.BytesIO(); Image.new("RGB", (64, 36), (90, 120, 160)).save(buf, "PNG")
    monkeypatch.setattr(vl, "GROK_OFF", None)
    monkeypatch.setattr(gp, "generate", lambda p: buf.getvalue())
    assert vl.grok_make({"visual": "x"}, tmp_path / "b.jpg") and (tmp_path / "b.jpg").is_file()


def test_description_fits_youtube_limit_with_many_credits():
    """2026-12-14: a 41-clip video's credits ran the description to 5.5k and YouTube refused the drop. The credits
    must now fit beside the description and chapters, keeping every attribution-required line."""
    import json as _json
    import publish_meta as pm
    stock = ["Video: Person %d on Pexels (https://www.pexels.com/video/some-long-descriptive-slug-%d/)" % (i, i)
             for i in range(60)]
    cc = ["Photo: Author %d, CC BY-SA 4.0, via Wikimedia Commons (https://commons.wikimedia.org/wiki/File:X%d.jpg)" % (i, i)
          for i in range(5)]
    credits = "\n".join(stock[:30] + cc + stock[30:])
    units = [(i * 10.0, i * 10.0 + 10, "line %d" % i) for i in range(48)]
    reply = _json.dumps(dict(title="T", description="d" * 900, tags=["a"], thumb_lines=["X"], thumb_accent=0,
                             thumb_unit=0, chapters=[{"index": i * 6, "title": "Chapter %d" % i} for i in range(8)]))
    meta = pm.make_meta("T", units, 480, credits, ask=lambda *a, **k: reply)
    full = meta["description"] + pm.chapter_text(meta["chapters"])
    assert len(full) <= 5000, len(full)
    assert all(c in meta["description"] for c in cc)
    assert "Plus more stock footage" in meta["description"]
    assert pm.fit_credits("a\nb", 100) == "a\nb"


def test_imagebot_rung_mocks_cli(tmp_path, monkeypatch):
    """2026-12-15: the imagebot rung asks tools/imagebot_request.mjs (mocked here) and fits the picture like grok; a
    timeout or a missing file is a normal climb, two timeouts turn it off for the run, a closed port turns it off now."""
    import json as _json
    import subprocess as _sp
    from PIL import Image
    import visual_ladder as vl
    src = tmp_path / "ImageBot" / "upright.png"
    src.parent.mkdir()
    Image.new("RGB", (768, 1024), (200, 30, 30)).save(src)   # a portrait: shown whole over a blurred fill
    replies = []

    def fake_run(cmd, **kw):
        assert cmd[0] == vl.NODE and cmd[1].endswith("imagebot_request.mjs") and "--prompt-file" in cmd
        prompt = open(cmd[cmd.index("--prompt-file") + 1], encoding="utf-8").read()
        assert "16:9" in prompt and "Do not show the face of any real, named person" in prompt
        assert "Save it to" not in prompt and "A founder at a whiteboard" in prompt
        return _sp.CompletedProcess(cmd, 0, stdout=_json.dumps(replies.pop(0)) + "\n", stderr="")
    monkeypatch.setattr(vl.subprocess, "run", fake_run)
    monkeypatch.setattr(vl, "IMAGEBOT_OFF", None)
    monkeypatch.setattr(vl, "_IMAGEBOT_MISSES", [0])
    scene = {"visual": "A founder at a whiteboard", "people": ["Sam Altman"], "narration": "x"}

    replies.append({"ok": True, "path": str(src), "reply": str(src), "secs": 41.0})
    out = tmp_path / "s01.jpg"
    assert vl.imagebot_make(scene, out)
    im = Image.open(out)
    assert im.size == (1920, 1080)
    assert im.getpixel((5, 540))[0] < 150   # the dimmed blurred fill at the side, not a stretched picture
    assert im.getpixel((960, 540))[0] > 180

    replies.append({"ok": False, "reason": "the reply has no picture"})
    assert not vl.imagebot_make(scene, tmp_path / "s02.jpg") and vl.IMAGEBOT_OFF is None
    replies.extend([{"ok": False, "reason": "no picture within 170 s"}] * 2)
    assert not vl.imagebot_make(scene, tmp_path / "s03.jpg") and vl.IMAGEBOT_OFF is None
    assert not vl.imagebot_make(scene, tmp_path / "s04.jpg") and vl.IMAGEBOT_OFF   # two timeouts in a row: off
    assert not vl.imagebot_make(scene, tmp_path / "s05.jpg") and not replies        # and no further CLI call

    monkeypatch.setattr(vl, "IMAGEBOT_OFF", None)
    replies.append({"ok": False, "reason": "Grok Bot is not running with its debug port (9333); not restarting it"})
    assert not vl.imagebot_make(scene, tmp_path / "s06.jpg") and "debug port" in vl.IMAGEBOT_OFF


def test_imagebot_prompt_reaches_the_cli_unchanged(tmp_path, monkeypatch):
    """2026-12-15: the prompt travels in a UTF-8 file, never argv - hyphens, quotes, apostrophes, & | < > and a newline
    reach the real tools/imagebot_request.mjs (in dry-run mode: Grok Bot is never touched) byte for byte."""
    import shutil
    import visual_ladder as vl
    node = shutil.which("node") or vl.NODE
    monkeypatch.setattr(vl, "NODE", node)
    monkeypatch.setenv("IMAGEBOT_DRY_RUN", "1")
    prompt = ("A pilot's view - \"climb\" & bank <left> | 50% throttle, it's 5 o'clock\n"
              "second line: don't stop - 'quoted' \u2014 caf\u00e9")
    res = vl.imagebot_request(prompt, wait_s=20)
    assert res.get("reason") == "dry run", res
    assert res.get("sent") == prompt + "\n\nAttach the image to your reply. Do not copy it to the PC.", res

    built = vl.imagebot_prompt({"visual": 'The Wright Flyer\'s wing - "warped" by hand', "people": []})
    assert 'The Wright Flyer\'s wing - "warped" by hand' in built and "F:\\ImageBot" not in built


def test_imagebot_cli_node_tests():
    """tests/imagebot_cli_test.mjs: run() with a mocked Grok Bot, and saveImages() on a mocked page in a headless
    Chromium (skipped there when no Chromium is installed). Never touches the real app."""
    import shutil
    import subprocess as _sp
    import visual_ladder as vl
    node = shutil.which("node") or vl.NODE
    test = Path(__file__).resolve().parent / "imagebot_cli_test.mjs"
    r = _sp.run([node, str(test)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    assert r.returncode == 0 and "all passed" in r.stdout, r.stdout[-2000:] + r.stderr[-1000:]


def test_imagebot_skips_an_empty_or_placeholder_visual(monkeypatch):
    """A shot with no real description is never sent to ImageBot (Studio's "...photorealistic: a beat" prompts); it
    climbs to the next rung, and the rung stays on."""
    import visual_ladder as vl
    calls = []
    monkeypatch.setattr(vl, "imagebot_request", lambda p, *a, **k: calls.append(p) or {"ok": False, "reason": "x"})
    monkeypatch.setattr(vl, "IMAGEBOT_OFF", None)
    for visual in ("", "   ", None, "a beat", "beat 3"):
        assert not vl.imagebot_make({"visual": visual, "narration": "x"}, "unused.jpg")
    assert calls == [] and vl.IMAGEBOT_OFF is None
