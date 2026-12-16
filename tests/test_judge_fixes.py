"""2026-12-07, the Gemini judge on the Apollo render: zooms cut off heads, wrong-moment / wrong-era archive picks, a
clip shown twice. Guards for the three causes."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blender_motion as bm   # noqa: E402
import legal_mode as lm       # noqa: E402
import visual_ladder as vl    # noqa: E402


def test_story_era_only_for_past_stories():
    assert vl.story_era("Apollo 11, July 1969: the landing", now_year=2026) == "1969"
    assert vl.story_era("from 1961 to 1972 NASA flew", now_year=2026) == "1961-1972"
    assert vl.story_era("the 2024 election", now_year=2026) == ""
    assert vl.story_era("1969 then the 2019 anniversary", now_year=2026) == ""   # a story that reaches today
    assert vl.story_era("no years here, 19690 is not one", now_year=2026) == ""


def test_judge_is_told_the_era_and_the_moment():
    q = vl.JUDGE.format(shot="s", narration="n", seen="x", era="The story happens in 1969.\n", vetoes="")
    assert "1969" in q and "different event" in q and "wrong era" in q and '"no_conflict"' in q
    assert "happens in" not in vl.JUDGE.format(shot="s", narration="n", seen="x", era="", vetoes="")


def test_source_key_same_for_credit_and_item():
    a = {"credit": "Video: Kindel Media on Pexels (https://www.pexels.com/video/a-spacecraft-7615703/)"}
    b = {"url": "https://www.pexels.com/video/a-spacecraft-7615703/?x=1"}
    pd = {"credit": '• "Apollo XI crew" - JSC (NASA): https://images.nasa.gov/details/S69-31740'}
    assert vl.source_key(a) == vl.source_key(b)
    assert vl.source_key(pd) == vl.source_key({"page": "https://images.nasa.gov/details/S69-31740"})


def test_real_photo_never_takes_a_source_another_scene_uses(tmp_path, monkeypatch):
    c1 = {"src": "commons", "url": "https://x/1.jpg", "desc": "one", "lic": "pdm", "credit": "Photo: one (https://c/1)"}
    c2 = {"src": "commons", "url": "https://x/2.jpg", "desc": "two", "lic": "pdm", "credit": "Photo: two (https://c/2)"}
    monkeypatch.setattr(vl, "_openverse", lambda q: [c1, c2, dict(c2)])
    monkeypatch.setattr(vl, "_commons", lambda q: [])
    monkeypatch.setattr(vl, "_rank", lambda c, n, a=None, shot="": c)
    import contextlib
    monkeypatch.setattr(vl, "vision_session", lambda d: contextlib.nullcontext())   # never the real GPU lock in a test
    got = []

    class R:
        status_code = 200
        headers = {"content-type": "image/jpeg"}
        content = b"x"
    monkeypatch.setattr(vl.requests, "get", lambda url, **k: got.append(url) or R())
    monkeypatch.setattr(vl, "_to_jpg", lambda d, o: Path(o).write_bytes(b"j"))
    monkeypatch.setattr(vl, "_to_jpg_fit", lambda d, o: Path(o).write_bytes(b"j"))
    monkeypatch.setattr(vl, "check", lambda *a, **k: (True, "ok"))
    vl.USED = set()
    vl.claim(c1)
    c = vl.real_photo({"photo": "q", "narration": "n"}, tmp_path / "a.jpg", None)
    assert c["desc"] == "two" and got == ["https://x/2.jpg"]
    assert vl.real_photo({"photo": "q", "narration": "n"}, tmp_path / "b.jpg", None) is None   # both used now
    vl.USED = set()


def test_archive_take_skips_items_already_used(tmp_path):
    from PIL import Image
    img = tmp_path / "a.jpg"; Image.new("RGB", (1200, 800), "gray").save(img)
    (tmp_path / "topic_plan.json").write_text(json.dumps({"title": "Apollo 11: the landing", "scenes": []}), encoding="utf-8")
    d = tmp_path / "legal" / "apollo-11-the-landing" / "build"; d.mkdir(parents=True)
    item = {"kind": "photo", "local": str(img), "file": "u", "page": "https://images.nasa.gov/details/a",
            "title": "Eagle lunar module on the Moon", "license": "pd", "license_name": "Public domain"}
    (d / "open_sources.json").write_text(json.dumps({"S01": [item], "S02": [item]}), encoding="utf-8")
    s = {"n": 1, "asset": "scene_01.jpg", "hash": "h", "mode": "still", "narration": "Eagle sat on the Moon"}
    yes = lambda *a: (True, "ok")
    vl.USED = set()
    meta = {}
    assert lm.take(tmp_path, 1, s, meta, None, None, None, checker=yes)
    assert lm.take(tmp_path, 2, dict(s, n=2, asset="scene_02.jpg"), meta, None, None, None, checker=yes) is None
    vl.USED = set()


STILL = Path(r"F:\videos\google-flow-videos\renders\20261207_111441\stills")


@pytest.mark.skipif(not (STILL / "scene_09.jpg").is_file() or not Path(bm.YUNET).is_file(), reason="Apollo stills / YuNet")
def test_head_box_finds_crew_and_a_helmet_visor():
    crew = bm.head_box(STILL / "scene_02.jpg")
    assert crew and crew[0] < 0.25 and crew[2] > 0.75 and crew[1] < 0.1   # all three heads, from the top
    visor = bm.head_box(STILL / "scene_09.jpg")
    assert visor and visor[3] < 0.3                                         # Aldrin's helmet, at the top


def test_head_box_none_without_faces(tmp_path):
    from PIL import Image
    p = tmp_path / "g.jpg"; Image.new("RGB", (1600, 900), "gray").save(p)
    assert bm.head_box(p) is None


def test_blender_template_keeps_heads():
    t = bm.BPY_TEMPLATE
    assert "def keep(" in t and "contains(end_for_log, rot1, lens1)" in t and 'sc.get("faces")' in t


def test_content_box_finds_a_padded_picture(tmp_path):
    from PIL import Image, ImageDraw
    import random
    random.seed(1)
    c = Image.new("RGB", (1920, 1080), "white")
    pic = Image.new("RGB", (1000, 700), "gray")
    d = ImageDraw.Draw(pic)
    for _ in range(400):
        x, y = random.randint(0, 990), random.randint(0, 690)
        d.rectangle((x, y, x + 8, y + 8), fill=random.choice(["black", "white"]))
    c.paste(pic, (460, 190)); p = tmp_path / "pad.jpg"; c.save(p)
    b = bm.content_box(p)
    assert b and abs(b[0] - 460 / 1920) < 0.03 and abs(b[3] - 890 / 1080) < 0.03
    full = tmp_path / "full.jpg"; pic.resize((1920, 1080)).save(full)
    assert bm.content_box(full) is None


def test_head_guard_slides_before_pulling_back_and_edges_are_held_inside():
    t = bm.BPY_TEMPLATE
    assert t.index("x += (cx - x) * 0.15") < t.index("z = min(z * 1.02, zmax)")   # slide first: a shot must not stand still
    assert "max(0.01, sc[\"faces\"][1])" in t                                      # a head on the picture's edge
    assert "push in as far as they allow" in t
