"""Production scheduler: your channel priority + this Mac's daily capacity decide what gets made.

Every item costs Mac working time (write + verify + voice + render; Settings › Mac minutes per item —
not the waits between cycles that the production tracker's timings include). The day's capacity is shared out in passes, always in your priority order:
  1. guaranteed Shorts  — every channel's `min_shorts_per_day`, top-ranked channel first
  2. long videos        — any channel whose weekly long-video target is due
  3. extra Shorts       — up to `shorts_per_day`, top channels first, while capacity lasts
  4. community posts    — cheap (no voice or render), always within their weekly target
A channel that doesn't fit today is skipped and reported; it's first in line tomorrow only if
you rank it higher. A boosted channel (`boost_until` in the future) is treated as rank 0.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from sqlmodel import col, func, select

from src import channels, db
from src.config import Settings
from src.db import Channel, VideoStatus

WAITING_FOR_UPLOAD = [
    VideoStatus.planned, VideoStatus.scripted, VideoStatus.verified, VideoStatus.voiced,
    VideoStatus.rendered, VideoStatus.awaiting_approval, VideoStatus.approved,
]  # fmt: skip


@dataclass
class Schedule:
    plan: dict[str, dict[str, int]] = field(default_factory=dict)  # slug → format → how many to start now
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (channel name, why)
    capacity_min: float = 0
    used_min: float = 0  # Mac time already taken by today's items
    planned_min: float = 0
    cost_min: dict[str, float] = field(default_factory=dict)
    upload_slots: int = 0  # uploads YouTube's API quota allows per day — for display; production doesn't wait
    slots_used: int = 0  # Shorts / long videos made but not uploaded yet (each still needs one upload)

    def take(self, slug: str, fmt: str, n: int = 1, cost: float | None = None) -> None:
        if fmt in ("short", "long"):
            self.slots_used += n
        self.plan.setdefault(slug, {}).setdefault(fmt, 0)
        self.plan[slug][fmt] += n
        self.planned_min += (self.cost_min[fmt] if cost is None else cost) * n

    @property
    def left_min(self) -> float:
        return self.capacity_min - self.used_min - self.planned_min

    def summary(self, names: dict[str, str]) -> list[str]:
        lines = [
            f"{names.get(slug, slug)}: " + ", ".join(f"{n} {fmt}" for fmt, n in fmts.items() if n)
            for slug, fmts in self.plan.items()
            if any(fmts.values())
        ]
        lines += [f"{name}: skipped — {why}" for name, why in self.skipped]
        return lines


def item_cost_minutes(s: Settings) -> dict[str, float]:
    return {"short": s.work_minutes_short, "long": s.work_minutes_long, "community": s.work_minutes_community}


def ordered(s: Settings) -> list[Channel]:
    """Active channels in priority order, boosted ones first."""
    now = db.utcnow()

    def boosted(ch: Channel) -> bool:
        return bool(ch.boost_until) and db.parse_iso(ch.boost_until) > now

    return sorted(channels.active(s), key=lambda c: (not boosted(c), c.priority_rank, c.slug))


def build(s: Settings) -> Schedule:
    now = db.utcnow()
    per_upload = db.COST["upload"] + db.COST["thumbnail"]
    sched = Schedule(
        capacity_min=s.daily_compute_hours * 60,
        cost_min=item_cost_minutes(s),
        upload_slots=max(0, (s.youtube_daily_units - s.youtube_scan_reserve_units) // per_upload),
    )
    chans = ordered(s)
    made: dict[tuple[str, str], int] = {}

    def cost(ch: Channel, fmt: str) -> float:  # a story chapter also draws ~10 illustrations
        return s.work_minutes_story if ch.content_type == "story" and fmt == "short" else sched.cost_min[fmt]

    with db.session(s.db_path) as ses:
        for ch in chans:
            for fmt, (_, days) in channels.quotas(ch).items():
                made[(ch.slug, fmt)] = db.count_videos_since(ses, fmt, now - timedelta(days=days), ch.slug)
            sched.used_min += sum(
                db.count_videos_since(ses, f, now - timedelta(days=1), ch.slug) * cost(ch, f)
                for f in ("short", "long", "community")
            )

    with db.session(s.db_path) as ses:  # videos made but not uploaded yet, network-wide
        sched.slots_used = ses.exec(
            select(func.count()).where(
                col(db.Video.format).in_(["short", "long"]), col(db.Video.status).in_(WAITING_FOR_UPLOAD)
            )
        ).one()

    def fits(ch: Channel, fmt: str) -> bool:
        # The upload quota never stops production: videos wait in the queue and upload, in your channel
        # priority, after the daily reset. Only your optional backlog limit holds new ones back.
        backlog_full = (
            fmt != "community" and s.upload_backlog_limit > 0 and sched.slots_used >= s.upload_backlog_limit
        )
        return not backlog_full and sched.left_min >= cost(ch, fmt)

    def give(ch: Channel, fmt: str, up_to: int, why_skipped: str) -> None:
        have = made[(ch.slug, fmt)] + sched.plan.get(ch.slug, {}).get(fmt, 0)
        for _ in range(max(0, up_to - have)):
            if not fits(ch, fmt):
                if why_skipped and not any(n == ch.name for n, _ in sched.skipped):
                    sched.skipped.append((ch.name, why_skipped))
                return
            sched.take(ch.slug, fmt, cost=cost(ch, fmt))

    for ch in chans:  # 1. guaranteed Shorts
        give(
            ch,
            "short",
            min(ch.min_shorts_per_day, ch.shorts_per_day),
            "no Mac time left today"
            + (" (or the upload backlog limit is reached)" if s.upload_backlog_limit else ""),
        )
    for ch in chans:  # 2. long videos still due this week — one at a time per channel
        if made[(ch.slug, "long")] < ch.long_per_week:
            give(ch, "long", made[(ch.slug, "long")] + 1, "")
    for ch in chans:  # 3. extra Shorts, top channels first
        give(ch, "short", ch.shorts_per_day, "")
    for ch in chans:  # 4. community posts: no voice or render, so they cost little
        give(ch, "community", ch.community_per_week, "")
    return sched
