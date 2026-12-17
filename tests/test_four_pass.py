"""Speed spec item 4 - the four-pass walk - with Grok Bot's acceptance tests (2026-12-16 18:43). The vision model,
DeepSeek and the downloads are mocked."""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import topic_video as tv    # noqa: E402
import visual_ladder as vl  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    vl.PRE.clear(), vl.MORE.clear(), vl.reset_judge(), vl.reset_spin()
    vl.READY_ONLY[0] = False
    vl.USED = set()   # a source claimed in one test is not taken in the next
    yield
    vl.PRE.clear(), vl.MORE.clear(), vl.reset_judge(), vl.reset_spin()
    vl.READY_ONLY[0] = False


class _R:
    def __init__(self, j):
        self.j = j

    def json(self):
        return {"message": {"content": json.dumps(self.j)}}


def _judge(monkeypatch, fits):
    """fits: set of file names the judge passes. -> the list of files actually looked at."""
    looks = []

    def look(b64, prompt, name):
        what = __import__("base64").b64decode(b64).decode("utf-8", "replace")   # the test files hold their own name
        looks.append(what)
        return _R({"thing": what, "text_share": "none", "seen": what, "overlay": False, "garbled": False})
    monkeypatch.setattr(vl, "_look", look)
    monkeypatch.setattr(vl, "fast_ask", lambda prompt, max_tokens=800: json.dumps(
        {"subject": 1, "line": 1, "no_conflict": 1, "veto": ""} if any(f in prompt for f in fits)
        else {"subject": 0, "line": 0, "no_conflict": 0, "veto": "", "why": "no"}))
    monkeypatch.setattr(vl, "vision_session", lambda desc: __import__("contextlib").nullcontext())
    return looks


def _stock(tmp_path, name):
    mp4, sheet = tmp_path / f"{name}.mp4", tmp_path / f"{name}.jpg"
    mp4.write_bytes(name.encode() + b"-clip")
    sheet.write_bytes(name.encode() + b"-sheet")
    return {"src": "pexels", "url": f"https://x/{name}", "preview": f"https://x/{name}", "film": True}, mp4, sheet


SCENE = {"narration": "A fox crosses the snow.", "visual": "red fox walking in snow", "queries": ["red fox snow"]}


def test_a_beat_with_a_passing_candidate_on_disk_locks_in_pass_1_with_no_search(tmp_path, monkeypatch):
    _judge(monkeypatch, {"a-sheet"})
    k = vl._skey(SCENE)
    vl.PRE[k] = {"stock": [_stock(tmp_path, "a")], "log": []}
    vl.MORE[("stock", k)] = ([{"src": "pexels", "url": "https://x/b"}], tmp_path, 1)
    monkeypatch.setattr(vl, "stock_prefetch", lambda *a: pytest.fail("pass 1 must not search"))
    monkeypatch.setattr(vl, "_stock_get", lambda *a: pytest.fail("pass 1 must not download"))
    monkeypatch.setattr(vl, "_pexels", lambda *a, **k: pytest.fail("pass 1 must not search"))
    vl.READY_ONLY[0] = True
    c = vl.stock_video(SCENE, tmp_path / "out.mp4", None, tmp_path)
    assert c and c["url"] == "https://x/a" and (tmp_path / "out.mp4").is_file()
    rows = [{"n": 1, "asset": "scene_01.mp4"}, {"n": 2, "asset": "scene_02.jpg"}]
    passes, ladder = {}, {1: {"tried": []}, 2: {"tried": ["stock pexels: does not fit [0/3, missed subject]: no"]}}
    assert tv.mark_passes(rows, lambda r: r["n"] == 1, passes, 1, ladder, lambda n: tv.last_reject(ladder[n]["tried"])) == [1]
    assert passes == {1: 1} and ladder[1]["state"] == "locked" and ladder[2]["state"] == "failed"


def test_nothing_on_disk_is_pending_not_failed_and_pass_1_leaves_the_rest_for_pass_2(tmp_path, monkeypatch):
    _judge(monkeypatch, set())
    k = vl._skey(SCENE)
    vl.MORE[("stock", k)] = ([{"src": "pexels", "url": "https://x/b"}], tmp_path, 1)
    vl.READY_ONLY[0] = True
    assert vl.stock_video(SCENE, tmp_path / "o.mp4", None, tmp_path) is None
    assert ("stock", k) in vl.MORE   # kept for pass 2
    ladder = {3: {"tried": ["stock: nothing that could fit among 0 result(s)"]}}
    tv.mark_passes([{"n": 3, "asset": "scene_03.jpg"}], lambda r: False, {}, 1, ladder, lambda n: tv.last_reject(ladder[n]["tried"]))
    assert ladder[3]["state"] == "pending"


def test_no_candidate_is_judged_twice_across_passes(tmp_path, monkeypatch):
    looks = _judge(monkeypatch, {"b-sheet"})
    k = vl._skey(SCENE)
    vl.PRE[k] = {"stock": [_stock(tmp_path, "a")], "log": []}
    b = _stock(tmp_path, "b")
    vl.MORE[("stock", k)] = ([b[0]], tmp_path, 1)
    monkeypatch.setattr(vl, "_stock_get", lambda cands, d, start: [b])
    vl.READY_ONLY[0] = True
    assert vl.stock_video(SCENE, tmp_path / "o.mp4", None, tmp_path) is None       # pass 1: a judged, rejected
    vl.READY_ONLY[0] = False
    c = vl.stock_video(SCENE, tmp_path / "o.mp4", None, tmp_path)                 # pass 2: a again (cached), then b
    assert c["url"] == "https://x/b"
    assert len(looks) == 2 and vl.judge_stats()["cached"] == 1


def test_a_pending_beat_picks_up_a_late_koda_delivery_in_pass_3():
    got = {4: ("k4.mp4", {}), 5: ("k5.mp4", {}), 6: ("k6.jpg", {})}
    pending = [(4, {}, {}), (6, {}, {})]          # beat 5 locked earlier; 6 was judged already
    assert tv.pass3_arrivals(got, pending, done={6}) == {4: ("k4.mp4", {})}
    src = Path(tv.__file__).read_text(encoding="utf-8")
    i = src.index("# pass 3, revisit: only what arrived since pass 1")
    p3 = src[i:src.index("# pass 4: the remaining rungs", i)]
    assert "join(" not in p3 and "koda_use(arrived" in p3   # nothing waits in pass 3


def test_pass_4_follows_the_measured_order_and_a_beat_stops_at_the_first_rung_that_fires(tmp_path):
    h = tmp_path / "timing_history"
    h.mkdir()
    calls = [{"rung": "stage", "secs": 20, "hit": True}, {"rung": "stage", "secs": 30, "hit": True},
             {"rung": "bing", "secs": 90, "hit": True}, {"rung": "imagebot batch", "secs": 60, "hit": True},
             {"rung": "grok", "secs": 45, "hit": True}]
    (h / "old.json").write_text(json.dumps({"calls": calls}), encoding="utf-8")
    order, med = tv.pass4_order(tmp_path, calls=[{"rung": "bing", "secs": 100, "hit": True}])
    assert order == ["stage", "grok", "imagebot", "bing"] and med["bing"] == 95.0
    assert tv.pass4_order(tmp_path / "none")[0] == ["bing", "grok", "imagebot", "stage"]   # defaults, no history
    seen = []

    def step(name, left, dl):
        seen.append((name, [x[0] for x in left]))
        fires = {"stage": {1}, "grok": {2}, "imagebot": set(), "bing": {3}}[name]
        return [x for x in left if x[0] not in fires]
    left = tv.run_steps(order, [(1,), (2,), (3,), (4,)], step, 600)
    assert seen == [("stage", [1, 2, 3, 4]), ("grok", [2, 3, 4]), ("imagebot", [3, 4]), ("bing", [3, 4])]
    assert left == [(4,)]


def test_a_batch_deadline_drops_its_beats_to_the_next_rung():
    clock = [0.0]
    seen = []

    def step(name, left, dl):
        out = []
        for x in left:
            if clock[0] > dl:            # the step's hard deadline passed: the rest go on
                out.append(x)
                continue
            seen.append((name, x[0]))
            clock[0] += 400 if name == "slow" else 1   # each beat costs 400 s in the slow step
            out.append(x)                # nothing fired
        return out
    tv.run_steps(["slow", "next"], [(1,), (2,), (3,)], step, 600, now=lambda: clock[0])
    assert ("slow", 1) in seen and ("slow", 2) in seen and ("slow", 3) not in seen
    assert ("next", 3) in seen


def test_every_beat_ends_locked_or_at_the_lit_card():
    rows = [{"n": n, "asset": f"scene_{n:02d}.jpg"} for n in (1, 2, 3)]
    passes, ladder = {1: 1}, {1: {"tried": [], "state": "locked"}, 2: {"tried": []}, 3: {"tried": []}}
    tv.mark_passes(rows, lambda r: True, passes, 4, ladder)   # after the last nets every beat has a picture
    assert passes == {1: 1, 2: 4, 3: 4} and all(ladder[n]["state"] == "locked" for n in (1, 2, 3))
    src = Path(tv.__file__).read_text(encoding="utf-8")
    assert 'ladder[s["n"]]["state"] = "card"' in src and "_card_still(" in src


def test_the_timing_report_fills_the_pass_column():
    import job_timing as jt
    rec = jt.Recorder(Path("."), job="J")
    d = rec.data({1: {"fired": "stock"}}, passes={1: 2})
    assert d["passes"] == {"1": 2}
    md = jt.report(d)
    assert "| 1 | stock | 2 |" in md


def test_koda_is_asked_at_the_plan_step_before_pass_1(tmp_path, monkeypatch):
    """Grok Bot's #52 review: the asks go out at the plan step, so passes 1-2 give Koda time to deliver for pass 3."""
    import koda_exchange as kx
    sent = []
    monkeypatch.setattr(kx, "send", lambda vid, needs, d: sent.append(needs) or
                        {"video": vid, "at": 1.0, "requests": {str(x["n"]): {"n": x["n"]} for x in needs}})
    monkeypatch.setattr(tv, "cfg", lambda t: {"koda_wait_min": 8})
    p = {"scenes": [{"queries": ["hummingbird hovering feeder"]}, {"people": ["Ada Lovelace"], "photo": "Ada Lovelace"},
                    {"queries": ["x"]}], "references": []}
    rows = [{"n": 1, "mode": "still", "narration": "a", "prompt": "a hummingbird"},
            {"n": 2, "mode": "still", "narration": "b", "prompt": "a portrait"},
            {"n": 3, "mode": "explainer", "narration": "c", "prompt": "c"}]
    (tmp_path / tv.KODA_EARLY).write_text('{"job": "OLD", "requests": {"9": {}}}', encoding="utf-8")
    b = tv.koda_plan_asks(tmp_path, p, rows, job="J1")
    assert [x["n"] for x in sent[0]] == [1, 2]                       # every picture beat; never an explainer
    assert sent[0][0]["query"] == "hummingbird hovering feeder" and sent[0][1]["person"] == "Ada Lovelace"
    assert tv.koda_early(tmp_path, "J1")["requests"] == b["requests"] and tv.koda_early(tmp_path, "J2") is None
    src = Path(tv.__file__).read_text(encoding="utf-8")
    plan = src[src.index("def cmd_plan("):src.index("__PLAN_DONE__")]
    assert "koda_plan_asks(" in plan                                 # sent by the plan step itself
    vis = src[src.index("def _visuals("):]
    assert vis.index("koda_collect(early_b") < vis.index("r = real_rungs(s, n, sc, real, True)")   # collected before pass 1


def test_a_late_koda_answer_never_replaces_a_real_pick():
    src = Path(tv.__file__).read_text(encoding="utf-8")
    take = src[src.index("    def koda_take():"):src.index("# pass 2 ends with FLUX")]
    assert "not in real" in take and '"person photo"' in take and "koda_use(got, only)" in take


def test_a_step_deadline_scales_with_its_work():
    med = {"bing": 40.0, "stage": 110.0}
    assert tv.step_deadline("bing", 3, med) == 180.0            # 3 beats x 40 s x 1.5
    assert tv.step_deadline("bing", 0, med) == tv.STEP_MIN_S    # floor 60 s
    assert tv.step_deadline("stage", 10, med) == tv.STEP_MAX_S  # cap 600 s
    got = []
    tv.run_steps(["bing", "stage"], [(1,), (2,)], lambda s, left, dl: got.append((s, dl)) or left,
                 lambda s, n: tv.step_deadline(s, n, med), now=lambda: 0.0)
    assert got == [("bing", 120.0), ("stage", 330.0)]


def test_only_finished_calls_count_and_each_median_says_where_it_came_from(tmp_path):
    """Grok Bot's #52 note: timeouts, errors and misses never stretch a median; a rung with no record has a default."""
    calls = [{"rung": "grok", "secs": 40, "hit": True}, {"rung": "grok", "secs": 170, "hit": False},   # a timeout
             {"rung": "grok", "secs": 300, "hit": False, "error": True}, {"rung": "bing", "secs": 35, "hit": True},
             {"rung": "grok", "secs": 60, "hit": False}]                                                 # a clean miss
    src = {}
    order, med = tv.pass4_order(tmp_path, calls=calls, sources=src)
    assert med["grok"] == 50.0 and med["bing"] == 35.0   # 40 and the clean miss's 60; the timeout and the error left out
    assert src["grok"] == "this job" and src["stage"] == "default" and med["stage"] == tv.PASS4_DEFAULT_S["stage"]
    assert min(tv.PASS4_DEFAULT_S.values()) >= tv.DEFAULT_MED_S
    import job_timing as jt
    rec = jt.Recorder(tmp_path, job="J")
    mod = type("M", (), {"f": staticmethod(lambda: 1 / 0), "g": staticmethod(lambda: True)})
    rec.wrap(mod, "f", "grok")
    rec.wrap(mod, "g", "bing")
    with pytest.raises(ZeroDivisionError):
        mod.f()
    mod.g()
    rec.unwrap()
    assert rec.calls[0]["error"] is True and "error" not in rec.calls[1]
