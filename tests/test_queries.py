"""Speed spec item 7: a search is subject + action (+ setting); never the full prompt, never style words, never a pose
or mood word on its own; Koda gets the same queries."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import visual_ladder as vl  # noqa: E402


def test_style_and_camera_words_go_and_a_query_keeps_at_most_six_words():
    assert vl.clean_query("concert pianist grand piano stage spotlight cinematic 4k") == "concert pianist grand piano stage spotlight"
    assert vl.clean_query("hummingbird hovering feeder slow-motion close-up footage") == "hummingbird hovering feeder"
    assert len(vl.clean_query("one two three four five six seven eight nine").split()) == vl.QUERY_MAX_WORDS


def test_a_pose_or_mood_on_its_own_is_dropped():
    for q in ("dramatic moody close-up", "standing portrait", "cinematic shot", "serene calm atmosphere view"):
        assert vl.clean_query(q) == "", q
    assert vl.clean_query("woman standing podium") == "woman standing podium"


def test_a_full_prompt_is_never_a_query():
    visual = ("A photorealistic cinematic wide shot of a hummingbird hovering at a red feeder in a sunlit garden, "
              "shallow depth of field, golden hour light, 16:9")
    q = vl.queries_of({"visual": visual})
    assert q and q[0].startswith("hummingbird hovering") and len(q[0].split()) <= vl.QUERY_MAX_WORDS
    assert vl.queries_of({"queries": [visual]})[0].startswith("hummingbird hovering")


def test_queries_are_cleaned_and_deduplicated_and_stock_is_the_fallback():
    sc = {"queries": ["red fox running snow", "Red fox running snow 4K", "dramatic"], "stock": "fox in winter"}
    assert vl.queries_of(sc) == ["red fox running snow", "fox winter"]


def test_the_search_rungs_and_koda_use_the_cleaned_queries(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(vl, "wide_search", lambda qs, want=30: seen.extend(qs) or [])
    vl.stock_prefetch({"queries": ["cinematic close-up", "otter floating river 8k"], "narration": "x"}, tmp_path)
    assert seen == ["otter floating river"]
    src = (Path(__file__).resolve().parents[1] / "topic_video.py").read_text(encoding="utf-8")
    assert src.count('(vl.queries_of(real) or [""])[0]') == 1 and src.count('(vl.queries_of(r) or [""])[0]') == 1
    assert 'real["visual"][:80]' not in src and 'r["visual"][:80]' not in src
    import topic_video as tv
    assert tv._clean_queries(["hummingbird hovering feeder, cinematic", "moody"]) == ["hummingbird hovering feeder"]
    assert tv._clean_queries([], "pelican diving ocean") == ["pelican diving ocean"]


def test_a_comparison_in_the_line_never_becomes_the_subject():
    """Grok Bot's #51 review: 'brief bursts like a kestrel' showed a kestrel in the Studio."""
    assert vl.clean_query("hummingbird darting brief bursts like a kestrel") == "hummingbird darting brief bursts"
    assert vl.clean_query("honeybee foraging flower unlike wasps") == "honeybee foraging flower"
    assert vl.clean_query("tiny egg nest as big as a dime") == "tiny egg nest"
    q = vl.queries_of({"visual": "A hummingbird darting between flowers in brief bursts, like a kestrel hovering over a field"})
    assert q[0].split()[0] == "hummingbird" and "kestrel" not in q[0]
    import topic_video as tv
    assert "never an example or contrast" in tv.SPLIT


def test_the_word_cap_never_drops_the_subject():
    q = vl.clean_query("In a quiet sunlit cottage garden at the edge of an old village, a hummingbird hovers at a feeder")
    assert q.split()[0] == "hummingbird" and len(q.split()) <= vl.QUERY_MAX_WORDS
    q = vl.queries_of({"visual": "Cinematic close-up of a hummingbird hovering at a red feeder in a sunlit cottage garden "
                                 "at dawn with dew on the leaves and mountains far behind"})
    assert q[0].split()[0] == "hummingbird" and "hovering" in q[0]
