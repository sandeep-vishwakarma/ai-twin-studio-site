"""The portal's AI writer page: configuration, today's usage per provider, live status, recent calls, history."""

import json
from collections import defaultdict
from datetime import timedelta

from sqlmodel import col, select

from src import ai_writer, db, progress


def overview(settings, recent: int = 60, days: int = 14) -> dict:
    path = settings.db_path
    cfg = ai_writer.load_config(path)
    used = ai_writer.used_today(path)
    with db.session(path) as ses:
        now_raw = db.kv_get(ses, "ai_now")
        rows = ses.exec(select(db.AICall).order_by(col(db.AICall.id).desc()).limit(recent)).all()
        since = db.utcnow() - timedelta(days=days)
        history = ses.exec(select(db.AICall).where(db.AICall.at >= since)).all()
        titles = _titles(ses, {r.video_id for r in rows if r.video_id})
    last_error = _current_errors(path)
    providers = []
    for p in cfg["providers"]:
        until = ai_writer.parked_until(path, p["id"])
        u = used.get(p["id"], {})
        providers.append({
            **p,
            "key_set": ai_writer.key_set(settings, p["kind"]),
            "parked_until": until,
            "parked_reason": ai_writer.park_reason(path, p["id"]) if until else "",
            "used_requests": u.get("requests", 0), "used_tokens": u.get("tokens", 0),
            "calls": u.get("calls", 0), "failed": u.get("failed", 0),
            "last_error": last_error.get(p["id"]),
            "model_label": p["model"] or (settings.ollama_model if p["kind"] == "mac" else "auto (newest Flash)"),
        })  # fmt: skip
    try:
        now = json.loads(now_raw) if now_raw else None
    except ValueError:
        now = None
    if now and not progress.cycle_running(settings.data_path) and not _recent(now):
        now = None  # left over from a process that ended mid-call
    return {
        "enabled": cfg["enabled"],
        "providers": providers,
        "now": now,
        "running": progress.cycle_running(settings.data_path),
        "reset_at": ai_writer.next_reset(),
        "recent": [
            {
                "id": r.id,
                "at": r.at,
                "provider": r.provider,
                "model": r.model,
                "task": r.task,
                "video_id": r.video_id,
                "title": titles.get(r.video_id, ""),
                "requests": r.requests,
                "tokens": r.tokens_in + r.tokens_out,
                "seconds": r.seconds,
                "ok": r.ok,
                "note": r.note,
            }
            for r in rows
        ],
        "history": _history(history),
    }


def _recent(now: dict) -> bool:
    from datetime import datetime

    try:
        since = datetime.fromisoformat(str(now.get("since")))
    except ValueError:
        return False
    if since.tzinfo is None:
        from datetime import UTC

        since = since.replace(tzinfo=UTC)
    return db.utcnow() - since < timedelta(minutes=10)


def _titles(ses, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    from src.portal.api import _title

    return {v.id: _title(v) for v in ses.exec(select(db.Video).where(col(db.Video.id).in_(ids))).all()}


def _history(rows) -> list[dict]:
    """Per day: calls per provider, fallbacks/failures, average seconds of writing calls."""
    days: dict[str, dict] = defaultdict(
        lambda: {"by_provider": defaultdict(int), "failed": 0, "secs": [], "tokens": 0}
    )
    for r in rows:
        d = days[db.ist_date(r.at)]
        if r.ok:
            d["by_provider"][r.provider] += 1
        else:
            d["failed"] += 1
        if r.ok and r.task == "write":
            d["secs"].append(r.seconds)
        d["tokens"] += r.tokens_in + r.tokens_out
    return [
        {"day": day, "by_provider": dict(d["by_provider"]), "failed": d["failed"], "tokens": d["tokens"],
         "avg_write_s": round(sum(d["secs"]) / len(d["secs"]), 1) if d["secs"] else None}
        for day, d in sorted(days.items())
    ]  # fmt: skip


def _row(r, titles: dict) -> dict:
    return {
        "id": r.id, "at": r.at, "provider": r.provider, "model": r.model, "task": r.task, "video_id": r.video_id,
        "title": titles.get(r.video_id, ""), "requests": r.requests, "tokens_in": r.tokens_in,
        "tokens_out": r.tokens_out, "tokens": r.tokens_in + r.tokens_out, "seconds": r.seconds, "ok": r.ok,
        "note": r.note, "summary": summary(r.ok, r.note),
    }  # fmt: skip


SHORT = {
    "limit": "limit",
    "busy": "busy",
    "key": "key rejected",
    "invalid": "bad reply",
    "network": "network",
}


def summary(ok: bool, note: str) -> str:
    """One short phrase for the calls table; the full text stays in the details panel."""
    if not note:
        return ""
    if not ok:
        return explain(note)[1].split(" — ")[0]
    skipped = []
    for part in note.split("; "):
        pid, _, why = part.partition(": ")
        if not why:
            skipped.append(part[:40])
            continue
        w = why.lower()
        if w.startswith("parked"):
            reason = "paused"
        elif w in ("off", "no key") or "budget" in w:
            reason = w
        else:
            reason = SHORT.get(explain(why)[0], "failed")
        skipped.append(f"{pid} ({reason})")
    return "fell back: " + ", ".join(skipped)


def calls(settings, offset=0, limit=50, provider=None, task=None, ok=None, video_id=None, q=None) -> dict:
    """Every AI call, newest first, with filters (portal → AI writer → All calls)."""
    query = select(db.AICall)
    if provider:
        query = query.where(db.AICall.provider == provider)
    if task:
        query = query.where(db.AICall.task == task)
    if ok is not None:
        query = query.where(db.AICall.ok == ok)
    if video_id:
        query = query.where(db.AICall.video_id == video_id)
    if q:
        like = f"%{q}%"
        query = query.where(
            col(db.AICall.note).like(like)
            | col(db.AICall.request).like(like)
            | col(db.AICall.response).like(like)
        )
    with db.session(settings.db_path) as ses:
        from sqlmodel import func

        total = ses.exec(select(func.count()).select_from(query.subquery())).one()
        rows = ses.exec(query.order_by(col(db.AICall.id).desc()).offset(offset).limit(limit)).all()
        titles = _titles(ses, {r.video_id for r in rows if r.video_id})
        providers = sorted(ses.exec(select(db.AICall.provider).distinct()).all())
        tasks = sorted(ses.exec(select(db.AICall.task).distinct()).all())
    return {"total": total, "items": [_row(r, titles) for r in rows], "providers": providers, "tasks": tasks}


def call(settings, call_id: int) -> dict | None:
    with db.session(settings.db_path) as ses:
        r = ses.get(db.AICall, call_id)
        if r is None:
            return None
        titles = _titles(ses, {r.video_id} if r.video_id else set())
    try:
        req = json.loads(r.request) if r.request else None
    except ValueError:
        req = {"raw": r.request}  # cut at the stored size
    return {**_row(r, titles), "request": req, "request_chars": len(r.request), "response": r.response}


def explain(note: str) -> tuple[str, str]:
    """A failed call's note → (kind, one short line for the portal)."""
    n = (note or "").lower()
    if "429" in n or "limit reached" in n or "quota" in n:
        return "limit", "Limit reached — paused, the next writer takes over"
    if "401" in n or "403" in n or "key rejected" in n or ("no " in n and "api_key" in n):
        return "key", "API key rejected — check the key in .env"
    if "503" in n or "overloaded" in n or "no answer" in n or "timed out" in n:
        return "busy", "Busy / no answer in time — paused for 15 min"
    if "invalid" in n:
        return "invalid", "Reply wasn't valid after retries"
    if "network" in n:
        return "network", "Network error"
    return "other", (note or "failed")[:120]


def _current_errors(path) -> dict[str, dict]:
    """Per provider: its latest failure, only if nothing has succeeded since (an old error isn't news)."""
    from sqlmodel import func

    with db.session(path) as ses:
        last_ok = dict(ses.exec(
            select(db.AICall.provider, func.max(db.AICall.id)).where(db.AICall.ok).group_by(db.AICall.provider)
        ).all())  # fmt: skip
        last_bad = dict(ses.exec(
            select(db.AICall.provider, func.max(db.AICall.id)).where(db.AICall.ok == False)  # noqa: E712
            .group_by(db.AICall.provider)
        ).all())  # fmt: skip
        out = {}
        for prov, bad_id in last_bad.items():
            if bad_id > last_ok.get(prov, 0):
                r = ses.get(db.AICall, bad_id)
                kind, short = explain(r.note)
                out[prov] = {"id": r.id, "at": r.at, "kind": kind, "short": short, "task": r.task}
    return out
