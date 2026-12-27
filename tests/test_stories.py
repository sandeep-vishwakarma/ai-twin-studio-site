"""Story channels: serial chapters, storyteller writing, consistent illustrations, logo & banner."""

import io
import json
import shutil
import subprocess

import pytest
from PIL import Image

from src import channels, db, stories
from src.agents.planning import PlanningAgent
from src.agents.post_maker import SYSTEM_STORY_VOICEOVER, PostMakerAgent
from src.agents.uploader import UploaderAgent
from src.db import VideoStatus
from src.render import illustrate
from tests.factories import make_script
from tests.fakes import FakeLLM

BIBLE = stories.SeriesBible(
    title="The Lantern Fox",
    premise="A clever fox and a grumpy dragon guard the last magic lantern of a floating island.",
    characters=[
        stories.Character(
            name="Fennel", role="clever fox inventor", look="orange adult fox, green scarf, brass goggles"
        ),
        stories.Character(
            name="Grumble", role="grumpy old dragon", look="huge purple dragon, tiny wings, round glasses"
        ),
    ],
    art_style="colorful 2D cartoon, bold outlines",
    planned_chapters=12,
)


def chapter(n_title="The Lantern Flickers"):
    return stories.ChapterPlan(
        chapter_title=n_title,
        hook="The lantern blinked twice — and the whole island dropped a metre.",
        beats=["The lantern dims", "Fennel builds a gadget", "Grumble sneezes fire at the wrong moment"],
        cliffhanger="A stranger's shadow falls across the lantern.",
    )


def _story_channel(settings):
    channels.all_channels(settings)
    channels.update(settings, "main-en", {"content_type": "story", "shorts_per_day": 1, "long_per_week": 0,
                                          "community_per_week": 0, "description": "Daily cartoon adventures!"})  # fmt: skip


def test_planning_starts_a_series_and_plans_one_chapter_at_a_time(make_ctx, settings):
    _story_channel(settings)
    llm = FakeLLM(SeriesBible=[BIBLE], ChapterPlan=[chapter(), chapter("Shadow on the Bridge")])
    agent = PlanningAgent(make_ctx(llm=llm))
    result = agent.run()
    assert result.produced == 1
    with db.session(settings.db_path) as ses:
        v = ses.exec(db.select(db.Video)).one()
        series = ses.exec(db.select(db.StorySeries)).one()
    assert v.plan["working_title"] == "The Lantern Fox — Chapter 1: The Lantern Flickers"
    assert v.artifacts["chapter"] == 1 and v.artifacts["series_id"] == series.id and v.topic_id is None
    assert "Daily cartoon adventures!" in llm.calls[0][1][0]["content"]  # the description steers the series
    assert agent.run().produced == 0  # chapter 1 isn't written yet: chapter 2 waits


def test_story_writer_uses_the_storyteller_and_series_memory(make_ctx, settings):
    _story_channel(settings)
    with db.session(settings.db_path) as ses:
        series = db.StorySeries(channel="main-en", title=BIBLE.title, premise=BIBLE.premise,
                                characters=[c.model_dump() for c in BIBLE.characters], art_style=BIBLE.art_style)  # fmt: skip
        ses.add(series)
        ses.flush()
    plan, n = stories.plan_chapter(
        settings, channels.get(settings, "main-en"), series, FakeLLM(ChapterPlan=[chapter()])
    )
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", plan.model_dump(), "en", "main-en")
        v.artifacts = {"series_id": series.id, "chapter": n, "cliffhanger": "A stranger's shadow"}
        ses.add(v)
    from src.planner.schema import Narration

    sentences = [f"Fennel tightened her goggles and grinned at the sky number {i}." for i in range(9)]
    llm = FakeLLM(
        Narration=[
            Narration(
                title="The Lantern Fox — Ch 1", description="d", hashtags=["story"], sentences=sentences
            )
        ]
        * 3
    )
    agent = PostMakerAgent(make_ctx(llm=llm))
    agent.make(v)
    messages = next(m for name, m in llm.calls if name == "Narration")
    assert not any(name == "ClaimsReview" for name, _ in llm.calls)  # fiction: no fact-check
    assert "Grumble" in messages[0]["content"] and "chapter 1" in messages[0]["content"]
    with db.session(settings.db_path) as ses:
        s = ses.get(db.StorySeries, series.id)
        assert s.chapters_done == 1 and "Fennel builds a gadget" in s.story_so_far
        assert s.last_cliffhanger == "A stranger's shadow"
    assert "storyteller" in SYSTEM_STORY_VOICEOVER and "never children" in stories.STORY_RULES


def test_image_prompt_keeps_every_characters_look():
    series = db.StorySeries(channel="x", title="t", premise="p", characters=[c.model_dump() for c in BIBLE.characters],
                            art_style="colorful 2D cartoon, bold outlines")  # fmt: skip
    p = stories.image_prompt(series, "Fennel hands Grumble a tiny umbrella on the bridge")
    assert (
        p.startswith("colorful 2D cartoon")
        and "green scarf" in p
        and "round glasses" in p
        and "No text" in p
        and "no children" in p
    )
    assert "green scarf" not in stories.image_prompt(series, "an empty bridge at dawn")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg needed")
def test_illustrations_become_moving_clips_and_are_cached(settings, tmp_path, monkeypatch):
    drawn = []

    def fake_draw(s, jobs, on_done=None):
        for j in jobs:
            Image.new("RGB", (j["width"], j["height"]), (200, 120, 40)).save(j["out"])
            drawn.append(j["prompt"])

    monkeypatch.setattr(illustrate, "draw", fake_draw)
    timeline = {"duration": 3.0, "segments": [{"start": 0, "end": 1.4}, {"start": 1.5, "end": 3}]}
    clips = illustrate.illustrate(settings, tmp_path, 7, timeline, [1.5, 1.5], ["a fox", "a dragon"], "short")
    assert len(clips) == 2 and all(c.is_file() for c in clips)
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_frames",
                            "-of", "json", str(clips[0])], capture_output=True, text=True, check=True)  # fmt: skip
    st = json.loads(probe.stdout)["streams"][0]
    assert (st["width"], st["height"]) == (1080, 1920) and int(st["nb_frames"]) == 45
    illustrate.illustrate(settings, tmp_path, 7, timeline, [1.5, 1.5], ["a fox", "a happy dragon"], "short")
    assert drawn == ["a fox", "a dragon", "a happy dragon"]  # only the changed line is redrawn


def test_logo_and_banner_uploads(settings):
    from fastapi.testclient import TestClient

    from src.portal.api import create_app

    client = TestClient(create_app(settings))
    channels.all_channels(settings)
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), "orange").save(buf, "PNG")
    r = client.post(
        "/api/channels/main-en/image/logo", files={"file": ("l.png", buf.getvalue(), "image/png")}
    )
    assert r.status_code == 200
    logo = Image.open(channels.get(settings, "main-en").logo_path)
    assert logo.size == (512, 512)
    r = client.post(
        "/api/channels/main-en/image/banner", files={"file": ("b.png", buf.getvalue(), "image/png")}
    )
    assert Image.open(channels.get(settings, "main-en").banner_path).size == (2560, 1440)
    assert client.get("/api/channels/main-en/image/logo").status_code == 200
    bad = client.post(
        "/api/channels/main-en/image/logo", files={"file": ("x.png", b"not an image", "image/png")}
    )
    assert bad.status_code == 400 and "not an image" in bad.json()["detail"]
    assert (
        client.post(
            "/api/channels/main-en/image/avatar", files={"file": ("l.png", buf.getvalue(), "image/png")}
        ).status_code
        == 400
    )
    assert client.post("/api/channels/main-en", json={"logo_path": "/etc/passwd"}).status_code == 400


def test_story_upload_uses_film_category_and_the_kids_flag(make_ctx, settings, tmp_path):
    _story_channel(settings)
    final = tmp_path / "f.mp4"
    final.write_bytes(b"x")
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", {"working_title": "t"}, "en", "main-en")
        db.set_video_status(
            ses,
            v.id,
            VideoStatus.approved,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final)},
        )
    ctx = make_ctx()
    UploaderAgent(ctx).run()
    up = ctx.overrides["youtube_publisher"].uploads[0]
    assert up["category"] == "1" and up["made_for_kids"] is False


def test_story_channel_skips_trend_topics_and_costs_more_in_the_scheduler(settings):
    from src import scheduler

    _story_channel(settings)
    settings.work_minutes_story = 50
    sched = scheduler.build(settings)
    assert sched.planned_min == 50 * sched.plan["main-en"]["short"]


def test_markdown_from_the_model_is_stripped():
    b = stories.plain(BIBLE.model_copy(update={"title": "**The Lantern Fox**",
        "characters": [stories.Character(name="**Fennel**", role="fox", look="orange"), BIBLE.characters[1]]}))  # fmt: skip
    assert b.title == "The Lantern Fox" and b.characters[0].name == "Fennel"


def test_chapter_title_is_not_doubled(settings):
    _story_channel(settings)
    series = db.StorySeries(
        channel="main-en", title="T", premise="p", characters=[c.model_dump() for c in BIBLE.characters]
    )
    plan, _ = stories.plan_chapter(
        settings,
        channels.get(settings, "main-en"),
        series,
        FakeLLM(ChapterPlan=[chapter("Chapter 1: The Start")]),
    )
    assert plan.working_title == "T — Chapter 1: The Start"


def test_characters_match_on_distinctive_name_words_only():
    series = db.StorySeries(channel="x", title="t", premise="p", art_style="s", characters=[
        {"name": "The Grand Chronomancer", "role": "r", "look": "ethereal light being"},
        {"name": "Glimmer", "role": "r", "look": "golden fox"}])  # fmt: skip
    assert "ethereal" not in stories.image_prompt(
        series, "The fox runs to the old clock"
    )  # "The" isn't a match
    assert "golden fox" in stories.image_prompt(series, "Glimmer runs")
    assert "ethereal" in stories.image_prompt(series, "the Chronomancer wakes")


def test_she_in_a_scene_keeps_the_previous_scenes_character():
    series = db.StorySeries(channel="x", title="t", premise="p", art_style="s",
                            characters=[{"name": "Glimmer", "role": "r", "look": "golden fox, red scarf"}])  # fmt: skip
    p = stories.image_prompts(
        series, ["Glimmer walks in the forest", "A crack sends her tumbling", "An empty bridge"]
    )
    assert "golden fox" in p[0] and "golden fox" in p[1] and "golden fox" not in p[2]
