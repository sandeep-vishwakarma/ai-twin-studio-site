"""SQLite state shared by all agents (SQLModel).

Flow of records between agents:
  Identification  → TrendItem (raw trending YouTube videos) → Topic(status=idea)
  Planning        → Topic(status=planned) + Video(status=planned, plan=…)
  Post Maker      → Video scripted (+ thumbnail / community text)
  Content Verify  → Video verified | blocked
  Post Maker      → Video voiced → rendered
  Manager         → Video awaiting_approval → approved | rejected (your phone)
  Uploader        → Video published + Publication rows
Every agent run is logged in AgentRun. New tables come from SQLModel metadata;
columns added to existing tables are listed in ADDED_COLUMNS.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Column, UniqueConstraint, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Field, Session, SQLModel, col, create_engine, func, select, text


class VideoStatus(StrEnum):
    planned = "planned"  # Planning agent wrote the content plan
    scripted = "scripted"  # Post Maker wrote the script (or community post text)
    verified = "verified"  # Content Verify passed it (children, violence, nudity, legality, IT law)
    blocked = "blocked"  # Content Verify stopped it — reasons in `error`
    voiced = "voiced"  # cloned voice + Whisper QA passed, captions built
    rendered = "rendered"  # lip-sync + b-roll + composite done
    awaiting_approval = "awaiting_approval"  # sent to your phone
    approved = "approved"
    published = "published"
    rejected = "rejected"
    failed = "failed"


class TopicStatus(StrEnum):
    idea = "idea"  # in the library, not yet used
    planned = "planned"
    skipped = "skipped"


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


# --- Indian Standard Time: the studio's clock -------------------------------------------------------
# Timestamps are stored in UTC; every "day" (quotas, charts, digests) and every time shown to you is IST.
# Only YouTube's and the AI providers' own daily limits reset at midnight US Pacific (13:30 IST), which we
# can't change — they're shown in IST too.
def _ist():
    from zoneinfo import ZoneInfo

    return ZoneInfo("Asia/Kolkata")


def ist(dt: datetime | None = None) -> datetime:
    """`dt` (UTC; naive = UTC) — or now — in IST."""
    dt = dt or utcnow()
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(_ist())


def ist_date(dt: datetime | None = None) -> str:
    """The IST calendar date (YYYY-MM-DD) of `dt` (or today)."""
    return ist(dt).date().isoformat()


def ist_day_start(now: datetime | None = None) -> datetime:
    """Midnight IST today, as an aware UTC datetime (for comparing with stored timestamps)."""
    return ist(now).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def quota_since(days: int, now: datetime | None = None) -> datetime:
    """Start of a quota period of `days` IST calendar days ending today: 1 = since midnight IST,
    7 = today and the 6 days before."""
    return ist_day_start(now) - timedelta(days=max(1, days) - 1)


def ist_clock(dt: datetime | None) -> str:
    return f"{ist(dt):%H:%M} IST" if dt else ""


def parse_iso(value: str) -> datetime:
    """ISO time from KV/artifacts; naive values are UTC."""
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class TwinAsset(SQLModel, table=True):
    __tablename__ = "twin_assets"
    id: int | None = Field(default=None, primary_key=True)
    kind: str = Field(index=True)  # voice_ref | face_loop
    path: str = Field(unique=True)
    source: str
    start_s: float
    duration_s: float
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class TrendItem(SQLModel, table=True):
    """A trending YouTube video seen by the Identification agent (metadata only, never the media)."""

    __tablename__ = "trend_items"
    id: int | None = Field(default=None, primary_key=True)
    yt_id: str = Field(unique=True)
    title: str
    channel_title: str = ""
    published_at: datetime
    duration_s: int = 0
    is_short: bool = False
    views: int = 0
    likes: int = 0
    comments: int = 0
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    category_id: str = ""
    source: str = ""  # e.g. "chart:US:28" or "search:AI tools"
    views_per_hour: float = 0
    engagement: float = 0
    score: float = Field(default=0, index=True)
    first_seen_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    analysed_at: datetime | None = None  # when it was last fed to topic extraction
    channel: str = Field(default="", index=True)  # the one channel a shared chart trend was routed to


class Signal(SQLModel, table=True):
    """A trend outside YouTube: a Google Trends India search spike or a news/official RSS item."""

    __tablename__ = "signals"
    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(unique=True)  # url or source+title, for de-duplication
    source: str = Field(index=True)  # "gtrends:IN" | "rss:<feed url>"
    title: str
    summary: str = ""
    url: str = ""
    traffic: int = 0  # Google Trends' approximate searches
    published_at: datetime | None = None
    channel: str = Field(default="", index=True)  # routed to ("" = not yet, "none" = fits no channel)
    fit: float = 0
    first_seen_at: datetime = Field(default_factory=utcnow)
    analysed_at: datetime | None = None


class TrendingReel(SQLModel, table=True):
    """A Short breaking out in one of our channels' niches (metadata only, never the media)."""

    __tablename__ = "trending_reels"
    id: int | None = Field(default=None, primary_key=True)
    yt_id: str = Field(unique=True)
    channel: str = Field(index=True)  # OUR channel it was found for — each reel feeds one channel only
    source_channel_id: str = ""
    source_channel: str = ""  # its creator's channel name
    title: str
    description: str = ""
    published_at: datetime
    duration_s: int = 0
    views: int = 0
    likes: int = 0
    comments: int = 0
    subscribers: int = 0
    prev_views: int = 0
    prev_at: datetime | None = None
    views_per_hour: float = 0
    outlier: float = 0  # views ÷ the creator's subscribers: a small channel's video beating its size
    acceleration: float = 1  # views/hour now ÷ views/hour at the previous check
    score: float = Field(default=0, index=True)
    hook_style: str = ""
    format: str = ""
    angle: str = ""
    status: str = Field(default="new", index=True)  # new | used | ignored
    found_via: str = ""  # benchmark:<channel> | search:<keyword> | chart
    first_seen_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Channel(SQLModel, table=True):
    """One YouTube channel of the network: its niche, language, voice, volume and priority.
    Logic lives in src/channels.py; seeded on first run from the old per-language settings."""

    __tablename__ = "channels"
    slug: str = Field(primary_key=True)  # e.g. "aiguru-hi"
    name: str  # shown on videos and in the portal
    handle: str = ""  # @handle, for the end card
    language: str = "hi"  # every new channel is Hindi unless you change it
    enabled: bool = True
    priority_rank: int = Field(default=100, index=True)  # 1 = made first
    niche: str = ""
    description: str = ""  # the channel's own description: its promise to viewers (fed to the writers)
    logo_path: str = ""  # data/channels/<slug>/logo.png — shown in the portal and next to the name on videos
    banner_path: str = ""  # data/channels/<slug>/banner.jpg — the channel art (2560×1440)
    content_type: str = "explainer"  # explainer (trends → how-to videos) | story (serial cartoon chapters)
    art_style: str = ""  # story channels: one illustration style for every image
    made_for_kids: bool = False  # YouTube's COPPA declaration; True only for content aimed at children
    youtube_category: str = ""  # "" = Settings' default (28 Science & Tech); stories use 1 (Film & Animation)
    audience: str = ""
    writing_style_extra: str = ""  # added to the language's writing style
    shorts_per_day: int = 1
    min_shorts_per_day: int = 1  # guaranteed before higher-ranked channels get extra
    long_per_week: int = 0
    community_per_week: int = 0
    trend_queries: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    # trend routing & trending reels (src/agents/router.py, src/agents/reels.py)
    topic_include: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    topic_exclude: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    rss_feeds: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    reel_keywords: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    benchmark_channels: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    reel_scan_every_hours: float = 0  # 0 = from your priority rank (top channels more often)
    voice_mode: str = "own"  # own = your cloned voice | ai = preset voice (YouTube AI label)
    ai_voice: str = ""  # Kokoro voice id when voice_mode = ai
    voice_ref: str = ""  # your reference clip for this channel ("" = your main one for the language)
    voice_exaggeration: float = 0.35  # delivery energy (0 flat … 1 very expressive)
    voice_speed: float = 1.0
    voice_tempo: float = 1.0  # own-voice character (src/audio/fx.py): 1.08 = 8% faster
    voice_pitch: float = 0.0  # semitones; −1.2 = a little deeper
    voice_reverb: float = 0.0  # 0 dry … 1 soft "mystery" room
    music_volume: float = 0.0  # background music dB under the voice; 0 = the global setting
    presenter_name: str = ""
    intro: str = ""  # spoken after the hook; {name} = presenter, {channel} = channel name
    cta: str = ""  # end-card text ("" = the language default)
    accent_color: str = "#FFD400"
    show_name_bug: bool = True  # channel name in the corner of every video
    presenter_enabled: bool = False  # your cut-out photo as the presenter (data/twin/presenter/cutouts)
    token_file: str = ""  # secrets/… OAuth token for this channel
    publish_mode: str = (
        "veto_window"  # manual | veto_window (auto after veto_minutes unless you reject) | auto
    )
    veto_minutes: int = 60
    min_upload_gap_hours: float = 3  # auto-published uploads per channel are spaced at least this far apart
    boost_until: str = ""  # ISO time; until then the scheduler treats this channel as rank 0
    paused_reason: str = ""
    risk_tier: str = "low"  # low | medium | high
    desk: str = ""  # specialist desk (src/desks): "" = the default for this channel
    series_name: str = ""  # a running series ("कार की असली बात"): playlist + "भाग N" in descriptions
    series_playlist_id: str = ""  # created on the first upload of the series
    visual_mode: str = ""  # "" = stock footage + slides; "animation" = 3D scenes for Shorts (src/render/anim)
    created_at: datetime = Field(default_factory=utcnow)


class StorySeries(SQLModel, table=True):
    """A serial for a story channel: recurring characters (with fixed looks, so every image matches),
    one art style, and a running summary so each new chapter continues the last one."""

    __tablename__ = "story_series"
    id: int | None = Field(default=None, primary_key=True)
    channel: str = Field(index=True)
    title: str
    premise: str
    characters: list[dict] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )  # name/role/look
    art_style: str = ""
    planned_chapters: int = 30
    chapters_done: int = 0
    story_so_far: str = ""  # one line per chapter
    last_cliffhanger: str = ""
    status: str = Field(default="active", index=True)  # active | finished
    created_at: datetime = Field(default_factory=utcnow)


class Topic(SQLModel, table=True):
    """The content library: ideas the Planning agent can pick from."""

    __tablename__ = "topics"
    id: int | None = Field(default=None, primary_key=True)
    title: str
    niche: str
    angle: str = ""
    why_trending: str = ""
    format: str = "short"  # short | long | community
    language: str = Field(default="en", index=True)
    channel: str = Field(default="", index=True)  # Channel.slug
    score: float = Field(default=0, index=True)
    status: TopicStatus = Field(default=TopicStatus.idea, index=True)
    sources: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))  # yt ids
    fingerprint: str = Field(unique=True)  # normalised title, for de-duplication
    created_at: datetime = Field(default_factory=utcnow)


class Video(SQLModel, table=True):
    """One content item: a short, a long video or a community post."""

    __tablename__ = "videos"
    id: int | None = Field(default=None, primary_key=True)
    topic_id: int | None = Field(default=None, foreign_key="topics.id")
    format: str = "short"  # short | long | community
    language: str = Field(default="en", index=True)
    channel: str = Field(default="", index=True)  # Channel.slug
    status: VideoStatus = Field(default=VideoStatus.planned, index=True)
    plan: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    script: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    artifacts: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    error: str | None = None
    reject_reason: str | None = None  # why you rejected it — feeds the learning loop
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class VideoEvent(SQLModel, table=True):
    """History of every content item: each status change, who made it, and why."""

    __tablename__ = "video_events"
    id: int | None = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="videos.id", index=True)
    at: datetime = Field(default_factory=utcnow)
    status: str
    actor: str  # agent name, or "you (phone)" / "you (cli)" / "you (portal)"
    note: str = ""


class Publication(SQLModel, table=True):
    __tablename__ = "publications"
    __table_args__ = (UniqueConstraint("video_id", "platform"),)
    id: int | None = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="videos.id")
    platform: str  # youtube | youtube_community
    external_id: str | None = None
    url: str | None = None
    status: str = "pending"  # pending | published | failed
    error: str | None = None
    published_at: datetime | None = None
    views: int | None = None  # refreshed by the analytics agent
    likes: int | None = None
    comments: int | None = None
    stats_at: datetime | None = None


class AgentRun(SQLModel, table=True):
    __tablename__ = "agent_runs"
    id: int | None = Field(default=None, primary_key=True)
    agent: str = Field(index=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    ok: bool = False
    summary: str = ""
    error: str | None = None


class AICall(SQLModel, table=True):
    """One writing step sent to an AI model (cloud or this Mac) — for the portal's AI writer page."""

    __tablename__ = "ai_calls"
    id: int | None = Field(default=None, primary_key=True)
    at: datetime = Field(default_factory=utcnow, index=True)
    provider: str = Field(index=True)  # gemini | groq:<model> | mac
    model: str = ""
    task: str = ""  # schema name, e.g. FactSheet, ShortScript, SafetyReview
    video_id: int | None = None
    requests: int = 1  # HTTP requests, fix attempts included
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    ok: bool = True
    note: str = ""  # why it fell back / failed
    request: str = ""  # what was sent: system prompt + messages (JSON), for the portal's call details
    response: str = ""  # what came back: every reply, fix attempts included (or the error)


class KV(SQLModel, table=True):
    """Small bits of agent state (Telegram update offset, …)."""

    __tablename__ = "kv"
    key: str = Field(primary_key=True)
    value: str


# Who is changing things right now — set by the Manager per agent, and by the CLI / portal / phone.
current_actor: ContextVar[str] = ContextVar("current_actor", default="system")


@contextmanager
def acting_as(actor: str) -> Iterator[None]:
    token = current_actor.set(actor)
    try:
        yield
    finally:
        current_actor.reset(token)


def log_event(s: Session, video_id: int, status: str, note: str = "") -> None:
    s.add(VideoEvent(video_id=video_id, status=status, actor=current_actor.get(), note=note[:2000]))


# Columns added after a table first shipped: (table, column, SQL type + default). Applied once each,
# only when missing — new databases already get them from the SQLModel definitions above.
ADDED_COLUMNS: list[tuple[str, str, str]] = [
    ("channels", "desk", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "visual_mode", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "presenter_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
    ("channels", "voice_tempo", "FLOAT NOT NULL DEFAULT 1.0"),
    ("channels", "voice_pitch", "FLOAT NOT NULL DEFAULT 0.0"),
    ("channels", "voice_reverb", "FLOAT NOT NULL DEFAULT 0.0"),
    ("channels", "music_volume", "FLOAT NOT NULL DEFAULT 0.0"),
    ("topics", "language", "VARCHAR NOT NULL DEFAULT 'en'"),
    ("videos", "language", "VARCHAR NOT NULL DEFAULT 'en'"),
    ("videos", "reject_reason", "VARCHAR"),
    ("publications", "views", "INTEGER"),
    ("publications", "likes", "INTEGER"),
    ("publications", "comments", "INTEGER"),
    ("publications", "stats_at", "DATETIME"),
    ("topics", "channel", "VARCHAR NOT NULL DEFAULT ''"),
    ("videos", "channel", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "min_upload_gap_hours", "FLOAT NOT NULL DEFAULT 3"),
    ("channels", "boost_until", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "topic_include", "JSON NOT NULL DEFAULT '[]'"),
    ("channels", "topic_exclude", "JSON NOT NULL DEFAULT '[]'"),
    ("channels", "rss_feeds", "JSON NOT NULL DEFAULT '[]'"),
    ("channels", "reel_keywords", "JSON NOT NULL DEFAULT '[]'"),
    ("channels", "benchmark_channels", "JSON NOT NULL DEFAULT '[]'"),
    ("channels", "reel_scan_every_hours", "FLOAT NOT NULL DEFAULT 0"),
    ("trend_items", "channel", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "description", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "logo_path", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "banner_path", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "content_type", "VARCHAR NOT NULL DEFAULT 'explainer'"),
    ("channels", "art_style", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "made_for_kids", "BOOLEAN NOT NULL DEFAULT 0"),
    ("channels", "youtube_category", "VARCHAR NOT NULL DEFAULT ''"),
    ("ai_calls", "request", "TEXT NOT NULL DEFAULT ''"),
    ("ai_calls", "response", "TEXT NOT NULL DEFAULT ''"),
    ("channels", "series_name", "VARCHAR NOT NULL DEFAULT ''"),
    ("channels", "series_playlist_id", "VARCHAR NOT NULL DEFAULT ''"),
]

# Before channels, the language code was the channel: en → the English channel, hi → the Hindi channel (slug aiguru-hi, now Daily News World).
LEGACY_CHANNEL_SQL = "CASE language WHEN 'hi' THEN 'aiguru-hi' ELSE 'main-en' END"


def legacy_channel(language: str) -> str:
    return "aiguru-hi" if language == "hi" else "main-en"


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON")
    cur.execute("PRAGMA journal_mode = WAL")
    cur.close()


_engines: dict[Path, Engine] = {}


def engine_for(db_path: Path) -> Engine:
    if db_path not in _engines:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        eng = create_engine(f"sqlite:///{db_path}")
        SQLModel.metadata.create_all(eng)
        migrate(eng)
        _engines[db_path] = eng
    return _engines[db_path]


def migrate(eng: Engine) -> int:
    added = 0
    with eng.begin() as conn:
        for table, column, ddl in ADDED_COLUMNS:
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                added += 1
        # rows from before channels existed belong to the channel their language used to mean
        for table in ("topics", "videos"):
            conn.exec_driver_sql(f"UPDATE {table} SET channel = {LEGACY_CHANNEL_SQL} WHERE channel = ''")
        # topic de-duplication is per channel: "title" / "hi:title" → "<channel>:title"
        conn.exec_driver_sql(
            "UPDATE topics SET fingerprint = channel || ':' || "
            "CASE WHEN fingerprint LIKE 'hi:%' THEN substr(fingerprint, 4) ELSE fingerprint END "
            "WHERE fingerprint NOT LIKE channel || ':%'"
        )
    return added


@contextmanager
def session(db_path: Path) -> Iterator[Session]:
    with Session(engine_for(db_path), expire_on_commit=False) as s:
        yield s
        s.commit()


# --- twin assets --------------------------------------------------------------


def replace_twin_assets(s: Session, assets: list[dict[str, Any]]) -> None:
    """Re-ingesting replaces the whole twin, so the set in the DB always matches disk."""
    s.exec(text("DELETE FROM twin_assets"))
    s.add_all(TwinAsset(**a) for a in assets)
    s.flush()


def twin_assets(s: Session, kind: str | None = None) -> list[TwinAsset]:
    q = select(TwinAsset).order_by(TwinAsset.id)
    if kind:
        q = q.where(TwinAsset.kind == kind)
    return list(s.exec(q))


# --- trends & topics ------------------------------------------------------------


def upsert_trend(s: Session, item: TrendItem) -> TrendItem:
    """Insert a new trend, or refresh the counters/score of one seen before."""
    existing = s.exec(select(TrendItem).where(TrendItem.yt_id == item.yt_id)).first()
    if existing is None:
        s.add(item)
        s.flush()
        return item
    for field in ("title", "views", "likes", "comments", "views_per_hour", "engagement", "score", "tags"):
        setattr(existing, field, getattr(item, field))
    existing.updated_at = utcnow()
    s.add(existing)
    s.flush()
    return existing


def topic_fingerprint(title: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", title.lower()).split())


def add_topic(s: Session, title: str, niche: str, **fields: Any) -> Topic | None:
    """Returns the new topic, or None if an equivalent topic already exists on the same channel."""
    fields.setdefault("channel", legacy_channel(fields.get("language", "en")))
    fp = f"{fields['channel']}:{topic_fingerprint(title)}"
    if s.exec(select(Topic).where(Topic.fingerprint == fp)).first():
        return None
    topic = Topic(title=title, niche=niche, fingerprint=fp, **fields)
    s.add(topic)
    s.flush()
    return topic


def recent_topic_titles(s: Session, limit: int = 200, channel: str | None = None) -> list[str]:
    q = select(Topic.title).order_by(col(Topic.id).desc()).limit(limit)
    if channel:
        q = q.where(Topic.channel == channel)
    return list(s.exec(q))


def best_ideas(s: Session, fmt: str, limit: int, channel: str) -> list[Topic]:
    q = (
        select(Topic)
        .where(Topic.status == TopicStatus.idea, Topic.format == fmt, Topic.channel == channel)
        .order_by(col(Topic.score).desc())
        .limit(limit)
    )
    return list(s.exec(q))


# --- videos ---------------------------------------------------------------------


def create_video(
    s: Session,
    topic_id: int | None,
    fmt: str = "short",
    plan: dict | None = None,
    language: str = "en",
    channel: str = "",
) -> Video:
    channel = channel or legacy_channel(language)
    video = Video(topic_id=topic_id, format=fmt, plan=plan, language=language, channel=channel)
    s.add(video)
    s.flush()
    log_event(s, video.id, VideoStatus.planned, "content plan written")
    return video


class StatusLocked(RuntimeError):
    """An agent tried to move a video that is already published, or that you rejected / skipped."""


FINAL = {VideoStatus.published, VideoStatus.rejected}


def may_change(current: VideoStatus, actor: str) -> bool:
    """Published is final for everyone. Rejected / skipped is final for agents; you can still Retry it."""
    if current == VideoStatus.published:
        return False
    if current == VideoStatus.rejected:
        return actor.startswith("you")
    return True


def set_video_status(
    s: Session,
    video_id: int,
    status: VideoStatus | str,
    *,
    error: str | None = None,
    artifacts: dict[str, Any] | None = None,
    script: dict | None = None,
    note: str = "",
) -> Video:
    status = VideoStatus(status)  # raises ValueError on unknown status
    video = s.get(Video, video_id)
    if video is None:
        raise KeyError(f"video {video_id} not found")
    if status != video.status and not may_change(video.status, current_actor.get()):
        # e.g. a long render finishing after you skipped the video, or a re-render of something already
        # on YouTube: the agent's late result is dropped instead of bringing the video back
        raise StatusLocked(f"#{video_id} is {video.status.value}; only you can change that (Retry)")
    video.status = status
    video.error = error
    video.artifacts = {**video.artifacts, **(artifacts or {})}  # reassign so the JSON column is marked dirty
    if script is not None:
        video.script = script
        # A dict edited in place and passed back is the same object, so SQLAlchemy wouldn't see a change.
        flag_modified(video, "script")
    video.updated_at = utcnow()
    s.add(video)
    log_event(s, video_id, status, note or error or "")
    s.flush()
    return video


def videos_with_status(s: Session, status: VideoStatus, fmt: str | None = None) -> list[Video]:
    q = select(Video).where(Video.status == status).order_by(Video.id)
    if fmt:
        q = q.where(Video.format == fmt)
    return list(s.exec(q))


def count_videos_since(s: Session, fmt: str, since: datetime, channel: str) -> int:
    """Items of a format on one channel created since `since`, excluding failed/rejected ones."""
    q = select(func.count()).where(
        Video.format == fmt,
        Video.channel == channel,
        Video.created_at >= since,
        col(Video.status).not_in([VideoStatus.failed, VideoStatus.rejected]),
    )
    return s.exec(q).one()


UNFINISHED = (
    VideoStatus.planned,
    VideoStatus.scripted,
    VideoStatus.verified,
    VideoStatus.voiced,
    VideoStatus.rendered,
    VideoStatus.awaiting_approval,
    VideoStatus.approved,
)


def count_unfinished(s: Session, fmt: str, channel: str) -> int:
    """Items of a format on one channel still in the production line (planned … approved, not yet up)."""
    q = select(func.count()).where(
        Video.format == fmt, Video.channel == channel, col(Video.status).in_(UNFINISHED)
    )
    return s.exec(q).one()


def status_counts(s: Session) -> dict[str, int]:
    rows = s.exec(select(Video.status, func.count()).group_by(Video.status))
    return {str(status): n for status, n in rows}


# --- agent runs & kv --------------------------------------------------------------


def last_successful_run(s: Session, agent: str) -> AgentRun | None:
    q = select(AgentRun).where(AgentRun.agent == agent, AgentRun.ok).order_by(col(AgentRun.id).desc())
    return s.exec(q).first()


def kv_get(s: Session, key: str, default: str = "") -> str:
    row = s.get(KV, key)
    return row.value if row else default


def kv_set(s: Session, key: str, value: str) -> None:
    s.merge(KV(key=key, value=value))
    s.flush()


# --- YouTube API quota (resets at midnight Pacific time) ---------------------------------
# Google's rules since 2026 (developers.google.com/youtube/v3/determine_quota_cost): videos.insert and
# search.list each have their own bucket (default 100 calls/day, 1 per call); every other method shares the
# general pool (default 10,000 units/day).

YOUTUBE_DAILY_UNITS = 10_000
COST = {"search": 1, "list": 1, "upload": 1, "thumbnail": 50, "update": 50, "insert": 50}
BUCKETS = ("units", "upload", "search")
_BUCKET_KEY = {"units": "yt_quota", "upload": "yt_uploads", "search": "yt_searches"}


def _quota_day() -> str:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


def youtube_reset_at(now: datetime | None = None) -> datetime:
    """Next midnight US Pacific (when YouTube's daily quota resets) as aware UTC — 13:30 IST in winter,
    12:30 IST in US summer time."""
    from zoneinfo import ZoneInfo

    pt = (now or utcnow()).astimezone(ZoneInfo("America/Los_Angeles"))
    nxt = (pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return nxt.astimezone(UTC)


def quota_used(s: Session, bucket: str = "units") -> int:
    return int(kv_get(s, f"{_BUCKET_KEY[bucket]}:{_quota_day()}", "0"))


def quota_spend(s: Session, units: int, bucket: str = "units") -> None:
    kv_set(s, f"{_BUCKET_KEY[bucket]}:{_quota_day()}", str(quota_used(s, bucket) + units))


def quota_limit(settings, bucket: str = "units") -> int:
    return {
        "units": settings.youtube_daily_units,
        "upload": settings.youtube_daily_uploads,
        "search": settings.youtube_daily_searches,
    }[bucket]


def quota_left(s: Session, settings, bucket: str = "units") -> int:
    return max(0, quota_limit(settings, bucket) - quota_used(s, bucket))
