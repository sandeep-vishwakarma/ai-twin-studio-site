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
column changes to existing tables are appended to MIGRATIONS.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Column, UniqueConstraint, event
from sqlalchemy.engine import Engine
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


class Topic(SQLModel, table=True):
    """The content library: ideas the Planning agent can pick from."""

    __tablename__ = "topics"
    id: int | None = Field(default=None, primary_key=True)
    title: str
    niche: str
    angle: str = ""
    why_trending: str = ""
    format: str = "short"  # short | long | community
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
    status: VideoStatus = Field(default=VideoStatus.planned, index=True)
    plan: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    script: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    artifacts: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    error: str | None = None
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


class AgentRun(SQLModel, table=True):
    __tablename__ = "agent_runs"
    id: int | None = Field(default=None, primary_key=True)
    agent: str = Field(index=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    ok: bool = False
    summary: str = ""
    error: str | None = None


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


# Column additions to existing tables, applied once each (tracked in PRAGMA user_version).
MIGRATIONS: list[str] = []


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
    with eng.begin() as conn:
        version = conn.exec_driver_sql("PRAGMA user_version").scalar() or 0
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.exec_driver_sql(sql)
            conn.exec_driver_sql(f"PRAGMA user_version = {i}")
    return len(MIGRATIONS)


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
    """Returns the new topic, or None if an equivalent topic already exists."""
    fp = topic_fingerprint(title)
    if s.exec(select(Topic).where(Topic.fingerprint == fp)).first():
        return None
    topic = Topic(title=title, niche=niche, fingerprint=fp, **fields)
    s.add(topic)
    s.flush()
    return topic


def recent_topic_titles(s: Session, limit: int = 200) -> list[str]:
    return list(s.exec(select(Topic.title).order_by(col(Topic.id).desc()).limit(limit)))


def best_ideas(s: Session, fmt: str, limit: int) -> list[Topic]:
    q = (
        select(Topic)
        .where(Topic.status == TopicStatus.idea, Topic.format == fmt)
        .order_by(col(Topic.score).desc())
        .limit(limit)
    )
    return list(s.exec(q))


# --- videos ---------------------------------------------------------------------


def create_video(s: Session, topic_id: int | None, fmt: str = "short", plan: dict | None = None) -> Video:
    video = Video(topic_id=topic_id, format=fmt, plan=plan)
    s.add(video)
    s.flush()
    log_event(s, video.id, VideoStatus.planned, "content plan written")
    return video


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
    video.status = status
    video.error = error
    video.artifacts = {**video.artifacts, **(artifacts or {})}  # reassign so the JSON column is marked dirty
    if script is not None:
        video.script = script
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


def count_videos_since(s: Session, fmt: str, since: datetime) -> int:
    """Items of a format created since `since`, excluding failed/rejected ones."""
    q = select(func.count()).where(
        Video.format == fmt,
        Video.created_at >= since,
        col(Video.status).not_in([VideoStatus.failed, VideoStatus.rejected]),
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
