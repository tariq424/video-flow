"""Speed spec item 5 (anti-spin) + Grok Bot's #49 follow-up (the Koda switch split by kind). Network, git and the
makers are mocked."""
import codecs
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import job_timing as jt     # noqa: E402
import koda_exchange as kx  # noqa: E402
import visual_ladder as vl  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    yield
    vl.reset_spin()   # nothing switched off here leaks into another test file
    kx.reset_job()


class _Resp:
    def __init__(self, code=200, j=None):
        self.status_code, self._j, self.text = code, j or {}, ""

    def json(self):
        return self._j


def test_outside_a_shot_each_search_call_counts_toward_the_breaker(monkeypatch):
    vl.reset_spin()
    calls = []
    answers = iter([[]] * 5 + [[{"x": 1}]] + [[]] * 6 + [[{"x": 2}]])

    @vl._searched("demo")
    def search(q):
        calls.append(q)
        return next(answers)
    for i in range(6):
        search(f"q{i}")          # 5 misses, then a hit resets the count
    assert not vl.spin_off("demo")
    for i in range(6, 12):
        search(f"q{i}")          # 6 misses in a row
    assert "6 shots in a row" in vl.spin_off("demo")
    assert search("q99") == [] and len(calls) == 12   # off: not called again
    vl.reset_spin()
    assert not vl.spin_off("demo")


def test_the_same_search_is_never_asked_twice_in_a_job(monkeypatch):
    vl.reset_spin()
    calls = []
    monkeypatch.setattr(vl, "_key", lambda name: "k")
    monkeypatch.setattr(vl.requests, "get", lambda *a, **k: calls.append(1) or _Resp(200, {"videos": []}))
    assert vl._pexels("red fox running") == [] and vl._pexels("Red fox running") == []
    assert len(calls) == 1 and vl.SPIN["miss"]["pexels"] == 1


def test_a_rung_that_fails_the_same_way_twice_is_off_for_the_job(monkeypatch):
    vl.reset_spin()
    calls = []
    monkeypatch.setattr(vl.requests, "get", lambda *a, **k: calls.append(1) or _Resp(503))
    vl._openverse("a"), vl._openverse("b")
    assert "failed the same way twice (HTTP 503)" in vl.spin_off("openverse")
    assert vl._openverse("c") == [] and len(calls) == 2
    vl.reset_spin()
    assert not vl.spin_fail("x", "HTTP 500 at 12:01") and not vl.spin_fail("x", "timeout")   # two different ways
    assert vl.spin_fail("x", "HTTP 500 at 12:07")   # the same way, other numbers


def test_a_maker_failing_twice_the_same_way_is_skipped_and_a_content_refusal_never_counts(monkeypatch, tmp_path):
    vl.reset_spin()
    import bing_creator
    seen = []

    def gen(prompt):
        seen.append(prompt)
        if "refuse" in prompt:
            raise bing_creator.Blocker("content policy: prompt refused")
        raise ConnectionError("browser closed")
    monkeypatch.setattr(bing_creator, "generate", gen)
    monkeypatch.setattr(vl, "BING_OFF", None)
    assert not vl.bing_make({"visual": "refuse me"}, tmp_path / "a.jpg")
    assert not vl.bing_make({"visual": "a"}, tmp_path / "a.jpg") and not vl.bing_make({"visual": "b"}, tmp_path / "a.jpg")
    assert vl.spin_off("bing") and not vl.BING_OFF
    assert not vl.bing_make({"visual": "c"}, tmp_path / "a.jpg") and len(seen) == 3


def test_cloudflare_is_called_once_per_shot_and_the_last_nets_run_once():
    src = (Path(__file__).resolve().parents[1] / "topic_video.py").read_text(encoding="utf-8")
    assert "for k in range(1):   # speed spec item 5" in src and "for rnd in range(3)" not in src
    assert "time.sleep(20)" not in src and "vl.reset_spin()" in src


def test_the_timing_report_lists_what_was_switched_off():
    md = jt.report({"job": "J", "started": 0, "visuals_s": 1, "calls": [], "stages": {},
                    "trips": [{"rung": "pexels", "why": "breaker: 6 searches in a row found nothing"},
                              {"rung": "koda made", "why": "rate limit"}]})
    assert "## Switched off for this job" in md and "- pexels: breaker" in md and "- koda made: rate limit" in md


# --- Koda: the switch split by kind (Grok Bot, #49 review) -------------------------------------------------------------
def _repo(tmp_path, monkeypatch):
    repo = tmp_path / "ex"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(kx, "REPO", repo)
    monkeypatch.setattr(kx, "_git", lambda *a, **k: SimpleNamespace(returncode=0, stderr=""))
    monkeypatch.setattr(kx, "_decodes", lambda p: True)
    kx.reset_job()
    return repo


def _res(repo, e, body):
    d = repo / "stock_results"
    d.mkdir(exist_ok=True)
    (d / f"{e['request_id']}.json").write_bytes(codecs.BOM_UTF8 + json.dumps(dict({"schema": kx.RESULT}, **body)).encode())


def test_a_made_only_rate_limit_turns_off_made_and_keeps_clips_and_stills(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "b", "shot": "b"}], tmp_path / "k")
    _res(repo, b["requests"]["1"], {"status": "rate_limited", "kind": "made", "notes": "image generation limit"})
    e2 = b["requests"]["2"]
    Path(e2["target_path"]).write_bytes(b"mp4")
    _res(repo, e2, {"status": "delivered", "kind": "video", "target_path": e2["target_path"], "licence": "Pexels"})
    got = kx.collect(b, wait_s=0, every=0)
    assert list(got) == [2] and kx.is_off("made") and not kx.is_off("picture")
    b2 = kx.send("v2", [{"n": 3, "query": "c", "shot": "c"}], tmp_path / "k")
    assert b2["requests"]["3"]["kinds"] == ["video", "still"] and "make an image" not in b2["requests"]["3"]["ask"].lower()


def test_made_errors_twice_turn_off_made_only(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "b", "shot": "b"}], tmp_path / "k")
    for k in "12":
        _res(repo, b["requests"][k], {"status": "error", "notes": "image generation failed"})
    kx.collect(b, wait_s=0, every=0)
    assert kx.is_off("made") and not kx.is_off("video") and not kx.is_off("picture")


def test_the_whole_picture_ask_goes_off_only_when_all_three_kinds_are_off(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    kx.switch_off("made", "x")
    kx.switch_off("still", "y")
    assert not kx.is_off("picture")
    b = kx.send("v", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "P", "shot": "P", "person": "Ada Lovelace"}],
                tmp_path / "k")
    assert b["requests"]["1"]["kinds"] == ["video"] and b["requests"]["2"]["kinds"] == ["video"]
    kx.switch_off("video", "z")
    assert "all off" in kx.OFF["picture"]
    assert kx.send("v", [{"n": 1, "query": "a", "shot": "a"}], tmp_path / "k") is None


def test_a_person_beat_is_not_asked_when_only_made_is_left(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    kx.switch_off("video", "x")
    kx.switch_off("still", "y")
    b = kx.send("v", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "P", "shot": "P", "person": "Ada Lovelace"}],
                tmp_path / "k")
    assert list(b["requests"]) == ["1"] and b["requests"]["1"]["kinds"] == ["made"]


def test_the_search_breaker_counts_shots_not_calls_and_a_hit_resets_it():
    """Grok Bot's #50 review: one miss per shot when every phrasing came back empty (searches run in worker threads)."""
    vl.reset_spin()
    calls = []
    hits = set()

    @vl._searched("demo2")
    def search(q):
        calls.append(q)
        return [{"x": q}] if q in hits else []

    def shot(i):
        with vl.shot_searches():
            vl._parallel(search, [f"s{i} a", f"s{i} b", f"s{i} c"], workers=3, budget=10)
    for i in range(5):
        shot(i)                 # 5 shots, 15 empty calls: not tripped (per call it would have been)
    assert not vl.spin_off("demo2") and vl.SPIN["miss"]["demo2"] == 5
    hits.add("s5 b")
    shot(5)                     # one phrasing found something: the shot is a hit, the count resets
    assert vl.SPIN["miss"]["demo2"] == 0
    for i in range(6, 11):
        shot(i)
    assert not vl.spin_off("demo2")
    shot(11)                    # the 6th empty shot in a row
    assert "6 shots in a row" in vl.spin_off("demo2")
    n = len(calls)
    shot(12)
    assert len(calls) == n      # off: no more calls


def test_stage_asks_deepseek_again_only_once_for_an_unusable_answer(tmp_path, monkeypatch):
    import stage_scene as ss
    kit = tmp_path / "kit"
    (kit / "tools").mkdir(parents=True)
    (kit / "tools" / "render.mjs").write_text("", encoding="utf-8")
    monkeypatch.setattr(ss, "KIT", kit)
    monkeypatch.setattr(ss.shutil, "which", lambda name: "node")
    asked = []
    ok = ss.scene_clip("a lighthouse at dusk", "The light still turns.", 6, tmp_path / "o.mp4", tmp_path / "w",
                       ask=lambda *a, **k: asked.append(1) or "not json at all")
    assert ok is False and len(asked) == 2
