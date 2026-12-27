"""The learning loop: outcomes → examples, lessons, topic boosts, training pairs, reject reasons."""

from src import db, learning
from src.agents.analytics import AnalyticsAgent
from src.agents.manager import Manager
from src.agents.post_maker import PostMakerAgent
from src.db import VideoStatus
from tests.factories import make_narration, make_plan, make_script
from tests.fakes import FakeLLM


def finished(settings, status, title, reason=None, views=None, fmt="short"):
    with db.session(settings.db_path) as ses:
        script = make_script().model_dump()
        script["title"] = title
        v = db.create_video(ses, None, fmt, make_plan(fmt).model_dump())
        db.set_video_status(ses, v.id, status, script=script)
        ses.get(db.Video, v.id).reject_reason = reason
        if status == VideoStatus.published:
            ses.add(
                db.Publication(
                    video_id=v.id,
                    platform="youtube",
                    external_id=f"yt{v.id}",
                    status="published",
                    published_at=db.utcnow(),
                    views=views,
                    likes=(views or 0) // 20,
                    comments=1,
                )
            )
        return v.id


def test_lessons_from_rejections_and_failures(settings):
    finished(settings, VideoStatus.rejected, "Gaming consoles", reason="off_topic")
    finished(settings, VideoStatus.rejected, "Dull list", reason="boring")
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short")
        db.set_video_status(ses, v.id, "failed", error="voice QA: segment 3 too many errors")
    ls = learning.lessons(settings)
    assert any("niche" in x for x in ls) and any("hook" in x for x in ls) and any("symbols" in x for x in ls)


def test_examples_rank_by_performance_and_topic_boost(settings):
    finished(settings, VideoStatus.published, "ChatGPT shortcuts for students", views=9000)
    finished(settings, VideoStatus.published, "Phone storage tips", views=100)
    finished(settings, VideoStatus.rejected, "Gaming console deals", reason="off_topic")
    ex = learning.examples(settings, "short", "main-en")
    assert ex[0].startswith("“ChatGPT shortcuts")
    assert learning.topic_boost(settings, "More ChatGPT shortcuts", "main-en") > 1
    assert learning.topic_boost(settings, "Best gaming console deals", "main-en") < 1
    assert learning.topic_boost(settings, "Something unrelated", "main-en") == 1
    assert learning.topic_boost(settings, "More ChatGPT shortcuts", "aiguru-hi") == 1  # per channel


def test_writer_gets_learned_block_and_records_training_pairs(make_ctx, settings):
    finished(settings, VideoStatus.published, "ChatGPT shortcuts", views=500)
    finished(settings, VideoStatus.rejected, "x", reason="boring")
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
    llm = FakeLLM(Narration=[make_narration()])
    PostMakerAgent(make_ctx(llm=llm)).run()
    prompt = next(m for name, m in llm.calls if name == "Narration")[0]["content"]
    assert "Scripts that worked well" in prompt and "Lessons from earlier videos" in prompt
    pairs = (settings.videos_path / f"{vid:05d}" / "training_pairs.jsonl").read_text().splitlines()
    assert any('"kind": "Narration"' in p for p in pairs)


def test_reject_reason_from_phone(make_ctx, settings):
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short").id
        db.set_video_status(ses, vid, VideoStatus.awaiting_approval)
    m = Manager(make_ctx())
    phone = m.ctx.overrides["notifier"]
    phone.pending_taps = [f"reject:{vid}"]
    m.read_decisions()
    assert "Why did you reject" in phone.texts[-1][0]
    phone.pending_taps = [f"why:{vid}:inaccurate"]
    m.read_decisions()
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, vid).reject_reason == "inaccurate"


def test_analytics_reads_stats_per_channel(make_ctx, settings):
    vid = finished(settings, VideoStatus.published, "t")

    class FakeYT:
        def videos(self):
            return self

        def list(self, part, id):
            self.ids = id
            return self

        def execute(self):
            return {
                "items": [
                    {
                        "id": self.ids,
                        "statistics": {"viewCount": "120", "likeCount": "9", "commentCount": "2"},
                    }
                ]
            }

    class Pub:
        yt = FakeYT()

    ctx = make_ctx()
    ctx.youtube_publisher_for = lambda code: Pub()
    assert AnalyticsAgent(ctx).run().produced == 1
    with db.session(settings.db_path) as ses:
        p = ses.exec(db.select(db.Publication).where(db.Publication.video_id == vid)).one()
        assert (p.views, p.likes, p.comments) == (120, 9, 2) and learning.performance(p) > 0
