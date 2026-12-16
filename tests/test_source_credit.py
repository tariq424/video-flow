"""A topic or script that links a YouTube video credits it in credits.txt (Grok Bot's ruling, 2026-12-16)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import topic_video as tv  # noqa: E402


def test_every_link_form_is_found_once_and_credited_with_title_and_channel():
    text = ("Summary of https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=30s and youtu.be/dQw4w9WgXcQ again, "
            "plus m.youtube.com/shorts/abcdefghijk and https://www.youtube.com/watch?list=PL1&v=ZZZZZZZZZZZ")
    seen = []
    got = tv.source_video_credits(text, fetch=lambda u: seen.append(u) or {"title": "T", "author_name": "Chan"})
    assert seen == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=abcdefghijk",
                    "https://www.youtube.com/watch?v=ZZZZZZZZZZZ"]
    assert got[0] == 'Based on "T" by Chan - https://www.youtube.com/watch?v=dQw4w9WgXcQ'


def test_no_link_no_credit_and_a_failed_lookup_still_credits_the_link():
    assert tv.source_video_credits("A topic about the Molasses Flood", fetch=lambda u: 1 / 0) == []
    assert tv.source_video_credits("see youtu.be/abcdefghijk", fetch=lambda u: {}) == \
        ["Based on this video - https://www.youtube.com/watch?v=abcdefghijk"]


def test_credits_go_first_into_credits_txt():
    src = Path(tv.__file__).read_text(encoding="utf-8")
    assert "credits = based + credits" in src and src.index("credits = based + credits") < src.index('"credits.txt"')
