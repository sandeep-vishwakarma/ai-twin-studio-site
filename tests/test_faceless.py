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


def test_shorts_take_720p_of_landscape_clips_long_videos_keep_1080p():
    """A landscape clip in a Short is shown 1080 px wide, so 720p looks the same and downloads faster."""
    files = [
        {"width": 1920, "height": 1080, "link": "1080"},
        {"width": 1280, "height": 720, "link": "720"},
        {"width": 960, "height": 540, "link": "540"},
    ]
    assert pick_file(files, portrait=True)["link"] == "720"
    assert pick_file(files, portrait=False)["link"] == "1080"
    tall = [{"width": 1080, "height": 1920, "link": "1080"}, {"width": 720, "height": 1280, "link": "720"}]
    assert pick_file(tall, portrait=True)["link"] == "1080"  # portrait clips fill the Short: keep 1080p


def test_a_clip_already_cached_at_another_size_is_not_downloaded_again(tmp_path):
    lib = Pixabay("k", tmp_path, httpx.Client(transport=httpx.MockTransport(lambda r: 1 / 0)))
    cached = tmp_path / "pixabay_7_1080p.mp4"
    cached.write_bytes(b"x" * 10)
    clip = StockClip(
        id=7, page_url="", author="", duration=5, width=1280, height=720, file_url="u", source="pixabay"
    )
    assert lib.download(clip) == cached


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
    from src.agents.post_maker import SPLIT_SHOT_OVER_S

    expected = sum(2 if d > SPLIT_SHOT_OVER_S else 1 for d in segment_durations(timeline))
    assert len(stock.queries) == expected > len(segment_durations(timeline))  # long shots get 2 clips
    ass = (settings.videos_path / f"{vid:05d}" / "render" / "captions_final.ass").read_text()
    assert (
        "AI-generated voice" not in ass
    )  # corner label is off by default (YouTube flag + description carry it)
    credits = json.loads((settings.videos_path / f"{vid:05d}" / "stock_credits.json").read_text())
    assert credits[0]["author"] == "Author" and len(credits) == expected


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


def test_stock_search_waits_out_a_per_minute_rate_limit(tmp_path, monkeypatch):
    from src.services import stock as stock_mod
    from src.services.stock import StockError

    waits = []
    monkeypatch.setattr(stock_mod.time, "sleep", waits.append)
    replies = [
        httpx.Response(429, headers={"x-ratelimit-reset": "12"}),
        httpx.Response(200, json={"hits": []}),
    ]
    px = Pixabay("key", tmp_path, httpx.Client(transport=httpx.MockTransport(lambda r: replies.pop(0))))
    assert px.search("laptop", portrait=True, min_seconds=4) == [] and waits == [12.0]

    always = Pixabay(
        "key", tmp_path, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    )
    with pytest.raises(StockError, match="rate limit"):  # still limited after 3 waits: retry next cycle
        always.search("laptop", portrait=True, min_seconds=4)
    assert waits[1:] == [61.0, 61.0, 61.0]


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


def test_placeholder_stock_queries_become_real_searches():
    from src.services.stock import clip_query

    assert clip_query("N/A", "A clean, minimalist information slide with a lock icon.") == "lock icon"
    assert clip_query("none", "") == "technology"
    assert clip_query("electric rickshaw", "anything") == "electric rickshaw"


def test_stock_reuses_a_clip_rather_than_stalling():
    from src.services.stock import StockClip, StockLibrary

    clip = StockClip(
        id=7, page_url="p", author="a", duration=10, width=1080, height=1920, file_url="u", tags="city road"
    )

    class Lib(StockLibrary):
        def search(self, query, portrait, min_seconds):
            return [clip]

    got = Lib(Path("/tmp"), None).find("city", True, 5, exclude={7}, fallback="technology abstract")
    assert got.id == 7


def test_music_track_prefers_the_channels_own_folder(tmp_path):
    from src.render.compose import music_track

    (tmp_path / "shared.mp3").write_bytes(b"x")
    (tmp_path / "vigyan").mkdir()
    (tmp_path / "vigyan" / "mystery.m4a").write_bytes(b"x")
    assert music_track(tmp_path, 3, "vigyan").name == "mystery.m4a"
    assert music_track(tmp_path, 3, "other").name == "shared.mp3"  # no own folder: shared tracks
    assert music_track(tmp_path, 3).name == "shared.mp3"  # subfolders are never picked as tracks


def test_slides_draw_alongside_stock_and_keep_segment_order(make_ctx, settings, tmp_path, monkeypatch):
    """Slides render in the background while stock is fetched; order is kept and a slide that can't be
    drawn falls back to footage."""
    import time
    from types import SimpleNamespace

    from src.agents import post_maker as pm
    from src.media import MediaError

    def fake_slide(scene, seconds, size, theme, words, start, out):
        time.sleep(0.05)
        if scene["kind"] == "broken":
            raise MediaError("chrome died")
        return tmp_path / f"slide-{scene['kind']}.mp4"

    monkeypatch.setattr(pm, "slide_clip", fake_slide)
    monkeypatch.setattr(pm.channels, "of_video", lambda s, v: SimpleNamespace(accent_color="#fff", name="Ch"))
    monkeypatch.setattr(pm.desks, "desk_for", lambda ch: SimpleNamespace(bg=("#000", "#111")))
    stock = FakeStock(tmp_path)
    agent = PostMakerAgent(make_ctx(stock=stock))
    monkeypatch.setattr(agent, "_recently_used_clips", lambda: set())
    segs = [
        {"index": 1, "start": 0.0, "end": 2.0, "stock_query": "city traffic", "scene": None},
        {"index": 2, "start": 2.2, "end": 4.0, "stock_query": "phone screen", "scene": {"kind": "steps"}},
        {"index": 3, "start": 4.2, "end": 6.0, "stock_query": "bank building", "scene": {"kind": "broken"}},
        {"index": 4, "start": 6.2, "end": 8.0, "stock_query": "rupee notes", "scene": {"kind": "stat"}},
    ]
    folder = tmp_path / "item"
    folder.mkdir()
    clips, credits = agent._stock_clips(
        SimpleNamespace(id=1, format="short"), folder, {"duration": 8.0, "segments": segs}, True
    )
    assert [c["segment"] for c in credits] == [1, 2, 3, 4]
    assert [c["source"] for c in credits] == ["pexels", "slide", "pexels", "slide"]
    assert clips[1].name == "slide-steps.mp4" and clips[3].name == "slide-stat.mp4"
    assert clips[0] == clips[2] == stock.src
    assert stock.queries == ["city traffic", "bank building"]  # the broken slide got footage


@needs_ffmpeg
def test_final_audio_hits_youtube_loudness_without_clipping(tmp_path):
    import re

    import numpy as np

    from src.audio.align import Word
    from src.audio.voice import write_wav
    from src.render.compose import render_video, voice_loudnorm

    item = tmp_path / "item"
    item.mkdir()
    t = np.linspace(0, 4, 24000 * 4)
    quiet_speechy = 0.12 * np.sin(2 * np.pi * 220 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t))  # ~−24 LUFS
    write_wav(item / "voice.wav", quiet_speechy.astype("float32"), 24000)
    assert "volume=" in voice_loudnorm(item / "voice.wav")
    (item / "timeline.json").write_text(
        json.dumps({"duration": 4.0, "segments": [{"index": 1, "start": 0.0, "end": 4.0}]})
    )
    (item / "words.json").write_text(json.dumps([Word("hello", 0.1, 0.5).to_dict()]))
    out = render_video(item, [make_stock_clip(tmp_path / "c.mp4", seconds=2)], "short")
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(out), "-af", "ebur128=peak=true",
                          "-f", "null", "-"], capture_output=True, text=True).stderr  # fmt: skip
    loud = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", err)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)[-1])
    assert abs(loud - -14) < 2 and peak < 0


def test_voice_loudnorm_leaves_silence_alone(tmp_path):
    import numpy as np

    from src.audio.voice import write_wav
    from src.render.compose import voice_loudnorm

    write_wav(tmp_path / "v.wav", np.zeros(24000, dtype="float32"), 24000)
    assert voice_loudnorm(tmp_path / "v.wav") == "aresample=48000"


def test_long_shot_gets_two_clips_or_falls_back_to_one(make_ctx, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from src.agents import post_maker as pm
    from src.services.stock import StockError

    monkeypatch.setattr(pm.channels, "of_video", lambda s, v: SimpleNamespace(accent_color="#fff", name="Ch"))
    monkeypatch.setattr(pm.desks, "desk_for", lambda ch: None)

    class OnlyOne(FakeStock):
        def find(self, query, portrait, min_seconds, exclude, fallback):
            if self.queries:  # nothing more to find
                self.queries.append(query)
                raise StockError("no more")
            return super().find(query, portrait, min_seconds, exclude, fallback)

    segs = [
        {"index": 1, "start": 0.0, "end": 6.0, "stock_query": "rocket launch", "visual_prompt": "ISRO rocket"}
    ]
    for stock, n_clips in ((FakeStock(tmp_path), 2), (OnlyOne(tmp_path), 1)):
        agent = PostMakerAgent(make_ctx(stock=stock))
        monkeypatch.setattr(agent, "_recently_used_clips", lambda: set())
        clips, credits = agent._stock_clips(
            SimpleNamespace(id=1, format="short"), tmp_path, {"duration": 6.0, "segments": segs}, True
        )
        assert len(credits) == n_clips and [c["segment"] for c in credits] == [1] * n_clips
        assert isinstance(clips[0], list) == (n_clips == 2)
    assert stock.queries == ["rocket launch", "ISRO rocket"]  # 2nd half searched by the picture description


@needs_ffmpeg
def test_fit_shot_joins_two_clips_to_exact_length(tmp_path):
    from src.render.compose import fit_shot

    a = make_stock_clip(tmp_path / "a.mp4", seconds=2)
    b = make_stock_clip(tmp_path / "b.mp4", seconds=2)
    out = fit_shot([a, b], 5.0, (540, 960), tmp_path / "shot.mp4")
    assert abs(probe(out).duration - 5.0) < 0.15


def test_stock_find_needs_a_tag_match_then_uses_the_channels_niche(tmp_path):
    from src.services.stock import StockLibrary

    def clip(i, tags):
        return StockClip(i, f"https://pixabay.com/videos/x-{i}/", "a", 10, 1080, 1920, "u", tags=tags)

    class Lib(StockLibrary):
        def __init__(self, results):
            super().__init__(tmp_path, None)
            self.results, self.calls = results, []

        def search(self, query, portrait, min_seconds):
            self.calls.append(query)
            return self.results.get(query, [])

    bees = clip(1, "bees, insects, honey")
    car = clip(2, "car, highway, driving, india")
    gearbox = clip(3, "torque, engine, mechanic")
    lib = Lib({"torque converter closeup": [bees], "torque converter": [bees], "torque": [bees, gearbox],
               "cars driving Indian": [car]})  # fmt: skip
    assert (
        lib.find("torque converter closeup", True, 3, set(), "cars driving Indian, technology abstract").id
        == 3
    )
    lib = Lib({"torque converter closeup": [bees], "torque": [bees], "cars driving Indian": [car]})
    assert (
        lib.find("torque converter closeup", True, 3, set(), "cars driving Indian, technology abstract").id
        == 2
    )
    lib.find("torque converter closeup", True, 3, {2}, "cars driving Indian")  # all used: reuse, no stall
    assert lib.calls.count("torque") == 1  # repeated searches come from the per-run memo


def test_stock_fallbacks_come_from_the_desk():
    from src import desks

    assert desks.stock_fallbacks(None) == "technology abstract"
    assert desks.stock_fallbacks(desks.DESKS["general"]) == "technology abstract"
    auto = desks.stock_fallbacks(desks.DESKS["auto_specs"])
    assert auto.startswith("cars driving Indian, EV charging") and auto.endswith("technology abstract")
