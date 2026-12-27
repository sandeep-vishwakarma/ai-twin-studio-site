"""Faceless mode: preset voice + Pexels stock footage, rendered with FFmpeg."""

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from src import db
from src.agents.content_verify import ContentVerifyAgent
from src.agents.post_maker import PostMakerAgent
from src.db import VideoStatus
from src.media import probe
from src.render.compose import segment_durations
from src.services.stock import Pexels, Pixabay, StockClip, is_safe, pick_file
from tests.factories import make_narration, make_plan
from tests.fakes import FakeASR, FakeLLM, FakeTTS

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def test_pick_file_prefers_1080_over_4k():
    files = [
        {"file_type": "video/mp4", "width": 2160, "height": 3840, "link": "4k"},
        {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "hd"},
        {"file_type": "video/mp4", "width": 360, "height": 640, "link": "sd"},
    ]
    assert pick_file(files, portrait=True)["link"] == "hd"


def test_pixabay_parses_hits_and_screens_tags(tmp_path):
    def handler(req):
        assert req.url.params["safesearch"] == "true"
        r = {
            "large": {"url": "big", "width": 3840, "height": 2160},
            "medium": {"url": "med", "width": 1920, "height": 1080},
        }
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "id": 7,
                        "pageURL": "https://pixabay.com/videos/office-laptop-7/",
                        "tags": "office, laptop, work",
                        "duration": 14,
                        "user": "u1",
                        "videos": r,
                    },
                    {
                        "id": 8,
                        "pageURL": "https://pixabay.com/videos/classroom-8/",
                        "tags": "kids, school, classroom",
                        "duration": 14,
                        "user": "u2",
                        "videos": r,
                    },
                ]
            },
        )

    px = Pixabay("key", tmp_path, httpx.Client(transport=httpx.MockTransport(handler)))
    clip = px.find("office laptop", portrait=True, min_seconds=5, exclude=set(), fallback="technology")
    assert (clip.id, clip.file_url, clip.source) == (
        7,
        "med",
        "pixabay",
    )  # 1080p, not 4K; kids clip screened out


def clip(slug, cid=1, duration=10):
    return StockClip(cid, f"https://www.pexels.com/video/{slug}-{cid}/", "A", duration, 1080, 1920, "x")


def test_stock_descriptions_are_screened():
    assert clip("woman-typing-on-a-laptop").description == "woman typing on a laptop"
    assert is_safe(clip("woman-typing-on-a-laptop"))
    assert not is_safe(clip("children-playing-with-a-tablet"))
    assert not is_safe(clip("man-holding-a-bloody-knife"))


def test_find_skips_unsafe_and_used_clips_and_broadens_query(tmp_path):
    def handler(req):
        q = req.url.params["query"]
        videos = []
        if q == "student laptop night":
            videos = [  # first is unsafe, second already used
                {
                    "id": 1,
                    "url": "https://www.pexels.com/video/kids-on-laptop-1/",
                    "duration": 12,
                    "user": {"name": "a"},
                    "video_files": [{"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "l1"}],
                },
                {
                    "id": 2,
                    "url": "https://www.pexels.com/video/laptop-night-2/",
                    "duration": 12,
                    "user": {"name": "b"},
                    "video_files": [{"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "l2"}],
                },
            ]
        elif q == "student laptop":
            videos = [
                {
                    "id": 3,
                    "url": "https://www.pexels.com/video/student-with-laptop-3/",
                    "duration": 9,
                    "user": {"name": "c"},
                    "video_files": [{"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "l3"}],
                }
            ]
        return httpx.Response(200, json={"videos": videos})

    px = Pexels("key", tmp_path, httpx.Client(transport=httpx.MockTransport(handler)))
    found = px.find("student laptop night", portrait=True, min_seconds=6, exclude={2}, fallback="technology")
    assert found.id == 3


def test_faceless_scripts_are_all_b_roll_with_stock_queries(make_ctx, settings):
    settings.presenter_mode = "faceless"
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
    PostMakerAgent(make_ctx(llm=FakeLLM(Narration=[make_narration()]))).run()
    with db.session(settings.db_path) as ses:
        segs = ses.get(db.Video, vid).script["segments"]
    assert {s["kind"] for s in segs} == {"b_roll"}
    assert all(s["stock_query"] for s in segs)


def make_stock_clip(path, seconds=3):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size=1280x720:rate=25:duration={seconds}", "-c:v", "libx264", "-preset", "ultrafast",
                    str(path)], check=True)  # fmt: skip
    return path


class FakeStock:
    def __init__(self, tmp_path):
        self.src = make_stock_clip(tmp_path / "stock.mp4")
        self.queries = []

    def find(self, query, portrait, min_seconds, exclude, fallback):
        self.queries.append(query)
        n = len(self.queries)
        return StockClip(n, f"https://www.pexels.com/video/desk-{n}/", "Author", 3, 1920, 1080, "x")

    def download(self, clip):
        return self.src


@needs_ffmpeg
def test_faceless_end_to_end_render(make_ctx, settings, tmp_path):
    """Plan → script → verify → voice → render: a real 1080x1920 MP4 with audio, captions and AI label."""
    settings.presenter_mode = "faceless"
    settings.pixabay_api_key = "set"
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
    tts = FakeTTS()
    stock = FakeStock(tmp_path)
    ctx = make_ctx(llm=FakeLLM(Narration=[make_narration()]), tts=tts, asr=FakeASR(tts), stock=stock)

    PostMakerAgent(ctx).run()  # write
    ContentVerifyAgent(ctx).run()  # verify
    result = PostMakerAgent(ctx).run()  # voice + render
    assert "1 voiced, 1 rendered" in result.summary, result

    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
    assert v.status == VideoStatus.rendered
    final = probe(Path(v.artifacts["final_video"]))
    timeline = json.loads((settings.videos_path / f"{vid:05d}" / "timeline.json").read_text())
    assert (final.width, final.height) == (1080, 1920) and final.has_audio
    assert abs(final.duration - timeline["duration"]) < 0.5
    assert len(stock.queries) == len(segment_durations(timeline))
    ass = (settings.videos_path / f"{vid:05d}" / "render" / "captions_final.ass").read_text()
    assert (
        "AI-generated voice" not in ass
    )  # corner label is off by default (YouTube flag + description carry it)
    credits = json.loads((settings.videos_path / f"{vid:05d}" / "stock_credits.json").read_text())
    assert credits[0]["author"] == "Author"


def test_missing_pexels_key_waits_instead_of_failing(make_ctx, settings):
    settings.presenter_mode = "faceless"
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short").id
        db.set_video_status(ses, vid, VideoStatus.voiced)
    result = PostMakerAgent(make_ctx()).run()
    assert any("PIXABAY_API_KEY" in n for n in result.notes)
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, vid).status == VideoStatus.voiced


def test_fit_filter_keeps_subject_for_horizontal_clips_in_shorts():
    from src.render.compose import fit_filter

    assert "boxblur" in fit_filter(1920, 1080, 1080, 1920)  # landscape → portrait: blurred-background fit
    assert "boxblur" not in fit_filter(1080, 1920, 1080, 1920)  # portrait → portrait: plain crop
    assert "boxblur" not in fit_filter(1920, 1080, 1920, 1080)


def test_stock_ranked_by_tag_relevance():
    from src.services.stock import relevance

    office = StockClip(
        1, "https://pixabay.com/videos/x-1/", "a", 10, 1920, 1080, "u", tags="laptop, typing, office"
    )
    dj = StockClip(
        2, "https://pixabay.com/videos/y-2/", "a", 10, 1080, 1920, "u", tags="dj, nightclub, laptop"
    )
    assert relevance("person typing on laptop in office", office) > relevance(
        "person typing on laptop in office", dj
    )


@needs_ffmpeg
def test_landscape_clip_renders_into_vertical_frame(tmp_path):
    from src.render.compose import normalise_clip

    src = make_stock_clip(tmp_path / "wide.mp4", seconds=2)
    out = normalise_clip(src, 1.5, (1080, 1920), tmp_path / "shot.mp4")
    m = probe(out)
    assert (m.width, m.height) == (1080, 1920) and abs(m.duration - 1.5) < 0.2


def test_hook_and_cta_overlays():
    import pysubs2

    from src.render.compose import add_overlays

    subs = add_overlays(
        pysubs2.SSAFile(), (1080, 1920), 40.0, "Arial Black", hook="Fix your PC", cta="Follow for more"
    )
    hook, cta = subs[0], subs[1]
    assert "Fix your PC" in hook.text and hook.start == 0 and hook.end <= 2800
    assert "Follow for more" in cta.text and cta.end == 40000
    assert (
        len(add_overlays(pysubs2.SSAFile(), (1080, 1920), 6.0, "Arial", hook="x", cta="y")) == 1
    )  # no CTA on tiny clips


def test_music_track_is_optional_and_stable(tmp_path):
    from src.render.compose import music_track

    assert music_track(tmp_path / "missing", 1) is None
    (tmp_path / "a.mp3").write_bytes(b"x")
    (tmp_path / "b.m4a").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("x")
    assert music_track(tmp_path, 1).name == "b.m4a" and music_track(tmp_path, 2).name == "a.mp3"


@needs_ffmpeg
def test_render_with_ducked_music(tmp_path):
    from src.audio.align import Word
    from src.audio.voice import write_wav
    from src.render.compose import render_video

    item = tmp_path / "item"
    item.mkdir()
    import numpy as np

    write_wav(item / "voice.wav", (0.3 * np.sin(np.linspace(0, 2000, 24000 * 4))).astype("float32"), 24000)
    (item / "timeline.json").write_text(
        json.dumps(
            {
                "duration": 4.0,
                "segments": [{"index": 1, "start": 0.0, "end": 2.0}, {"index": 2, "start": 2.0, "end": 4.0}],
            }
        )
    )
    (item / "words.json").write_text(
        json.dumps([Word("hello", 0.1, 0.5).to_dict(), Word("world", 2.1, 2.6).to_dict()])
    )
    clip = make_stock_clip(tmp_path / "c.mp4", seconds=2)
    music = tmp_path / "music.m4a"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=3",
                    "-c:a", "aac", str(music)], check=True)  # fmt: skip
    out = render_video(item, [clip, clip], "short", hook="Hello", cta="Follow", music=music)
    m = probe(out)
    assert (m.width, m.height) == (1080, 1920) and m.has_audio and abs(m.duration - 4.0) < 0.3


@needs_ffmpeg
def test_baked_in_black_bars_are_cropped(tmp_path):
    from src.render.compose import detect_bars

    src = tmp_path / "boxed.mp4"  # 1280x720 frame with a 720-wide picture pillarboxed inside
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=720x720:rate=25:duration=3",
                    "-vf", "pad=1280:720:280:0:black", "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)  # fmt: skip
    w, h, x, _ = detect_bars(src)
    assert abs(w - 720) <= 8 and abs(x - 280) <= 8 and h >= 700
    assert detect_bars(make_stock_clip(tmp_path / "full.mp4")) is None


def test_stock_network_errors_become_retryable_stock_errors(tmp_path, monkeypatch):
    from src.services import stock as stock_mod
    from src.services.stock import StockError

    monkeypatch.setattr(stock_mod.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        raise httpx.ReadTimeout("slow network", request=req)

    px = Pixabay("key", tmp_path, httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(StockError, match="ReadTimeout"):
        px.download(StockClip(9, "https://pixabay.com/videos/x-9/", "a", 5, 1920, 1080, "https://cdn/x.mp4"))
    assert calls["n"] == 3 and not list(tmp_path.glob("*.part"))
    with pytest.raises(StockError, match="search failed"):
        px.search("laptop", portrait=True, min_seconds=4)


def test_no_corner_label_when_disabled():
    from src.audio.align import Word
    from src.render.compose import labelled_captions

    words = [Word("hi", 0.0, 0.4)]
    assert not any(e.style == "Label" for e in labelled_captions(words, (1080, 1920), 5.0, ""))
    assert any(e.style == "Label" for e in labelled_captions(words, (1080, 1920), 5.0, "AI-generated voice"))


def test_medical_and_body_clips_are_skipped():
    """Live case: 'AI sensor wildlife monitoring' matched a clip tagged 'patient, abdomen, electrode'."""
    medical = StockClip(
        144013,
        "https://pixabay.com/videos/x-144013/",
        "a",
        10,
        1920,
        1080,
        "u",
        tags="patient, woman, medical-examination, abdomen, electrode, sensor",
    )
    wildlife = StockClip(
        1, "https://pixabay.com/videos/y-1/", "a", 10, 1920, 1080, "u", tags="forest, camera trap, deer"
    )
    assert not is_safe(medical) and is_safe(wildlife)
