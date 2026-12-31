"""Numbers behind the portal's charts and health panel."""

import shutil
from collections import Counter, defaultdict
from datetime import timedelta

import httpx
from sqlmodel import col, select

from src import db
from src.config import Settings

FUNNEL = [
    "planned",
    "scripted",
    "verified",
    "voiced",
    "rendered",
    "awaiting_approval",
    "approved",
    "published",
]


def output_by_day(s: Settings, days: int = 14) -> list[dict]:
    """Items created per day, split by format and channel (failed/rejected excluded)."""
    since = db.quota_since(days)  # midnight IST, `days` days ago
    buckets: dict[str, Counter] = defaultdict(Counter)
    with db.session(s.db_path) as ses:
        rows = ses.exec(select(db.Video).where(db.Video.created_at >= since))
        for v in rows:
            if v.status in (db.VideoStatus.failed, db.VideoStatus.rejected, db.VideoStatus.blocked):
                continue
            buckets[db.ist_date(v.created_at)][f"{v.format}_{v.channel}"] += 1
    out = []
    for i in range(days):
        day = db.ist_date(since + timedelta(days=i))
        out.append({"day": day[5:], **buckets.get(day, {})})
    return out


def published_by_day(s: Settings, days: int = 14) -> list[dict]:
    """Uploads per day (IST, by publish time), split by format and channel, plus Shorts / Long totals."""
    since = db.quota_since(days)
    buckets: dict[str, Counter] = defaultdict(Counter)
    with db.session(s.db_path) as ses:
        rows = ses.exec(
            select(db.Publication, db.Video)
            .where(db.Publication.video_id == db.Video.id)
            .where(db.Publication.status == "published")
            .where(col(db.Publication.published_at).is_not(None))
            .where(db.Publication.published_at >= since)
        )
        for pub, v in rows:
            b = buckets[db.ist_date(pub.published_at)]
            b[f"{v.format}_{v.channel}"] += 1
            if v.format in ("short", "long"):
                b[f"total_{v.format}"] += 1
    out = []
    for i in range(days):
        day = db.ist_date(since + timedelta(days=i))
        out.append({"day": day[5:], "total_short": 0, "total_long": 0, **buckets.get(day, {})})
    return out


def funnel(s: Settings) -> list[dict]:
    """How many items reached each stage (an item that is published also passed every earlier stage)."""
    reached = Counter()
    with db.session(s.db_path) as ses:
        for v_id, status in ses.exec(select(db.VideoEvent.video_id, db.VideoEvent.status)):
            reached[(status, v_id)] = 1
    per_stage = Counter(status for status, _ in reached)
    return [{"stage": st.replace("_", " "), "items": per_stage.get(st, 0)} for st in FUNNEL]


def agent_health(s: Settings, days: int = 7) -> list[dict]:
    since = db.utcnow() - timedelta(days=days)
    stats: dict[str, dict] = defaultdict(lambda: {"ok": 0, "failed": 0, "seconds": []})
    with db.session(s.db_path) as ses:
        for r in ses.exec(select(db.AgentRun).where(db.AgentRun.started_at >= since)):
            st = stats[r.agent]
            st["ok" if r.ok else "failed"] += 1
            if r.finished_at:
                st["seconds"].append((r.finished_at - r.started_at).total_seconds())
    return [
        {"agent": a, "ok": v["ok"], "failed": v["failed"],
         "avg_seconds": round(sum(v["seconds"]) / len(v["seconds"]), 1) if v["seconds"] else None}
        for a, v in sorted(stats.items())
    ]  # fmt: skip


def trend_tags(s: Settings, limit: int = 15) -> list[dict]:
    """Most common tags among the top trending videos, weighted by score."""
    weights: Counter = Counter()
    with db.session(s.db_path) as ses:
        for it in ses.exec(select(db.TrendItem).order_by(col(db.TrendItem.score).desc()).limit(150)):
            for tag in {t.lower().strip() for t in it.tags if 2 < len(t) < 25}:
                weights[tag] += it.score
    return [{"tag": t, "weight": round(w, 1)} for t, w in weights.most_common(limit)]


def health(s: Settings) -> list[dict]:
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    try:
        models = [
            m["name"] for m in httpx.get(f"{s.ollama_host}/api/tags", timeout=3).json().get("models", [])
        ]
        add(
            "AI brain (Ollama)",
            s.ollama_model in models,
            f"{s.ollama_model} {'ready' if s.ollama_model in models else 'not pulled'}",
        )
    except httpx.HTTPError:
        add("AI brain (Ollama)", False, "not running — the Manager starts it automatically")
    add("YouTube data key", bool(s.youtube_api_key), "trend research")
    from src import channels

    for ch in channels.active(s):
        token = channels.token_path(s, ch)
        add(
            f"YouTube sign-in ({ch.name})",
            token.exists(),
            "uploads" if token.exists() else f"twin auth-youtube --channel {ch.slug}",
        )
    key = s.pixabay_api_key if s.stock_provider == "pixabay" else s.pexels_api_key
    add(f"Stock footage ({s.stock_provider})", bool(key), "faceless videos")
    add("Telegram", bool(s.telegram_bot_token and s.telegram_chat_id), "phone approvals")
    with db.session(s.db_path) as ses:
        used = db.quota_used(ses)
        uploads = db.quota_used(ses, "upload")
    add(
        "YouTube API quota today",
        used < 0.9 * s.youtube_daily_units and uploads < s.youtube_daily_uploads,
        f"{uploads} of {s.youtube_daily_uploads} uploads, {used:,} of {s.youtube_daily_units:,} units used "
        f"(YouTube resets it at {db.ist_clock(db.youtube_reset_at())})",
    )
    free = shutil.disk_usage(s.data_path if s.data_path.exists() else "/").free / 2**30
    add("Disk space", free > 20, f"{free:.0f} GB free")
    return checks
