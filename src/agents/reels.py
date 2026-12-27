"""Agent — Trending Reels: finds the Shorts breaking out in each channel's niche and turns them into
original topics for that channel.

Per channel, in your priority order (top channels are scanned more often):
  1. collect   — new uploads of the channel's benchmark creators (1 API unit each), a niche keyword
                 search when the search bucket allows (top-ranked channels get more), and chart Shorts
                 the router sent to this channel (free)
  2. keep      — real Shorts (≤ 3 min) from the last 7 days, in the channel's language, not spam
  3. score     — views/hour × outlier (views ÷ the creator's subscribers: a small channel's video
                 beating its size is the strongest signal) × engagement × acceleration since last check
  4. analyse   — the LLM reads only public metadata (title, description, tags, numbers — never the
                 video) and names the topic, the hook style, the format and an ORIGINAL angle for us
  5. topics    — strong fits become topics for that channel only; a reel never feeds two channels
The hook/format counts become the channel's "playbook" in its writing prompt (`playbook()`).
"""

import json
import math
import re
from collections import Counter
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlmodel import col, select

from src import channels, db, learning, scheduler
from src.agents.base import Agent, AgentResult
from src.agents.identification import SPAM, parse_duration
from src.db import Channel
from src.safety.policy import scan

MAX_AGE_DAYS = 7
SHORT_MAX_S = 180
REELS_SEARCH_RESERVE = 40  # searches left in today's search.list bucket that stay for the trend scans
ANALYSE_PER_SCAN = 8
MIN_FIT = 6
HOT_OUTLIER = 20  # tell you on Telegram when a top channel's niche has a reel this far above its size
DEVANAGARI = re.compile(r"[ऀ-ॿ]")

HookStyle = Literal[
    "question",
    "shocking_fact",
    "stop_doing",
    "myth_vs_fact",
    "story",
    "how_to",
    "list",
    "warning",
    "comparison",
    "news",
]
Format = Literal["list", "explainer", "news_update", "comparison", "tutorial", "story"]

SYSTEM = """You study why short videos go viral in one YouTube niche, from their public title, description and numbers.
For each reel: name its topic in plain English, its hook style, its format, and an ORIGINAL angle our channel
could take — different examples or a more useful take, never a copy of their script or title. Score how well
the topic fits our channel's niche 0–10. Our channel: {name} — {niche}. Audience: {audience}."""


class ReelInsight(BaseModel):
    n: int
    topic: str = Field(description="a specific video title idea for OUR channel, in English")
    hook_style: HookStyle
    format: Format
    angle: str = Field(description="what our version does differently / better, one sentence")
    fit: int = Field(ge=0, le=10)


class ReelInsights(BaseModel):
    reels: list[ReelInsight]


def breakout_score(
    views: int, likes: int, comments: int, age_h: float, subscribers: int, accel: float
) -> tuple[float, float, float]:
    """(views per hour, outlier ratio, score)."""
    vph = views / max(age_h, 1)
    outlier = views / max(subscribers, 1000)
    engagement = (likes + 2 * comments) / max(views, 1)
    score = (
        math.log10(1 + vph)
        * (1 + math.log10(1 + outlier))
        * (1 + 5 * min(engagement, 0.2))
        * min(max(accel, 0.5), 2)
    )
    return round(vph, 1), round(outlier, 2), round(score, 3)


def scan_interval_hours(ch: Channel, position: int) -> float:
    """Top 3 channels every 2 h, the next 4 every 6 h, the rest every 12 h (or the channel's own setting)."""
    if ch.reel_scan_every_hours:
        return ch.reel_scan_every_hours
    return 2 if position < 3 else 6 if position < 7 else 12


def searches_per_day(position: int) -> int:
    return 2 if position < 3 else 1 if position < 7 else 0


def in_language(raw: dict, language: str) -> bool:
    if language != "hi":
        return True
    sn = raw.get("snippet", {})
    lang = (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower()
    return lang.startswith("hi") or bool(
        DEVANAGARI.search(sn.get("title", "") + sn.get("description", "")[:300])
    )


def playbook(s, slug: str, days: int = 14) -> str:
    """What's winning in this channel's niche right now, for its writing prompt."""
    since = db.utcnow() - timedelta(days=days)
    with db.session(s.db_path) as ses:
        rows = ses.exec(
            select(db.TrendingReel.hook_style, db.TrendingReel.format)
            .where(
                db.TrendingReel.channel == slug,
                db.TrendingReel.hook_style != "",
                db.TrendingReel.first_seen_at >= since,
            )
            .order_by(col(db.TrendingReel.score).desc())
            .limit(20)
        ).all()
    if len(rows) < 3:
        return ""
    hooks = Counter(h for h, _ in rows).most_common(3)
    formats = Counter(f for _, f in rows).most_common(2)
    return (
        "Shorts breaking out in this niche right now mostly use these hooks: "
        + ", ".join(f"{h.replace('_', ' ')} ({n})" for h, n in hooks)
        + "; formats: " + ", ".join(f"{f.replace('_', ' ')} ({n})" for f, n in formats)
        + ". Use what fits — in your own words."
    )  # fmt: skip


class ReelsAgent(Agent):
    name = "reels"

    def run(self) -> AgentResult:
        notes, found, topics = [], 0, 0
        for pos, ch in enumerate(scheduler.ordered(self.s)):
            if not self._due(ch, pos):
                continue
            new, added, hot = self.scan(ch, pos)
            found, topics = found + new, topics + added
            notes += hot
        return AgentResult(
            summary=f"{found} new breakout reels, {topics} new topics", produced=topics, notes=notes
        )

    def _due(self, ch: Channel, pos: int) -> bool:
        with db.session(self.s.db_path) as ses:
            last = db.kv_get(ses, f"reels_scan:{ch.slug}")
            now = db.utcnow()
            if last and now - db.parse_iso(last) < timedelta(hours=scan_interval_hours(ch, pos)):
                return False
            db.kv_set(ses, f"reels_scan:{ch.slug}", now.isoformat())
        return True

    # --- 1. collect -------------------------------------------------------------------------

    def _candidates(self, ch: Channel, pos: int) -> tuple[dict[str, str], int]:
        """video id → how it was found; and API units spent."""
        reader, units, out = self.ctx.youtube_reader, 0, {}
        for ref in ch.benchmark_channels[:15]:
            with db.session(self.s.db_path) as ses:
                cached = db.kv_get(ses, f"yt_channel:{ref}")
            info = json.loads(cached) if cached else None
            if info is None:
                info = reader.channel_info(ref)
                units += 1
                if info is None:
                    continue
                with db.session(self.s.db_path) as ses:
                    db.kv_set(ses, f"yt_channel:{ref}", json.dumps(info))
            for vid in reader.playlist_videos(info["uploads"], 15):
                out.setdefault(vid, f"benchmark:{info['title']}")
            units += 1
        n = searches_per_day(pos)
        if n and ch.reel_keywords and self._search_budget_ok(n):
            with db.session(self.s.db_path) as ses:
                start = int(db.kv_get(ses, f"reels_kw:{ch.slug}", "0") or 0)
                db.kv_set(ses, f"reels_kw:{ch.slug}", str(start + 1))
            # spread the day's searches over the scans: one keyword per scan, rotating
            kw = ch.reel_keywords[start % len(ch.reel_keywords)]
            since = db.utcnow() - timedelta(days=2)
            region = channels.language(ch).trend_region
            for vid in reader.search_recent(kw, since, "short", 25, language=ch.language, region=region):
                out.setdefault(vid, f"search:{kw}")
            with db.session(self.s.db_path) as ses:  # search.list has its own daily bucket
                db.quota_spend(ses, db.COST["search"], "search")
        with db.session(self.s.db_path) as ses:  # chart Shorts the router sent here: no extra cost
            for it in ses.exec(
                select(db.TrendItem).where(db.TrendItem.channel == ch.slug, db.TrendItem.is_short)
            ):
                out.setdefault(it.yt_id, "chart")
        return out, units

    def _search_budget_ok(self, per_day: int) -> bool:
        """Keyword searches only while the search bucket keeps room for the trend scans."""
        with db.session(self.s.db_path) as ses:
            left = db.quota_left(ses, self.s, "search")
            searched = int(db.kv_get(ses, f"reels_searches:{db.utcnow().date()}", "0") or 0)
            if left < REELS_SEARCH_RESERVE or searched >= per_day * max(1, len(channels.active(self.s))):
                return False
            db.kv_set(ses, f"reels_searches:{db.utcnow().date()}", str(searched + 1))
        return True

    # --- 2–3. keep & score --------------------------------------------------------------------

    def scan(self, ch: Channel, pos: int) -> tuple[int, int, list[str]]:
        cands, units = self._candidates(ch, pos)
        with db.session(self.s.db_path) as ses:  # a reel already feeding another channel stays there
            taken = set(ses.exec(select(db.TrendingReel.yt_id).where(db.TrendingReel.channel != ch.slug)))
        ids = [v for v in cands if v not in taken]
        raws = self.ctx.youtube_reader.videos(ids) if ids else []
        units += -(-len(ids) // 50)
        now = db.utcnow()
        keep = []
        for raw in raws:
            sn = raw.get("snippet", {})
            dur = parse_duration(raw.get("contentDetails", {}).get("duration", ""))
            published = (
                db.parse_iso(sn.get("publishedAt", "").replace("Z", "+00:00"))
                if sn.get("publishedAt")
                else None
            )
            text = f"{sn.get('title', '')} {sn.get('description', '')[:300]}"
            if not published or not 0 < dur <= SHORT_MAX_S or now - published > timedelta(days=MAX_AGE_DAYS):
                continue
            if not in_language(raw, ch.language) or SPAM.search(text) or excluded(ch, text):
                continue
            if any(f.severity == "hard" for f in scan({"title": sn.get("title", "")})):
                continue
            keep.append((raw, dur, published))
        subs = (
            self.ctx.youtube_reader.subscribers(
                sorted({r["snippet"].get("channelId", "") for r, _, _ in keep} - {""})
            )
            if keep
            else {}
        )
        units += -(-len(subs) // 50) if keep else 0
        with db.session(self.s.db_path) as ses:
            db.quota_spend(ses, units)
        new = 0
        with db.session(self.s.db_path) as ses:
            for raw, dur, published in keep:
                sn, st = raw["snippet"], raw.get("statistics", {})
                views, likes, comments = (
                    int(st.get(k, 0) or 0) for k in ("viewCount", "likeCount", "commentCount")
                )
                row = ses.exec(select(db.TrendingReel).where(db.TrendingReel.yt_id == raw["id"])).first()
                age_h = (now - published).total_seconds() / 3600
                accel = 1.0  # views/hour since the last check ÷ the average views/hour before it
                if row is not None:
                    span = max((now - db.parse_iso(row.updated_at.isoformat())).total_seconds() / 3600, 0.5)
                    accel = ((views - row.views) / span) / max(row.views_per_hour, 1)
                vph, outlier, score = breakout_score(
                    views, likes, comments, age_h, subs.get(sn.get("channelId", ""), 0), accel
                )
                if row is None:
                    row = db.TrendingReel(
                        yt_id=raw["id"], channel=ch.slug, source_channel_id=sn.get("channelId", ""),
                        source_channel=sn.get("channelTitle", ""), title=sn.get("title", "")[:300],
                        description=sn.get("description", "")[:600], published_at=published, duration_s=dur,
                        found_via=cands.get(raw["id"], ""),
                    )  # fmt: skip
                    new += 1
                else:
                    row.prev_views, row.prev_at = row.views, row.updated_at
                row.views, row.likes, row.comments = views, likes, comments
                row.subscribers = subs.get(row.source_channel_id, 0)
                row.views_per_hour, row.outlier, row.acceleration, row.score = (
                    vph,
                    outlier,
                    round(accel, 2),
                    score,
                )
                row.updated_at = now
                ses.add(row)
        added = self.analyse(ch)
        return new, added, self._hot(ch, pos)

    # --- 4–5. analyse → topics -----------------------------------------------------------------

    def analyse(self, ch: Channel) -> int:
        with db.session(self.s.db_path) as ses:
            fresh = list(
                ses.exec(
                    select(db.TrendingReel)
                    .where(
                        db.TrendingReel.channel == ch.slug,
                        db.TrendingReel.hook_style == "",
                        db.TrendingReel.status == "new",
                    )
                    .order_by(col(db.TrendingReel.score).desc())
                    .limit(ANALYSE_PER_SCAN)
                )
            )
        if not fresh:
            return 0
        lane = channels.language(ch)
        listing = "\n".join(
            f"[{n}] “{r.title}” by {r.source_channel} — {r.views:,} views in {max((db.utcnow() - db.parse_iso(r.published_at.isoformat())).total_seconds() / 3600, 1):.0f} h, "
            f"{r.outlier:.0f}× its creator's subscribers. Description: {r.description[:200]}"
            for n, r in enumerate(fresh, start=1)
        )
        system = SYSTEM.format(
            name=ch.name, niche=ch.niche or self.s.niche, audience=ch.audience or lane.audience
        )
        result = self.ctx.llm.structured(
            system, [{"role": "user", "content": f"Breakout Shorts in our niche:\n{listing}"}], ReelInsights
        )
        added = 0
        with db.session(self.s.db_path) as ses:
            for ins in result.reels:
                if not 1 <= ins.n <= len(fresh):
                    continue
                reel = ses.get(db.TrendingReel, fresh[ins.n - 1].id)
                reel.hook_style, reel.format, reel.angle = ins.hook_style, ins.format, ins.angle
                if ins.fit < MIN_FIT:
                    reel.status = "ignored"
                    ses.add(reel)
                    continue
                topic = db.add_topic(
                    ses, ins.topic, ch.niche or self.s.niche, angle=ins.angle,
                    why_trending=f"Breakout Short “{reel.title[:80]}”: {reel.views_per_hour:,.0f} views/h, "
                    f"{reel.outlier:.0f}× its creator's size — hook: {ins.hook_style.replace('_', ' ')}, {ins.format.replace('_', ' ')}",
                    format="short", language=ch.language, channel=ch.slug,
                    score=round(reel.score * ins.fit / 10 * learning.topic_boost(self.s, ins.topic, ch.slug), 3),
                    sources=[reel.yt_id],
                )  # fmt: skip
                if topic is not None:
                    reel.status = "used"
                    added += 1
                ses.add(reel)
        return added

    def _hot(self, ch: Channel, pos: int) -> list[str]:
        if pos >= 3:
            return []
        since = db.utcnow() - timedelta(hours=12)
        with db.session(self.s.db_path) as ses:
            hot = ses.exec(
                select(db.TrendingReel).where(
                    db.TrendingReel.channel == ch.slug,
                    db.TrendingReel.outlier >= HOT_OUTLIER,
                    db.TrendingReel.published_at >= since,
                    db.TrendingReel.first_seen_at >= since,
                )
            ).all()
        return [
            f"🔥 {ch.name}: “{r.title[:70]}” is {r.outlier:.0f}× its creator's size — a topic is in the library"
            for r in hot[:2]
        ]


def excluded(ch: Channel, text: str) -> bool:
    """The channel's `topic_exclude` words: never make videos about these."""
    low = text.lower()
    return any(w.strip().lower() in low for w in ch.topic_exclude if w.strip())
