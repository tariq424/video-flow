"""Legal-sourced topic mode (owner 2026-12-07): archive media first, the asset plan / 12-point QC / TASL credits after."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import legal_mode as lm  # noqa: E402

P = {"title": "Apollo 11: the landing", "topic": "Apollo 11", "brief": [
    {"claim": "Apollo 11 landed on 20 July 1969", "source": "nasa.gov", "evidence": "NASA landing photo", "license": "PUBLIC DOMAIN"}]}


def rows():
    return [{"n": 1, "asset": "scene_01.jpg", "prompt": "the Moon", "narration": "one two three four five six", "shot": "NASA photo"},
            {"n": 2, "asset": "scene_02.jpg", "prompt": "a crowd", "narration": "seven eight nine ten", "shot": ""},
            {"n": 3, "asset": "scene_03.mp4", "prompt": "launch", "narration": "eleven twelve", "shot": ""}]


def test_report_writes_the_three_files_and_the_tasl_block(tmp_path):
    (tmp_path / "credits.txt").write_text("Photo: Pexels\n", encoding="utf-8")
    pd = {"kind": "photo", "title": "Buzz Aldrin on the Moon", "author": "NASA", "license": "pd", "license_name": "Public domain",
          "src": "NASA", "page": "https://images.nasa.gov/details/as11-40-5903", "file": "x.jpg"}
    by = {"kind": "video", "title": "Launch day", "author": "Carter Library", "license": "by", "license_name": "CC BY 3.0",
          "src": "YouTube (CC BY)", "page": "https://www.youtube.com/watch?v=abc", "file": "https://www.youtube.com/watch?v=abc"}
    meta = {"scene_01.jpg": {"source": "photo", "open": pd}, "scene_02.jpg": {"source": "flow"}, "scene_03.mp4": {"source": "stock", "open": by}}
    assert lm.report(tmp_path, P, rows(), meta) == "GO"
    d = tmp_path / "legal" / "apollo-11-the-landing"
    cc = (d / "apollo-11-the-landing_cc-attribution.txt").read_text(encoding="utf-8")
    assert "VIDEO SOURCES & CREATIVE COMMONS ATTRIBUTION" in cc and "creativecommons.org/licenses/by/3.0" in cc
    assert "PUBLIC DOMAIN" in (d / "apollo-11-the-landing_sources.md").read_text(encoding="utf-8")
    qc = (d / "apollo-11-the-landing_qc.md").read_text(encoding="utf-8")
    assert "GO" in qc and qc.count("\n1") >= 1 and "12. Unlisted Content ID" in qc
    cred = (tmp_path / "credits.txt").read_text(encoding="utf-8")
    assert cred.startswith("Photo: Pexels") and "Launch day" in cred and "Buzz Aldrin" in cred
    lm.report(tmp_path, P, rows(), meta)   # run twice: the block is not doubled
    assert (tmp_path / "credits.txt").read_text(encoding="utf-8").count("Launch day") == 1


def test_a_missing_picture_is_no_go(tmp_path):
    assert lm.report(tmp_path, P, rows(), {"scene_01.jpg": {"source": "flow"}}) == "NO-GO"


def test_take_uses_a_licensed_photo_before_the_ladder(tmp_path):
    from PIL import Image
    img = tmp_path / "a.jpg"; Image.new("RGB", (1200, 800), "gray").save(img)
    (tmp_path / "topic_plan.json").write_text(json.dumps(P), encoding="utf-8")
    d = tmp_path / "legal" / "apollo-11-the-landing" / "build"; d.mkdir(parents=True)
    (d / "open_sources.json").write_text(json.dumps({"S01": [{"kind": "video", "file": "u2", "title": "Research ship Neil Armstrong", "person": "Neil Armstrong",
                                                              "license": "pd", "license_name": "Public domain"},
                                                             {"kind": "photo", "local": str(img), "file": "u", "title": "Eagle lunar module on the Moon",
                                                              "license": "pd", "license_name": "Public domain"}]}), encoding="utf-8")
    meta = {}
    s = {"n": 1, "asset": "scene_01.jpg", "hash": "h", "mode": "still", "narration": "Eagle sat on the Moon as Neil Armstrong stepped out"}
    yes = lambda *a: (True, "ok")
    assert lm.take(tmp_path, 1, s, {}, None, None, None, checker=lambda *a: (False, "does not fit")) is None
    assert not (tmp_path / "scene_01.jpg").exists()
    x = lm.take(tmp_path, 1, s, meta, None, None, None, checker=yes)
    assert x and x["file"] == "u" and (tmp_path / "scene_01.jpg").is_file() and meta["scene_01.jpg"]["open"]["license"] == "pd"
    assert lm.take(tmp_path, 2, dict(s, n=2, asset="scene_02.jpg"), meta, None, None, None, checker=yes) is None


def test_brief_tags_are_normalised():
    claims = lm.brief("t", "notes", lambda *a, **k: "{}", lambda t: {"claims": [{"claim": "c", "license": "public domain (NASA)"},
                                                                                 {"claim": "d", "license": "who knows"}]})
    assert [c["license"] for c in claims] == ["PUBLIC DOMAIN", "OWN-RENDER"]
