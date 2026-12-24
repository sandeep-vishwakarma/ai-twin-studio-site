import json
import shutil
import subprocess

import pytest

from src import db
from src.ingest.prepare_twin import (
    best_voice_window,
    loop_cuts,
    prepare_twin,
    round_robin,
    speech_seconds,
)
from src.media import probe


def test_speech_seconds_subtracts_overlapping_silence():
    assert speech_seconds([(2, 4), (8, 12)], 0, 10) == pytest.approx(6)


def test_voice_window_respects_bounds_and_maximises_speech():
    # 4 s speech / 1 s pause, 60 s long
    silences = [(t + 4, t + 5) for t in range(0, 60, 5)]
    a, b = best_voice_window(silences, 60)
    assert 15 <= b - a <= 30
    assert speech_seconds(silences, a, b) >= 23


def test_voice_window_none_when_recording_too_short():
    assert best_voice_window([], 10) is None


def test_loop_cuts_sit_on_pause_midpoints_and_stay_in_range():
    silences = [(t + 4, t + 5) for t in range(0, 40, 5)]
    cuts = loop_cuts(silences, 40)
    assert cuts
    mids = {s + 0.5 for s, _ in silences} | {0.0, 40.0}
    for a, b in cuts:
        assert 8 <= b - a <= 12
        assert a in mids and b in mids
    assert all(cuts[i][1] <= cuts[i + 1][0] for i in range(len(cuts) - 1))


def test_loop_cuts_skip_gaps_without_a_fitting_pause():
    assert loop_cuts([], 30) == []


def test_round_robin_spreads_across_seeds():
    assert round_robin([[1, 2, 3], ["a"], ["x", "y"]], 5) == [1, "a", "x", 2, "y"]


needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def make_seed(path, seconds=40, size="720x1280"):
    # Tone for 4 s, silence for 1 s — stands in for sentences with closed-mouth pauses.
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={size}:rate=30:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc='0.4*sin(2*PI*220*t)*lt(mod(t,5),4)':s=48000:d={seconds}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


@needs_ffmpeg
def test_prepare_twin_end_to_end(tmp_path):
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    make_seed(seeds / "take1.mp4")
    make_seed(seeds / "take2.mov", seconds=25)
    twin, dbp = tmp_path / "twin", tmp_path / "studio.db"

    m = prepare_twin(seeds, twin, dbp)

    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=sample_rate,channels:format=duration",
            "-of",
            "json",
            str(twin / "voice_ref.wav"),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(out.stdout)
    assert info["streams"][0]["sample_rate"] == "24000"
    assert info["streams"][0]["channels"] == 1
    assert 15 <= float(info["format"]["duration"]) <= 30.5

    loops = sorted((twin / "face_loops").glob("*.mp4"))
    assert len(loops) == len(m["face_loops"]) >= 4
    first = probe(loops[0])
    assert not first.has_audio and first.is_portrait and round(first.fps) == 25
    assert 7.9 <= first.duration <= 12.1
    assert {loop["source"] for loop in m["face_loops"]} == {"take1.mp4", "take2.mov"}

    # synthetic footage has no face and only 2 seeds — both must be flagged
    assert any("face found" in w for w in m["warnings"])
    assert any("only 2 seed" in w for w in m["warnings"])
    assert json.loads((twin / "twin_manifest.json").read_text())["voice_ref"]["source"] == "take1.mp4"

    with db.session(dbp) as s:
        assert len(db.twin_assets(s, "voice_ref")) == 1
        assert len(db.twin_assets(s, "face_loop")) == len(loops)


def test_prepare_twin_without_seeds_raises(tmp_path):
    (tmp_path / "seeds").mkdir()
    with pytest.raises(FileNotFoundError):
        prepare_twin(tmp_path / "seeds", tmp_path / "twin", tmp_path / "db.sqlite")
