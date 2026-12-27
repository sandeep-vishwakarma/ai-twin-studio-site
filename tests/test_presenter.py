"""Your photo as presenter: poses follow the script, the overlay sits under the captions, the render
streams frames without temp files, and an AI-made presenter is declared as synthetic media."""

import json
import os
import shutil
import subprocess
import threading

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import channels, db
from src.agents.uploader import is_synthetic
from src.audio.align import Word
from src.audio.voice import write_wav
from src.media import probe
from src.render import presenter as pres

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _cutout(path, color=(240, 120, 120), arm=False):
    """A fake waist-up cut-out: transparent background, a head and a body, waist on the bottom edge."""
    im = Image.new("RGBA", (400, 520), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((140, 40, 260, 180), fill=(*color, 255))
    d.rectangle((90, 190, 310, 520), fill=(*color, 255))
    if arm:
        d.rectangle((0, 260, 120, 290), fill=(*color, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def _presenter(tmp_path, synthetic=True, poses=("neutral", "point_left", "explain", "think")):
    folder = tmp_path / "presenter"
    for i, p in enumerate(poses):
        _cutout(folder / "cutouts" / f"{p}.png", color=(60 * i % 255, 120, 200), arm=p == "point_left")
    (folder / "presenter.json").write_text(json.dumps({"synthetic": synthetic}))
    return folder


def test_load_needs_a_neutral_pose_and_reads_the_synthetic_flag(tmp_path):
    assert pres.load(tmp_path / "nothing") is None
    assert pres.load(_presenter(tmp_path / "a", poses=("explain",))) is None
    p = pres.load(_presenter(tmp_path / "b", synthetic=False))
    assert p is not None and not p.synthetic and set(p.poses) == {"neutral", "point_left", "explain", "think"}
    folder = _presenter(tmp_path / "c")
    (folder / "presenter.json").write_text("not json")
    assert pres.load(folder).synthetic  # unknown origin: declared


def test_missing_pose_falls_back_to_neutral(tmp_path):
    p = pres.load(_presenter(tmp_path, poses=("neutral",)))
    assert p.image("point_right").size == p.image("neutral").size


def test_image_trims_empty_space_but_keeps_the_waist_on_the_bottom_edge(tmp_path):
    p = pres.load(_presenter(tmp_path))
    im = p.image("neutral")
    assert im.height == 520 - 40 and im.width == 310 - 90 + 1  # trimmed above the head and at the sides
    assert im.getpixel((im.width // 2, im.height - 1))[3] == 255  # the bottom row is the body


def test_poses_follow_the_script():
    timeline = {
        "duration": 20,
        "segments": [
            {"start": 0, "text": "नमस्ते दोस्तों"},
            {"start": 3, "text": "मेरा नाम संदीप है", "scene": {"kind": "clip"}},
            {"start": 6, "text": "तीन संकेत देखिए", "scene": {"kind": "checklist"}},
            {"start": 9, "text": "क्या यह सच है?"},
            {"start": 12, "text": "बैंक कभी OTP नहीं माँगता", "scene": None},
            {"start": 15, "text": "फॉलो करें"},
        ],
    }
    track = pres.pose_track(timeline, intro_index=1)
    poses = [p for _, p in track]
    assert poses[0] == "neutral" and poses[1] == "neutral"  # opening and the intro line: facing you
    assert poses[2] == "point_left"  # a slide is on screen (on its left): it points at it
    assert poses[3] == "think"  # a question
    assert poses[4] in ("explain", "neutral") and set(poses) <= set(pres.POSES)
    assert [t for t, _ in track] == [0, 3, 6, 9, 12, 15]


def test_loudness_follows_the_voice(tmp_path):
    rate = 24000
    t = np.arange(rate * 2) / rate
    sig = np.where(t < 1, 0.0, 0.5 * np.sin(2 * np.pi * 220 * t)).astype("float32")  # 1 s silence, 1 s tone
    write_wav(tmp_path / "v.wav", sig, rate)
    lvl = pres.loudness(tmp_path / "v.wav", 60)
    assert lvl.shape == (60,) and lvl[:25].max() < 0.05 and lvl[50:].min() > 0.6 and lvl.max() <= 1
    assert pres.loudness(tmp_path / "missing.wav", 10).tolist() == [0.0] * 10  # no voice: stands still


def test_overlay_fits_the_frame_and_stays_clear_of_captions_and_buttons(tmp_path):
    p = pres.load(_presenter(tmp_path))
    timeline = {"duration": 2.0, "segments": [{"start": 0, "text": "a"}, {"start": 1, "text": "b?"}]}
    for size in ((1080, 1920), (1920, 1080)):
        ov = pres.build_overlay(p, timeline, tmp_path / "none.wav", size)
        w, h = size
        assert ov.x >= 0 and ov.x + ov.width <= w and ov.y + ov.height == h
        assert ov.width % 2 == 0 and ov.height % 2 == 0 and ov.n_frames == 60
        frames = list(ov.frames())
        assert len(frames) == 60 and all(len(f) == ov.width * ov.height * 4 for f in frames)
        if h > w:  # Shorts: the figure stays under the captions (bottom at 73%), in from YouTube's buttons
            top = min(
                Image.frombytes("RGBA", (ov.width, ov.height), f)
                .getchannel("A")
                .point(lambda a: 255 if a > 40 else 0)
                .getbbox()[1]
                for f in frames[20:]
            )
            assert ov.y + top >= h * 0.73 and ov.x + ov.width <= w * 0.93
    last = Image.frombytes("RGBA", (ov.width, ov.height), frames[-1])
    assert last.getpixel((ov.width - 40, ov.height - 1))[3] > 200  # standing on the bottom edge
    assert last.getpixel((0, 0))[3] == 0  # transparent around the figure
    first = Image.frombytes("RGBA", (ov.width, ov.height), frames[0])
    assert first.getchannel("A").getextrema()[1] == 0  # fades in from nothing


def test_release_does_not_hang_when_ffmpeg_never_reads(tmp_path):
    p = pres.load(_presenter(tmp_path))
    ov = pres.build_overlay(
        p, {"duration": 1.0, "segments": [{"start": 0}]}, tmp_path / "x.wav", (1080, 1920)
    )
    fifo = tmp_path / "p.rgba"
    os.mkfifo(fifo)
    feeder = pres.feed(ov, fifo)
    pres.release(fifo, feeder)  # nobody opened the pipe (ffmpeg failed to start)
    assert not feeder.is_alive() and not fifo.exists()
    assert threading.active_count() < 50


def _item(tmp_path, duration=3.0):
    item = tmp_path / "item"
    item.mkdir()
    rate = 24000
    write_wav(
        item / "voice.wav", (0.3 * np.sin(np.linspace(0, 3000, int(rate * duration)))).astype("float32"), rate
    )
    segs = [
        {"index": 1, "start": 0.0, "end": 1.5, "text": "hello"},
        {"index": 2, "start": 1.5, "end": duration, "text": "world", "scene": {"kind": "bullets"}},
    ]
    (item / "timeline.json").write_text(json.dumps({"duration": duration, "segments": segs}))
    (item / "words.json").write_text(
        json.dumps([Word("hello", 0.1, 0.5).to_dict(), Word("world", 1.6, 2.0).to_dict()])
    )
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c=navy:size=1280x720:rate=30:duration={duration}",
                    "-c:v", "libx264", "-preset", "ultrafast", str(clip)], check=True)  # fmt: skip
    return item, clip


@needs_ffmpeg
@pytest.mark.parametrize("fmt", ["short", "long"])
def test_render_with_presenter(tmp_path, fmt):
    from src.render.compose import SIZES, render_video

    item, clip = _item(tmp_path)
    p = pres.load(_presenter(tmp_path))
    out = render_video(item, [clip, clip], fmt, label="", hook="Hi", cta="Follow", presenter=p,
                       on_progress=(lambda *a: None) if fmt == "long" else None)  # fmt: skip
    m = probe(out)
    assert (m.width, m.height) == SIZES[fmt] and abs(m.duration - 3.0) < 0.3 and m.has_audio
    assert not (item / "render" / "presenter.rgba").exists()  # the pipe is gone, nothing big left behind
    frame = tmp_path / "f.png"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "2.5", "-i", str(out), "-frames:v", "1", str(frame)], check=True)  # fmt: skip
    im = Image.open(frame).convert("RGB")
    w, h = SIZES[fmt]
    ov = pres.build_overlay(p, json.loads((item / "timeline.json").read_text()), item / "voice.wav", (w, h))
    cx, cy = ov.x + ov.width - ov.width // 3, h - 5  # inside the figure's body, near the bottom
    r, g, b = im.getpixel((cx, cy))
    assert not (r < 40 and g < 40 and b > 90), "the presenter should cover the navy footage there"


@needs_ffmpeg
def test_render_without_presenter_has_no_overlay_input(tmp_path, monkeypatch):
    from src.render import compose

    item, clip = _item(tmp_path)
    seen = []
    real = compose.run
    monkeypatch.setattr(compose, "run", lambda cmd, *a, **k: seen.append(cmd) or real(cmd, *a, **k))
    compose.render_video(item, [clip, clip], "short", label="")
    assert not any("rawvideo" in c for c in seen[-1])


def test_ai_made_presenter_is_declared_synthetic():
    v = db.Video(format="short", plan={}, language="hi", channel="x", artifacts={"voice_source": "own"})
    assert not is_synthetic(v)  # your own voice over stock footage: not declared
    v.artifacts = {"voice_source": "own", "presenter": "photo"}
    assert not is_synthetic(v)  # your real photo
    v.artifacts = {"voice_source": "own", "presenter": "ai"}
    assert is_synthetic(v)  # AI-made photos of you: a realistic synthetic person


def test_presenter_switch_is_per_channel_and_off_by_default(settings):
    ch = channels.get(settings, "main-en")
    assert ch.presenter_enabled is False
    channels.update(settings, "main-en", {"presenter_enabled": True})
    assert channels.get(settings, "main-en").presenter_enabled is True


def test_release_right_after_feed_never_stalls_or_leaks(tmp_path):
    import time

    p = pres.load(_presenter(tmp_path))
    ov = pres.build_overlay(
        p, {"duration": 1.0, "segments": [{"start": 0}]}, tmp_path / "x.wav", (1080, 1920)
    )
    t = time.time()
    threads = []
    for i in range(60):  # ffmpeg failing instantly: release can win the race against the writer's open()
        fifo = tmp_path / f"p{i}.rgba"
        os.mkfifo(fifo)
        th = pres.feed(ov, fifo)
        assert pres.release(fifo, th) is None
        threads.append(th)
    assert time.time() - t < 5 and not any(th.is_alive() for th in threads)


@needs_ffmpeg
def test_a_broken_frame_stream_fails_the_render(tmp_path, monkeypatch):
    from src.media import MediaError
    from src.render.compose import render_video

    item, clip = _item(tmp_path)
    real = pres.build_overlay

    def broken(*a, **k):
        ov = real(*a, **k)
        frames = ov.frames

        def gen():
            for i, data in enumerate(frames()):
                if i == 10:
                    raise ValueError("bad pose image")
                yield data

        ov.frames = gen
        return ov

    monkeypatch.setattr(pres, "build_overlay", broken)
    with pytest.raises(MediaError, match="presenter overlay broke"):
        render_video(item, [clip, clip], "short", label="", presenter=pres.load(_presenter(tmp_path)))


def test_rim_and_shadow_go_around_the_whole_figure(tmp_path):
    fig = Image.new("RGBA", (100, 200), (200, 50, 50, 255))  # tight crop: figure touches every edge
    out = pres.styled(fig, "#00FF00", 1.0)
    pad = (out.width - 100 - pres._SHADOW[0]) // 2
    above = out.crop((pad + 20, pad - 3, pad + 80, pad))  # just above the top edge of the figure
    left = out.crop((pad - 3, pad + 50, pad, pad + 150))
    assert above.getchannel("A").getextrema()[1] > 100 and left.getchannel("A").getextrema()[1] > 100
    assert above.getpixel((30, 2))[1] > 150  # the rim is the channel colour


def test_long_video_presenter_stays_under_the_slide_card(tmp_path):
    from src.render.slides import layout as slide_layout

    p = pres.load(_presenter(tmp_path))
    w, h = 1920, 1080
    ov = pres.build_overlay(p, {"duration": 1.0, "segments": [{"start": 0}]}, tmp_path / "x.wav", (w, h))
    frame = Image.frombytes("RGBA", (ov.width, ov.height), list(ov.frames())[-1])
    top = frame.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox()[1]
    card = slide_layout((w, h))
    assert ov.y + top >= card["T"] + card["CH"]
