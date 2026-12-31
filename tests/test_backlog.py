"""Finish what's in the production line before planning (or hunting topics for) more."""

from datetime import timedelta

from src import channels, db
from src.agents.planning import needed, room_for_new


def add(settings, status, fmt="short", channel="aiguru-hi", days_ago=3):
    with db.session(settings.db_path) as ses:
        ses.add(
            db.Video(
                format=fmt, plan={}, language="hi", channel=channel, status=status,
                created_at=db.utcnow() - timedelta(days=days_ago),
            )
        )  # fmt: skip
        ses.commit()


def only_aiguru(settings):
    for ch in channels.all_channels(settings):
        channels.update(settings, ch.slug, {"enabled": ch.slug == "aiguru-hi"})
    channels.update(settings, "aiguru-hi", {"shorts_per_day": 3, "long_per_week": 0, "community_per_week": 0})
    return channels.get(settings, "aiguru-hi")


def test_old_unfinished_videos_stop_new_planning(settings):
    ch = only_aiguru(settings)
    assert needed(settings, "short", ch) == 3 and room_for_new(settings)
    add(settings, db.VideoStatus.planned)  # from earlier days: not counted by "made today"
    add(settings, db.VideoStatus.approved)  # waiting for its upload slot
    assert needed(settings, "short", ch) == 1
    add(settings, db.VideoStatus.scripted)
    assert needed(settings, "short", ch) == 0 and not room_for_new(settings)


def test_finished_videos_free_the_line(settings):
    ch = only_aiguru(settings)
    for st in (db.VideoStatus.published, db.VideoStatus.failed, db.VideoStatus.rejected):
        add(settings, st)
    assert needed(settings, "short", ch) == 3  # done or dropped: none of these block planning
    add(settings, db.VideoStatus.published, days_ago=0)  # but today's quota still counts
    assert needed(settings, "short", ch) == 2


def test_identification_waits_while_every_line_is_full(make_ctx, settings, monkeypatch):
    from src.agents.manager import Manager

    only_aiguru(settings)
    for _ in range(3):
        add(settings, db.VideoStatus.planned)
    mgr = Manager(make_ctx())
    mgr.report = []
    assert mgr._room_for_new() is False and "line is full" in mgr.report[0]


def test_rotation_waits_only_for_videos_still_being_made(settings):
    from src.agents.planning import in_making

    add(settings, db.VideoStatus.verified, fmt="community")  # only waits for you to post it
    add(settings, db.VideoStatus.rendered)
    add(settings, db.VideoStatus.approved)
    assert in_making(settings) == 0
    add(settings, db.VideoStatus.voiced)
    add(settings, db.VideoStatus.verified)
    assert in_making(settings) == 2


def test_a_stuck_video_does_not_hold_up_the_other_channels(settings):
    """#173: its render was postponed cycle after cycle (stock-site rate limit) and nothing new got planned."""
    from src.agents.planning import STALLED_AFTER, in_making, stalled

    add(settings, db.VideoStatus.voiced)
    assert in_making(settings) == 1 and stalled(settings) == []
    from sqlmodel import select

    with db.session(settings.db_path) as ses:
        v = ses.exec(select(db.Video)).first()
        v.updated_at = db.utcnow() - STALLED_AFTER - timedelta(minutes=5)
        ses.add(v)
        ses.commit()
        vid = v.id
    assert in_making(settings) == 0 and stalled(settings) == [vid]
