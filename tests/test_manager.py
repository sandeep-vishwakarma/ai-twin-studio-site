import httpx

from src import db
from src.agents.manager import Manager
from src.agents.uploader import AI_DISCLOSURE, build_metadata
from src.db import VideoStatus
from src.planner.schema import CommunityPost, TopicCandidate, TopicCandidates
from src.services import youtube
from src.services.telegram import Telegram
from tests.factories import make_narration, make_plan
from tests.fakes import FakeLLM, FakeReader, yt_video


def test_synthetic_media_flag_is_hardcoded_on():
    assert youtube.CONTAINS_SYNTHETIC_MEDIA is True


def test_full_cycle_from_trend_to_youtube(make_ctx, settings, tmp_path):
    llm = FakeLLM(
        TopicCandidates=[
            TopicCandidates(
                topics=[
                    TopicCandidate(
                        title="Free AI tools",
                        angle="a",
                        why_trending="w",
                        format="short",
                        niche_fit=9,
                        source_ids=[1],
                    ),
                    TopicCandidate(
                        title="Poll: favourite AI",
                        angle="a",
                        why_trending="w",
                        format="community",
                        niche_fit=8,
                        source_ids=[1],
                    ),
                ]
            )
        ],
        ContentPlan=[make_plan("short"), make_plan("community")],
        Narration=[make_narration()],
        CommunityPost=[
            CommunityPost(
                text="Which AI tool saves you the most time each week? I keep switching between three "
                "and really want to hear what actually works for you in practice.",
                poll_question="",
                poll_options=[],
            )
        ],
    )
    ctx = make_ctx(llm=llm, youtube_reader=FakeReader(search=[yt_video("s1", "AI tools short")]))
    m = Manager(ctx)

    report = m.cycle()
    assert any(r.startswith("✅ identification") for r in report)
    phone, yt = ctx.overrides["notifier"], ctx.overrides["youtube_publisher"]
    assert "Community post" in phone.texts[0][0]  # community goes straight to approval
    assert any(r.startswith("✅ content_verify: 2 verified") for r in report)

    # Pretend Phase 3 rendered the short.
    with db.session(settings.db_path) as ses:
        short = db.videos_with_status(ses, VideoStatus.verified, "short")[0]
        final = tmp_path / "final.mp4"
        final.write_bytes(b"mp4")
        db.set_video_status(ses, short.id, VideoStatus.rendered, artifacts={"final_video": str(final)})
        community = db.videos_with_status(ses, VideoStatus.awaiting_approval, "community")[0]

    m.cycle()  # identification not due again; sends the short for approval
    assert phone.files[0][1] == final and yt.uploads == []  # nothing uploads without approval

    phone.pending_taps = [f"approve:{short.id}", f"posted:{community.id}"]
    m.cycle()
    assert len(yt.uploads) == 1
    up = yt.uploads[0]
    assert up["title"].endswith("#Shorts") and AI_DISCLOSURE not in up["description"]  # off by default
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, short.id).status == VideoStatus.published
        assert ses.get(db.Video, community.id).status == VideoStatus.published
        assert ses.get(db.Video, short.id).artifacts["youtube_url"] == "https://youtu.be/yt1"
        runs = ses.exec(db.select(db.AgentRun)).all()
        assert sum(r.agent == "identification" for r in runs) == 1


def test_agent_crash_is_contained(make_ctx, settings):
    class Boom:
        def most_popular(self, *a):
            raise RuntimeError("quota exceeded")

    m = Manager(make_ctx(youtube_reader=Boom()))
    report = m.cycle()
    assert any("identification: crashed: RuntimeError: quota exceeded" in r for r in report)
    assert any(r.startswith("✅ planning") for r in report)  # the rest of the cycle still ran
    assert any("quota exceeded" in t[0] for t in m.ctx.overrides["notifier"].texts)  # digest may come after


def test_decisions_only_apply_to_waiting_items(make_ctx, settings):
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short").id
    assert "not waiting" in Manager(make_ctx()).apply_decision("approve", vid)


def test_long_video_metadata_has_chapters():
    v = db.Video(
        format="long",
        script={"title": "T", "description": "D", "hashtags": ["ai tools"]},
        artifacts={"chapters": [[0.0, "Intro"], [65.2, "Step one"], [3700, "Wrap"]]},
    )
    title, desc, tags = build_metadata(v)
    assert tags == ["ai tools"]
    assert title == "T" and "0:00 Intro\n1:05 Step one\n1:01:40 Wrap" in desc and "#aitools" in desc


def test_telegram_only_trusts_configured_chat():
    def handler(req):
        return httpx.Response(
            200,
            json={
                "ok": True,
                "result": [
                    {
                        "update_id": 5,
                        "callback_query": {"id": "a", "data": "approve:1", "message": {"chat": {"id": 42}}},
                    },
                    {
                        "update_id": 6,
                        "callback_query": {"id": "b", "data": "approve:2", "message": {"chat": {"id": 99}}},
                    },
                ],
            },
        )

    tg = Telegram("t", "42", httpx.Client(base_url="https://x/", transport=httpx.MockTransport(handler)))
    taps, offset = tg.taps(0)
    assert taps == [("a", "approve:1")] and offset == 7


def test_telegram_upload_retries_after_broken_pipe(tmp_path):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.WriteError("Broken pipe", request=req)
        assert req.headers.get("connection") == "close"
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})

    video = tmp_path / "v.mp4"
    video.write_bytes(b"x" * 1000)
    tg = Telegram("t", "42", httpx.Client(base_url="https://x/", transport=httpx.MockTransport(handler)))
    assert tg.send_file("video", video, "caption") == 7 and calls["n"] == 2


def test_cycle_gives_the_ai_brain_back_at_the_end(make_ctx, monkeypatch):
    m = Manager(make_ctx())
    monkeypatch.setattr(m, "_cycle", lambda: ["done"])
    llm = m.ctx.llm
    before = llm.unloaded
    assert m.cycle() == ["done"]
    assert llm.unloaded == before + 1


def test_cycle_goes_on_while_the_minute_pass_is_uploading(make_ctx):
    """Live case: a long upload pass held the publish lock and the cycle crashed with CycleBusy."""
    from src.agents.manager import CycleBusy

    m = Manager(make_ctx())
    calls = []
    m.run_agent = lambda name, *a, **k: calls.append(name)
    m.ensure_ollama = lambda: None

    def busy(wait_s=0):
        raise CycleBusy("another publish run is already in progress")

    m._publish_steps = busy
    m._cycle()
    assert "post_maker" in calls and "uploader" not in calls
    assert any("production continues" in line for line in m.report)
