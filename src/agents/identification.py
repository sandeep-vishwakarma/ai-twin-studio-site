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

from src import channels, db, learning
from src.agents import router
from src.agents.base import Agent, AgentResult
from src.db import Channel
from src.planner.schema import TopicCandidates
from src.safety.policy import scan

SHORT_MAX_S = 180  # YouTube Shorts can be up to 3 minutes
ANALYSE_TOP_N = 25  # a 7B model judges a short, clean list far better than a long noisy one
NICHE_SHARE = 0.7  # most of the list comes from our niche keyword searches, the rest from the charts

# Engagement bait that tops the charts but is useless (or harmful) to copy.
SPAM = re.compile(
    r"giveaway|lucky winn|free (iphone|phone|ps5|gift)|#noads|subscribe (to|and) win|win (a|an|free)\b|"
    r"\bfree fire\b.*diamond|prank",
    re.IGNORECASE,
)


def worth_analysing(item: db.TrendItem) -> bool:
    """Drops spam / giveaway bait and anything the Content Verify rules would block anyway."""
    if SPAM.search(item.title):
        return False
    return not [f for f in scan({"title": item.title}) if f.severity == "hard"]


def pick_for_analysis(items: list[db.TrendItem], ch: Channel, n: int = ANALYSE_TOP_N) -> list[db.TrendItem]:
    """Best trends from this channel's own niche searches first, topped up with the best chart trends
    (the channel's country chart first, e.g. India for Hindi)."""
    clean = [it for it in items if worth_analysing(it)]
    niche = [it for it in clean if it.source.startswith(f"search:{ch.slug}:")]
    region = f":{channels.language(ch).trend_region}:"
    charts = sorted(  # shared chart trends only when the router sent them to this channel
        (it for it in clean if it.source.startswith("chart:") and it.channel == ch.slug),
        key=lambda it: (region in it.source, it.score),
        reverse=True,
    )
    take = niche[: round(n * NICHE_SHARE)]
    take += charts[: n - len(take)]
    take += [it for it in niche if it not in take][: n - len(take)]
    return sorted(take, key=lambda it: it.score, reverse=True)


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
        searches = [
            (q, ch.language, f"search:{ch.slug}:{q}")
            for ch in channels.active(self.s)
            for q in ch.trend_queries
        ]
        plan = self.search_plan(searches)
        for q, language, source, duration in plan:
            for vid in reader.search_recent(q, since, duration, language=language):
                searched.setdefault(vid, source)
        missing = [v for v in searched if v not in raw]
        for item in reader.videos(missing):
            raw[item["id"]] = (item, searched[item["id"]])
        charts = len(self.s.trend_regions) * len(self.s.trend_categories)
        with db.session(self.s.db_path) as ses:
            db.quota_spend(ses, len(plan) * db.COST["search"], "search")
            db.quota_spend(ses, charts + -(-len(missing) // 50))
        return [to_trend(item, source, now) for item, source in raw.values()]

    @staticmethod
    def search_plan(searches: list[tuple[str, str, str]]) -> list[tuple[str, str, str, str]]:
        """Every query for Shorts; the first two queries of each channel also for longer videos."""
        plan, seen = [], {}
        for q, language, source in searches:
            plan.append((q, language, source, "short"))
            slug = source.split(":")[1]
            seen[slug] = seen.get(slug, 0) + 1
            if seen[slug] <= 2:
                plan.append((q, language, source, "medium"))
        return plan

    def scan_budget_ok(self) -> tuple[bool, int, int]:
        """(ok, searches left in today's search.list bucket, searches one scan needs).

        Uploads have their own bucket now, so a scan can't eat into them; it only needs its searches plus a
        little of the general pool (charts and video lookups, 1 unit each)."""
        active = channels.active(self.s)
        searches = sum(len(ch.trend_queries) for ch in active)
        needed = (searches + 2 * len(active)) * db.COST["search"]
        with db.session(self.s.db_path) as ses:
            left = db.quota_left(ses, self.s, "search")
            units_left = db.quota_left(ses, self.s, "units")
        return left >= needed and units_left >= 200, left, needed

    def extract_topics(self) -> int:
        since = db.utcnow() - timedelta(days=self.s.trend_lookback_days)
        with db.session(self.s.db_path) as ses:
            pool = list(
                ses.exec(
                    select(db.TrendItem)
                    .where(db.TrendItem.updated_at >= since, col(db.TrendItem.analysed_at).is_(None))
                    .order_by(col(db.TrendItem.score).desc())
                )
            )
        # story channels write serial chapters, not trend topics
        added = sum(
            self._extract_for(ch, pool) for ch in channels.active(self.s) if ch.content_type != "story"
        )
        with db.session(
            self.s.db_path
        ) as ses:  # everything seen this round is analysed, even if filtered out
            now = db.utcnow()
            for it in pool:
                it.analysed_at = now
                ses.add(it)
        return added

    def _extract_for(self, ch: Channel, pool: list[db.TrendItem]) -> int:
        items = pick_for_analysis(pool, ch)
        signals = self._signals_for(ch)
        if not items and not signals:
            return 0
        lane = channels.language(ch)
        niche, audience = ch.niche or self.s.niche, ch.audience or lane.audience
        with db.session(self.s.db_path) as ses:
            covered = db.recent_topic_titles(ses, 60, ch.slug)
        listing = "\n".join(
            f"[{n}] {it.title} | {it.channel_title} | {it.views:,} views | {it.views_per_hour:,.0f}/h | "
            f"{'short' if it.is_short else f'{it.duration_s // 60} min'} | tags: {', '.join(it.tags[:6])}"
            for n, it in enumerate(items, start=1)
        )
        news = "\n".join(
            f"[S{n}] {sg.title}" + (f" — {sg.summary[:200]}" if sg.summary else "")
            + (f" ({sg.traffic:,}+ searches)" if sg.traffic else "")
            for n, sg in enumerate(signals, start=1)
        )  # fmt: skip
        prompt = (
            (f"Trending on YouTube right now (highest momentum first):\n{listing}\n\n" if items else "")
            + (f"In the news and Google searches right now:\n{news}\n\n" if signals else "")
            + f"Propose 8 original topic ideas for our {lane.name} channel “{ch.name}” about {niche}, for "
            f"{audience}, based on these "
            "trends: at least 5 with format short (one quick, useful idea for a 45-second video), 1–2 long "
            "(an in-depth how-to) and 1 community (a poll or question). Each title must be specific and useful — "
            "not generic like 'The future of AI'. Write the titles and angles in English.\n\n"
            "Our library already has these — do not repeat them:\n"
            + ("\n".join(f"- {t}" for t in covered) or "(empty)")
        )
        system = SYSTEM.format(niche=niche, audience=audience)
        result = self.ctx.llm.structured(system, [{"role": "user", "content": prompt}], TopicCandidates)

        added = 0
        with db.session(self.s.db_path) as ses:
            for cand in result.topics:
                srcs = [items[i - 1] for i in cand.source_ids if 1 <= i <= len(items)]
                if cand.niche_fit < MIN_NICHE_FIT:
                    continue
                trend_strength = max(
                    (it.score for it in srcs), default=min((it.score for it in items), default=5.0)
                )
                topic = db.add_topic(
                    ses,
                    cand.title,
                    niche,
                    angle=cand.angle,
                    why_trending=cand.why_trending,
                    format="community" if "poll" in cand.title.lower() else cand.format,
                    language=ch.language,
                    channel=ch.slug,
                    # trend momentum × niche fit × what worked for you before
                    score=round(
                        trend_strength
                        * cand.niche_fit
                        / 10
                        * learning.topic_boost(self.s, cand.title, ch.slug),
                        3,
                    ),
                    sources=[it.yt_id for it in srcs],
                )
                added += topic is not None
        if signals:
            with db.session(self.s.db_path) as ses:
                for sg in signals:
                    row = ses.get(db.Signal, sg.id)
                    row.analysed_at = db.utcnow()
                    ses.add(row)
        return added

    def _signals_for(self, ch: Channel, limit: int = 10) -> list[db.Signal]:
        """News / Google Trends items routed to this channel and not used yet (last 3 days)."""
        since = db.utcnow() - timedelta(days=3)
        with db.session(self.s.db_path) as ses:
            return list(
                ses.exec(
                    select(db.Signal)
                    .where(
                        db.Signal.channel == ch.slug,
                        col(db.Signal.analysed_at).is_(None),
                        db.Signal.first_seen_at >= since,
                    )
                    .order_by(col(db.Signal.traffic).desc(), col(db.Signal.id).desc())
                    .limit(limit)
                )
            )

    # --- trends outside YouTube, and routing shared trends to one channel ---------------------

    def collect_signals(self) -> int:
        """Google Trends for each channel language's country + every channel's own RSS feeds (free)."""
        feeds, active, new = self.ctx.feeds, channels.active(self.s), 0
        batches = [
            (feeds.google_trends(geo), "")
            for geo in sorted({channels.language(c).trend_region for c in active})
        ]
        batches += [(feeds.rss(url), ch.slug) for ch in active for url in ch.rss_feeds]
        recent = db.utcnow() - timedelta(days=3)
        with db.session(self.s.db_path) as ses:
            for items, owner in batches:
                for it in items:
                    if it.published_at and it.published_at < recent:
                        continue
                    if ses.exec(select(db.Signal.id).where(db.Signal.key == it.key[:500])).first():
                        continue
                    ses.add(db.Signal(
                        key=it.key[:500], source=it.source, title=it.title[:300], summary=it.summary,
                        url=it.url, traffic=it.traffic, published_at=it.published_at,
                        channel=owner, fit=10 if owner else 0,
                    ))  # fmt: skip
                    new += 1
        return new

    def route_shared(self) -> int:
        """Send each unrouted Google Trends spike and chart video to the one channel it fits (or none)."""
        active = channels.active(self.s)
        if not active:
            return 0
        since = db.utcnow() - timedelta(days=self.s.trend_lookback_days)
        with db.session(self.s.db_path) as ses:
            sigs = list(ses.exec(select(db.Signal).where(db.Signal.channel == "")))
            charts = list(
                ses.exec(
                    select(db.TrendItem).where(
                        col(db.TrendItem.source).startswith("chart:"),
                        db.TrendItem.channel == "",
                        db.TrendItem.updated_at >= since,
                    )
                )
            )
        texts = [f"{sg.title} — {sg.summary[:160]}" for sg in sigs]
        texts += [f"{it.title} | {it.channel_title} | {', '.join(it.tags[:5])}" for it in charts]
        if not texts:
            return 0
        active = [c for c in active if c.content_type != "story"]  # stories don't take trends
        if not active:
            return 0
        routes = router.route(self.ctx.llm, texts, active)
        with db.session(self.s.db_path) as ses:
            for row, (slug, fit) in zip([*sigs, *charts], routes, strict=True):
                row = ses.get(type(row), row.id)
                row.channel = slug
                if isinstance(row, db.Signal):
                    row.fit = fit
                ses.add(row)
        return sum(slug != "none" for slug, _ in routes)

    def run(self) -> AgentResult:
        signals = self.collect_signals()  # free: Google Trends + RSS, every scan
        ok, left, needed = self.scan_budget_ok()
        if not ok:
            self.route_shared()
            added = self.extract_topics()  # still use trends already collected
            return AgentResult(
                summary=f"scan postponed: {left} searches left in today's YouTube quota, a scan needs {needed}",
                produced=added,
            )
        trends = self.collect()
        with db.session(self.s.db_path) as ses:
            for t in trends:
                db.upsert_trend(ses, t)
        routed = self.route_shared()
        added = self.extract_topics()
        shorts = sum(t.is_short for t in trends)
        return AgentResult(
            summary=f"{len(trends)} trending videos ({shorts} shorts) + {signals} news/search trends scanned, "
            f"{routed} shared trends routed, {added} new topics in the library",
            produced=added,
        )
