"""2026-12-15: an explainer over ~16 s hung at 'rendering sound' - its score came back from the page as ONE CDP reply
of more than ~4 MB, which never arrived. The score now comes in 1 MB pieces, and a CDP reply that never comes fails the
render in 120 s instead of hanging it. (Live: the aircraft scene at 16.5 s and a 30 s clip both render.)"""
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "explainer"


def test_score_is_fetched_in_pieces():
    render = (KIT / "tools" / "render.mjs").read_text(encoding="utf-8")
    player = (KIT / "player.html").read_text(encoding="utf-8")
    assert "window.renderAudioStash = async" in player
    assert "renderAudioStash(48000)" in render and "window.__AUDIO.slice(" in render
    assert "evaluate('window.renderAudio(48000)')" not in render


def test_a_lost_cdp_reply_times_out():
    render = (KIT / "tools" / "render.mjs").read_text(encoding="utf-8")
    assert "within 120 s" in render and "clearTimeout(timer)" in render
