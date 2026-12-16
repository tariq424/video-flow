"""Speed spec item 3 (Grok Bot's rulings 2026-12-16): pass at 2 of 3, vetoes, judge cache, one re-ask, size floors.
The vision model and DeepSeek are mocked."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import job_timing as jt     # noqa: E402
import visual_ladder as vl  # noqa: E402

DESC = {"thing": "an office", "text_share": "none", "seen": "people at desks", "overlay": False, "garbled": False}


class _R:
    def __init__(self, j):
        self.j = j

    def json(self):
        return {"message": {"content": json.dumps(self.j)}}


def _setup(monkeypatch, verdicts, desc=DESC):
    looks, asks = [], []
    monkeypatch.setattr(vl, "_look", lambda b64, prompt, name: looks.append(name) or _R(desc))
    it = iter(verdicts)

    def ask(prompt, max_tokens=800):
        asks.append(prompt)
        v = next(it)
        return v if isinstance(v, str) else json.dumps(v)
    monkeypatch.setattr(vl, "fast_ask", ask)
    vl.reset_judge()
    return looks, asks


def _pic(tmp_path, name="a.jpg", data=b"pic"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


def test_two_of_three_passes_three_is_full_one_fails_with_its_missed_flags(tmp_path, monkeypatch):
    _setup(monkeypatch, [{"subject": 1, "line": 1, "no_conflict": 0, "veto": "", "why": "modern office"},
                         {"subject": 1, "line": 1, "no_conflict": 1, "veto": ""},
                         {"subject": 0, "line": 1, "no_conflict": 0, "veto": "", "why": "a boat"}])
    ok2, why2 = vl.check(_pic(tmp_path, "a.jpg", b"1"), "The company grew fast.", "an office")
    ok3, why3 = vl.check(_pic(tmp_path, "b.jpg", b"2"), "The company grew fast.", "an office")
    ok1, why1 = vl.check(_pic(tmp_path, "c.jpg", b"3"), "The company grew fast.", "an office")
    assert ok2 and why2.startswith("ok (related) [2/3, missed no_conflict]")
    assert ok3 and why3.startswith("ok [3/3]")
    assert not ok1 and "[1/3, missed subject, no_conflict]" in why1
    st = vl.judge_stats()
    assert (st["pass_3"], st["pass_2"], st["rejected"], st["missed"]) == (1, 1, 1, {"subject": 1, "no_conflict": 1})


def test_a_veto_rejects_whatever_the_score(tmp_path, monkeypatch):
    _setup(monkeypatch, [{"subject": 1, "line": 1, "no_conflict": 1, "veto": "stand_in", "why": "a stranger as the CEO"}])
    ok, why = vl.check(_pic(tmp_path), "Altman spoke.", "the CEO on stage")
    assert not ok and why.startswith("veto: stand_in") and vl.judge_stats()["vetoes"] == {"stand_in": 1}


def test_ai_and_era_vetoes_are_asked_only_when_they_apply(tmp_path, monkeypatch):
    _, asks = _setup(monkeypatch, [{"subject": 1, "line": 1, "no_conflict": 1, "veto": ""}] * 3)
    vl.check(_pic(tmp_path, "a.jpg", b"1"), "The company grew fast.", "an office")
    vl.check(_pic(tmp_path, "b.jpg", b"2"), "In 1952 the board met in this room.", "a boardroom", ai_made=True)
    vl.check(_pic(tmp_path, "c.jpg", b"3"), "Archival footage shows the crowd.", "archival photo of a crowd", avoid="phones")
    assert '"real_person"' not in asks[0] and '"era"' not in asks[0] and '"avoid"' not in asks[0]
    assert '"real_person"' in asks[1] and '"era": the narration names its own date or period (1952)' in asks[1]
    assert '"era"' in asks[2] and "Archival" in asks[2] and '"avoid": its main focus is something this shot must NOT show: phones' in asks[2]


def test_mostly_text_is_kept_when_the_shot_asks_for_a_document(tmp_path, monkeypatch):
    letter = dict(DESC, thing="a handwritten letter", text_share="lots")
    _setup(monkeypatch, [{"subject": 1, "line": 1, "no_conflict": 1, "veto": ""}], desc=letter)
    ok, why = vl.check(_pic(tmp_path, "a.jpg", b"1"), "Pilate's letter survives.", "close-up of an old letter")
    assert ok
    ok, why = vl.check(_pic(tmp_path, "b.jpg", b"2"), "The city woke up.", "a city street at dawn")
    assert not ok and why.startswith("mostly text")


def test_nothing_is_judged_twice_and_a_new_judge_version_or_an_outage_is_not_reused(tmp_path, monkeypatch):
    looks, asks = _setup(monkeypatch, [{"subject": 1, "line": 1, "no_conflict": 1, "veto": ""}] * 3)
    p = _pic(tmp_path)
    first = vl.check(p, "line", "shot")
    again = vl.check(_pic(tmp_path, "copy.jpg", b"pic"), "line", "shot")   # same bytes, another file name
    assert again == (first[0], first[1] + " (cached)") and len(looks) == 1 and len(asks) == 1
    assert vl.judge_stats()["cached"] == 1
    monkeypatch.setattr(vl, "JUDGE_VERSION", "other")
    vl.check(p, "line", "shot")
    assert len(asks) == 2
    monkeypatch.setattr(vl, "_look", lambda *a: 1 / 0)
    q = _pic(tmp_path, "new.jpg", b"new")
    assert vl.check(q, "line", "shot")[1].startswith("check unavailable")
    assert not any(k[0] == __import__("hashlib").sha1(b"new").hexdigest() for k in vl.JUDGE_CACHE)


def test_an_empty_answer_is_asked_again_exactly_once(tmp_path, monkeypatch):
    _, asks = _setup(monkeypatch, ["", "", {"subject": 1}])
    ok, why = vl.check(_pic(tmp_path), "line", "shot")
    assert not ok and why.startswith("judge unavailable") and len(asks) == 2


def test_size_floors_are_lowered_and_the_report_shows_the_judge():
    assert vl.MIN_W == 640 and vl.STOCK_MIN_W == 960
    md = jt.report({"job": "J", "started": 0, "visuals_s": 60, "calls": [], "stages": {},
                    "judge": {"judged": 5, "cached": 2, "pass_3": 1, "pass_2": 2, "rejected": 2,
                              "missed": {"subject": 2, "line": 1}, "vetoes": {"overlay": 1}}})
    assert "passed 1 at 3/3 and 2 at 2/3; rejected 2" in md and "subject 2, line 1" in md and "overlay 1" in md
