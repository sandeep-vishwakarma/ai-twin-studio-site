"""Hourly channel numbers to Telegram: subscribers and views with last-hour and today's change."""

from datetime import datetime, timedelta

from src import channels
from src.channel_report import build


def only_two(settings):
    keep = {"aiguru-hi", "vyapar-pulse"}
    slugs = [c.slug for c in channels.all_channels(settings)]
    keep = set(slugs[:2]) if not keep <= set(slugs) else keep
    for slug in slugs:
        channels.update(settings, slug, {"enabled": slug in keep})
    return sorted(keep)


def test_report_shows_hourly_and_daily_change(settings):
    a, b = only_two(settings)
    t0 = datetime(2026, 12, 31, 9, 0)
    first = build(
        settings, {a: {"subscribers": 100, "views": 5000}, b: {"subscribers": 10, "views": 300}}, t0
    )
    assert "100 subs (+0)\n" in first  # no last hour to compare with yet; today starts here
    later = build(
        settings,
        {a: {"subscribers": 103, "views": 5250}, b: {"subscribers": 10, "views": 320}},
        t0 + timedelta(hours=1),
    )
    assert "103 subs (+3) (+3)" in later and "5,250 views (+250) (+250)" in later
    assert "Total: 👥 113 (+3 · +3) | 👁 5,570 (+270 · +270)" in later
    third = build(
        settings,
        {a: {"subscribers": 104, "views": 5300}, b: {"subscribers": 11, "views": 320}},
        t0 + timedelta(hours=2),
    )
    assert "104 subs (+1) (+4)" in third and "5,300 views (+50) (+300)" in third


def test_new_day_counts_from_last_nights_numbers(settings):
    a, b = only_two(settings)
    night = datetime(2026, 12, 31, 23, 0)
    build(settings, {a: {"subscribers": 100, "views": 5000}, b: {"subscribers": 1, "views": 1}}, night)
    morning = build(
        settings,
        {a: {"subscribers": 101, "views": 5100}, b: {"subscribers": 1, "views": 1}},
        night + timedelta(hours=2),
    )
    assert "101 subs (+1) (+1)" in morning and "5,100 views (+100) (+100)" in morning


def test_a_channel_without_numbers_is_reported_not_crashed(settings):
    a, b = only_two(settings)
    text = build(settings, {a: {"subscribers": 5, "views": 50}, b: {"error": "not signed in"}})
    assert "⚠️ not signed in" in text and "5 subs" in text
