"""The Koda video inspector, no count caps, and a busy ImageBot lock that is not a miss (2026-12-16).
Koda, git and ImageBot are all mocked: nothing is sent anywhere."""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import koda_exchange as kx  # noqa: E402
import topic_video as tv    # noqa: E402
import video_qc as vqc      # noqa: E402
import visual_ladder as vl  # noqa: E402


# ---- Koda's answer -------------------------------------------------------------------------------------------------
def test_verdict_from_field_notes_or_none():
    ok = {"schema": kx.RESULT, "status": "delivered"}
    assert kx.qc_verdict(dict(ok, verdict="reject", reason="a phone is visible")) == ("REJECT", "a phone is visible")
    assert kx.qc_verdict(dict(ok, notes="PASS - the chat app is on screen"))[0] == "PASS"
    assert kx.qc_verdict(dict(ok, notes="looked at it"))[0] is None                  # no verdict word -> no verdict
    assert kx.qc_verdict({"schema": kx.RESULT, "status": "error", "notes": "ChatGPT down"})[0] is None
    assert kx.qc_verdict({"status": "delivered", "verdict": "PASS"})[0] is None      # not a stock-result/1


def test_request_has_the_checks_and_nothing_personal():
    e = kx.qc_request("qc_1_s14", r"F:\x\scene_14.mp4", "a man at a desk, 16:9", "He typed.", "phones", ["Sam Altman"])
    assert e["kind"] == "video_qc" and e["clip_path"].endswith("scene_14.mp4") and e["avoid"] == "phones"
    for word in ("PROMPT CORRECTNESS", "near enough is a PASS", "wrong subject", "wrong person", "avoid-list",
                 "final judge", "notes", "Sam Altman", "PASS", "REJECT"):
        assert word in e["ask"]
    assert "@" not in json.dumps(e)


def test_ask_waits_for_the_result_file(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(kx, "REPO", tmp_path)
    pushes = []

    def git(*a, **k):
        pushes.append(a[0])
        if a[0] == "pull" and pushes.count("pull") == 2:   # Koda's answer arrives with the 2nd pull
            (tmp_path / "stock_results").mkdir(exist_ok=True)
            (tmp_path / "stock_results" / "qc_j_s03.json").write_text(json.dumps(
                {"schema": kx.RESULT, "status": "delivered", "verdict": "REJECT", "reason": "terminal, not a chat app"}))
        return type("R", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(kx, "_git", git)
    v, why, secs, extra = kx.qc_ask("qc_j_s03", "F:/c.mp4", "a chat app", timeout_s=5, every=0.01)
    assert (v, why) == ("REJECT", "terminal, not a chat app")
    req = json.loads((tmp_path / "stock_requests" / "qc_j_s03.json").read_text())
    assert req["requests"][0]["kind"] == "video_qc" and "push" in pushes


def test_ask_timeout_is_no_verdict(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(kx, "REPO", tmp_path)
    monkeypatch.setattr(kx, "_git", lambda *a, **k: type("R", (), {"returncode": 0, "stderr": ""})())
    v, why, *_ = kx.qc_ask("qc_j_s04", "F:/c.mp4", "x", timeout_s=0.05, every=0.01)
    assert v is None and "timeout" in why


# ---- the inspector -------------------------------------------------------------------------------------------------
def test_three_no_verdicts_in_a_row_turn_it_off_and_a_verdict_resets_the_count():
    answers = iter([(None, "timeout", 180), ("PASS", "ok", 20), (None, "t", 1), (None, "t", 1), (None, "t", 1),
                    ("PASS", "never asked", 1)])
    asked = []

    def ask(rid, *a, **k):
        asked.append(rid)
        return next(answers)

    insp = vqc.Inspector("J", "shadow", ask=ask, log=lambda m: None)
    recs = [insp.check({"n": n, "clip": f"c{n}.mp4"}) for n in range(1, 7)]
    assert [r["verdict"] for r in recs] == [None, "PASS", None, None, None, None]
    assert insp.off and len(asked) == 5 and "off for this job" in recs[5]["reason"]
    assert asked[0] == "qc_J_s01"


def test_targets_are_final_clips_flagged_first(tmp_path):
    for a in ("scene_01.mp4", "scene_03.mp4"):
        (tmp_path / a).write_bytes(b"x")
    rows = [{"n": 1, "asset": "scene_01.mp4", "prompt": "p1", "narration": "n1"},
            {"n": 2, "asset": "scene_02.jpg", "prompt": "p2", "narration": "n2"},      # a still: local check only
            {"n": 3, "asset": "scene_03.mp4", "prompt": "p3", "narration": "n3"},
            {"n": 4, "asset": "scene_04.mp4", "prompt": "p4", "narration": "n4"}]      # no file
    meta = {"scene_03.mp4": {"source": "stage"}}
    out = vqc.targets(rows, meta, tmp_path, lambda n: ("phones", ["A"]), flagged=[3])
    assert [x["n"] for x in out] == [3, 1] and out[0]["source"] == "stage" and out[0]["avoid"] == "phones"


def test_save_logs_and_adds_to_the_trail_only_while_ladder_is_this_runs(tmp_path):
    lf = tmp_path / "ladder.json"
    lf.write_text(json.dumps({"3": {"tried": ["stock: no fit"]}}))
    rec = {"job": "J", "n": 3, "mode": "shadow", "verdict": "REJECT", "reason": "no breach display", "secs": 30}
    vqc.save(tmp_path, [rec], lf.stat().st_mtime)
    assert json.loads(lf.read_text())["3"]["tried"][-1].startswith("video qc (shadow): REJECT - no breach display")
    assert json.loads((tmp_path / "video_qc_log.jsonl").read_text().splitlines()[0])["n"] == 3
    before = lf.read_text()
    vqc.save(tmp_path, [dict(rec, n=4)], ladder_mtime=1.0)   # ladder.json is a later job's now: left alone
    assert lf.read_text() == before
    assert [r["n"] for r in json.loads((tmp_path / "video_qc.json").read_text())] == [3, 4]


def test_shadow_job_changes_nothing_but_the_logs(tmp_path):
    clip = tmp_path / "scene_05.mp4"
    clip.write_bytes(b"clip")
    jf = tmp_path / "job.json"
    jf.write_text(json.dumps({"t": str(tmp_path), "job": "J", "timeout_s": 5, "ladder_mtime": None,
                              "items": [{"n": 5, "clip": str(clip), "prompt": "p"}]}))
    recs = vqc.run_job(jf, ask=lambda *a, **k: ("REJECT", "a phone", 3), log=lambda m: None)
    assert recs[0]["verdict"] == "REJECT" and clip.read_bytes() == b"clip"


def test_enforce_reject_drops_the_clip_and_climbs(tmp_path, monkeypatch):
    rows = [{"n": 1, "asset": "scene_01.mp4", "prompt": "a chat app", "narration": "x"},
            {"n": 2, "asset": "scene_02.mp4", "prompt": "a court", "narration": "y"}]
    for a in ("scene_01.mp4", "scene_02.mp4", "scene_01.jpg"):
        (tmp_path / a).write_bytes(b"x")
    meta = {"scene_01.mp4": {"source": "flow"}, "scene_01.jpg": {"source": "video-frame"}, "scene_02.mp4": {"source": "koda"}}
    tags, climbed, sent = [], set(), []
    monkeypatch.setattr(tv, "cfg", lambda t: {"video_qc_mode": "enforce", "video_qc_timeout_s": 5})
    monkeypatch.setattr(tv, "_rows", lambda t: ("", [dict(r, asset=r["asset"].replace(".mp4", ".jpg")) if r["n"] in tags
                                                     else r for r in rows]))
    monkeypatch.setattr(tv, "_set_video_tag", lambda t, n, on: tags.append(n))
    monkeypatch.setattr(tv.fg, "_save_meta", lambda t, m: None)
    monkeypatch.setattr(tv, "log", lambda m: None)
    insp = vqc.Inspector("J", "enforce", ask=lambda rid, *a, **k: ("REJECT", "terminal", 9) if rid.endswith("01")
                         else (None, "timeout", 180), log=lambda m: None)
    ladder = {}
    done = tv.video_qc_enforce(tmp_path, {}, meta, ladder, "J", lambda s: ({}, {}), sent.extend, climbed, inspector=insp)
    assert done == {1, 2} and tags == [1] and climbed == {1} and [x[0] for x in sent] == [1]
    assert "scene_01.mp4" not in meta and "scene_01.jpg" not in meta and not (tmp_path / "scene_01.jpg").exists()
    assert "scene_02.mp4" in meta                                  # no verdict: the beat keeps its clip
    assert ladder[1]["tried"][-1].endswith("-> next rung") and "no verdict" in ladder[2]["tried"][-1]


def test_shadow_and_off_do_nothing_in_the_enforce_pass(monkeypatch):
    for m in ("shadow", "off", "bogus"):
        monkeypatch.setattr(tv, "cfg", lambda t, m=m: {"video_qc_mode": m})
        assert tv.video_qc_enforce("t", {}, {}, {}, "J", None, None, set()) == set()


def test_settings_default_to_shadow_and_no_imagebot_cap():
    assert tv.DEFAULTS["video_qc_mode"] == "shadow" and tv.DEFAULTS["video_qc_timeout_s"] == 720
    assert tv.DEFAULTS["video_qc_enforce_timeout_s"] == 180
    assert tv.DEFAULTS["imagebot_max"] is None


# ---- no count caps -------------------------------------------------------------------------------------------------
def test_imagebot_no_cap_means_every_shot():
    assert tv.imagebot_turns([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], None, 99) == {n: True for n in range(1, 11)}
    assert tv.imagebot_turns([1, 2, 3], 2, 1) == {1: True, 2: False, 3: False}   # a number still works if set


def test_koda_stock_asks_have_no_cap(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(kx, "REPO", tmp_path)
    monkeypatch.setattr(kx, "_git", lambda *a, **k: type("R", (), {"returncode": 0, "stderr": ""})())
    needs = [{"n": n, "query": f"thing {n}", "shot": "s", "person": ""} for n in range(1, 21)]
    b = kx.send("V", needs, tmp_path / "out")
    assert len(b["requests"]) == 20 and not hasattr(kx, "MAX_PER_VIDEO")
    src = Path(tv.__file__).read_text(encoding="utf-8")
    assert "koda_other_max" not in src and "MAX_PER_VIDEO" not in src


# ---- a busy ImageBot lock is not a miss ----------------------------------------------------------------------------
def test_busy_lock_is_not_a_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "IMAGEBOT_OFF", None)
    vl._IMAGEBOT_MISSES[0] = 1
    monkeypatch.setattr(vl, "imagebot_batch", lambda items, wait_s=None: {"ok": False, "scenes": {},
                                                                          "reason": "busy: another ImageBot request is running"})
    sc = {"visual": "a long enough description of a shot"}
    out = vl.imagebot_batch_make([(1, sc, tmp_path / "a.jpg"), (2, sc, tmp_path / "b.jpg")])
    assert out == {1: False, 2: False} and vl.IMAGEBOT_BUSY[0] and vl._IMAGEBOT_MISSES[0] == 1 and not vl.IMAGEBOT_OFF
    monkeypatch.setattr(vl, "imagebot_request", lambda prompt, wait_s=None: {"ok": False, "reason": "busy: x"})
    assert vl.imagebot_make(sc, tmp_path / "c.jpg") is False and vl.IMAGEBOT_BUSY[0] and vl._IMAGEBOT_MISSES[0] == 1
    src = Path(tv.__file__).read_text(encoding="utf-8")
    assert src.count("if vl.IMAGEBOT_BUSY[0]") == 2   # both ImageBot paths give the count back


# ---- Grok Bot's rulings, 2026-12-16 ---------------------------------------------------------------------------------
def test_real_footage_may_show_the_named_person_but_an_ai_clip_may_not():
    real = kx.qc_request("r", "c.mp4", "p", people=["Sam Altman"], real=True)
    ai = kx.qc_request("a", "c.mp4", "p", people=["Sam Altman"], real=False)
    assert real["clip_kind"] == "real" and "known or famous person in it is fine" in real["ask"]
    assert "a different person shown is a wrong person" in real["ask"]
    assert ai["clip_kind"] == "ai" and "Sam Altman included" in ai["ask"] and "is fine (GREEN)" not in ai["ask"]
    assert "ANY recognisable real, known person is a REJECT" in kx.qc_request("b", "c.mp4", "p")["ask"]


def test_clip_kind_comes_from_its_source(tmp_path):
    for a in ("scene_01.mp4", "scene_02.mp4", "scene_03.mp4"):
        (tmp_path / a).write_bytes(b"x")
    rows = [{"n": k, "asset": f"scene_0{k}.mp4"} for k in (1, 2, 3)]
    meta = {"scene_01.mp4": {"source": "stock"}, "scene_02.mp4": {"source": "flow"}, "scene_03.mp4": {"source": "stage"}}
    got = {x["n"]: x["real"] for x in vqc.targets(rows, meta, tmp_path, lambda n: ("", []))}
    assert got == {1: True, 2: False, 3: False}
    seen = []
    vqc.Inspector("J", ask=lambda rid, *a, **k: seen.append(k["real"]) or ("PASS", "", 1), log=lambda m: None).check(
        {"n": 1, "clip": "c", "real": True})
    assert seen == [True]


def _job(tmp_path, n_items=3, **extra):
    jf = tmp_path / "job.json"
    jf.write_text(json.dumps(dict({"t": str(tmp_path), "job": "J", "timeout_s": 5, "ladder_mtime": None,
                                   "items": [{"n": k, "clip": "c", "prompt": "p"} for k in range(1, n_items + 1)]}, **extra)))
    return jf


def test_background_run_stops_when_asked_past_its_deadline_or_when_its_job_was_cancelled(tmp_path):
    asked = []

    def ask(rid, *a, **k):
        asked.append(rid)
        if len(asked) == 1:
            vqc.StopFile(tmp_path).set("a newer run started")
        return "PASS", "", 1

    assert len(vqc.run_job(_job(tmp_path), ask=ask, log=lambda m: None, ended=lambda j: False)) == 1
    left = [r for r in json.loads((tmp_path / "video_qc.json").read_text()) if r["verdict"] is None]
    assert [r["n"] for r in left] == [2, 3] and "a newer run started" in left[0]["reason"]
    (tmp_path / "STOP").unlink()
    assert vqc.run_job(_job(tmp_path, deadline=time.time() - 1), ask=ask, log=lambda m: None, ended=lambda j: False) == []
    assert vqc.run_job(_job(tmp_path, factory_job="F1"), ask=ask, log=lambda m: None, ended=lambda j: j == "F1") == []
    assert len(vqc.run_job(_job(tmp_path), ask=lambda *a, **k: ("PASS", "", 1), log=lambda m: None,
                           ended=lambda j: False)) == 3 and (tmp_path / "DONE").is_file()


def test_a_new_background_run_stops_the_old_one(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(vqc.subprocess, "Popen", lambda *a, **k: started.append(a) or type("P", (), {"pid": 1})())
    monkeypatch.setattr(vqc, "factory_job", lambda: ("F1", None))
    clip = tmp_path / "scene_02.mp4"
    clip.write_bytes(b"x")
    item = [{"n": 2, "clip": str(clip), "prompt": "p"}]
    j1 = vqc.start_shadow(tmp_path, "A", item, log=lambda m: None)
    j2 = vqc.start_shadow(tmp_path, "B", item, log=lambda m: None)
    assert (j1.parent / "STOP").is_file() and not (j2.parent / "STOP").exists() and len(started) == 2
    job = json.loads(j2.read_text())
    assert job["factory_job"] == "F1" and job["deadline"] > time.time() and job["items"][0]["clip"].endswith("scene_02.mp4")


# ---- D561 follow-ups (Grok Bot, 2026-12-16) ------------------------------------------------------------------------
D561 = ("<one-line reason>. Show more Copy message Share prompt Edit message Visualizing Video Frames Across Timeline "
        "ChatGPT can make mistakes. Check important info. Latest response Add files and more Ask ChatGPT")


def test_page_chrome_is_cut_and_a_bare_placeholder_is_reason_missing():
    assert vqc.clean_reason(D561) == ("(no reason given)", True)
    assert vqc.clean_reason("REJECT: a terminal with Access Denied, not a chat app. Copy message Share") == \
        ("REJECT: a terminal with Access Denied, not a chat app", False)
    assert vqc.clean_reason("The phone on the table is on the avoid list") == ("The phone on the table is on the avoid list", False)


def test_raw_reply_is_kept_and_bare_verdicts_are_not_counted():
    insp = vqc.Inspector("J", ask=lambda *a, **k: ("REJECT", D561, 570), log=lambda m: None)
    r = insp.check({"n": 36, "clip": "c"})
    assert r["verdict"] == "REJECT" and r["reason_missing"] and r["raw"].startswith("<one-line reason>")
    assert "1 verdict(s) without a reason (not counted)" in vqc.summary(insp.records) and "0 REJECT" in vqc.summary(insp.records)
    t = vqc.Inspector("J", ask=lambda *a, **k: (None, "timeout after 720 s", 720), log=lambda m: None).check({"n": 1, "clip": "c"})
    assert t["reason"] == "timeout after 720 s" and not t["reason_missing"]


def test_checks_wait_behind_open_stock_asks(tmp_path):
    waits = iter([["factory_x_s01"], ["factory_x_s01"], []])
    slept = []
    assert vqc.wait_turn(vqc.StopFile(tmp_path), time.time() + 99, lambda m: None, lambda: next(waits), sleep=slept.append)
    assert len(slept) == 2
    vqc.StopFile(tmp_path).set("newer run")
    assert not vqc.wait_turn(vqc.StopFile(tmp_path), time.time() + 99, lambda m: None, lambda: ["s"], sleep=slept.append)


def test_a_stop_while_waiting_records_the_scene_it_was_waiting_for(tmp_path):
    asked = []

    def pending():
        vqc.StopFile(tmp_path).set("a newer run started")
        return ["factory_x_s01"]

    recs = vqc.run_job(_job(tmp_path, n_items=2), ask=lambda *a, **k: asked.append(1), log=lambda m: None,
                       ended=lambda j: False, pending=pending)
    assert recs == [] and not asked
    assert [r["n"] for r in json.loads((tmp_path / "video_qc.json").read_text())] == [1, 2]


def test_stock_open_lists_unanswered_stock_asks_only(tmp_path, monkeypatch):
    monkeypatch.setattr(kx, "REPO", tmp_path)
    (tmp_path / "stock_requests").mkdir()
    (tmp_path / "stock_results").mkdir()
    (tmp_path / "stock_requests" / "factory_V.json").write_text(json.dumps({"requests": [
        {"request_id": "factory_V_s01"}, {"request_id": "factory_V_s02"}]}))
    (tmp_path / "stock_requests" / "qc_J_s03.json").write_text(json.dumps({"requests": [{"request_id": "qc_J_s03", "kind": "video_qc"}]}))
    (tmp_path / "stock_results" / "factory_V_s02.json").write_text("{}")
    assert kx.stock_open() == ["factory_V_s01"]
    assert kx.stock_open(now=time.time() + 5000) == []        # an old ask Koda never answered does not block forever


def test_waiting_behind_stock_moves_the_deadline_on(tmp_path):
    now = time.time()
    clock = [now]
    real_time = vqc.time.time
    vqc.time.time = lambda: clock[0]
    try:
        n = [0]

        def pending():   # stock is open for an hour: far past the 10-minute deadline, inside the 3x hard cap
            n[0] += 1
            clock[0] += 600
            return ["factory_x_s01"] if n[0] < 7 else []

        recs = vqc.run_job(_job(tmp_path, n_items=1, started=now - 1200, deadline=now + 600), ask=lambda *a, **k: ("PASS", "ok fine", 1),
                           log=lambda m: None, ended=lambda j: False, pending=pending, sleep=lambda s: None)
    finally:
        vqc.time.time = real_time
    assert [r["verdict"] for r in recs] == ["PASS"]   # waited out the stock asks and was still checked
    clock[0] = now
    vqc.time.time = lambda: clock[0]
    try:
        n[0] = -100   # stock never clears: the hard cap (3x the planned time) ends the wait, the scene is recorded
        recs = vqc.run_job(_job(tmp_path, n_items=1, started=now - 1200, deadline=now + 600), ask=lambda *a, **k: ("PASS", "x", 1),
                           log=lambda m: None, ended=lambda j: False, pending=pending, sleep=lambda s: None)
    finally:
        vqc.time.time = real_time
    assert recs == [] and "not checked - past its deadline" in json.loads((tmp_path / "video_qc.json").read_text())[-1]["reason"]


# ---- Tariq's QC criteria ruling, 2026-12-16 (koda_notes/qc_criteria_override.md) -----------------------------------
D563 = {"schema": "stock-result/1", "request_id": "qc_live20261216_s36", "status": "delivered", "verdict": "REJECT",
        "reason": "The clip shows a developer facing a large desktop monitor displaying green terminal code and a red "
                  "rectangular notification. The prompt required a laptop displaying rounded message bubbles, a "
                  "conversation sidebar, and a glowing bottom input bar, none of which are visible.",
        "notes": "D563: ChatGPT REJECT"}


def test_d563_reply_reads_whole_and_keeps_kodas_notes():
    v, why = kx.qc_verdict(D563)
    insp = vqc.Inspector("J", ask=lambda *a, **k: (v, why, 17, {"notes": D563["notes"]}), log=lambda m: None)
    r = insp.check({"n": 36, "clip": "c", "real": True, "source": "stock"})
    assert r["verdict"] == "REJECT" and not r["reason_missing"] and r["reason"].startswith("The clip shows a developer")
    assert r["koda_notes"] == "D563: ChatGPT REJECT" and "overridden" not in r and r["clip_kind"] == "real"


def _one(reason, real):
    return vqc.Inspector("J", ask=lambda *a, **k: ("REJECT", reason, 9), log=lambda m: None).check(
        {"n": 1, "clip": "c", "real": real})


def test_a_known_person_in_real_footage_is_green_but_never_in_an_ai_clip():
    famous = "The clip clearly shows a recognisable real person, a famous public figure, at a podium."
    r = _one(famous, real=True)
    assert r["verdict"] == "PASS" and r["overridden"] == "REJECT" and r["reason"].startswith("GREEN")
    assert r["reason_original"] == famous.rstrip(".")
    assert _one(famous, real=False)["verdict"] == "REJECT"                       # AI-made: the people rule stands


def test_wrong_person_or_subject_is_still_a_reject_on_real_footage():
    assert _one("The prompt asks for Trump in a suit; the clip shows a different man, a recognisable actor, in the same attire.",
                real=True)["verdict"] == "REJECT"
    assert _one("A high-school diploma is shown instead of a building certificate.", real=True)["verdict"] == "REJECT"


def test_a_bare_verdict_word_is_no_reason():
    for bare in ("REJECT", "PASS.", "Verdict: REJECT", "green"):
        assert vqc.clean_reason(bare) == ("(no reason given)", True), bare
    assert vqc.clean_reason("REJECT: a phone is the focus")[1] is False


# ---- speed spec item 2: selection + batches of 4 (Grok Bot, 2026-12-16) --------------------------------------------
def test_select_checks_risky_beats_and_skips_clean_real_stock():
    sel = lambda **k: vqc.select(dict({"source": "stock", "real": True, "people": [], "partial": False}, **k))
    assert sel() == (False, "real media, full fit, no person")
    assert sel(people=["Sam Altman"])[0] and sel(partial=True)[0]
    assert sel(source="flow", real=False)[1] == "AI-made" and sel(source="card", real=False)[1] == "a last-net stand-in"


def test_targets_mark_a_related_pass_as_partial(tmp_path):
    for a in ("scene_01.mp4", "scene_02.mp4", "scene_03.jpg"):
        (tmp_path / a).write_bytes(b"x")
    rows = [{"n": 1, "asset": "scene_01.mp4"}, {"n": 2, "asset": "scene_02.mp4"}, {"n": 3, "asset": "scene_03.jpg"}]
    meta = {"scene_01.mp4": {"source": "stock"}, "scene_02.mp4": {"source": "stock"}, "scene_03.jpg": {"source": "bing"}}
    trails = {1: ["stock pexels: ok (related) - a man"], 2: ["stock pexels: ok (fits) - a hummingbird"]}
    got = {x["n"]: (x["check"], x["partial"]) for x in vqc.targets(rows, meta, tmp_path, lambda n: ("", []),
                                                                   trail=lambda n: trails.get(n, []))}
    assert got == {1: (True, True), 2: (False, False), 3: (True, False)}
    assert [x["n"] for x in vqc.targets(rows, meta, tmp_path, lambda n: ("", []), clips_only=True)] == [1, 2]


CHROME_REPLY = """View analysis Copy Feedback Read aloud Share
s03 | REJECT | A terminal on a desktop monitor. The prompt asked for a chat app on a laptop. No chat bubbles.
beat 7 | pass | Server racks with a red alert map, as asked.
s09 | MAYBE | unsure
garbage line
s99 | PASS | not asked for"""


def test_reply_lines_parse_per_beat_and_ignore_everything_else():
    got = kx.parse_qc_lines(CHROME_REPLY, ["s03", "s07", "s09"])
    assert set(got) == {"s03", "s07"} and got["s03"][0] == "REJECT" and got["s07"] == ("PASS", "Server racks with a red alert map, as asked.")


def test_batch_request_labels_up_to_four_clips():
    items = [{"n": k, "clip": f"F:/c{k}.mp4", "prompt": f"p{k}", "narration": f"line {k}", "real": k == 1} for k in range(1, 7)]
    r = kx.qc_batch_request("qc_J_b01", items)
    assert r["kind"] == "video_qc_batch" and [c["beat_id"] for c in r["clips"]] == ["s01", "s02", "s03", "s04"]
    assert r["clips"][0]["clip_kind"] == "real" and r["clips"][1]["line"] == "line 2" and "<beat_id> | PASS or REJECT |" in r["ask"]


def test_batch_records_parsed_unparsed_and_the_off_switch():
    calls = []

    def ask_batch(rid, items, **k):
        calls.append(rid)
        if len(calls) == 1:
            return {"s01": ("REJECT", "A phone is the focus. Copy message Share")}, "raw", 40, ""
        return {}, "", 720, "timeout after 720 s"

    insp = vqc.Inspector("J", ask_batch=ask_batch, log=lambda m: None)
    recs = insp.check_batch([{"n": 1, "clip": "a"}, {"n": 2, "clip": "b"}])
    assert recs[0]["verdict"] == "REJECT" and recs[0]["reason"] == "A phone is the focus" and recs[0]["batch_secs"] == 40
    assert recs[1]["verdict"] is None and recs[1]["reason"] == "(no reason given)"
    for _ in range(3):
        insp.check_batch([{"n": 3, "clip": "c"}])
    assert insp.off and calls == ["qc_J_b01", "qc_J_b02", "qc_J_b03", "qc_J_b04"]
    assert "off for this job" in insp.check_batch([{"n": 4, "clip": "d"}])[0]["reason"] and len(calls) == 4
    s = vqc.summary(insp.records, insp.batches)
    assert "1 REJECT" in s and "1 '(no reason given)'" in s and "4 batch(es)" in s


def test_background_run_sends_batches_of_four_and_logs_skipped(tmp_path):
    items = [{"n": k, "clip": "c", "prompt": "p", "check": k != 2, "why": "x"} for k in range(1, 8)]
    jf = tmp_path / "job.json"
    jf.write_text(json.dumps({"t": str(tmp_path), "job": "J", "timeout_s": 5, "ladder_mtime": None, "items": items}))
    sent = []

    def ask_batch(rid, its, **k):
        sent.append([x["n"] for x in its])
        return {kx.beat_id(x["n"]): ("PASS", "fits the line well") for x in its}, "", 20, ""

    import video_qc as v
    orig = v.Inspector.__init__

    def init(self, *a, **k):
        k.pop("ask", None)
        orig(self, *a, ask_batch=ask_batch, **k)
    v.Inspector.__init__ = init
    try:
        recs = v.run_job(jf, log=lambda m: None, ended=lambda j: False)
    finally:
        v.Inspector.__init__ = orig
    assert sent == [[1, 3, 4, 5], [6, 7]] and len(recs) == 6
    logged = json.loads((tmp_path / "video_qc.json").read_text())
    assert [r["n"] for r in logged if r.get("skipped")] == [2]
    assert "6 checked, 1 skipped" in (tmp_path / "DONE").read_text()


def test_a_result_file_with_a_bom_parses(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(kx, "REPO", tmp_path)

    def git(*a, **k):
        if a[0] == "pull":
            (tmp_path / "stock_results").mkdir(exist_ok=True)
            (tmp_path / "stock_results" / "qc_J_b01.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(
                {"schema": kx.RESULT, "status": "delivered", "reply": "s05 | PASS | right subject, fits"}).encode())
        return type("R", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(kx, "_git", git)
    got, raw, secs, why = kx.qc_batch_ask("qc_J_b01", [{"n": 5, "clip": "c"}], timeout_s=5, every=0.01)
    assert got == {"s05": ("PASS", "right subject, fits")} and why == ""


def test_first_batch_with_no_verdict_falls_back_to_single_asks_for_this_job_only(monkeypatch):
    singles, batches = [], []
    monkeypatch.setattr(kx, "qc_ask", lambda rid, *a, **k: singles.append(rid) or ("PASS", "fits the line", 15, {}))

    def ask_batch(rid, items, **k):
        batches.append(rid)
        return {}, "", 30, "error: unknown kind video_qc_batch"

    logs = []
    insp = vqc.Inspector("J", ask_batch=ask_batch, log=logs.append)
    first = insp.check_batch([{"n": 1, "clip": "a"}, {"n": 2, "clip": "b"}])
    later = insp.check_batch([{"n": 3, "clip": "c"}])
    assert [r["verdict"] for r in first + later] == ["PASS"] * 3 and batches == ["qc_J_b01"]
    assert singles == ["qc_J_s01", "qc_J_s02", "qc_J_s03"] and insp.single and any("BATCHES OFF" in m for m in logs)
    nxt = vqc.Inspector("J2", ask_batch=ask_batch, log=lambda m: None)   # the next job tries batches again
    assert nxt.single is None and nxt.ask is None


def test_the_off_switch_resets_with_the_next_job():
    dead = lambda rid, items, **k: ({}, "", 1, "timeout")
    insp = vqc.Inspector("J", ask=lambda *a, **k: (None, "timeout", 1), log=lambda m: None)
    for n in range(3):
        insp.check({"n": n, "clip": "c"})
    assert insp.off
    assert vqc.Inspector("J2", ask_batch=dead, log=lambda m: None).off is None
