"""Hourly channel numbers to Telegram (`twin channel-report`, run every hour by launchd).

Per channel: subscribers and total views, with the change since the last report and since the start of
the day (IST). Reads each channel's own YouTube sign-in: 1 API unit per channel, skipped when the day's
quota is low (uploads come first). YouTube itself refreshes these public counts with some delay, so an
hour can show +0 even when views came in — they appear in a later report."""

import json

from src import channels, db
from src.portal import subscribers

LAST_KEY = "channel_report_last"  # {slug: {subscribers, views}} from the previous report
DAY_KEY = "channel_report_day"  # {"date": "YYYY-MM-DD", "counts": {slug: {...}}} — first report of the day


def _delta(now: int, before: int | None) -> str:
    if before is None:
        return ""
    d = now - before
    return f" ({'+' if d >= 0 else ''}{d:,})"


def format_report(rows: list[dict], when: str) -> str:
    """rows: [{name, subscribers, views, prev, day, error}] → the Telegram text."""
    lines = [f"📊 Channels — {when} IST", "(change: last hour · today)"]
    tot = {"subs": 0, "views": 0, "subs_h": 0, "views_h": 0, "subs_d": 0, "views_d": 0}
    for r in rows:
        if r.get("error"):
            lines.append(f"\n{r['name']}: ⚠️ {r['error']}")
            continue
        prev, day = r.get("prev") or {}, r.get("day") or {}
        subs, views = r["subscribers"], r["views"]
        lines.append(
            f"\n{r['name']}\n"
            f"  👥 {subs:,} subs{_delta(subs, prev.get('subscribers'))}{_delta(subs, day.get('subscribers'))}\n"
            f"  👁 {views:,} views{_delta(views, prev.get('views'))}{_delta(views, day.get('views'))}"
        )
        tot["subs"] += subs
        tot["views"] += views
        tot["subs_h"] += subs - prev.get("subscribers", subs)
        tot["views_h"] += views - prev.get("views", views)
        tot["subs_d"] += subs - day.get("subscribers", subs)
        tot["views_d"] += views - day.get("views", views)
    lines.append(
        f"\nTotal: 👥 {tot['subs']:,} ({tot['subs_h']:+,} · {tot['subs_d']:+,}) | "
        f"👁 {tot['views']:,} ({tot['views_h']:+,} · {tot['views_d']:+,})"
    )
    return "\n".join(lines)


def build(settings, counts=None, now=None) -> str:
    """Fetch fresh counts, compare with the last report and the day's first, remember them; return text."""
    counts = counts if counts is not None else subscribers.counts(settings, force=True)
    now = now or db.ist(db.utcnow())
    today = f"{now:%Y-%m-%d}"
    with db.session(settings.db_path) as ses:
        last = json.loads(db.kv_get(ses, LAST_KEY) or "{}")
        day = json.loads(db.kv_get(ses, DAY_KEY) or "{}")
        if day.get("date") != today:
            # the day's baseline: last night's final numbers, so "today" counts from midnight
            day = {"date": today, "counts": dict(last)}
        rows, fresh = [], {}
        for ch in channels.all_channels(settings):
            if not ch.enabled:
                continue
            c = counts.get(ch.slug) or {"error": "no data"}
            if c.get("error") and "subscribers" not in c:
                rows.append({"name": ch.name, "error": c["error"]})
                continue
            cur = {"subscribers": int(c.get("subscribers", 0)), "views": int(c.get("views", 0))}
            fresh[ch.slug] = cur
            day["counts"].setdefault(ch.slug, cur)
            rows.append({"name": ch.name, **cur, "prev": last.get(ch.slug), "day": day["counts"][ch.slug]})
        db.kv_set(ses, LAST_KEY, json.dumps({**last, **fresh}))
        db.kv_set(ses, DAY_KEY, json.dumps(day))
    return format_report(rows, f"{now:%d %b %H:%M}")


def send(settings) -> str:
    from src.services.telegram import Telegram

    text = build(settings)
    Telegram.from_settings(settings).send_text(text)
    return text
