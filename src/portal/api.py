"""Portal API: everything about every post — live pipeline, history, files — plus your actions.

Runs locally (`twin portal`, http://127.0.0.1:8100) and serves the built React app from
portal/dist. Bound to localhost only: it can approve uploads, so it is never exposed.
"""

import json
import re
import subprocess
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import col, func, or_, select

from src import autopilot, channels, db, progress
from src.agents.base import Context
from src.agents.manager import AGENTS, CycleBusy, Manager
from src.config import PROJECT_ROOT, Settings, get_settings
from src.db import VideoStatus
from src.languages import LANGS
from src.planner.guardrails import code_problems
from src.portal import eta, settings_store, stats

DIST = PROJECT_ROOT / "portal" / "dist"
NEEDS_YOU = (VideoStatus.awaiting_approval, VideoStatus.blocked, VideoStatus.failed)


def _youtube_id(url: str | None) -> str | None:
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", url or "")
    return m.group(1) if m else None


def _title(v: db.Video) -> str:
    raw = (v.script or {}).get("title") or (v.plan or {}).get("working_title") or f"#{v.id}"
    return raw.replace("**", "").strip("*_# ").strip()


def _summary(v: db.Video) -> dict:
    return {
        "id": v.id,
        "format": v.format,
        "language": v.language,
        "channel": v.channel,
        "status": v.status,
        "reject_reason": v.reject_reason,
        "title": _title(v),
        "error": v.error,
        "youtube_url": v.artifacts.get("youtube_url"),
        "auto_publish_at": v.artifacts.get("auto_publish_at")
        if v.status == VideoStatus.awaiting_approval
        else None,
        "thumbnail": v.artifacts.get("thumbnail") or v.artifacts.get("preview"),
        "duration_s": v.artifacts.get("duration_s"),
        "created_at": v.created_at,
        "updated_at": v.updated_at,
    }


def _reads_code(script: dict | None) -> bool:
    """True when a saved script's narration has code, JSON or URLs in it (short or chaptered long)."""
    if not isinstance(script, dict):
        return False
    segs = list(script.get("segments") or [])
    for ch in script.get("chapters") or []:
        segs += ch.get("segments") or []
    return any(code_problems(str(seg.get("narration", ""))) for seg in segs if isinstance(seg, dict))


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
            quota = {}
            for ch in channels.active(s):  # your priority order
                for fmt, (target, days) in channels.quotas(ch).items():
                    if target:
                        quota[f"{fmt}_{ch.slug}"] = {
                            "done": db.count_videos_since(ses, fmt, db.quota_since(days, now), ch.slug),
                            "target": target,
                            "period": "day" if days == 1 else "week",
                            "channel": ch.name,
                            "format": fmt,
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
        language: str | None = None,
        channel: str | None = None,
        q: str | None = None,
        limit: int = Query(50, le=200),
        offset: int = 0,
    ) -> dict:
        query = select(db.Video)
        if status:
            query = query.where(db.Video.status == status)
        if format:
            query = query.where(db.Video.format == format)
        if language:
            query = query.where(db.Video.language == language)
        if channel:
            query = query.where(db.Video.channel == channel)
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
            "posts_page": _posts_page(v.channel) if v.format == "community" else None,
        }

    def _posts_page(slug: str) -> str | None:
        """The channel's Posts tab, where you create community posts (the API can't post them)."""
        key = f"channel_id:{slug}"
        with db.session(s.db_path) as ses:
            cid = db.kv_get(ses, key)
        if not cid:
            try:
                from src.services.youtube import YouTubePublisher

                cid = YouTubePublisher.from_settings(s, slug).channel()["id"]
            except Exception:  # not signed in for this channel
                return None
            with db.session(s.db_path) as ses:
                db.kv_set(ses, key, cid)
        return f"https://www.youtube.com/channel/{cid}/posts"

    @app.get("/api/file")
    def file(path: str) -> FileResponse:
        """Serve a generated file (audio, video, image, captions) — only from inside data/."""
        target = Path(path).resolve()
        if not target.is_relative_to(s.data_path.resolve()) or not target.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(target)

    # --- your actions ---------------------------------------------------------------------

    @app.post("/api/content/{video_id}/{action}")
    def act(video_id: int, action: str, reason: str | None = None, url: str | None = None) -> dict:
        with db.acting_as("you (portal)"):
            if action == "link":
                return _link_post(video_id, url or "")
            if action in ("approve", "reject"):
                with db.session(s.db_path) as ses:
                    v = ses.get(db.Video, video_id)
                if v is None:
                    raise HTTPException(404, "not found")
                verb = "posted" if action == "approve" and v.format == "community" else action
                return {"message": manager().apply_decision(verb, video_id, reason)}
            if action == "reason" and reason:
                return {"message": manager().set_reject_reason(video_id, reason)}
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
            if action == "retry":
                with db.session(s.db_path) as ses:
                    v = ses.get(db.Video, video_id)
                    if v is None or v.status not in (
                        VideoStatus.failed,
                        VideoStatus.blocked,
                        VideoStatus.rejected,
                    ):
                        raise HTTPException(
                            409, f"#{video_id} can only be retried when failed, blocked or rejected"
                        )
                    err = (v.error or "").lower()
                    # voice / render problems keep the approved script; anything else is rewritten from the plan
                    stage = (
                        VideoStatus.verified if err.startswith(("voice", "render")) else VideoStatus.planned
                    )
                    # ...unless the script reads code aloud (#173: a JSON body): re-voicing that fails again
                    if stage == VideoStatus.verified and _reads_code(v.script):
                        stage = VideoStatus.planned
                    # a long script that was only too long keeps its chapters: the retry re-assembles
                    # and trims them in seconds instead of rewriting for half an hour
                    too_long = "total runtime" in err and "long script" in err
                    if stage == VideoStatus.planned and not too_long:  # rewrite: drop chapters saved earlier
                        (s.videos_path / f"{video_id:05d}" / "chapters_partial.json").unlink(missing_ok=True)
                    db.set_video_status(
                        ses, video_id, stage, note=f"retry requested from the portal (was {v.status})"
                    )
                return {"message": f"#{video_id} will be redone from the {stage.value} stage on the next run"}
            if action == "skip":
                with db.session(s.db_path) as ses:
                    v = ses.get(db.Video, video_id)
                    if v is None or v.status == VideoStatus.published:
                        raise HTTPException(409, "published items can't be skipped")
                    db.set_video_status(ses, video_id, VideoStatus.rejected, note="skipped from the portal")
                return {"message": f"#{video_id} skipped"}
        raise HTTPException(400, f"unknown action {action}")

    def _link_post(video_id: int, url: str) -> dict:
        """Save the link of a community post you made on YouTube (and mark it posted)."""
        url = url.strip()
        host = urlparse(url).hostname or ""
        if urlparse(url).scheme != "https" or not (host == "youtu.be" or host.endswith("youtube.com")):
            raise HTTPException(400, "paste the post's YouTube link (https://www.youtube.com/post/…)")
        with db.session(s.db_path) as ses:
            v = ses.get(db.Video, video_id)
            if v is None or v.format != "community":
                raise HTTPException(409, "links can only be added to community posts")
            waiting = v.status == VideoStatus.awaiting_approval
        if waiting:
            manager().apply_decision("posted", video_id, None)
        with db.session(s.db_path) as ses:
            v = ses.get(db.Video, video_id)
            v.artifacts = {**v.artifacts, "youtube_url": url}
            ses.add(v)
            pub = ses.exec(
                select(db.Publication).where(
                    db.Publication.video_id == video_id, db.Publication.platform == "youtube_community"
                )
            ).first() or db.Publication(video_id=video_id, platform="youtube_community", status="published")
            pub.url = url
            pub.external_id = url.rstrip("/").rsplit("/", 1)[-1][:64]
            ses.add(pub)
            db.log_event(ses, video_id, v.status.value, f"post link added: {url}")
        return {"message": f"#{video_id} linked to {url}"}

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

    # --- control: run agents (in their own process), autopilot, logs, settings -----------------

    jobs: dict[str, dict[str, Any]] = {}

    def spawn(key: str, args: list[str]) -> dict:
        job = jobs.get(key)
        if job and job["proc"].poll() is None:
            raise HTTPException(409, f"{key} is already running")
        log_path = s.data_path / "logs" / "portal-actions.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as log:
            log.write(f"\n=== {db.ist():%Y-%m-%d %H:%M:%S} IST  twin {' '.join(args)}\n")
            proc = subprocess.Popen(  # own process: models never stay loaded in the portal
                [str(autopilot.twin_binary()), *args], cwd=PROJECT_ROOT, stdout=log, stderr=subprocess.STDOUT
            )
        jobs[key] = {"proc": proc, "started": db.utcnow()}
        return {"message": f"started {key}"}

    def job_states() -> dict[str, dict]:
        return {
            k: {"running": j["proc"].poll() is None, "exit": j["proc"].poll(), "started": j["started"]}
            for k, j in jobs.items()
        }

    @app.post("/api/agents/{name}/run")
    def run_agent(name: str) -> dict:
        if name == "cycle":
            return spawn("cycle", ["run"])
        if name not in AGENTS:
            raise HTTPException(404, f"unknown agent {name}")
        return spawn(name, ["agent", name])

    @app.get("/api/jobs")
    def get_jobs() -> dict:
        return job_states()

    @app.get("/api/autopilot")
    def autopilot_status() -> dict:
        return autopilot.status()

    @app.post("/api/autopilot/{action}")
    def autopilot_toggle(action: str) -> dict:
        background = ["manager", "approvals"]  # the portal itself keeps running
        if action == "resume":
            autopilot.install(settings_store.current(), only=background)
        elif action == "pause":
            autopilot.uninstall(only=background)
        else:
            raise HTTPException(400, "use pause or resume")
        return autopilot.status()

    @app.get("/api/logs/{name}")
    def logs(name: str, lines: int = Query(200, le=2000)) -> dict:
        if name not in ("manager", "approvals", "portal", "portal-actions"):
            raise HTTPException(404, "unknown log")
        path = s.data_path / "logs" / f"{name}.log"
        text = path.read_text(errors="replace") if path.exists() else ""
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)  # strip terminal colours
        return {"lines": text.splitlines()[-lines:]}

    @app.get("/api/settings")
    def get_settings_view() -> dict:
        return settings_store.read()

    @app.post("/api/settings")
    def save_settings(changes: dict[str, Any]) -> dict:
        try:
            return settings_store.update(changes)
        except settings_store.Locked as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/run-state")
    def run_state() -> dict:
        return progress.run_state(s.data_path, s.videos_path)

    # --- AI writer (cloud providers + the Mac) ---------------------------------------------------------------

    def _with_fresh_keys() -> Settings:
        """Keys added to .env after the portal started count straight away (only for this portal's views/tests)."""
        if settings is not None:  # tests / an explicit configuration
            return s
        cur = settings_store.current()
        return s.model_copy(update={"gemini_api_key": cur.gemini_api_key, "groq_api_key": cur.groq_api_key})

    @app.get("/api/ai")
    def ai_overview() -> dict:
        from src.portal import ai_view

        return ai_view.overview(_with_fresh_keys())

    @app.get("/api/ai/calls")
    def ai_calls(
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=500),
        provider: str | None = None,
        task: str | None = None,
        ok: bool | None = None,
        video_id: int | None = None,
        q: str | None = None,
    ) -> dict:
        from src.portal import ai_view

        return ai_view.calls(s, offset, limit, provider, task, ok, video_id, q)

    @app.get("/api/ai/calls/{call_id}")
    def ai_call(call_id: int) -> dict:
        from src.portal import ai_view

        out = ai_view.call(s, call_id)
        if out is None:
            raise HTTPException(404, "unknown call")
        return out

    @app.post("/api/ai/config")
    def ai_config(body: dict[str, Any]) -> dict:
        """Live: the next AI call uses it, even inside a running cycle."""
        from src import ai_writer

        try:
            cfg = ai_writer.save_config(s.db_path, body)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e)) from e
        state = "on" if cfg["enabled"] else "off (the Mac writes everything)"
        return {"message": f"AI writer saved — cloud writing {state}; applies from the next AI call"}

    @app.post("/api/ai/test/{pid:path}")
    def ai_test(pid: str) -> dict:
        from src import ai_writer

        p = next((p for p in ai_writer.load_config(s.db_path)["providers"] if p["id"] == pid), None)
        if p is None:
            raise HTTPException(404, "unknown provider")
        out = ai_writer.test_provider(_with_fresh_keys(), p)
        if not out["ok"]:
            raise HTTPException(502, out["message"])
        return {"message": out["message"]}

    @app.post("/api/ai/unpark/{pid:path}")
    def ai_unpark(pid: str) -> dict:
        from src import ai_writer

        ai_writer.unpark(s.db_path, pid)
        return {"message": f"{pid} will be tried again from the next AI call"}

    @app.get("/api/stats")
    def get_stats() -> dict:
        return {
            "output_by_day": stats.output_by_day(s),
            "published_by_day": stats.published_by_day(s),
            "funnel": stats.funnel(s),
            "agents": stats.agent_health(s),
            "trend_tags": stats.trend_tags(s),
        }

    @app.get("/api/learning")
    def get_learning() -> dict:
        from collections import Counter

        from src import finetune, learning

        rows = learning.outcomes(s, 90)
        return {
            "finetune": finetune.status(s),
            "lessons": {ch.name: learning.lessons(s, ch.slug) for ch in channels.all_channels(s)},
            "examples": {
                f"{fmt}_{ch.name}": learning.examples(s, fmt, ch.slug)
                for ch in channels.all_channels(s)
                for fmt in ("short", "long")
            },
            "reject_reasons": [
                {"reason": learning.REJECT_REASONS.get(k, k), "count": n}
                for k, n in Counter(
                    r["reason"] or "not given" for r in rows if r["status"] == "rejected"
                ).most_common()
            ],
            "performance": sorted(
                [r for r in rows if r["status"] == "published"], key=lambda r: r["score"] or -1, reverse=True
            ),
            "reasons": learning.REJECT_REASONS,
        }

    @app.post("/api/learning/{action}")
    def learning_action(action: str) -> dict:
        from src import finetune

        if action == "train":
            if not finetune.status(s)["ready"]:
                raise HTTPException(409, "not enough approved examples yet")
            return spawn("finetune", ["learn", "train"])
        if action == "use-base":
            finetune.use_base(s)
            return {"message": "writing with the base model again"}
        raise HTTPException(400, "use train or use-base")

    @app.get("/api/production")
    def get_production() -> dict:
        """Every item in production: step, live progress, and expected ready / on-YouTube times."""
        return eta.production_line(s)

    @app.get("/api/health")
    def get_health() -> list[dict]:
        return stats.health(settings_store.current())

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

    @app.post("/api/topics")
    def add_topic(body: dict[str, Any]) -> dict:
        title = str(body.get("title", "")).strip()
        fmt = body.get("format", "short")
        try:
            ch = channels.get(s, str(body.get("channel") or body.get("language") or ""))
        except KeyError:
            ch = None
        if len(title) < 5 or fmt not in ("short", "long", "community") or ch is None:
            raise HTTPException(400, "give a title (5+ characters), a format and a channel")
        with db.session(s.db_path) as ses:
            top = max((t.score for t in ses.exec(select(db.Topic))), default=5)
            topic = db.add_topic(ses, title, ch.niche or s.niche, angle=str(body.get("angle", "")), format=fmt,
                                 language=ch.language, channel=ch.slug, why_trending="added by you",
                                 score=round(top + 1, 3))  # fmt: skip
        if topic is None:
            raise HTTPException(409, "a topic with that title already exists on this channel")
        return {"message": f"added — it's now the top {fmt} idea for {ch.name}", "id": topic.id}

    @app.post("/api/topics/{topic_id}/{action}")
    def topic_action(topic_id: int, action: str) -> dict:
        with db.session(s.db_path) as ses:
            t = ses.get(db.Topic, topic_id)
            if t is None:
                raise HTTPException(404, "not found")
            if action == "skip":
                t.status = db.TopicStatus.skipped
            elif action == "restore":
                t.status = db.TopicStatus.idea
            elif action == "boost":
                t.score = round(max((x.score for x in ses.exec(select(db.Topic))), default=t.score) + 1, 3)
            else:
                raise HTTPException(400, "use skip, restore or boost")
            ses.add(t)
        return {"message": f"topic {action} done"}

    @app.get("/api/topics")
    def topics(
        status: str | None = None,
        q: str | None = None,
        language: str | None = None,
        channel: str | None = None,
        limit: int = Query(200, le=1000),
    ) -> list[db.Topic]:
        query = select(db.Topic).order_by(col(db.Topic.score).desc()).limit(limit)
        if status:
            query = query.where(db.Topic.status == status)
        if language:
            query = query.where(db.Topic.language == language)
        if channel:
            query = query.where(db.Topic.channel == channel)
        if q:
            query = query.where(or_(col(db.Topic.title).contains(q), col(db.Topic.angle).contains(q)))
        with db.session(s.db_path) as ses:
            return list(ses.exec(query))

    # --- channels ---------------------------------------------------------------------------

    @app.get("/api/published")
    def published(
        channel: str | None = None,
        sort: str = Query("views", pattern="^(views|recent)$"),
        offset: int = Query(0, ge=0),
        limit: int | None = Query(None, ge=1, le=200),
        format: str | None = None,
        days: int | None = Query(None, ge=1, le=3650),
    ) -> dict:
        """Every video on YouTube with its views / likes / comments (refreshed by the analytics agent)."""
        from src.learning import performance

        query = (
            select(db.Publication, db.Video)
            .join(db.Video, db.Video.id == db.Publication.video_id)
            .where(db.Publication.platform == "youtube", db.Publication.status == "published")
        )
        if channel:
            query = query.where(db.Video.channel == channel)
        if format:
            query = query.where(db.Video.format == format)
        if days:
            query = query.where(col(db.Publication.published_at) >= db.utcnow() - timedelta(days=days))
        with db.session(s.db_path) as ses:
            rows = ses.exec(query).all()
        now = db.utcnow()
        items = []
        for p, v in rows:
            at = (
                p.published_at.replace(tzinfo=now.tzinfo)
                if p.published_at and p.published_at.tzinfo is None
                else p.published_at
            )
            days = max(((now - at).total_seconds() / 86400) if at else 1, 1 / 24)
            items.append({
                "id": v.id, "title": _title(v), "channel": v.channel, "format": v.format, "url": p.url,
                "thumbnail": v.artifacts.get("preview") or v.artifacts.get("thumbnail"),
                "views": p.views or 0, "likes": p.likes or 0, "comments": p.comments or 0,
                "views_per_day": round((p.views or 0) / days, 1), "score": performance(p),
                "published_at": p.published_at, "stats_at": p.stats_at,
                "youtube_id": _youtube_id(p.url), "language": v.language,
            })  # fmt: skip
        if sort == "recent":
            items.sort(key=lambda x: str(x["published_at"] or ""), reverse=True)
        else:
            items.sort(key=lambda x: x["views"], reverse=True)
        stats_at = max((i["stats_at"] for i in items if i["stats_at"]), default=None)
        total_views = sum(i["views"] for i in items)
        total = len(items)
        if limit is not None:
            items = items[offset : offset + limit]
            for i in items:  # the local copy, while it is kept (30 days after publishing)
                f = s.videos_path / f"{i['id']:05d}" / "final.mp4"
                i["file"] = str(f) if f.is_file() else None
        return {"items": items, "total": total, "total_views": total_views, "stats_at": stats_at}

    @app.get("/api/network")
    def network_overview() -> dict:
        from src.portal import network

        return network.overview(s)

    @app.get("/api/channels/subscribers")
    def channel_subscribers(refresh: bool = False) -> dict:
        """Subscriber count per channel (cached 3 h; refresh=true re-reads YouTube, 1 unit per channel)."""
        from src.portal import subscribers

        return subscribers.counts(s, force=refresh)

    @app.get("/api/channels/{slug}/subscribers")
    def channel_subscriber_list(slug: str, refresh: bool = False) -> dict:
        """The channel's subscribers whose subscriptions are public (cached 1 h)."""
        from src.portal import subscribers

        try:
            return subscribers.subscriber_list(s, slug, force=refresh)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/channels/{slug}/page")
    def channel_page(slug: str) -> dict:
        from src.portal import network

        try:
            return network.channel_page(s, slug)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/channels")
    def channel_list() -> dict:
        """Every channel in your priority order, with what the Channels page needs to edit it."""
        out = []
        with db.session(s.db_path) as ses:
            day = db.quota_since(1)  # made today (IST)
            for ch in channels.all_channels(s):
                made = ses.exec(
                    select(func.count()).where(db.Video.channel == ch.slug, db.Video.created_at >= day)
                ).one()
                out.append({
                    **ch.model_dump(), "language_name": LANGS.get(ch.language, LANGS["en"]).name,
                    "signed_in": channels.token_path(s, ch).exists(),
                    "voice_ready": channels.voice_ref(s, ch) is not None, "made_24h": made,
                })  # fmt: skip
        voice_samples = {
            code: (s.twin_path / ("voice_ref.wav" if code == "en" else f"voice_ref_{code}.wav")).is_file()
            for code in LANGS
        }
        return {
            "channels": out,
            "languages": [
                {"code": c, "name": lang.name, "voice_sample": voice_samples[c]} for c, lang in LANGS.items()
            ],
        }

    # --- trending reels & news signals -----------------------------------------------------------

    @app.get("/api/reels")
    def reels(
        channel: str | None = None, status: str | None = None, limit: int = Query(100, le=500)
    ) -> list[dict]:
        query = select(db.TrendingReel).order_by(col(db.TrendingReel.score).desc()).limit(limit)
        if channel:
            query = query.where(db.TrendingReel.channel == channel)
        if status:
            query = query.where(db.TrendingReel.status == status)
        with db.session(s.db_path) as ses:
            rows = list(ses.exec(query))
        return [{**r.model_dump(), "url": f"https://www.youtube.com/shorts/{r.yt_id}"} for r in rows]

    @app.post("/api/reels/{reel_id}/{action}")
    def reel_action(reel_id: int, action: str) -> dict:
        with db.session(s.db_path) as ses:
            r = ses.get(db.TrendingReel, reel_id)
            if r is None:
                raise HTTPException(404, "not found")
            ch = channels.get(s, r.channel)
            if action == "ignore":
                r.status = "ignored"
                ses.add(r)
                return {"message": "ignored"}
            if action == "benchmark":
                ref = r.source_channel_id
                if ref and ref not in ch.benchmark_channels:
                    channels.update(s, ch.slug, {"benchmark_channels": [*ch.benchmark_channels, ref]})
                return {"message": f"{r.source_channel} is now a benchmark for {ch.name}"}
            if action == "make":
                top = max((t.score for t in ses.exec(select(db.Topic))), default=5) + 1
                topic = next(
                    (
                        t
                        for t in ses.exec(select(db.Topic).where(db.Topic.channel == ch.slug))
                        if r.yt_id in t.sources
                    ),
                    None,
                )
                if topic is None:
                    topic = db.add_topic(
                        ses, f"Our take: {r.title}"[:150], ch.niche or s.niche, angle=r.angle or "an original, more useful take",
                        why_trending=f"you picked this breakout Short ({r.views_per_hour:,.0f} views/h)", format="short",
                        language=ch.language, channel=ch.slug, sources=[r.yt_id],
                    )  # fmt: skip
                if topic is None:
                    raise HTTPException(409, "a topic with that title already exists")
                topic.score, topic.status = round(top, 3), db.TopicStatus.idea
                r.status = "used"
                ses.add(topic)
                ses.add(r)
                return {"message": f"top of {ch.name}'s queue — planned on the next cycle"}
        raise HTTPException(400, "use make, ignore or benchmark")

    @app.get("/api/signals")
    def signals(channel: str | None = None, limit: int = Query(100, le=500)) -> list[db.Signal]:
        query = select(db.Signal).order_by(col(db.Signal.id).desc()).limit(limit)
        if channel:
            query = query.where(db.Signal.channel == channel)
        with db.session(s.db_path) as ses:
            return list(ses.exec(query))

    @app.get("/api/schedule")
    def schedule() -> dict:
        """What the scheduler would start now: your priority order × the Mac's remaining capacity."""
        from src import scheduler

        sched = scheduler.build(s)
        names = {c.slug: c.name for c in channels.all_channels(s)}
        return {
            "lines": sched.summary(names),
            "capacity_h": round(sched.capacity_min / 60, 1),
            "used_h": round(sched.used_min / 60, 1),
            "planned_h": round(sched.planned_min / 60, 1),
            "cost_min": sched.cost_min,
        }

    @app.post("/api/channels/{slug}/image/{kind}")
    async def channel_image_upload(slug: str, kind: str, file: UploadFile) -> dict:
        data = await file.read(channels.MAX_UPLOAD_BYTES + 1)
        try:
            with db.acting_as("you (portal)"):
                path = channels.save_image(s, slug, kind, data)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"message": f"{kind} saved", "path": str(path)}

    @app.get("/api/channels/{slug}/image/{kind}")
    def channel_image(slug: str, kind: str) -> FileResponse:
        try:
            ch = channels.get(s, slug)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        path = Path(getattr(ch, f"{kind}_path", "") or "") if kind in channels.IMAGE_KINDS else None
        if not path or not path.is_file():
            raise HTTPException(404, f"no {kind} yet")
        return FileResponse(path, headers={"Cache-Control": "no-cache"})

    @app.post("/api/channels/order")
    def channel_order(body: dict[str, Any]) -> dict:
        slugs = [str(x) for x in body.get("slugs", [])]
        if not slugs:
            raise HTTPException(400, "send the channel slugs in your order")
        with db.acting_as("you (portal)"):
            channels.reorder(s, slugs)
        return {"message": "priority order saved — top channels are made first"}

    @app.post("/api/channels/{slug}")
    def channel_update(slug: str, body: dict[str, Any]) -> dict:
        try:
            with db.acting_as("you (portal)"):
                return {"message": channels.update(s, slug, body)}
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    # --- the React app ----------------------------------------------------------------------

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            return FileResponse(DIST / "index.html")

    return app
