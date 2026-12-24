import itertools
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest

from src.audio.voice import VoiceQAError, trim_silence, voice_script
from tests.factories import make_script
from tests.fakes import FakeASR, FakeTTS


def test_trim_silence():
    a = np.concatenate([np.zeros(24000), np.ones(500) * 0.5, np.zeros(24000)]).astype(np.float32)
    assert len(trim_silence(a, 24000, pad_s=0.04)) == 500 + 2 * 960  # tone + 40 ms pad each side


def test_voice_script_builds_timeline_words_and_captions(tmp_path):
    tts = FakeTTS()
    asr = FakeASR(tts, garble_first=1)  # first attempt of segment 1 fails QA, retry passes
    script = make_script()
    res = voice_script(script, tmp_path / "ref.wav", tmp_path, tts, asr, max_wer=0.15, attempts=3)

    tl = json.loads(res.timeline.read_text())
    segs = tl["segments"]
    assert [s["kind"] for s in segs] == [s.kind for s in script.segments]
    assert segs[0]["attempts"] == 2 and segs[1]["attempts"] == 1
    assert all(b["start"] > a["end"] for a, b in itertools.pairwise(segs))  # gap between segments
    with wave.open(str(res.voice)) as f:
        assert f.getframerate() == 24000
        assert abs(f.getnframes() / 24000 - tl["duration"]) < 0.01

    words = json.loads(res.words.read_text())
    assert len(words) == sum(len(s.narration.split()) for s in script.segments)
    assert words[-1]["text"].endswith(".")
    assert segs[1]["start"] <= words[15]["start"] < segs[1]["end"]  # shifted onto the timeline
    assert res.captions.read_text().count("Dialogue:") == len(words)
    assert res.artifacts()["worst_wer"] == 0


def test_voice_script_fails_when_qa_never_passes(tmp_path):
    tts = FakeTTS()
    with pytest.raises(VoiceQAError, match="segment 1"):
        voice_script(
            make_script(), tmp_path / "ref.wav", tmp_path, tts, FakeASR(tts, garble_first=99), attempts=2
        )


@pytest.mark.mlx
@pytest.mark.skipif(shutil.which("say") is None, reason="needs macOS `say` for a reference voice")
def test_real_mlx_voice_clone(tmp_path):
    """Downloads Chatterbox + Whisper on first run (~3 GB). Run: pytest -m mlx"""
    from src.audio.engines import MlxVoiceClone, MlxWhisper
    from src.config import Settings

    aiff, ref = tmp_path / "ref.aiff", tmp_path / "ref.wav"
    subprocess.run(
        [
            "say",
            "-o",
            str(aiff),
            "Hi, I make short videos about useful AI tools. "
            "Today I will show you something simple that saves real time every single day. "
            "Let's get into it, and keep it practical.",
        ],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(aiff), "-ar", "24000", "-ac", "1", str(ref)],
        check=True,
    )
    s = Settings()
    script = make_script(n_segments=4, words=14)
    res = voice_script(
        script,
        ref,
        tmp_path / "out",
        MlxVoiceClone(s.tts_model),
        MlxWhisper(s.whisper_model),
        max_wer=0.2,
        attempts=3,
    )
    assert res.duration_s > 15 and res.worst_wer <= 0.2
