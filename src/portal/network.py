"""The network at a glance: one call for the portal's overview and each channel page."""

from collections import Counter, defaultdict
from datetime import timedelta

from sqlmodel import col, select

from src import channels, db, scheduler
from src.agents.uploader import channel_upload_block
from src.config import Settings
from src.db import VideoStatus

IN_PRODUCTION = (
    VideoStatus.planned, VideoStatus.scripted, VideoStatus.verified,
    VideoStatus.voiced, VideoStatus.rendered, VideoStatus.approved,
)  # fmt: skip


def _iso(dt):
    return dt.isoformat() if dt else None


def overview(s: Settings) -> dict:
    now = db.utcnow()
    day, week = db.quota_since(1, now), db.quota_since(7, now)  # today / last 7 days, IST
    chans = channels.all_channels(s)
    with db.session(s.db_path) as ses:
        videos = list(ses.exec(select(db.Video).where(db.Video.updated_at >= now - timedelta(days=60))))
        pubs = list(ses.exec(select(db.Publication).where(db.Publication.platform == "youtube")))
        quota = db.quota_used(ses)
        uploads_used = db.quota_used(ses, "upload")
        searches_used = db.quota_used(ses, "search")
        ideas = Counter(
            slug for slug in ses.exec(select(db.Topic.channel).where(db.Topic.status == db.TopicStatus.idea))
        )
        reels = Counter(
            slug
            for slug in ses.exec(select(db.TrendingReel.channel).where(db.TrendingReel.first_seen_at >= day))
        )
    video_channel = {v.id: v.channel for v in videos}
    by_channel: dict[str, dict] = defaultdict(lambda: {"status": Counter(), "made_24h": 0, "waiting": []})
    for v in videos:
        row = by_channel[v.channel]
        row["status"][v.status.value] += 1
        if v.created_at.replace(tzinfo=now.tzinfo) >= day and v.status not in (
            VideoStatus.failed,
            VideoStatus.rejected,
        ):
            row["made_24h"] += 1
        if v.status == VideoStatus.awaiting_approval:
            row["waiting"].append(v.artifacts.get("auto_publish_at"))
    pub_stats: dict[str, dict] = defaultdict(
        lambda: {"published": 0, "published_7d": 0, "views": 0, "last": None}
    )
    with db.session(s.db_path) as ses:
        all_channel = {vid: ch for vid, ch in ses.exec(select(db.Video.id, db.Video.channel))}
    for p in pubs:
        slug = video_channel.get(p.video_id) or all_channel.get(p.video_id, "")
        st = pub_stats[slug]
        st["published"] += 1
        st["views"] += p.views or 0
        if p.published_at:
            at = (
                p.published_at.replace(tzinfo=now.tzinfo) if p.published_at.tzinfo is None else p.published_at
            )
            st["published_7d"] += at >= week
            st["last"] = max(st["last"], at) if st["last"] else at
    sched = scheduler.build(s)
    cards = []
    for ch in chans:
        row, ps = by_channel[ch.slug], pub_stats[ch.slug]
        auto = sorted(a for a in row["waiting"] if a)
        cards.append({
            "slug": ch.slug, "name": ch.name, "handle": ch.handle, "language": ch.language,
            "content_type": ch.content_type, "accent_color": ch.accent_color, "logo": bool(ch.logo_path),
            "banner": bool(ch.banner_path), "niche": ch.niche, "priority_rank": ch.priority_rank,
            "enabled": ch.enabled, "paused_reason": ch.paused_reason, "publish_mode": ch.publish_mode,
            "risk_tier": ch.risk_tier, "voice_mode": ch.voice_mode,
            "signed_in": channels.token_path(s, ch).exists(), "voice_ready": channels.voice_ref(s, ch) is not None,
            "boosted": bool(ch.boost_until) and db.parse_iso(ch.boost_until) > now,
            "target_shorts": ch.shorts_per_day, "made_24h": row["made_24h"],
            "in_production": sum(row["status"][x.value] for x in IN_PRODUCTION),
            "waiting_for_you": row["status"]["awaiting_approval"], "next_auto_publish": auto[0] if auto else None,
            "blocked": row["status"]["blocked"], "failed": row["status"]["failed"],
            "published": ps["published"], "published_7d": ps["published_7d"], "views": ps["views"],
            "last_published": _iso(ps["last"]), "ideas": ideas[ch.slug], "new_reels": reels[ch.slug],
            "planned_now": sched.plan.get(ch.slug, {}),
            "skipped_today": next((why for name, why in sched.skipped if name == ch.name), ""),
            "upload_block": channel_upload_block(s, ch.slug),
        })  # fmt: skip
    active = [c for c in cards if c["enabled"] and not c["paused_reason"]]
    return {
        "now": _iso(now),
        "kpis": {
            "channels_active": len(active),
            "channels_total": len(cards),
            "made_24h": sum(c["made_24h"] for c in cards),
            "in_production": sum(c["in_production"] for c in cards),
            "waiting_for_you": sum(c["waiting_for_you"] for c in cards),
            "published_7d": sum(c["published_7d"] for c in cards),
            "views": sum(c["views"] for c in cards),
            "problems": sum(c["blocked"] + c["failed"] for c in cards),
        },
        "quota": {
            "used": quota,
            "limit": s.youtube_daily_units,
            "upload_slots": sched.upload_slots,
            "uploads_used": uploads_used,
            "uploads_limit": s.youtube_daily_uploads,
            "uploads_left": max(0, s.youtube_daily_uploads - uploads_used),
            "searches_used": searches_used,
            "searches_limit": s.youtube_daily_searches,
        },
        "capacity": {
            "hours": round(sched.capacity_min / 60, 1),
            "used_h": round(sched.used_min / 60, 1),
            "planned_h": round(sched.planned_min / 60, 1),
        },
        "channels": cards,
    }


def channel_page(s: Settings, slug: str) -> dict:
    """Everything the channel page shows (besides the editable settings, which come from /api/channels)."""
    ch = channels.get(s, slug)
    now = db.utcnow()
    with db.session(s.db_path) as ses:
        vids = list(
            ses.exec(
                select(db.Video)
                .where(db.Video.channel == ch.slug)
                .order_by(col(db.Video.updated_at).desc())
                .limit(60)
            )
        )
        pubs = {
            p.video_id: p
            for p in ses.exec(
                select(db.Publication).where(col(db.Publication.video_id).in_([v.id for v in vids]))
            )
        }
        series = list(
            ses.exec(
                select(db.StorySeries)
                .where(db.StorySeries.channel == ch.slug)
                .order_by(col(db.StorySeries.id).desc())
            )
        )
        ideas = list(
            ses.exec(
                select(db.Topic)
                .where(db.Topic.channel == ch.slug, db.Topic.status == db.TopicStatus.idea)
                .order_by(col(db.Topic.score).desc())
                .limit(12)
            )
        )

    def title(v):
        return ((v.script or {}).get("title") or (v.plan or {}).get("working_title") or f"#{v.id}").replace(
            "**", ""
        )

    days = defaultdict(lambda: {"made": 0, "published": 0})
    for v in vids:
        d = db.ist_date(v.created_at)
        if v.created_at.replace(tzinfo=now.tzinfo) >= now - timedelta(days=14):
            days[d]["made"] += 1
        p = pubs.get(v.id)
        if p and p.published_at and p.published_at.replace(tzinfo=now.tzinfo) >= now - timedelta(days=14):
            days[db.ist_date(p.published_at)]["published"] += 1
    timeline = [
        {
            "day": db.ist_date(now - timedelta(days=13 - i))[5:],
            **days[db.ist_date(now - timedelta(days=13 - i))],
        }
        for i in range(14)
    ]
    return {
        "videos": [
            {
                "id": v.id,
                "title": title(v),
                "format": v.format,
                "status": v.status,
                "updated_at": v.updated_at,
                "thumbnail": v.artifacts.get("preview") or v.artifacts.get("thumbnail"),
                "youtube_url": v.artifacts.get("youtube_url"),
                "views": pubs[v.id].views if v.id in pubs else None,
                "auto_publish_at": v.artifacts.get("auto_publish_at")
                if v.status == VideoStatus.awaiting_approval
                else None,
            }
            for v in vids
        ],
        "series": [s_.model_dump() for s_ in series],
        "ideas": [
            {"id": t.id, "title": t.title, "format": t.format, "score": t.score, "why": t.why_trending}
            for t in ideas
        ],
        "timeline": timeline,
    }
