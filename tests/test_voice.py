import itertools
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest

from src.audio.align import Word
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


def test_one_borderline_section_does_not_sink_a_long_video(tmp_path):
    """Live case: 1 of 142 sections at 17% (limit 15%) failed a whole long video."""
    from src.planner.schema import Segment, VideoScript

    tts = FakeTTS()

    class SlightlyOffASR(FakeASR):
        def transcribe(self, audio):
            text, words = super().transcribe(audio)
            if "deliberately" in self.tts.last:  # this section always comes back slightly wrong
                text = text.replace("deliberately", "deliberate ly")
            return text, words

    segs = [
        Segment(
            kind="b_roll",
            narration=f"Section {i} " + "word " * 12 + ("deliberately." if i == 3 else "done."),
            visual_prompt="x",
            motion_prompt="y",
            stock_query="z",
        )
        for i in range(1, 25)
    ]
    script = VideoScript(title="t", description="d", hashtags=[], segments=segs)
    res = voice_script(script, None, tmp_path, tts, SlightlyOffASR(tts), max_wer=0.1, attempts=2)
    assert 0.1 < res.worst_wer < 0.2  # accepted as borderline (under the 2× hard limit), not failed


def test_voicing_resumes_from_checked_sections(tmp_path):
    tts = FakeTTS()
    asr = FakeASR(tts)
    script = make_script()
    voice_script(script, None, tmp_path, tts, asr)
    first_calls = asr.calls
    voice_script(script, None, tmp_path, tts, asr)  # second run: every section reused
    assert asr.calls == first_calls


def test_dash_joined_words_match_whisper():
    from src.audio.align import wer

    assert (
        wer(
            "It's not just about pets—wildlife monitoring benefits too.",
            "It's not just about pets, wildlife monitoring benefits too.",
        )
        == 0
    )


class SquashedNameASR(FakeASR):
    """The voice garbles a squashed name ('HaveIBeenPwned' → mumble), so that line fails QA as written."""

    def transcribe(self, audio):
        self.calls += 1
        words = " ".join(self.tts.last.split()).replace("HaveIBeenPwned", "hav ibe enp wned").split()
        return " ".join(words), [Word(w, i * 0.38, i * 0.38 + 0.3) for i, w in enumerate(words)]


def test_failing_line_is_reworded_and_voiced(tmp_path):
    from src.agents.post_maker import spoken_form

    tts = FakeTTS()
    script = make_script()
    script.segments[1].narration = "Check your passwords with HaveIBeenPwned."
    asked = []

    def rephrase(text, attempt):
        asked.append(attempt)
        return spoken_form(text)

    res = voice_script(script, None, tmp_path, tts, SquashedNameASR(tts), attempts=2, rephrase=rephrase)
    assert asked == [0]
    assert res.rewritten == {1: "Check your passwords with Have I Been Pwned."}
    tl = json.loads(res.timeline.read_text())
    assert tl["segments"][1]["narration"] == res.rewritten[1] and tl["segments"][1]["wer"] == 0


def test_gives_up_when_rewrites_dont_help(tmp_path):
    tts = FakeTTS()
    asr = FakeASR(tts, garble_first=99)
    with pytest.raises(VoiceQAError):
        voice_script(make_script(), None, tmp_path, tts, asr, attempts=1, rephrase=lambda t, r: f"{t} v{r}")


def test_switching_voice_revoices_cached_sections(tmp_path):
    tts = FakeTTS()
    asr = FakeASR(tts)
    script = make_script()
    voice_script(script, None, tmp_path, tts, asr)
    first = asr.calls
    voice_script(script, None, tmp_path, tts, asr)
    assert asr.calls == first  # same voice: every section reused
    voice_script(script, tmp_path / "my_voice.wav", tmp_path, tts, asr)
    assert asr.calls == 2 * first  # different voice: everything voiced again


def test_voice_fx_filter_and_channel_clamps():
    from types import SimpleNamespace

    from src.audio.fx import VoiceFx

    assert not VoiceFx().active and VoiceFx().filter(24000) == "anull"
    f = VoiceFx(tempo=1.08, pitch=-1.2, reverb=1.0).filter(24000)
    assert "asetrate=" in f and "atempo=" in f and "aecho=" in f and "equalizer" in f
    assert VoiceFx(tempo=1.08).filter(24000) == "atempo=1.08000"
    ch = SimpleNamespace(voice_tempo=9, voice_pitch=-9, voice_reverb=-1)
    assert VoiceFx.of(ch) == VoiceFx(1.5, -4.0, 0.0)
    assert VoiceFx.of(SimpleNamespace()) == VoiceFx()  # channels without the fields stay untouched


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_voice_fx_speeds_up_audio_and_timings_together(tmp_path):
    from src.audio.fx import VoiceFx

    script = make_script()
    t0 = FakeTTS()
    plain = voice_script(script, tmp_path / "ref.wav", tmp_path / "a", t0, FakeASR(t0))
    fast_dir = tmp_path / "b"
    tts = FakeTTS()
    fast = voice_script(script, tmp_path / "ref.wav", fast_dir, tts, FakeASR(tts),
                        fx=VoiceFx(tempo=1.25, pitch=-1.2, reverb=1.0))  # fmt: skip
    p_tl, f_tl = json.loads(plain.timeline.read_text()), json.loads(fast.timeline.read_text())
    assert abs(f_tl["duration"] - p_tl["duration"] / 1.25) < 0.02 * p_tl["duration"]  # ~25% faster
    with wave.open(str(fast.voice)) as f:  # timings match the real (shorter) audio exactly
        assert f.getframerate() == 24000
        assert abs(f.getnframes() / 24000 - f_tl["duration"]) < 0.01
        scale = f_tl["duration"] / p_tl["duration"]
    assert abs(f_tl["segments"][1]["start"] - p_tl["segments"][1]["start"] * scale) < 0.01
    pw, fw = json.loads(plain.words.read_text()), json.loads(fast.words.read_text())
    assert abs(fw[-1]["end"] - pw[-1]["end"] * scale) < 0.01


def test_release_voice_drops_only_models_it_built(settings):
    from src.agents.base import Context

    ctx = Context(settings, {"tts": "injected fake"})
    ctx._get("clone:hi", lambda: "clone model")
    ctx._get("asr:hi", lambda: "whisper")
    ctx._get("youtube_reader", lambda: "reader")
    assert ctx.release_voice() == 2
    assert ctx.overrides == {
        "tts": "injected fake",
        "youtube_reader": "reader",
    }  # fakes + other services stay
    assert ctx._get("clone:hi", lambda: "reloaded") == "reloaded"  # loads again on the next voicing
