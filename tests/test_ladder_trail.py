"""Grok Bot's review 2026-12-15: ladder.json shows every rung in order - a rung that is off says so in each shot's
trail, every shot sent to Flow says what came of it, and the ImageBot cap counts over the whole video."""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import topic_video as tv  # noqa: E402

SRC = inspect.getsource(tv.cmd_visuals)


def test_rungs_that_are_off_are_written_into_the_trail():
    for rung in ('skipped("cloudflare"', 'skipped("bing creator"', 'skipped("grok"', 'skipped("imagebot"'):
        assert rung in SRC, rung
    order = [SRC.index(x) for x in ('skipped("cloudflare"', 'skipped("bing creator"', 'skipped("grok"', 'skipped("imagebot"')]
    assert order == sorted(order)                       # the trail keeps the ladder's order


def test_imagebot_cap_is_per_video_not_per_batch():
    assert "ib_used = [0]" in SRC and SRC.index("ib_used = [0]") < SRC.index("def ai_batch(items):")
    assert "room = cap - ib_used[0]" in SRC and "ib_used[0] += 1" in SRC
    assert "this video's cap of" in SRC


def test_every_shot_sent_to_flow_gets_its_outcome():
    assert "sent_rows = " in SRC and '"flow: delivered"' in SRC and 'f"flow: {flow_why}"' in SRC
