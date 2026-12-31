"""Phase 1 safety: veto-window auto-publish, kill switch, duplicate guard, auto-pause, scheduler,
maintenance."""

import contextlib
from datetime import timedelta
from unittest.mock import MagicMock

from src import channels, db, scheduler
from src.agents.content_verify import ContentVerifyAgent
from src.agents.guardian import GuardianAgent
from src.agents.maintenance import MaintenanceAgent
from src.agents.manager import Manager
from src.agents.uploader import UploaderAgent
from src.db import VideoStatus
from src.safety import similarity
from tests.factories import make_plan, make_script


def _rendered(settings, tmp_path, channel="main-en", fmt="short"):
    final = tmp_path / f"final_{channel}.mp4"
    final.write_bytes(b"x")
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, fmt, make_plan().model_dump(), "en", channel)
        db.set_video_status(
            ses,
            v.id,
            VideoStatus.rendered,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final)},
        )
        return v.id


def _status(settings, vid):
    with db.session(settings.db_path) as ses:
        return ses.get(db.Video, vid).status


def test_veto_window_publishes_after_the_window_unless_rejected(make_ctx, settings, tmp_path):
    channels.update(settings, "main-en", {"publish_mode": "veto_window", "veto_minutes": 60})
    ctx = make_ctx()
    m = Manager(ctx)
    keep, drop = _rendered(settings, tmp_path), _rendered(settings, tmp_path)
    m.report = []
    assert m.request_approvals() == 2
    caption = ctx.overrides["notifier"].files[0][2]
    assert "Publishes automatically at" in caption and "IST" in caption
    assert m.auto_approve_due() == 0  # window still open
    m.apply_decision("reject", drop)
    with db.session(settings.db_path) as ses:  # an hour later
        v = ses.get(db.Video, keep)
        v.artifacts = {**v.artifacts, "auto_publish_at": (db.utcnow() - timedelta(minutes=1)).isoformat()}
        ses.add(v)
    assert m.auto_approve_due() == 1
    assert _status(settings, keep) == VideoStatus.approved and _status(settings, drop) == VideoStatus.rejected
    with db.session(settings.db_path) as ses:
        last = ses.exec(
            db.select(db.VideoEvent).where(db.VideoEvent.video_id == keep).order_by(db.VideoEvent.id.desc())
        ).first()
        assert last.actor == "autopilot (veto window passed)"


def test_manual_channels_and_community_posts_always_wait_for_you(make_ctx, settings, tmp_path):
    channels.update(settings, "main-en", {"publish_mode": "manual"})
    m = Manager(make_ctx())
    vid = _rendered(settings, tmp_path)
    m.report = []
    m.request_approvals()
    with db.session(settings.db_path) as ses:
        assert "auto_publish_at" not in ses.get(db.Video, vid).artifacts
        community = db.create_video(ses, None, "community", make_plan("community").model_dump())
    assert m._auto_publish_at(community) is None


def test_auto_publish_spaces_uploads_and_respects_pause(make_ctx, settings, tmp_path):
    channels.update(settings, "main-en", {"publish_mode": "auto", "min_upload_gap_hours": 3})
    m = Manager(make_ctx())
    m.report = []
    first, second = _rendered(settings, tmp_path), _rendered(settings, tmp_path)
    m.request_approvals()
    assert m.auto_approve_due() == 1  # the second waits: one upload per 3 h per channel
    assert {_status(settings, first), _status(settings, second)} == {
        VideoStatus.approved,
        VideoStatus.awaiting_approval,
    }
    channels.update(settings, "main-en", {"paused_reason": "testing"})
    result = UploaderAgent(m.ctx).run()
    assert "paused" in " ".join(result.notes) and not m.ctx.overrides["youtube_publisher"].uploads


def test_telegram_commands_pause_and_resume_channels(make_ctx, settings):
    ctx = make_ctx()
    phone = ctx.overrides["notifier"]
    phone.pending_taps = ["cmd:/pause main-en", "cmd:/channels"]
    m = Manager(ctx)
    m.report = []
    m.read_decisions()
    assert channels.get(settings, "main-en").paused_reason == "paused from Telegram"
    assert "Channels (priority order)" in phone.texts[-1][0]
    assert m.command("/resume daily story latest story daily stories").startswith("▶")
    assert channels.get(settings, "main-en").paused_reason == ""
    m.command("/stop")
    assert not channels.active(settings)
    m.command("/start")
    assert "No channel" in m.command("/pause nope")


def test_near_copy_is_rewritten_once_then_blocked(make_ctx, settings):
    script = make_script().model_dump()
    with db.session(settings.db_path) as ses:
        original = db.create_video(ses, None, "short", make_plan().model_dump(), "hi", "aiguru-hi").id
        db.set_video_status(ses, original, VideoStatus.published, script=script)
        copy = db.create_video(ses, None, "short", make_plan().model_dump(), "en", "main-en").id
        db.set_video_status(ses, copy, VideoStatus.scripted, script=script)
    agent = ContentVerifyAgent(make_ctx())
    result = agent.run()
    assert _status(settings, copy) == VideoStatus.planned and "new angle" in result.notes[0]
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, copy).artifacts["rewrite_for_similarity"] == original
        db.set_video_status(ses, copy, VideoStatus.scripted, script=script)  # the rewrite came out the same
    agent.run()
    assert _status(settings, copy) == VideoStatus.blocked


def test_similarity_scores_rewrites_high_and_different_scripts_low():
    a = "open your phone settings and tap battery to see which apps drain power in the background every day"
    b = "open your phone settings and tap battery to see which apps drain power in the background each day"
    c = "two factor authentication protects your email and bank account from hackers in just two minutes"
    assert similarity.jaccard(similarity.shingles(a), similarity.shingles(b)) > similarity.SIMILAR
    assert similarity.jaccard(similarity.shingles(a), similarity.shingles(c)) == 0


def test_guardian_pauses_on_repeated_blocks_and_removed_uploads(make_ctx, settings):
    ctx = make_ctx()
    with db.session(settings.db_path) as ses:
        for _ in range(3):
            v = db.create_video(ses, None, "short", make_plan().model_dump(), "en", "main-en")
            db.set_video_status(ses, v.id, VideoStatus.blocked, error="rule: x")
    result = GuardianAgent(ctx).run()
    assert channels.get(settings, "main-en").paused_reason.startswith("3 items blocked")
    assert "PAUSED" in result.notes[0]

    channels.update(settings, "aiguru-hi", {"enabled": True})
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", make_plan().model_dump(), "hi", "aiguru-hi")
        db.set_video_status(ses, v.id, VideoStatus.published)
        ses.add(
            db.Publication(
                video_id=v.id,
                platform="youtube",
                external_id="gone1",
                status="published",
                published_at=db.utcnow(),
            )
        )
        db.kv_set(ses, "guardian_yt_check", "")
    yt = MagicMock()
    yt.videos().list().execute.return_value = {"items": []}  # YouTube no longer has it
    pub = MagicMock()
    pub.yt = yt
    ctx.overrides["youtube_publisher:aiguru-hi"] = pub
    GuardianAgent(ctx).run()
    assert "removed from YouTube" in channels.get(settings, "aiguru-hi").paused_reason


def test_scheduler_fills_guaranteed_shorts_in_priority_order_then_extras(settings):
    channels.update(
        settings,
        "aiguru-hi",
        {
            "enabled": True,
            "min_shorts_per_day": 1,
            "shorts_per_day": 3,
            "long_per_week": 0,
            "community_per_week": 0,
        },
    )
    channels.update(
        settings,
        "main-en",
        {"min_shorts_per_day": 1, "shorts_per_day": 3, "long_per_week": 0, "community_per_week": 0},
    )
    channels.reorder(settings, ["main-en", "aiguru-hi"])
    short = scheduler.item_cost_minutes(settings)["short"]
    settings.daily_compute_hours = (short * 3.5) / 60  # room for 3 Shorts
    sched = scheduler.build(settings)
    # both get their guaranteed one; the single extra goes to the top-ranked channel
    assert sched.plan == {"main-en": {"short": 2}, "aiguru-hi": {"short": 1}}
    settings.daily_compute_hours = (short * 1.5) / 60  # room for 1
    sched = scheduler.build(settings)
    assert sched.plan == {"main-en": {"short": 1}} and sched.skipped[0][0] == "Daily News World"
    channels.update(settings, "aiguru-hi", {"boost_until": (db.utcnow() + timedelta(days=1)).isoformat()})
    assert scheduler.build(settings).plan == {"aiguru-hi": {"short": 1}}  # boosted: treated as rank 0


def test_maintenance_cleans_published_work_files_and_backs_up(make_ctx, settings):
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", make_plan().model_dump())
        db.set_video_status(ses, v.id, VideoStatus.published)
    folder = settings.videos_path / f"{v.id:05d}"
    (folder / "segments").mkdir(parents=True)
    (folder / "segments" / "seg_01.wav").write_bytes(b"0" * 1000)
    (folder / "final.mp4").write_bytes(b"0" * 500)
    (folder / "script.json").write_text("{}")
    agent = MaintenanceAgent(make_ctx())
    assert agent.clean_up() == 0  # just published: kept for 3 days
    assert agent.clean_up(now=db.utcnow() + timedelta(days=4)) == 1000
    assert (folder / "final.mp4").exists() and (folder / "script.json").exists()
    assert agent.clean_up(now=db.utcnow() + timedelta(days=31)) == 500
    assert (folder / "script.json").exists()
    backup = agent.backup()
    assert backup.exists() and backup.stat().st_size > 0


def test_paused_channel_items_are_not_written_voiced_or_rendered(make_ctx, settings):
    from src.agents.post_maker import PostMakerAgent

    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", make_plan().model_dump(), "en", "main-en")
        db.set_video_status(ses, v.id, VideoStatus.voiced, script=make_script().model_dump())
    channels.update(settings, "main-en", {"paused_reason": "testing"})
    PostMakerAgent(make_ctx()).run()
    assert _status(settings, v.id) == VideoStatus.voiced  # untouched while paused


def test_uploads_wait_when_the_api_quota_is_used_up(make_ctx, settings, tmp_path):
    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
        db.quota_spend(ses, settings.youtube_daily_uploads, "upload")  # today's upload bucket is used up
    ctx = make_ctx()
    result = UploaderAgent(ctx).run()
    assert not ctx.overrides["youtube_publisher"].uploads and _status(settings, vid) == VideoStatus.approved
    assert "quota for today is used up" in " ".join(result.notes)


def test_youtube_quota_errors_postpone_instead_of_failing(make_ctx, settings, tmp_path):
    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
    ctx = make_ctx()

    def refuse(*a, **k):
        raise RuntimeError(
            '<HttpError 403 "The request cannot be completed because you have exceeded your quota." reason: quotaExceeded>'
        )

    ctx.overrides["youtube_publisher"].upload = refuse
    result = UploaderAgent(ctx).run()
    assert _status(settings, vid) == VideoStatus.approved and "refused more uploads" in " ".join(result.notes)
    with db.session(settings.db_path) as ses:  # the upload bucket counts as full; other calls still allowed
        assert db.quota_left(ses, settings, "upload") == 0 and db.quota_left(ses, settings, "units") > 0


UPLOAD_LIMIT = (
    '<HttpError 400 when requesting None returned "The user has exceeded the number of videos they may '
    "upload.\". Details: \"[{'reason': 'uploadLimitExceeded'}]\">"
)


def test_a_channels_upload_limit_only_holds_that_channel(make_ctx, settings, tmp_path):
    from src.agents.uploader import channel_upload_block

    channels.update(settings, "aiguru-hi", {"enabled": True})
    channels.reorder(settings, ["aiguru-hi", "main-en"])
    first = _rendered(settings, tmp_path, "aiguru-hi")
    second = _rendered(settings, tmp_path, "aiguru-hi")
    other = _rendered(settings, tmp_path, "main-en")
    with db.session(settings.db_path) as ses:
        for vid in (first, second, other):
            db.set_video_status(ses, vid, VideoStatus.approved)
    ctx = make_ctx()
    pub = ctx.overrides["youtube_publisher"]
    real_upload, calls = pub.upload, []

    def upload(path, **k):
        calls.append(path)
        if len(calls) == 1:  # the Hindi channel hit YouTube's per-channel limit
            raise RuntimeError(UPLOAD_LIMIT)
        return real_upload(path, **k)

    pub.upload = upload
    result = UploaderAgent(ctx).run()
    notes = " ".join(result.notes)
    assert _status(settings, first) == _status(settings, second) == VideoStatus.approved
    assert _status(settings, other) == VideoStatus.published  # the other channel kept uploading
    assert len(calls) == 2  # the held channel's second video wasn't even tried
    assert "upload limit for this channel" in notes and f"#{first}, #{second}" in notes
    assert "other channels keep uploading" in notes
    with db.session(settings.db_path) as ses:  # the API quota is not marked used up
        assert db.quota_left(ses, settings, "upload") == settings.youtube_daily_uploads - 1
    block = channel_upload_block(settings, "aiguru-hi")
    assert block and "exceeded the number of videos" in block["reason"]
    later = db.utcnow() + timedelta(hours=settings.youtube_upload_limit_retry_hours, minutes=1)
    assert channel_upload_block(settings, "aiguru-hi", now=later) is None  # tries again after the pause


def test_a_held_channel_uploads_again_after_the_pause(make_ctx, settings, tmp_path):
    from src.agents.uploader import block_channel_uploads

    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
    block_channel_uploads(settings, "main-en", "limit", now=db.utcnow() - timedelta(hours=10))
    UploaderAgent(make_ctx()).run()
    assert _status(settings, vid) == VideoStatus.published


def test_rate_limits_wait_for_the_next_run_without_using_up_the_day(make_ctx, settings, tmp_path):
    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
    ctx = make_ctx()

    def slow_down(*a, **k):
        raise RuntimeError("<HttpError 403 reason: rateLimitExceeded>")

    ctx.overrides["youtube_publisher"].upload = slow_down
    result = UploaderAgent(ctx).run()
    assert _status(settings, vid) == VideoStatus.approved and "next run" in " ".join(result.notes)
    with db.session(settings.db_path) as ses:
        assert db.quota_left(ses, settings, "upload") == settings.youtube_daily_uploads


def test_a_backlog_uploads_in_channel_priority_order(make_ctx, settings, tmp_path):
    channels.update(settings, "aiguru-hi", {"enabled": True})
    channels.reorder(settings, ["aiguru-hi", "main-en"])  # the Hindi channel is your top priority
    older = _rendered(settings, tmp_path, "main-en")  # made first, lower priority
    newer = _rendered(settings, tmp_path, "aiguru-hi")
    with db.session(settings.db_path) as ses:
        for vid in (older, newer):
            db.set_video_status(ses, vid, VideoStatus.approved)
        # room for exactly one upload today
        db.quota_spend(ses, settings.youtube_daily_uploads - 1, "upload")
    UploaderAgent(make_ctx()).run()
    assert _status(settings, newer) == VideoStatus.published  # top channel first, despite being newer
    assert _status(settings, older) == VideoStatus.approved  # waits for the reset


def test_running_out_of_upload_quota_never_stops_production(settings):
    channels.update(
        settings,
        "main-en",
        {"min_shorts_per_day": 3, "shorts_per_day": 3, "long_per_week": 0, "community_per_week": 0},
    )
    settings.youtube_daily_uploads = 2  # room for 2 uploads
    sched = scheduler.build(settings)
    assert sched.upload_slots == 2 and sched.plan == {"main-en": {"short": 3}}  # all 3 made; 1 waits


def test_maintenance_deletes_third_party_youtube_data_after_30_days(make_ctx, settings):
    old = db.utcnow() - timedelta(days=31)
    with db.session(settings.db_path) as ses:
        ses.add(db.TrendItem(yt_id="old", title="t", published_at=old, updated_at=old))
        ses.add(db.TrendItem(yt_id="new", title="t", published_at=db.utcnow()))
        ses.add(
            db.TrendingReel(yt_id="r_old", channel="main-en", title="t", published_at=old, updated_at=old)
        )
    assert MaintenanceAgent(make_ctx()).purge_third_party() == 2
    with db.session(settings.db_path) as ses:
        assert [t.yt_id for t in ses.exec(db.select(db.TrendItem))] == ["new"]


def test_optional_backlog_limit_counts_the_queue_not_published_videos(settings, tmp_path):
    channels.update(
        settings,
        "main-en",
        {"min_shorts_per_day": 2, "shorts_per_day": 2, "long_per_week": 0, "community_per_week": 0},
    )
    settings.upload_backlog_limit = 2
    with db.session(settings.db_path) as ses:  # yesterday's two uploads are done: they don't block today
        for _ in range(2):
            v = db.create_video(ses, None, "short", make_plan().model_dump(), "hi", "aiguru-hi")
            db.set_video_status(ses, v.id, VideoStatus.published)
    assert scheduler.build(settings).plan == {"main-en": {"short": 2}}
    with db.session(settings.db_path) as ses:  # one waiting in the queue: only one more is started
        v = db.create_video(ses, None, "short", make_plan().model_dump(), "hi", "aiguru-hi")
        db.set_video_status(ses, v.id, VideoStatus.rendered)
    assert scheduler.build(settings).plan == {"main-en": {"short": 1}}


def test_a_late_render_cannot_revive_a_video_you_skipped():
    from src.db import StatusLocked, may_change

    assert not may_change(VideoStatus.published, "you (phone)")  # published is final for everyone
    assert not may_change(VideoStatus.rejected, "post_maker")
    assert may_change(VideoStatus.rejected, "you (portal)")  # your Retry still works
    assert may_change(VideoStatus.voiced, "post_maker")
    assert issubclass(StatusLocked, RuntimeError)


def test_rejected_video_stays_rejected_when_the_agent_finishes(settings):
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", make_plan().model_dump())
        db.set_video_status(ses, v.id, VideoStatus.voiced)
        with db.acting_as("you (portal)"):
            db.set_video_status(ses, v.id, VideoStatus.rejected)
    with (
        db.session(settings.db_path) as ses,
        db.acting_as("post_maker"),
        contextlib.suppress(db.StatusLocked),
    ):
        db.set_video_status(ses, v.id, VideoStatus.rendered)
    assert _status(settings, v.id) == VideoStatus.rejected


def test_uploader_never_uploads_a_second_copy(make_ctx, settings, tmp_path):
    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
        ses.add(
            db.Publication(
                video_id=vid,
                platform="youtube",
                external_id="X1",
                url="https://youtu.be/X1",
                status="published",
            )
        )
    ctx = make_ctx()
    result = UploaderAgent(ctx).run()
    assert not ctx.overrides["youtube_publisher"].uploads
    assert _status(settings, vid) == VideoStatus.published and "already on YouTube" in " ".join(result.notes)


def test_queued_replacement_uploads_first_and_hides_the_old_copy(make_ctx, settings, tmp_path):
    from unittest.mock import MagicMock

    from src.agents.uploader import pending_replacements, queue_replacement

    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.published)
        ses.add(
            db.Publication(
                video_id=vid,
                platform="youtube",
                external_id="OLD1",
                url="https://youtu.be/OLD1",
                status="published",
            )
        )
    queue_replacement(settings, vid, "OLD1")
    ctx = make_ctx()
    pub = ctx.overrides["youtube_publisher"]
    pub.yt = MagicMock()
    pub.yt.videos().list().execute.return_value = {
        "items": [{"status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}]
    }
    result = UploaderAgent(ctx).run()
    assert len(pub.uploads) == 1 and not pending_replacements(settings)
    body = pub.yt.videos().update.call_args.kwargs["body"]
    assert body == {"id": "OLD1", "status": {"selfDeclaredMadeForKids": False, "privacyStatus": "private"}}
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, vid).artifacts["youtube_url"] == "https://youtu.be/yt1"
    assert "replaced" in " ".join(result.notes)


def test_uploads_use_their_own_quota_bucket(make_ctx, settings, tmp_path):
    """Google's 2026 rules: videos.insert costs 1 from a 100/day bucket, not 1,600 of the 10,000 units."""
    vids = [_rendered(settings, tmp_path) for _ in range(6)]
    with db.session(settings.db_path) as ses:
        for vid in vids:
            db.set_video_status(ses, vid, VideoStatus.approved)
        db.quota_spend(ses, 9_000)  # a busy research day in the general pool doesn't block uploads
    channels.update(settings, "main-en", {"min_upload_gap_hours": 0})
    settings.uploads_per_run = 10
    UploaderAgent(make_ctx()).run()
    assert all(_status(settings, v) == VideoStatus.published for v in vids)
    with db.session(settings.db_path) as ses:
        # each upload's own channel comment costs 50 units from the general pool
        assert db.quota_used(ses, "upload") == 6 and db.quota_used(ses) == 9_000 + 6 * 50


def test_a_big_backlog_uploads_a_few_per_pass(make_ctx, settings, tmp_path):
    """Live case: 59 approved videos in one pass held the publish lock and the production cycle crashed."""
    settings.uploads_per_run = 2
    channels.update(settings, "main-en", {"min_upload_gap_hours": 0})
    vids = [_rendered(settings, tmp_path) for _ in range(3)]
    with db.session(settings.db_path) as ses:
        for vid in vids:
            db.set_video_status(ses, vid, VideoStatus.approved)
    result = UploaderAgent(make_ctx()).run()
    assert [_status(settings, v) for v in vids].count(VideoStatus.published) == 2
    assert "continue on the next pass" in " ".join(result.notes)


def test_uploads_on_one_channel_are_spaced_out(make_ctx, settings, tmp_path):
    """Live case: 10 Shorts of one channel went out within 15 minutes and competed with each other."""
    vids = [_rendered(settings, tmp_path) for _ in range(3)]
    with db.session(settings.db_path) as ses:
        for vid in vids:
            db.set_video_status(ses, vid, VideoStatus.approved)
    result = UploaderAgent(make_ctx()).run()
    assert [_status(settings, v) for v in vids].count(VideoStatus.published) == 1
    assert "spaced out" in " ".join(result.notes)


def test_nothing_uploads_outside_the_upload_hours(make_ctx, settings, tmp_path):
    from datetime import datetime

    from src.agents.uploader import in_upload_hours

    settings.upload_hours_ist = "7-23"
    assert not in_upload_hours(settings, datetime(2026, 12, 30, 20, 0))  # 01:30 IST
    assert in_upload_hours(settings, datetime(2026, 12, 30, 6, 0))  # 11:30 IST
    settings.upload_hours_ist = "5-5"  # never
    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
    result = UploaderAgent(make_ctx()).run()
    assert _status(settings, vid) == VideoStatus.approved
    assert "upload hours" in " ".join(result.notes)


def test_uploads_link_the_full_video_subscribe_and_series_and_the_channel_comments(
    make_ctx, settings, tmp_path
):
    from tests.fakes import FakePublisher

    channels.update(settings, "main-en", {"min_upload_gap_hours": 0, "series_name": "AI in a minute"})
    long_id = _rendered(settings, tmp_path, fmt="long")
    with db.session(settings.db_path) as ses:
        db.kv_set(ses, "yt_subs:main-en", '{"id": "UC123", "subscribers": 3}')
        ses.add(
            db.Publication(
                video_id=long_id, platform="youtube", status="published",
                url="https://youtu.be/LONG1", published_at=db.utcnow() - timedelta(days=1),
            )
        )  # fmt: skip
        db.set_video_status(ses, long_id, VideoStatus.published)
    shorts = [_rendered(settings, tmp_path) for _ in range(2)]
    with db.session(settings.db_path) as ses:
        for vid in shorts:
            db.set_video_status(ses, vid, VideoStatus.approved)
    pub = FakePublisher()
    UploaderAgent(make_ctx(youtube_publisher=pub)).run()
    first = pub.uploads[0]["description"]
    assert "Watch the full video: https://youtu.be/LONG1" in first
    assert "https://www.youtube.com/channel/UC123?sub_confirmation=1" in first
    assert "AI in a minute — part 2" in first and "AI in a minute — part 3" in pub.uploads[1]["description"]
    assert pub.playlists == [{"title": "AI in a minute", "privacy": settings.youtube_privacy}]  # made once
    assert pub.playlist_items == [("PL1", "yt1"), ("PL1", "yt2")]
    assert channels.get(settings, "main-en").series_playlist_id == "PL1"
    assert [c[0] for c in pub.comments] == ["yt1", "yt2"]
    assert "https://youtu.be/LONG1" in pub.comments[0][1] and "sub_confirmation=1" in pub.comments[0][1]


def test_a_failed_comment_never_fails_the_upload(make_ctx, settings, tmp_path):
    from tests.fakes import FakePublisher

    class NoComments(FakePublisher):
        def comment(self, video_id, text):
            raise RuntimeError("commentsDisabled")

    vid = _rendered(settings, tmp_path)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.approved)
    result = UploaderAgent(make_ctx(youtube_publisher=NoComments())).run()
    assert _status(settings, vid) == VideoStatus.published
    assert "comment not posted" in " ".join(result.notes)


def test_the_channels_own_cta_goes_into_the_script_brief():
    from types import SimpleNamespace

    from src.agents.post_maker import PostMakerAgent

    agent = PostMakerAgent.__new__(PostMakerAgent)
    plan = make_plan()
    agent.channel = SimpleNamespace(cta="", series_name="")
    assert agent._cta(plan) == plan.call_to_action
    agent.channel = SimpleNamespace(cta="Subscribe to Auto Junction", series_name="कार की असली बात")
    assert "Subscribe to Auto Junction" in agent._cta(plan) and "कार की असली बात" in agent._cta(plan)
