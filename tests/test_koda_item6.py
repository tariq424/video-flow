"""Speed spec item 6: one open Koda ask per beat (clip / found still / made image), a per-job switch per request kind,
BOM-safe reads. git and ffprobe are mocked; nothing is pushed."""
import codecs
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import koda_exchange as kx  # noqa: E402


def _repo(tmp_path, monkeypatch, push_rc=0):
    repo = tmp_path / "ex"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(kx, "REPO", repo)
    monkeypatch.setattr(kx, "_git", lambda *a, **k: SimpleNamespace(returncode=push_rc if a[0] == "push" else 0, stderr=""))
    monkeypatch.setattr(kx, "_decodes", lambda p: True)
    kx.reset_job()
    return repo


def _result(repo, e, body, bom=False):
    d = repo / "stock_results"
    d.mkdir(exist_ok=True)
    raw = json.dumps(dict({"schema": kx.RESULT}, **body)).encode("utf-8")
    (d / f"{e['request_id']}.json").write_bytes((codecs.BOM_UTF8 if bom else b"") + raw)


def test_one_open_ask_covers_three_kinds_but_never_a_made_image_of_a_person(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v1", [{"n": 1, "query": "hummingbird hovering feeder", "shot": "a hummingbird"},
                       {"n": 2, "query": "Lincoln speech", "shot": "Lincoln speaks", "person": "Abraham Lincoln"}],
                tmp_path / "koda")
    r1, r2 = b["requests"]["1"], b["requests"]["2"]
    assert r1["kinds"] == ["video", "still", "made"] and r1["target_image_path"].endswith("koda_s01.jpg")
    assert "source_url" in r1["ask"] and "made" in r1["ask"]
    assert r2["kinds"] == ["video", "still"] and "never a made image" in r2["ask"]
    sent = json.loads(next((repo / "stock_requests").glob("*.json")).read_text(encoding="utf-8"))
    assert len(sent["requests"]) == 2


def test_a_bom_result_is_read_and_a_found_still_and_a_made_image_are_taken(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v1", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "b", "shot": "b"},
                       {"n": 3, "query": "c", "shot": "c"}], tmp_path / "koda")
    e1, e2, e3 = (b["requests"][k] for k in "123")
    for e in (e1, e2):
        Path(e["target_image_path"]).write_bytes(b"jpg")
    Path(e3["target_path"]).write_bytes(b"mp4")
    _result(repo, e1, {"status": "delivered", "kind": "still", "target_path": e1["target_image_path"],
                       "source": "Wikimedia Commons", "licence": "CC BY 4.0", "source_url": "https://x/1"}, bom=True)
    _result(repo, e2, {"status": "delivered", "origin": "made", "target_path": e2["target_image_path"]})
    _result(repo, e3, {"status": "delivered", "target_path": e3["target_path"], "source": "Pexels", "licence": "Pexels"})
    got = kx.collect(b, wait_s=1, every=0)
    assert {n: r["kind"] for n, (_, r) in got.items()} == {1: "still", 2: "made", 3: "video"}
    assert kx.credit(got[1][1], "still") == "Photo: Wikimedia Commons, CC BY 4.0 (https://x/1)"
    assert kx.credit(got[2][1], "made") == "Image: AI-generated"
    assert not kx.is_off("picture")


def test_a_made_image_for_a_named_person_is_refused(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v1", [{"n": 1, "query": "Lincoln", "shot": "Lincoln", "person": "Abraham Lincoln"}], tmp_path / "koda")
    e = b["requests"]["1"]
    Path(e["target_image_path"]).write_bytes(b"jpg")
    ok, why = kx.verify(e, {"schema": kx.RESULT, "kind": "made", "target_path": e["target_image_path"]})
    assert not ok and "not asked" in why


def test_a_rate_limit_switches_picture_asks_off_for_the_job_and_reset_turns_them_back_on(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v1", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "b", "shot": "b"}], tmp_path / "koda")
    _result(repo, b["requests"]["1"], {"status": "error", "notes": "429 Too Many Requests"})
    assert kx.collect(b, wait_s=60, every=0) == {}
    assert kx.is_off("picture")
    assert kx.send("v2", [{"n": 3, "query": "c", "shot": "c"}], tmp_path / "koda") is None   # nothing pounds Koda
    kx.reset_job()   # the next job
    assert kx.send("v3", [{"n": 3, "query": "c", "shot": "c"}], tmp_path / "koda") is not None


def test_zero_of_n_answered_or_all_errors_or_a_failed_push_switch_it_off(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v1", [{"n": 1, "query": "a", "shot": "a"}], tmp_path / "koda")
    kx.collect(b, wait_s=0, every=0)
    assert "0 of 1" in kx.OFF["picture"]
    kx.reset_job()
    b = kx.send("v1", [{"n": 1, "query": "a", "shot": "a"}, {"n": 2, "query": "b", "shot": "b"}], tmp_path / "koda")
    for k in "12":
        _result(repo, b["requests"][k], {"status": "error", "notes": "browser crashed"})
    kx.collect(b, wait_s=0, every=0)
    assert "were errors" in kx.OFF["picture"]
    kx.reset_job()
    _repo(tmp_path, monkeypatch, push_rc=1)
    assert kx.send("v1", [{"n": 1, "query": "a", "shot": "a"}], tmp_path / "koda") is None and kx.is_off("picture")


def test_not_found_answers_do_not_switch_it_off(tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    b = kx.send("v1", [{"n": 1, "query": "a", "shot": "a"}], tmp_path / "koda")
    _result(repo, b["requests"]["1"], {"status": "not_found"})
    kx.collect(b, wait_s=0, every=0)
    assert not kx.is_off("picture")


def test_the_visuals_stage_resets_the_switch_and_asks_only_beats_with_a_picture_slot():
    src = (Path(__file__).resolve().parents[1] / "topic_video.py").read_text(encoding="utf-8")
    assert "_kx.reset_job()" in src and "int(k) in slots" in src
    assert 'ai_made=kind == "made"' in src and "a made image never stands in for a named person" in src
