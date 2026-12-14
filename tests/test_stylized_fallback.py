"""owner 2026-12-14: no 3D cap, a stylized fallback before giving up, and cards never black."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import ImageStat  # noqa: E402

import cards  # noqa: E402
import topic_video as tv  # noqa: E402
import visual_ladder as vl  # noqa: E402


def test_no_3d_explainer_cap_by_default():
    assert tv._exp_cap(tv.DEFAULTS) is None
    assert tv._exp_cap({"max_explainers": 0}) == 0 and tv._exp_cap({"max_explainers": 3}) == 3
    rule = tv.explainer_rule("auto", dict(tv.DEFAULTS))
    assert "AT MOST" not in rule and "every scene" in rule
    p = {"scenes": [{"explainer": "auto", "motion": 0} for _ in range(5)]}
    import explainer as ex
    name = next(iter(ex.STYLES))
    for s in p["scenes"]: s["explainer"] = name
    allowed = {name: 10 ** 6}
    used = {}
    for i, s in enumerate(p["scenes"]):
        k = tv._explainer_of(s, allowed, used)
        if k: used[i] = k
    assert len(used) == 5   # five scenes that fit -> all five get the 3D explainer


def test_stylized_style_by_scene():
    vl.ERA = ""
    assert vl.stylized_scene({"visual": "Union soldiers march past a burning farm in 1864"})[1] == "woodcut"
    assert vl.stylized_scene({"visual": "a jury listens in a packed courtroom"})[1] == "court"
    sty, st = vl.stylized_scene({"visual": "a container ship in a storm"})
    assert st == "editorial" and "container ship" in sty["visual"] and "No words" in sty["visual"]


def test_card_without_a_picture_is_not_black(tmp_path):
    out = tmp_path / "t.jpg"
    cards.title_card("A title", None, out)
    from PIL import Image
    assert sum(ImageStat.Stat(Image.open(out).convert("L")).mean) > 30


def test_card_over_a_dark_picture_is_lifted(tmp_path):
    from PIL import Image
    dark = tmp_path / "dark.jpg"; Image.new("RGB", (640, 360), (20, 18, 16)).save(dark)
    out = tmp_path / "t.jpg"
    cards.title_card("A title", str(dark), out)
    assert sum(ImageStat.Stat(Image.open(out).convert("L")).mean) > 45
