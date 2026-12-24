import itertools
import json

from src import db
from src.agents.content_verify import ContentVerifyAgent
from src.agents.planning import PlanningAgent
from src.agents.post_maker import PostMakerAgent
from src.db import VideoStatus
from src.planner.schema import ChapterNarration, CommunityPost, LongScript
from tests.factories import make_narration, make_plan
from tests.fakes import FakeASR, FakeLLM, FakeTTS


def seed_ideas(settings, **per_format):
    with db.session(settings.db_path) as ses:
        for fmt, n in per_format.items():
            for i in range(n):
                db.add_topic(ses, f"{fmt} idea {i}", settings.niche, format=fmt, score=float(i))


def test_planning_fills_quotas_with_best_ideas(make_ctx, settings):
    seed_ideas(settings, short=3, long=1)  # no community ideas
    llm = FakeLLM(ContentPlan=[make_plan("short"), make_plan("short"), make_plan("long", 6)])
    result = PlanningAgent(make_ctx(llm=llm)).run()

    assert result.produced == 3  # 2 shorts/day + 1 long/week
    assert any("0/3 community" in n for n in result.notes)
    with db.session(settings.db_path) as ses:
        used = [
            t.title for t in ses.exec(db.select(db.Topic).where(db.Topic.status == db.TopicStatus.planned))
        ]
        assert sorted(used) == ["long idea 0", "short idea 1", "short idea 2"]  # highest scores
    assert PlanningAgent(make_ctx(llm=FakeLLM())).run().produced == 0  # quotas met


def planned(settings, fmt, plan):
    with db.session(settings.db_path) as ses:
        return db.create_video(ses, None, fmt, plan.model_dump()).id


def test_post_maker_short_retries_guardrails_then_voices(make_ctx, settings):
    vid = planned(settings, "short", make_plan())
    llm = FakeLLM(Narration=[make_narration(persona="As a doctor"), make_narration()])
    settings.twin_path.mkdir(parents=True)
    (settings.twin_path / "voice_ref.wav").write_bytes(b"x")
    tts = FakeTTS()

    ctx = make_ctx(llm=llm, tts=tts, asr=FakeASR(tts))
    assert "1 written, 0 voiced" in PostMakerAgent(ctx).run().summary  # not voiced before verification
    assert "1 verified" in ContentVerifyAgent(ctx).run().summary
    result = PostMakerAgent(ctx).run()

    assert result.ok and "0 written, 1 voiced" in result.summary
    assert "restricted persona" in llm.calls[1][1][-1]["content"]
    shot_calls = [c for c in llm.calls if c[0] == "Shots"]
    assert len(shot_calls) == 1 and "Give exactly" in shot_calls[0][1][0]["content"]
    assert llm.unloaded == 1  # Ollama freed before the voice models load
    assert any("renderer" in n for n in result.notes)
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.voiced and {"script", "voice", "captions"} <= v.artifacts.keys()
        kinds = [s["kind"] for s in v.script["segments"]]
        assert kinds[0] == "avatar" and all(a != b for a, b in itertools.pairwise(kinds))
        assert all(s["visual_prompt"] for s in v.script["segments"] if s["kind"] == "b_roll")


def test_post_maker_long_writes_chapters_and_thumbnail(make_ctx, settings):
    vid = planned(settings, "long", make_plan("long", chapters=8))
    chapter = ChapterNarration(sentences=make_narration(n_sentences=14).sentences)  # ~182 words ≈ 70 s
    llm = FakeLLM(ChapterNarration=[chapter] * 8)

    result = PostMakerAgent(make_ctx(llm=llm)).run()

    assert "1 written" in result.summary
    chapter_calls = [c for c in llm.calls if c[0] == "ChapterNarration"]
    assert (
        "Chapter 3" in chapter_calls[2][1][0]["content"]
        and "2. Chapter 2" in chapter_calls[2][1][0]["content"]
    )
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.scripted
        script = LongScript.model_validate(v.script)
        assert len(script.chapters) == 8
        kinds = [s.kind for s in script.flatten().segments]  # alternation holds across chapter borders
        assert all(a != b for a, b in itertools.pairwise(kinds))
        from PIL import Image

        assert Image.open(v.artifacts["thumbnail"]).size == (1280, 720)


def test_post_maker_community_and_failure_handling(make_ctx, settings):
    ok = planned(settings, "community", make_plan("community"))
    bad = planned(settings, "short", make_plan())
    # What qwen2.5 actually produced in the live test: video directions leaked into a text post.
    leaky = CommunityPost(
        text="[avatar] Which AI tool do you use? Camera move: zoom in. " * 4,
        poll_question="Pick one\n- A\n- B",
        poll_options=list("ABCDEF"),
    )
    good = CommunityPost(
        text="Which AI tool do you reach for first when a deadline is close? "
        "Tell me in the comments and vote below so I know what to cover next week.",
        poll_question="Pick one",
        poll_options=["A", "B"],
    )
    llm = FakeLLM(
        CommunityPost=[leaky, good],
        Narration=[make_narration(n_sentences=3)],
        ChapterNarration=[ChapterNarration(sentences=["Short."])] * 3,  # never long enough
    )
    result = PostMakerAgent(make_ctx(llm=llm)).run()
    assert not result.ok and "1 failed" in result.summary
    feedback = next(m for name, m in llm.calls[1:] if name == "CommunityPost")[-1]["content"]
    assert "video directions" in feedback and "6 poll options" in feedback and "one line" in feedback
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, ok).status == VideoStatus.scripted
        failed = ses.get(db.Video, bad)
        assert failed.status == VideoStatus.failed and "the narration is" in failed.error
    assert json.loads((settings.videos_path / f"{ok:05d}" / "script.json").read_text())["poll_options"] == [
        "A",
        "B",
    ]
