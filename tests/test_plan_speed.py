"""Grok Bot's review 2026-12-15: a long plan's parts are written side by side, and a small JSON slip is repaired instead
of costing a whole retry."""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import topic_video as tv  # noqa: E402


def test_json_slips_are_repaired_without_a_retry():
    missing = '{"title": "x", "scenes": [\n {"visual": "a", "narration": "b"}\n {"visual": "c", "narration": "d"},\n]}'
    assert [s["visual"] for s in tv._json_of(missing)["scenes"]] == ["a", "c"]
    assert tv._json_of('{"a": [1, 2,], "b": {"c": 1}}') == {"a": [1, 2], "b": {"c": 1}}
    try:
        tv._json_of('{"a": [1, 2')
        assert False, "a reply cut off mid-way still raises (and gets the retry)"
    except ValueError:
        pass


def test_parts_are_written_side_by_side_in_order(monkeypatch):
    outline = {"title": "T", "parts": [{"title": f"P{k}", "covers": f"covers {k}"} for k in range(1, 5)]}
    monkeypatch.setattr(tv, "ask", lambda *a, **k: json.dumps(outline))
    live, peak, notes = [0], [0], {}
    lock = threading.Lock()

    def fake_once(ask_text, rules, ns, pw, label=""):
        k = int(label.split()[1].split("/")[0])
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        notes[k] = ask_text
        time.sleep(0.3)
        with lock:
            live[0] -= 1
        return {"references": [{"name": "Sam Altman", "sheet": "s"}] if k in (1, 3) else [],
                "scenes": [{"visual": f"v{k}-{i}", "narration": f"n{k}-{i}", "refs": ["Sam Altman"]} for i in range(ns)]}

    monkeypatch.setattr(tv, "_plan_once", fake_once)
    c = dict(tv.DEFAULTS)
    out = tv._plan_parts("ASK", c, "off", "topic", "notes", 16.0, 4, 2400, "rules")
    assert peak[0] >= 2                                                      # side by side (wall clock is too noisy under load)
    assert [s["visual"].split("-")[0] for s in out["scenes"]][::len(out["scenes"]) // 4] == ["v1", "v2", "v3", "v4"]
    assert [r["name"] for r in out["references"]] == ["Sam Altman"]         # one shared reference, not two
    assert "OPENS the video" in notes[1] and "ENDS the video" in notes[4]
    assert "continues straight on from part 1 (\"P1\"" in notes[2]          # neighbours known from the outline
    assert "leads into part 2 (\"P2\")" in notes[1] and "leads into part" not in notes[4]   # no mini-wrap mid-video


def test_only_a_failed_part_is_written_again(monkeypatch):
    outline = {"title": "T", "parts": [{"title": f"P{k}", "covers": f"covers {k}"} for k in range(1, 4)]}
    monkeypatch.setattr(tv, "ask", lambda *a, **k: json.dumps(outline))
    calls = []

    def fake_once(ask_text, rules, ns, pw, label=""):
        k = int(label.split()[1].split("/")[0])
        calls.append(k)
        if k == 2 and calls.count(2) == 1:
            raise SystemExit("plan failed: DeepSeek did not return a usable plan twice")
        return {"references": [], "scenes": [{"visual": f"v{k}-{i}", "narration": f"n{k}-{i}"} for i in range(ns)]}

    monkeypatch.setattr(tv, "_plan_once", fake_once)
    out = tv._plan_parts("ASK", dict(tv.DEFAULTS), "off", "topic", "notes", 12.0, 3, 1800, "rules")
    assert sorted(calls) == [1, 2, 2, 3]                       # part 2 twice, the others once
    assert [s["visual"][:2] for s in out["scenes"]][::len(out["scenes"]) // 3] == ["v1", "v2", "v3"]
