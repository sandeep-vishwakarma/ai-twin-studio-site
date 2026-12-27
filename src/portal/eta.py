"""Production tracker: where each video is, how far along, and when it will be ready / on YouTube.

Step durations are learned from this Mac's own history (median of recent transitions between
statuses, per format — waits for the next autopilot cycle included). The step in progress is
estimated from its live speed when progress.json reports one (e.g. 54/162 sections in 9 min).
"""

import statistics
from datetime import datetime, timedelta

from sqlmodel import col, select

from src import db, progress
from src.config import Settings
from src.db import VideoStatus

# (step key, label, status that starts it, status that ends it)
STEPS = [
    ("writing", "Write", "planned", "scripted"),
    ("verifying", "Verify", "scripted", "verified"),
    ("voicing", "Voice", "verified", "voiced"),
    ("rendering", "Render", "voiced", "rendered"),
    ("sending", "To your phone", "rendered", "awaiting_approval"),
    ("approval", "Your approval", "awaiting_approval", "approved"),
    ("uploading", "Upload", "approved", "published"),
]
STEP_OF_STATUS = {start: i for i, (_, _, start, _) in enumerate(STEPS)}
COMMUNITY_SKIP = {"voicing", "rendering", "uploading"}  # community posts are pasted in by you

# Until there's history: rough times on a 16 GB Apple Silicon Mac (seconds).
DEFAULTS = {
    "short": {
        "writing": 300,
        "verifying": 300,
        "voicing": 1200,
        "rendering": 600,
        "sending": 90,
        "uploading": 120,
    },
    "long": {
        "writing": 2400,
        "verifying": 600,
        "voicing": 2400,
        "rendering": 1800,
        "sending": 90,
        "uploading": 900,
    },
    "community": {"writing": 180, "verifying": 300, "sending": 90},
}
LIVE_WITHIN = timedelta(minutes=3)


def learned_durations(s: Settings, recent: int = 12) -> dict[str, dict[str, float]]:
    """Median seconds per step and format from the event history (falls back to DEFAULTS)."""
    with db.session(s.db_path) as ses:
        events = ses.exec(select(db.VideoEvent).order_by(db.VideoEvent.video_id, db.VideoEvent.id)).all()
        formats = dict(ses.exec(select(db.Video.id, db.Video.format)).all())
    samples: dict[tuple[str, str], list[float]] = {}
    last_seen: dict[tuple[int, str], datetime] = {}
    for e in events:
        for key, _, start, end in STEPS:
            if e.status == end and (e.video_id, start) in last_seen:
                secs = (e.at - last_seen[(e.video_id, start)]).total_seconds()
                if 10 <= secs <= 8 * 3600 and key != "approval":  # your approval time isn't predictable
                    samples.setdefault((formats.get(e.video_id, "short"), key), []).append(secs)
        last_seen[(e.video_id, e.status)] = e.at
    out: dict[str, dict[str, float]] = {}
    for fmt, defaults in DEFAULTS.items():
        out[fmt] = {
            # median of recent runs, kept within ¼–3× the normal time so a night of retries or a
            # sleeping Mac doesn't distort every estimate
            key: min(max(statistics.median(samples[(fmt, key)][-recent:]), default / 4), default * 3)
            if samples.get((fmt, key))
            else default
            for key, default in defaults.items()
        }
    return out


def _steps_for(fmt: str) -> list[tuple[str, str, str, str]]:
    return [st for st in STEPS if not (fmt == "community" and st[0] in COMMUNITY_SKIP)]


def track(
    s: Settings, video: db.Video, durations: dict, entered_at: datetime | None, queue_ahead: int
) -> dict:
    now = db.utcnow()
    steps = _steps_for(video.format)
    keys = [k for k, *_ in steps]
    status = video.status.value
    current = next((i for i, (_, _, start, _) in enumerate(steps) if start == status), len(steps))
    dur = durations.get(video.format, durations["short"])

    live = progress.read(s.videos_path / f"{video.id:05d}") or {}
    step_key = keys[current] if current < len(keys) else None
    updated = datetime.fromisoformat(live["updated_at"]) if live.get("updated_at") else None
    same_step = bool(step_key and live.get("stage") == step_key)
    fresh = bool(updated and now - updated < LIVE_WITHIN)
    # live if updated recently, or the process that wrote it is still running (long silent steps like
    # the final encode), or — for progress written before pids were recorded — a cycle is running
    legacy = not live.get("pid") and bool(updated and now - updated < timedelta(minutes=25))
    working = progress.process_alive(live.get("pid")) or (legacy and progress.cycle_running(s.data_path))
    is_live = same_step and (fresh or working)
    frac = (live["done"] / live["total"]) if is_live and live.get("total") else 0.0

    # remaining time in the current step: live speed if we have it, otherwise the typical duration
    typical = dur.get(step_key, 0) if step_key else 0
    if step_key == "approval":
        current_left = None  # depends on you
    elif is_live and entered_at and live.get("done", 0) >= 1:
        elapsed = (now - entered_at).total_seconds()
        current_left = max(30.0, elapsed / live["done"] * (live["total"] - live["done"]))
    else:
        elapsed = (now - entered_at).total_seconds() if entered_at else 0
        current_left = max(60.0, typical - elapsed) + queue_ahead * typical

    def after(i: int, stop: str) -> float:
        return sum(dur.get(k, 0) for k in keys[i + 1 : keys.index(stop) + 1] if k != "approval")

    ready_at = live_at = None
    if current_left is not None and current < keys.index("approval"):
        ready_at = now + timedelta(seconds=current_left + after(current, "sending"))
    if status == "approved":
        live_at = now + timedelta(seconds=current_left or dur.get("uploading", 120))

    return {
        "steps": [
            {
                "key": k,
                "label": label,
                "state": "done" if i < current else "current" if i == current else "todo",
            }
            for i, (k, label, _, _) in enumerate(steps)
        ],
        "current": step_key,
        "overall": round((current + frac) / len(steps), 3),
        "live": is_live,
        "detail": (
            (
                live.get("detail", "")
                + (
                    ""
                    if fresh
                    else f" · working, last update {int((now - updated).total_seconds() // 60)} min ago"
                )
            )
            if is_live
            else _waiting_text(step_key, queue_ahead)
        ),
        "step_done": live.get("done") if is_live else None,
        "step_total": live.get("total") if is_live else None,
        "in_step_since": entered_at,
        "ready_for_approval_at": ready_at,
        "on_youtube_at": live_at,
        "upload_after_approval_s": round(dur.get("uploading", 120)) if video.format != "community" else None,
        "queue_ahead": queue_ahead,
    }


def _waiting_text(step: str | None, queue_ahead: int) -> str:
    if step == "approval":
        return "waiting for your Approve / Reject (Telegram or portal)"
    if queue_ahead:
        return f"queued — {queue_ahead} item(s) ahead in this step"
    return {
        "writing": "waiting for the next autopilot cycle to write it",
        "verifying": "waiting for Content Verify",
        "voicing": "waiting for the next cycle to voice it",
        "rendering": "waiting for the next cycle to render it",
        "sending": "about to be sent to your phone",
        "uploading": "uploading to YouTube within a minute",
    }.get(step or "", "")


def clean_title(title: str) -> str:
    return title.replace("**", "").strip("*_# ").strip()


ACTIVE = [VideoStatus(st) for _, _, st, _ in STEPS]


def production_line(s: Settings) -> dict:
    durations = learned_durations(s)
    with db.session(s.db_path) as ses:
        items = ses.exec(select(db.Video).where(col(db.Video.status).in_(ACTIVE)).order_by(db.Video.id)).all()
        entered = {}
        for v in items:
            ev = ses.exec(
                select(db.VideoEvent)
                .where(db.VideoEvent.video_id == v.id, db.VideoEvent.status == v.status.value)
                .order_by(col(db.VideoEvent.id).desc())
            ).first()
            entered[v.id] = ev.at if ev else v.updated_at
        last_cycle = ses.exec(
            select(db.AgentRun).where(db.AgentRun.agent == "planning").order_by(col(db.AgentRun.id).desc())
        ).first()
    out = []
    for v in items:
        ahead = sum(
            1
            for o in items
            if o.status == v.status and o.id < v.id and v.status != VideoStatus.awaiting_approval
        )
        out.append({
            "id": v.id, "title": clean_title((v.script or {}).get("title") or (v.plan or {}).get("working_title") or f"#{v.id}"),
            "format": v.format, "language": v.language, "channel": v.channel, "status": v.status, "created_at": v.created_at,
            "preview": v.artifacts.get("preview") or v.artifacts.get("thumbnail"),
            **track(s, v, durations, entered[v.id], ahead),
        })  # fmt: skip
    next_cycle = last_cycle.started_at + timedelta(minutes=30) if last_cycle else None
    return {
        "items": out,
        "durations": {fmt: {k: round(v) for k, v in d.items()} for fmt, d in durations.items()},
        "next_cycle_at": next_cycle,
        "now": db.utcnow(),
    }
