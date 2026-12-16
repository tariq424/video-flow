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
    assert "imagebot_turns(" in SRC and "ib_used[0] += 1" in SRC
    assert "this video's cap of" in SRC


def test_every_shot_sent_to_flow_gets_its_outcome():
    assert "sent_rows = " in SRC and '"flow: delivered"' in SRC and 'f"flow: {flow_why}"' in SRC


def test_imagebot_cap_reached_partway_through():
    cap, used = 6, 0
    first = tv.imagebot_turns([3, 7, 9, 12], cap, used)          # the AI rungs: 4 shots, all may ask
    assert all(first.values())
    used += sum(first.values())
    second = tv.imagebot_turns([20, 21, 22, 23], cap, used)      # Flow's misses: only 2 turns left
    assert second == {20: True, 21: True, 22: False, 23: False}
    assert tv.imagebot_turns([30], cap, used + 2) == {30: False}  # cap used up
    assert tv.imagebot_turns([5, 5, 6], 1, 0) == {5: True, 6: False}   # a shot listed twice counts once
