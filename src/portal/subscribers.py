"""Subscriber counts and lists for your channels, read with each channel's own YouTube sign-in.

Counts are cached for 3 hours and lists for 1 hour (in the kv table), so the portal's 5-second refresh never
spends YouTube quota. YouTube only lists subscribers who keep their subscriptions public; the rest are counted
but can't be named — by anyone, including the channel owner."""

import json
import logging
import threading
from datetime import datetime, timedelta

from src import channels, db

log = logging.getLogger(__name__)

COUNT_TTL = timedelta(hours=3)
LIST_TTL = timedelta(hours=1)
_lock = threading.Lock()


def _publisher(s, ch):
    from src.services.youtube import YouTubePublisher

    return YouTubePublisher.from_channel(s, ch)


def _cached(ses, key: str, ttl: timedelta, force: bool = False) -> dict | None:
    raw = db.kv_get(ses, key)
    if not raw:
        return None
    data = json.loads(raw)
    fresh = db.utcnow() - datetime.fromisoformat(data["fetched_at"]) < ttl
    return data if fresh and not force else {**data, "stale": True}


def counts(s, force: bool = False, publisher=_publisher) -> dict[str, dict]:
    """{slug: {subscribers, hidden, views, videos, fetched_at} | {error}} for every signed-in channel."""
    out: dict[str, dict] = {}
    with _lock, db.session(s.db_path) as ses:
        for ch in channels.all_channels(s):
            key = f"yt_subs:{ch.slug}"
            data = _cached(ses, key, COUNT_TTL, force)
            if data and not data.get("stale"):
                out[ch.slug] = data
                continue
            if not channels.token_path(s, ch).exists():
                out[ch.slug] = {"error": "not signed in"}
                continue
            if db.quota_left(ses, s) < 50:  # keep the units for uploads
                out[ch.slug] = data or {"error": "YouTube quota low — counts refresh after the reset"}
                continue
            try:
                st = publisher(s, ch).stats()
                db.quota_spend(ses, 1)
                data = {**st, "fetched_at": db.utcnow().isoformat()}
                db.kv_set(ses, key, json.dumps(data))
            except Exception as e:
                log.warning("subscriber count for %s: %s", ch.slug, e)
                data = {**(data or {}), "error": str(e)[:200]}
            out[ch.slug] = data
    return out


def subscriber_list(s, slug: str, force: bool = False, publisher=_publisher) -> dict:
    ch = channels.get(s, slug)
    with db.session(s.db_path) as ses:
        key = f"yt_sub_list:{slug}"
        data = _cached(ses, key, LIST_TTL, force)
        if data and not data.get("stale"):
            return data
        if not channels.token_path(s, ch).exists():
            return {"error": f"{ch.name} isn't signed in to YouTube", "people": []}
        if db.quota_left(ses, s) < 50:
            return data or {"error": "YouTube quota low — try after the reset", "people": []}
        try:
            people, public, calls = publisher(s, ch).subscriber_list()
        except Exception as e:
            log.warning("subscriber list for %s: %s", slug, e)
            return {**(data or {"people": []}), "error": str(e)[:200]}
        db.quota_spend(ses, calls)
        data = {"people": people, "public": public, "fetched_at": db.utcnow().isoformat()}
        db.kv_set(ses, key, json.dumps(data))
        return data
