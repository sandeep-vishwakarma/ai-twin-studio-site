"""Agent 1 — Identification: finds what is trending on YouTube right now and keeps the library.

1. Collects trending videos (metadata only) from the most-popular charts of each
   region × category and from recent most-viewed searches for the niche keywords,
   for both Shorts and longer videos.
2. Scores each one by momentum: views per hour since publishing, boosted by engagement.
3. Asks the local LLM to turn the strongest trends into *original* topic ideas for
   our channel, and adds them to the library (Topic, status=idea) without duplicates.
"""

import math
import re
from datetime import datetime, timedelta

from sqlmodel import col, select

from src import db
from src.agents.base import Agent, AgentResult
from src.planner.schema import TopicCandidates

SHORT_MAX_S = 180  # YouTube Shorts can be up to 3 minutes
ANALYSE_TOP_N = 40
MIN_NICHE_FIT = 6

_ISO_DURATION = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")

SYSTEM = """\
You are the trend researcher for a YouTube channel in this niche: {niche}. Audience: {audience}.
You study what is trending and propose ORIGINAL video ideas for our channel that ride the same
interest. Never copy a title, a creator's catchphrase or their content; never build a topic around
another creator, celebrity or private person. Skip trends outside the niche, news/politics,
medical, legal or financial advice, and anything sensational or misleading.
"""


def parse_duration(iso: str) -> int:
    m = _ISO_DURATION.fullmatch(iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


def momentum(views: int, likes: int, comments: int, hours: float) -> tuple[float, float, float]:
    """(views_per_hour, engagement, score).

    Momentum (log views/hour) dominates; engagement (typically 2–8%) adds at most 30%,
    capped so a tiny video with a few enthusiastic viewers can't outrank a real hit.
    """
    vph = views / max(hours, 1.0)
    engagement = (likes + 2 * comments) / max(views, 1)
    score = math.log10(1 + vph) * (1 + 3 * min(engagement, 0.1))
    return round(vph, 2), round(engagement, 4), round(score, 3)


def to_trend(raw: dict, source: str, now: datetime) -> db.TrendItem:
    sn, st = raw.get("snippet", {}), raw.get("statistics", {})
    published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
    views, likes, comments = (int(st.get(k, 0)) for k in ("viewCount", "likeCount", "commentCount"))
    duration = parse_duration(raw.get("contentDetails", {}).get("duration", ""))
    vph, eng, score = momentum(views, likes, comments, (now - published).total_seconds() / 3600)
    return db.TrendItem(
        yt_id=raw["id"],
        title=sn.get("title", ""),
        channel_title=sn.get("channelTitle", ""),
        published_at=published,
        duration_s=duration,
        is_short=0 < duration <= SHORT_MAX_S,
        views=views,
        likes=likes,
        comments=comments,
        tags=sn.get("tags", [])[:15],
        category_id=sn.get("categoryId", ""),
        source=source,
        views_per_hour=vph,
        engagement=eng,
        score=score,
    )


class IdentificationAgent(Agent):
    name = "identification"

    def collect(self) -> list[db.TrendItem]:
        reader, now = self.ctx.youtube_reader, db.utcnow()
        raw: dict[str, tuple[dict, str]] = {}
        for region in self.s.trend_regions:
            for cat in self.s.trend_categories:
                for item in reader.most_popular(region, cat):
                    raw.setdefault(item["id"], (item, f"chart:{region}:{cat}"))
        since = now - timedelta(days=self.s.trend_lookback_days)
        searched: dict[str, str] = {}
        for q in self.s.trend_queries:
            for duration in ("short", "medium"):
                for vid in reader.search_recent(q, since, duration):
                    searched.setdefault(vid, f"search:{q}")
        missing = [v for v in searched if v not in raw]
        for item in reader.videos(missing):
            raw[item["id"]] = (item, searched[item["id"]])
        return [to_trend(item, source, now) for item, source in raw.values()]

    def extract_topics(self) -> int:
        since = db.utcnow() - timedelta(days=self.s.trend_lookback_days)
        with db.session(self.s.db_path) as ses:
            items = list(
                ses.exec(
                    select(db.TrendItem)
                    .where(db.TrendItem.updated_at >= since, col(db.TrendItem.analysed_at).is_(None))
                    .order_by(col(db.TrendItem.score).desc())
                    .limit(ANALYSE_TOP_N)
                )
            )
            covered = db.recent_topic_titles(ses, 60)
        if not items:
            return 0

        listing = "\n".join(
            f"[{n}] {it.title} | {it.channel_title} | {it.views:,} views | {it.views_per_hour:,.0f}/h | "
            f"{'short' if it.is_short else f'{it.duration_s // 60} min'} | tags: {', '.join(it.tags[:6])}"
            for n, it in enumerate(items, start=1)
        )
        prompt = (
            f"Trending on YouTube right now (highest momentum first):\n{listing}\n\n"
            "Propose up to 8 original topic ideas for our channel based on these trends. Mix formats: "
            "mostly short, plus 1–2 long (in-depth) and 1–2 community (poll/question) ideas.\n\n"
            "Our library already has these — do not repeat them:\n"
            + ("\n".join(f"- {t}" for t in covered) or "(empty)")
        )
        system = SYSTEM.format(niche=self.s.niche, audience=self.s.audience)
        result = self.ctx.llm.structured(system, [{"role": "user", "content": prompt}], TopicCandidates)

        added = 0
        with db.session(self.s.db_path) as ses:
            for cand in result.topics:
                srcs = [items[i - 1] for i in cand.source_ids if 1 <= i <= len(items)]
                if cand.niche_fit < MIN_NICHE_FIT:
                    continue
                trend_strength = max((it.score for it in srcs), default=min(it.score for it in items))
                topic = db.add_topic(
                    ses,
                    cand.title,
                    self.s.niche,
                    angle=cand.angle,
                    why_trending=cand.why_trending,
                    format=cand.format,
                    score=round(trend_strength * cand.niche_fit / 10, 3),
                    sources=[it.yt_id for it in srcs],
                )
                added += topic is not None
            now = db.utcnow()
            for it in items:
                it.analysed_at = now
                ses.add(it)
        return added

    def run(self) -> AgentResult:
        trends = self.collect()
        with db.session(self.s.db_path) as ses:
            for t in trends:
                db.upsert_trend(ses, t)
        added = self.extract_topics()
        shorts = sum(t.is_short for t in trends)
        return AgentResult(
            summary=f"{len(trends)} trending videos ({shorts} shorts) scanned, {added} new topics in the library",
            produced=added,
        )
