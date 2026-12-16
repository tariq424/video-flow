"""A clip's fill frame is never an all-black fade-out frame (2026-12-16: scene 33 of two renders)."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import flow_generate as fg  # noqa: E402


def _clip(path, tail_black):
    """8 s of a bright test picture, then tail_black s of black."""
    v = f"testsrc2=size=320x180:rate=10:duration=8[a];color=black:size=320x180:rate=10:duration={tail_black}[b];[a][b]concat=n=2:v=1"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-filter_complex", v, "-pix_fmt", "yuv420p", str(path)], check=True)


def test_a_fade_to_black_steps_back_to_a_real_frame(tmp_path):
    _clip(tmp_path / "c.mp4", 1.5)
    assert fg._last_frame(tmp_path / "c.mp4", tmp_path / "c.jpg") and not fg._all_black(tmp_path / "c.jpg")


def test_a_bright_ending_is_taken_as_is_and_an_all_black_clip_still_gives_a_frame(tmp_path):
    _clip(tmp_path / "b.mp4", 0.1)
    assert fg._last_frame(tmp_path / "b.mp4", tmp_path / "b.jpg") and not fg._all_black(tmp_path / "b.jpg")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:size=320x180:rate=10:duration=3",
                    "-pix_fmt", "yuv420p", str(tmp_path / "k.mp4")], check=True)
    assert fg._last_frame(tmp_path / "k.mp4", tmp_path / "k.jpg") and fg._all_black(tmp_path / "k.jpg")
