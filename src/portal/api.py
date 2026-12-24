"""Portal API: everything about every post — live pipeline, history, files — plus your actions.

Runs locally (`twin portal`, http://127.0.0.1:8100) and serves the built React app from
portal/dist. Bound to localhost only: it can approve uploads, so it is never exposed.
"""

import json
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import col, func, or_, select

from src import db
from src.agents.base import Context
from src.agents.manager import AGENTS, CycleBusy, Manager
from src.config import PROJECT_ROOT, Settings, get_settings
from src.db import VideoStatus

DIST = PROJECT_ROOT / "portal" / "dist"
NEEDS_YOU = (VideoStatus.awaiting_approval, VideoStatus.blocked, VideoStatus.failed)


def _title(v: db.Video) -> str:
    return (v.script or {}).get("title") or (v.plan or {}).get("working_title") or f"#{v.id}"


def _summary(v: db.Video) -> dict:
    return {
        "id": v.id,
        "format": v.format,
        "status": v.status,
        "title": _title(v),
        "error": v.error,
        "youtube_url": v.artifacts.get("youtube_url"),
        "thumbnail": v.artifacts.get("thumbnail"),
        "duration_s": v.artifacts.get("duration_s"),
        "created_at": v.created_at,
        "updated_at": v.updated_at,
    }


def _read_json(path: str | None) -> Any:
    try:
        return json.loads(Path(path).read_text()) if path else None
    except (OSError, ValueError):
        return None


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    app = FastAPI(title="AI Twin Studio portal")
    cycle_state: dict[str, Any] = {"running": False, "report": [], "error": None}

    def manager() -> Manager:
        return Manager(Context(s))

    # --- overview ------------------------------------------------------------------

    @app.get("/api/overview")
    def overview() -> dict:
        now = db.utcnow()
        with db.session(s.db_path) as ses:
            counts = db.status_counts(ses)
            by_format = dict(ses.exec(select(db.Video.format, func.count()).group_by(db.Video.format)).all())
            needs_you = [
                _summary(v)
                for v in ses.exec(
                    select(db.Video)
                    .where(col(db.Video.status).in_(NEEDS_YOU))
                    .order_by(col(db.Video.updated_at).desc())
                    .limit(20)
                )
            ]
            agents = []
            for name in AGENTS:
                last = ses.exec(
                    select(db.AgentRun).where(db.AgentRun.agent == name).order_by(col(db.AgentRun.id).desc())
                ).first()
                fails = ses.exec(
                    select(func.count()).where(
                        db.AgentRun.agent == name,
                        db.AgentRun.started_at >= now - timedelta(days=1),
                        col(db.AgentRun.ok).is_(False),
                    )
                ).one()
                agents.append({"name": name, "last": last, "failures_24h": fails})
            quota = {
                "short": {
                    "done": db.count_videos_since(ses, "short", now - timedelta(days=1)),
                    "target": s.shorts_per_day,
                    "period": "day",
                },
                "long": {
                    "done": db.count_videos_since(ses, "long", now - timedelta(days=7)),
                    "target": s.long_per_week,
                    "period": "week",
                },
                "community": {
                    "done": db.count_videos_since(ses, "community", now - timedelta(days=7)),
                    "target": s.community_per_week,
                    "period": "week",
                },
            }
            library = {
                "trends": ses.exec(select(func.count()).select_from(db.TrendItem)).one(),
                "ideas": ses.exec(select(func.count()).where(db.Topic.status == db.TopicStatus.idea)).one(),
            }
            published = ses.exec(select(func.count()).select_from(db.Publication)).one()
            twin_loops = len(db.twin_assets(ses, "face_loop"))
            events = ses.exec(select(db.VideoEvent).order_by(col(db.VideoEvent.id).desc()).limit(30)).all()
        return {
            "counts": counts,
            "by_format": by_format,
            "needs_you": needs_you,
            "agents": agents,
            "quota": quota,
            "library": library,
            "published": published,
            "twin": {"voice": (s.twin_path / "voice_ref.wav").exists(), "face_loops": twin_loops},
            "events": events,
            "cycle": cycle_state,
            "settings": {"niche": s.niche, "model": s.ollama_model, "account": s.youtube_account},
        }

    # --- content ------------------------------------------------------------------------

    @app.get("/api/content")
    def content(
        status: str | None = None,
        format: str | None = None,
        q: str | None = None,
        limit: int = Query(50, le=200),
        offset: int = 0,
    ) -> dict:
        query = select(db.Video)
        if status:
            query = query.where(db.Video.status == status)
        if format:
            query = query.where(db.Video.format == format)
        with db.session(s.db_path) as ses:
            items = list(ses.exec(query.order_by(col(db.Video.updated_at).desc())))
        if q:
            needle = q.lower()
            items = [v for v in items if needle in _title(v).lower() or needle in str(v.id)]
        return {"total": len(items), "items": [_summary(v) for v in items[offset : offset + limit]]}

    @app.get("/api/content/{video_id}")
    def content_detail(video_id: int) -> dict:
        with db.session(s.db_path) as ses:
            v = ses.get(db.Video, video_id)
            if v is None:
                raise HTTPException(404, "not found")
            topic = ses.get(db.Topic, v.topic_id) if v.topic_id else None
            sources = (
                list(ses.exec(select(db.TrendItem).where(col(db.TrendItem.yt_id).in_(topic.sources))))
                if topic and topic.sources
                else []
            )
            events = ses.exec(
                select(db.VideoEvent).where(db.VideoEvent.video_id == video_id).order_by(db.VideoEvent.id)
            ).all()
            pubs = ses.exec(select(db.Publication).where(db.Publication.video_id == video_id)).all()
        files = {
            k: p
            for k, p in v.artifacts.items()
            if isinstance(p, str) and p.startswith("/") and Path(p).is_file()
        }
        return {
            **_summary(v),
            "plan": v.plan,
            "script": v.script,
            "artifacts": v.artifacts,
            "files": files,
            "verify_report": _read_json(v.artifacts.get("verify_report")),
            "timeline": _read_json(v.artifacts.get("timeline")),
            "topic": topic,
            "trend_sources": sources,
            "events": events,
            "publications": pubs,
        }

    @app.get("/api/file")
    def file(path: str) -> FileResponse:
        """Serve a generated file (audio, video, image, captions) — only from inside data/."""
        target = Path(path).resolve()
        if not target.is_relative_to(s.data_path.resolve()) or not target.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(target)

    # --- your actions ---------------------------------------------------------------------

    @app.post("/api/content/{video_id}/{action}")
    def act(video_id: int, action: str) -> dict:
        with db.acting_as("you (portal)"):
            if action in ("approve", "reject"):
                with db.session(s.db_path) as ses:
                    v = ses.get(db.Video, video_id)
                if v is None:
                    raise HTTPException(404, "not found")
                verb = "posted" if action == "approve" and v.format == "community" else action
                return {"message": manager().apply_decision(verb, video_id)}
            if action == "unblock":
                with db.session(s.db_path) as ses:
                    v = ses.get(db.Video, video_id)
                    if v is None or v.status != VideoStatus.blocked:
                        raise HTTPException(409, f"#{video_id} is not blocked")
                    db.set_video_status(
                        ses,
                        video_id,
                        VideoStatus.verified,
                        artifacts={"verify_override": "portal"},
                        note="block overridden after manual review",
                    )
                return {"message": f"#{video_id} unblocked — it still needs your approval before upload"}
        raise HTTPException(400, f"unknown action {action}")

    @app.post("/api/cycle")
    def run_cycle() -> dict:
        if cycle_state["running"]:
            raise HTTPException(409, "a cycle is already running")

        def work():
            cycle_state.update(running=True, error=None)
            try:
                with db.acting_as("manager"):
                    cycle_state["report"] = manager().cycle()
            except CycleBusy as e:
                cycle_state["error"] = str(e)
            except Exception as e:
                cycle_state["error"] = f"{type(e).__name__}: {e}"
            finally:
                cycle_state["running"] = False

        threading.Thread(target=work, daemon=True).start()
        return {"message": "cycle started"}

    # --- agents, trends, library ----------------------------------------------------------

    @app.get("/api/runs")
    def runs(agent: str | None = None, limit: int = Query(100, le=500)) -> list[db.AgentRun]:
        query = select(db.AgentRun).order_by(col(db.AgentRun.id).desc()).limit(limit)
        if agent:
            query = query.where(db.AgentRun.agent == agent)
        with db.session(s.db_path) as ses:
            return list(ses.exec(query))

    @app.get("/api/events")
    def events(limit: int = Query(200, le=1000)) -> list[db.VideoEvent]:
        with db.session(s.db_path) as ses:
            return list(ses.exec(select(db.VideoEvent).order_by(col(db.VideoEvent.id).desc()).limit(limit)))

    @app.get("/api/trends")
    def trends(limit: int = Query(100, le=500), shorts: bool | None = None) -> list[db.TrendItem]:
        query = select(db.TrendItem).order_by(col(db.TrendItem.score).desc()).limit(limit)
        if shorts is not None:
            query = query.where(db.TrendItem.is_short == shorts)
        with db.session(s.db_path) as ses:
            return list(ses.exec(query))

    @app.get("/api/topics")
    def topics(
        status: str | None = None, q: str | None = None, limit: int = Query(200, le=1000)
    ) -> list[db.Topic]:
        query = select(db.Topic).order_by(col(db.Topic.score).desc()).limit(limit)
        if status:
            query = query.where(db.Topic.status == status)
        if q:
            query = query.where(or_(col(db.Topic.title).contains(q), col(db.Topic.angle).contains(q)))
        with db.session(s.db_path) as ses:
            return list(ses.exec(query))

    # --- the React app ----------------------------------------------------------------------

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            return FileResponse(DIST / "index.html")

    return app
