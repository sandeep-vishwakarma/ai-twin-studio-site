"""The studio runs on Indian Standard Time: days start at midnight IST."""

from datetime import UTC, datetime, timedelta

from src import db


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def test_ist_day_boundaries():
    morning = utc(2026, 12, 28, 3, 0)  # 08:30 IST on the 28th
    after_midnight = utc(2026, 12, 27, 20, 0)  # 01:30 IST on the 28th
    before_midnight = utc(2026, 12, 27, 18, 0)  # 23:30 IST on the 27th
    assert db.ist_date(morning) == db.ist_date(after_midnight) == "2026-12-28"
    assert db.ist_date(before_midnight) == "2026-12-27"
    assert db.quota_since(1, morning) == db.quota_since(1, after_midnight) == utc(2026, 12, 27, 18, 30)
    assert db.quota_since(7, morning) == utc(2026, 12, 21, 18, 30)
    assert db.ist_clock(morning) == "08:30 IST"
    assert db.ist(datetime(2026, 12, 28, 3, 0)).hour == 8  # naive values are UTC


def test_youtube_quota_reset_shown_in_ist():
    assert db.ist_clock(db.youtube_reset_at(utc(2026, 12, 28, 3, 0))) == "13:30 IST"  # US winter
    assert db.ist_clock(db.youtube_reset_at(utc(2026, 6, 28, 3, 0))) == "12:30 IST"  # US summer time


def test_daily_quota_counts_since_midnight_ist(settings):
    now = utc(2026, 12, 28, 3, 0)  # 08:30 IST
    with db.session(settings.db_path) as ses:
        for when in (utc(2026, 12, 27, 18, 0), utc(2026, 12, 27, 18, 45), utc(2026, 12, 28, 2, 0)):
            v = db.create_video(ses, None, "short")
            v.channel, v.created_at = "vigyan_rahasya", when  # 23:30 IST (yesterday), 00:15 and 07:30 IST
            ses.add(v)
        ses.commit()
        assert db.count_videos_since(ses, "short", db.quota_since(1, now), "vigyan_rahasya") == 2
        assert (
            db.count_videos_since(ses, "short", now - timedelta(days=1), "vigyan_rahasya") == 3
        )  # old rolling
