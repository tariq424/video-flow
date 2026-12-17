"""Owner 2026-12-07 eve: in Legal Mode NASA / archives always go first - the planner's archive item, then CC / public-domain
photos - before stock footage; with Legal Mode off, stock stays first."""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import topic_video  # noqa: E402


def test_legal_mode_tries_archives_before_stock():
    src = inspect.getsource(topic_video._visuals)
    take = src.index("lm.take(")
    legal_photo = src.index("if p.get(\"legal\"):   # owner 2026-12-07 eve")
    stock = src.index("vl.stock_video(")
    later_photo = src.index("None if photo_tried else vl.real_photo(")
    # the four-pass walk (spec item 4): the free real-picture rungs live in real_rungs(), which runs after lm.take
    assert legal_photo < stock < later_photo   # legal: archive item -> CC/PD photo -> stock; off: stock -> photo
    assert take < src.index("r = real_rungs(s, n, sc, real, True)")
