"""Your lip-synced face in a circle: when it shows, the curved @handle, the overlay frames (transparent
off screen, hidden under Shorts slides), the lip-sync job's cache, and the Hindi hook on screen."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from src.agents.post_maker import PostMakerAgent, ScreenHook
from src.media import MediaError
from src.render import talking
from tests.fakes import FakeLLM


def test_short_window_skips_hook_and_cta():
    assert talking.windows("short", 45.6, hook=True, cta=True) == [(2.8, 43.0)]
    assert talking.windows("short", 45.6, hook=False, cta=False) == [(0.0, 45.6)]
    assert talking.windows("short", 1.2, hook=True, cta=True) == []  # too short to show a face


def test_long_windows_intro_chapters_and_outro_merge():
    spans = talking.windows("long", 600.0, hook=True, cta=True, chapter_starts=[0.0, 20.0, 200.0, 590.0])
    assert spans[0] == (
        0.0,
        32.8,
    )  # intro + chapter 2 (starts at 20 s) run together, no blink
    assert (202.8, 212.8) in spans
    assert spans[-1] == (577.4, 597.4)  # the closing lines, before the end card
    assert all(e - s >= 1.0 for s, e in spans)


def test_slide_spans_merge_close_slides():
    tl = {"duration": 30.0, "segments": [
        {"start": 0.0, "end": 5.0, "scene": None},
        {"start": 5.0, "end": 9.0, "scene": {"kind": "bullets"}},
        {"start": 9.5, "end": 14.0, "scene": None},
        {"start": 14.0, "end": 20.0, "scene": {"kind": "stat"}},
        {"start": 20.0, "end": 30.0, "scene": {"kind": "steps"}},
    ]}  # fmt: skip
    assert talking.slide_spans(tl) == [(5.0, 9.5), (14.0, 30.0)]


def test_shirt_per_channel():
    assert talking.shirt_for("vyapar_pulse") == talking.SHIRTS["maroon"]
    assert talking.shirt_for("cyber_kavach") is None  # the real shirt
    assert talking.shirt_for("someone-new") is None


@pytest.mark.parametrize("top", [False, True])
def test_handle_curves_outside_the_ring(top):
    img = np.array(talking.arc_text("@VyaparPulse", 400, 177, 25, top))
    ys, xs = np.nonzero(img[..., 3] > 128)
    assert len(ys) > 200
    r = np.hypot(xs - 200, ys - 200)
    assert r.min() > 157  # never over the face or the ring
    assert (ys.mean() > 300) != top  # below the circle on Shorts, above it on long videos


def _clip(path: Path, seconds: float, color: str) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=360x360:r=25:d={seconds}",
                    "-pix_fmt", "yuv420p", str(path)], check=True)  # fmt: skip
    return path


def test_overlay_frames_show_face_only_in_its_window(tmp_path):
    clip = _clip(tmp_path / "w.mp4", 2.0, "red")
    prep = talking.Prepared(clips=[(1.0, 3.0, clip)], accent="#6A1B9A", handle="@x", hide=[(2.0, 2.4)])
    ov = talking.build_overlay(prep, (1080, 1920), 4.0)
    assert ov.x >= 0 and ov.y > 0 and ov.width == ov.height
    frames = [np.frombuffer(b, np.uint8).reshape(ov.height, ov.width, 4) for b in ov.frames()]
    assert len(frames) == ov.n_frames == 120
    c = ov.width // 2
    assert frames[10][..., 3].max() == 0  # before the window: nothing drawn
    mid = frames[int(1.6 * 30)]
    assert mid[c, c, 3] == 255 and mid[c, c, 0] > 200 and mid[c, c, 2] < 60  # the face (red) in the circle
    assert frames[int(2.2 * 30)][..., 3].max() == 0  # hidden while the slide is up
    assert frames[int(2.8 * 30)][c, c, 3] > 0  # back after it
    assert frames[110][..., 3].max() == 0  # after the window


def test_long_overlay_sits_bottom_left():
    lay = talking.layout((1920, 1080))
    assert lay["top"] and lay["cx"] < 400 and lay["cy"] > 800


def test_make_clips_runs_the_job_once(tmp_path, monkeypatch):
    loop = tmp_path / "loop.mp4"
    loop.write_bytes(b"loop")
    voice = tmp_path / "voice.wav"
    voice.write_bytes(b"voice")
    runs = []

    class FakeProc:
        def __init__(self, cmd, **kw):
            runs.append(cmd)
            out = Path(cmd[cmd.index("--out-dir") + 1])
            n = (
                len(cmd[cmd.index("--windows") + 1 :])
                if "--color" not in cmd
                else cmd.index("--color") - cmd.index("--windows") - 1
            )
            for k in range(n):
                (out / f"win_{k:02d}.mp4").write_bytes(b"x")
            self.stdout = iter(["PROGRESS 5 10\n", "PROGRESS 10 10\n", "DONE 1s\n"])
            self.returncode = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(talking.subprocess, "Popen", FakeProc)
    seen = []
    face = talking.Talking(loop=loop)
    clips = talking.make_clips(
        face,
        tmp_path,
        voice,
        [(2.8, 40.0)],
        (1, 2, 3),
        lambda d, t: seen.append((d, t)),
    )
    assert [c[2].name for c in clips] == ["win_00.mp4"] and seen[-1] == (10, 10)
    assert "--color" in runs[0] and runs[0][runs[0].index("--color") + 1] == "1,2,3"
    talking.make_clips(face, tmp_path, voice, [(2.8, 40.0)], (1, 2, 3))
    assert len(runs) == 1  # same voice, windows and shirt: reused
    talking.make_clips(face, tmp_path, voice, [(2.8, 40.0)], None)
    assert len(runs) == 2  # another shirt: made again


def test_make_clips_failure_is_a_media_error(tmp_path, monkeypatch):
    (tmp_path / "loop.mp4").write_bytes(b"l")
    (tmp_path / "voice.wav").write_bytes(b"v")

    class Broken:
        def __init__(self, *a, **k):
            self.stdout = iter(["Traceback ...\n", "RuntimeError: MPS out of memory\n"])
            self.returncode = 1

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(talking.subprocess, "Popen", Broken)
    with pytest.raises(MediaError, match="out of memory"):
        talking.make_clips(
            talking.Talking(tmp_path / "loop.mp4"),
            tmp_path,
            tmp_path / "voice.wav",
            [(0, 5)],
            None,
        )


def test_load_needs_the_recording(tmp_path):
    assert talking.load(tmp_path) is None


def _agent(llm):
    agent = PostMakerAgent.__new__(PostMakerAgent)
    agent.ctx = SimpleNamespace(llm=llm)
    return agent


def _video(title, language="hi", artifacts=None):
    return SimpleNamespace(id=1, script={"title": title}, language=language, artifacts=artifacts or {})


def test_hindi_hook_from_an_english_title_with_a_fix_round():
    llm = FakeLLM(ScreenHook=[
        lambda _m: ScreenHook(text="US Chip Ban explained"),
        lambda _m: ScreenHook(text="अमेरिकी चिप बैन: आपके फ़ोन पर असर"),
    ])  # fmt: skip
    hook = _agent(llm)._screen_hook(_video("US Chip Ban: The Real Cost to Your Next Phone"))
    assert hook == "अमेरिकी चिप बैन: आपके फ़ोन पर असर"
    assert llm.unloaded == 1


def test_hook_kept_or_dropped_without_the_llm():
    llm = FakeLLM()
    agent = _agent(llm)
    assert agent._screen_hook(_video("Chip ban explained", language="en")) == "Chip ban explained"
    assert agent._screen_hook(_video("कैफे की ग्रोथ का राज़")) == "कैफे की ग्रोथ का राज़"  # short Hindi: as is
    assert agent._screen_hook(_video("Anything", artifacts={"screen_hook": "पहले से बना"})) == "पहले से बना"
    assert agent._screen_hook(_video("US Chip Ban")) == ""  # the LLM failed: no hook, never English


def test_long_hindi_title_is_shortened():
    llm = FakeLLM(ScreenHook=[lambda _m: ScreenHook(text="छोटे कैफे की बड़ी ग्रोथ")])
    title = "चलिए देखते हैं कैसे एक छोटा कैफे बहुत कम समय में इतनी बड़ी ग्रोथ हासिल कर लेता है।"
    assert _agent(llm)._screen_hook(_video(title)) == "छोटे कैफे की बड़ी ग्रोथ"


def test_hook_with_invented_number_is_rejected():
    llm = FakeLLM(ScreenHook=[lambda _m: ScreenHook(text="5 बड़े राज़")] * 3)
    assert _agent(llm)._screen_hook(_video("Cafe growth secrets")) == ""
