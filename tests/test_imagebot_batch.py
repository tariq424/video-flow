"""Grok Bot's review 2026-12-15: ImageBot batch mode - up to 8 shots in ONE message; each picture is fitted and later
checked against its OWN scene; misses climb on; the same off-switches as single requests."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image  # noqa: E402

import visual_ladder as vl  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _scene(v, people=()):
    return {"visual": v, "people": list(people), "narration": "n"}


def test_batch_prompt_labels_every_scene_in_order():
    p = vl.imagebot_batch_prompt([(3, _scene("a cargo ship in a storm at night")),
                                  (7, _scene("a man signing a contract in an office", ["Sam Altman"]))])
    assert p.startswith("Make 2 separate images with Grok Imagine")
    assert p.index("Scene 3: a cargo ship") < p.index("Scene 7: a man signing")
    assert "Do not show the face" in p.split("Scene 7:")[1] and "Do not show the face" not in p.split("Scene 7:")[0]


def test_cli_dry_run_sends_one_message_with_the_attach_line(tmp_path):
    bf = tmp_path / "b.json"
    bf.write_text(json.dumps({"prompt": vl.imagebot_batch_prompt([(1, _scene("a red barn in snow"))]), "scenes": [1]}),
                  encoding="utf-8")
    r = subprocess.run([vl.NODE, str(vl.IMAGEBOT_CLI), "--batch-file", str(bf)], capture_output=True, text=True,
                       encoding="utf-8", env={**__import__("os").environ, "IMAGEBOT_DRY_RUN": "1"}, timeout=60)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["reason"] == "dry run" and out["wait"] == 105
    assert out["sent"].endswith("Attach every image to your reply, in scene order. Do not copy them to the PC.")


def test_batch_make_maps_pictures_to_their_shots(monkeypatch, tmp_path):
    vl.IMAGEBOT_OFF = None
    pics = {}
    for n in (3, 9):
        f = tmp_path / f"scene_{n:02d}.png"
        Image.new("RGB", (1280, 720), (n * 20, 80, 120)).save(f)
        pics[str(n)] = str(f)
    sent = {}
    monkeypatch.setattr(vl, "imagebot_batch", lambda items, wait_s=None: sent.update(items=items) or
                        {"ok": True, "scenes": pics, "missing": [5], "secs": 140})
    items = [(3, _scene("a lighthouse on a cliff at dusk"), tmp_path / "o3.jpg"),
             (4, _scene("a beat"), tmp_path / "o4.jpg"),                        # placeholder: never sent
             (5, _scene("a train crossing a stone bridge"), tmp_path / "o5.jpg"),
             (9, _scene("a market street in the rain"), tmp_path / "o9.jpg")]
    got = vl.imagebot_batch_make(items)
    assert [n for n, _ in sent["items"]] == [3, 5, 9]
    assert got == {3: True, 4: False, 5: False, 9: True}
    assert (tmp_path / "o3.jpg").is_file() and not (tmp_path / "o5.jpg").exists()


def test_batch_timeouts_turn_imagebot_off(monkeypatch, tmp_path):
    vl.IMAGEBOT_OFF = None
    vl._IMAGEBOT_MISSES[0] = 0
    monkeypatch.setattr(vl, "imagebot_batch", lambda items, wait_s=None: {"ok": False, "reason": "timeout after 460 s"})
    items = [(1, _scene("a lighthouse on a cliff at dusk"), tmp_path / "a.jpg"),
             (2, _scene("a train crossing a stone bridge"), tmp_path / "b.jpg")]
    vl.imagebot_batch_make(items)
    assert vl.IMAGEBOT_OFF is None
    vl.imagebot_batch_make(items)
    assert "two timeouts" in vl.IMAGEBOT_OFF
    vl.IMAGEBOT_OFF = None
    vl._IMAGEBOT_MISSES[0] = 0


def test_a_rejected_batch_picture_is_tried_for_the_other_rejected_shots(monkeypatch, tmp_path):
    import contextlib
    import topic_video as tv
    pool = {}
    for n, colour in ((3, "ship"), (7, "port"), (9, "storm")):   # ImageBot put the port picture first, the ship second
        pool[n] = tmp_path / f"pool_{n}.jpg"
        pool[n].write_text({3: "port", 7: "ship", 9: "nothing"}[n], encoding="utf-8")
    srow = {n: {"asset": f"scene_{n:02d}.jpg", "hash": f"h{n}"} for n in (3, 7, 9)}
    ladder = {n: {"tried": []} for n in (3, 7, 9)}
    meta = {}
    wants = {3: "ship", 7: "port", 9: "storm"}
    monkeypatch.setattr(tv.vl, "vision_session", lambda d: contextlib.nullcontext())
    monkeypatch.setattr(tv.vl, "ai_check", lambda sc, dest, label: Path(dest).read_text(encoding="utf-8") == wants[sc["n"]])
    left = [(n, {"n": n}, None) for n in (3, 7, 9)]
    still = tv.swap_pool(tmp_path, srow, ladder, meta, left, pool)
    assert [x[0] for x in still] == [9]                                   # nothing in the batch shows the storm
    assert meta["scene_03.jpg"]["source"] == "imagebot" and meta["scene_07.jpg"]["source"] == "imagebot"
    assert (tmp_path / "scene_03.jpg").read_text(encoding="utf-8") == "ship"
    assert not any(Path(f).exists() for f in pool.values())               # the pool is cleaned up
