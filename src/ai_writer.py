"""Who writes: cloud providers first (in the order set in the portal), this Mac's model last.

The configuration lives in the database (kv "ai_writer"), not in .env, and is read again for every AI call, so
a switch in the portal applies to the very next call — even inside a running cycle.

A provider is skipped when it is off, has no key, is parked (it said "limit reached" — until its Retry-After or
the next daily reset), or today's own request / token budget is used up. Any failure moves on to the next one;
the Mac model is always the last resort, so production never stops because of the cloud.

Every call is recorded in ai_calls (portal → AI writer). Only prompt text goes out: system prompt, topic, public
source excerpts and the script. No personal data, credentials or YouTube data.
"""

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlmodel import col, delete, func, select

from src import db, progress
from src.llm import LLMError
from src.llm_cloud import (
    CloudAuth,
    CloudLimit,
    CloudTimeout,
    GeminiClient,
    GroqClient,
    Usage,
    pick_gemini_model,
)

log = logging.getLogger(__name__)
PT = ZoneInfo("America/Los_Angeles")  # Gemini's daily limits reset at midnight Pacific
CONFIG_KEY = "ai_writer"
DEFAULT_PARK_MIN = 15  # "limit reached" without a Retry-After: try again after this
AUTH_PARK_MIN = 60
KEEP_DAYS = 90

# What each reply type is for (portal labels). Unknown names are shown as they are.
RESERVED_TASK = "AnimationPlan"  # gets the reserved end of each cloud budget (see ChainLLM._skip_reason)
VOICE_FIX_TASK = "voice fix"  # gets the end kept for it (voicing has the voice models loaded on the Mac)
TASKS = {
    "FactSheet": "research",
    "ClaimsReview": "fact check",
    "SafetyReview": "safety check",
    "Confirmation": "safety check",
    "Scene": "slide",
    "Rephrased": "voice fix",
    "ContentPlan": "planning",
    "TopicCandidates": "topics",
    "Routes": "topic routing",
    "ReelInsights": "reels",
    "SeriesBible": "story",
    "ChapterPlan": "story",
}

# Free-tier limits as published by Groq (per model); Gemini's depend on your project (AI Studio → Rate limit),
# so its budget starts at 0 = "no own limit, stop when Google says so".
DEFAULT_PROVIDERS: list[dict[str, Any]] = [
    {"id": "gemini", "kind": "gemini", "model": "", "enabled": True, "daily_requests": 0, "daily_tokens": 0},
    {"id": "groq:openai/gpt-oss-120b", "kind": "groq", "model": "openai/gpt-oss-120b", "enabled": True,
     "daily_requests": 100, "daily_tokens": 200_000},
    {"id": "groq:qwen/qwen3.8-27b", "kind": "groq", "model": "qwen/qwen3.8-27b", "enabled": True,
     "daily_requests": 100, "daily_tokens": 200_000},
    {"id": "groq:openai/gpt-oss-20b", "kind": "groq", "model": "openai/gpt-oss-20b", "enabled": True,
     "daily_requests": 100, "daily_tokens": 200_000},
    {"id": "mac", "kind": "mac", "model": "", "enabled": True, "daily_requests": 0, "daily_tokens": 0},
]  # fmt: skip


def task_of(schema: type[BaseModel]) -> str:
    name = schema.__name__
    return TASKS.get(name) or ("write" if "Script" in name or "Chapter" in name or "Post" in name else name)


# --- configuration (kv) -------------------------------------------------------------------------------------


def default_config() -> dict:
    return {"enabled": False, "providers": [dict(p) for p in DEFAULT_PROVIDERS]}


def load_config(db_path: Path) -> dict:
    with db.session(db_path) as ses:
        raw = db.kv_get(ses, CONFIG_KEY)
    try:
        cfg = json.loads(raw) if raw else default_config()
    except ValueError:
        cfg = default_config()
    providers = [p for p in cfg.get("providers", []) if isinstance(p, dict) and p.get("id")]
    if not any(p["id"] == "mac" for p in providers):  # the Mac is always in the chain
        providers.append(dict(DEFAULT_PROVIDERS[-1]))
    return {"enabled": bool(cfg.get("enabled")), "providers": providers}


def save_config(db_path: Path, changes: dict) -> dict:
    """Validate and store: on/off for the whole writer, and the provider list (order, on/off, model, budgets)."""
    cfg = load_config(db_path)
    if "enabled" in changes:
        cfg["enabled"] = bool(changes["enabled"])
    if "providers" in changes:
        known = {p["id"]: p for p in cfg["providers"]}
        out = []
        for p in changes["providers"]:
            if not isinstance(p, dict) or p.get("kind") not in ("gemini", "groq", "mac"):
                raise ValueError("each provider needs kind gemini, groq or mac")
            model = str(p.get("model") or "").strip()
            if p["kind"] == "groq" and not model:
                raise ValueError("a Groq provider needs a model name")
            pid = "mac" if p["kind"] == "mac" else ("gemini" if p["kind"] == "gemini" else f"groq:{model}")
            if pid in (o["id"] for o in out):
                raise ValueError(f"{pid} is listed twice")
            base = known.get(pid, {})
            out.append({
                "id": pid, "kind": p["kind"], "model": "" if p["kind"] == "mac" else model,
                "enabled": bool(p.get("enabled", base.get("enabled", True))),
                "daily_requests": max(0, int(p.get("daily_requests", base.get("daily_requests", 0)) or 0)),
                "daily_tokens": max(0, int(p.get("daily_tokens", base.get("daily_tokens", 0)) or 0)),
            })  # fmt: skip
        if not any(o["id"] == "mac" for o in out):
            out.append(dict(DEFAULT_PROVIDERS[-1]))
        cfg["providers"] = out
    with db.session(db_path) as ses, db.acting_as("you (portal)"):
        db.kv_set(ses, CONFIG_KEY, json.dumps(cfg))
    return cfg


# --- usage, parking ------------------------------------------------------------------------------------------


def day_start() -> datetime:
    """Start of today's Pacific day, in UTC."""
    now = datetime.now(PT)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def next_reset() -> datetime:
    return day_start() + timedelta(days=1)


def used_today(db_path: Path) -> dict[str, dict[str, int]]:
    """provider id → {requests, tokens, calls, failed} since the daily reset."""
    with db.session(db_path) as ses:
        rows = ses.exec(
            select(
                db.AICall.provider,
                func.sum(db.AICall.requests),
                func.sum(db.AICall.tokens_in + db.AICall.tokens_out),
                func.count(),
                func.sum(1 - col(db.AICall.ok)),
            )
            .where(db.AICall.at >= day_start())
            .group_by(db.AICall.provider)
        ).all()
    return {p: {"requests": int(r or 0), "tokens": int(t or 0), "calls": int(c), "failed": int(f or 0)}
            for p, r, t, c, f in rows}  # fmt: skip


def _now() -> datetime:
    return db.utcnow()


def parked_until(db_path: Path, pid: str) -> datetime | None:
    with db.session(db_path) as ses:
        raw = db.kv_get(ses, f"ai_park:{pid}")
    if not raw:
        return None
    try:
        until = datetime.fromisoformat(raw.split("|")[0])
    except ValueError:
        return None
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until if until > _now() else None


def park_reason(db_path: Path, pid: str) -> str:
    with db.session(db_path) as ses:
        raw = db.kv_get(ses, f"ai_park:{pid}")
    return raw.split("|", 1)[1] if "|" in raw else ""


def park(db_path: Path, pid: str, until: datetime, reason: str) -> None:
    with db.session(db_path) as ses:
        db.kv_set(ses, f"ai_park:{pid}", f"{until.isoformat(timespec='seconds')}|{reason[:200]}")


def unpark(db_path: Path, pid: str) -> None:
    with db.session(db_path) as ses:
        db.kv_set(ses, f"ai_park:{pid}", "")


MAX_TEXT = 40_000  # per stored prompt / reply


def _request_text(system: str, messages: list[dict]) -> str:
    return json.dumps({"system": system, "messages": messages}, ensure_ascii=False, default=str)[:MAX_TEXT]


def _replies_text(replies: list[str], error: str = "") -> str:
    parts = [f"--- attempt {i} ---\n{r}" if len(replies) > 1 else r for i, r in enumerate(replies, start=1)]
    if error:
        parts.append(f"--- error ---\n{error}")
    return "\n\n".join(parts)[:MAX_TEXT]


def record(db_path: Path, **row) -> None:
    try:
        with db.session(db_path) as ses:
            ses.add(db.AICall(**row))
            ses.commit()
    except Exception as e:  # tracking must never break writing
        log.warning("recording an AI call failed: %s", e)


def set_now(db_path: Path, value: dict | None) -> None:
    try:
        with db.session(db_path) as ses:
            db.kv_set(ses, "ai_now", json.dumps(value, default=str) if value else "")
    except Exception:
        pass


def cleanup(db_path: Path, keep_days: int = KEEP_DAYS) -> int:
    cutoff = _now() - timedelta(days=keep_days)
    with db.session(db_path) as ses:
        n = ses.execute(delete(db.AICall).where(col(db.AICall.at) < cutoff)).rowcount
        ses.commit()
    return n or 0


# --- clients -------------------------------------------------------------------------------------------------


def gemini_model(settings, db_path: Path, client_factory=None) -> str:
    """The configured model, or the newest stable Flash model this key can use (looked up once a day)."""
    key = f"ai_gemini_model:{day_start().date().isoformat()}"
    with db.session(db_path) as ses:
        cached = db.kv_get(ses, key)
    if cached:
        return cached
    c = (client_factory or GeminiClient)(settings.gemini_api_key, "")
    model = pick_gemini_model(c.list_models())
    if not model:
        raise LLMError("Gemini: no text model available for this key")
    with db.session(db_path) as ses:
        db.kv_set(ses, key, model)
    return model


def make_client(p: dict, settings, db_path: Path, factories: dict | None = None):
    factories = factories or {}
    if p["kind"] == "gemini":
        factory = factories.get("gemini", GeminiClient)
        model = p.get("model") or gemini_model(settings, db_path, factory)
        return factory(settings.gemini_api_key, model)
    return factories.get("groq", GroqClient)(settings.groq_api_key, p["model"])


def key_set(settings, kind: str) -> bool:
    return kind == "mac" or bool(getattr(settings, f"{kind}_api_key", ""))


def _estimate_tokens(system: str, messages: list[dict]) -> int:
    chars = len(system) + sum(len(str(m.get("content", ""))) for m in messages)
    return chars // 3 + 2000  # rough input (Devanagari is token-dense) + a typical reply


# --- the chain -----------------------------------------------------------------------------------------------


class ChainLLM:
    """Implements the LLM protocol. Reads the configuration for every call."""

    def __init__(self, settings, mac, factories: dict | None = None):
        self.s, self.mac, self.factories = settings, mac, factories
        self.db_path = settings.db_path
        self._mac_used = False

    def structured[T: BaseModel](
        self, system: str, messages: list[dict], schema: type[T], temperature: float | None = None
    ) -> T:
        cfg = load_config(self.db_path)
        task, video_id = task_of(schema), progress.current.get("video_id")
        temp = self.s.ollama_temperature if temperature is None else temperature
        notes: list[str] = []
        if cfg["enabled"]:
            used = used_today(self.db_path)
            for p in cfg["providers"]:
                if p["kind"] == "mac":
                    if p["enabled"]:
                        break  # the Mac's place in the order: cloud providers after it are not tried
                    continue
                skip = self._skip_reason(p, used.get(p["id"], {}), system, messages, task)
                if skip:
                    notes.append(f"{p['id']}: {skip}")
                    continue
                out = self._try(p, system, messages, schema, temp, task, video_id, notes)
                if out is not None:
                    return out
        return self._on_mac(system, messages, schema, temperature, task, video_id, notes)

    def _skip_reason(self, p: dict, used: dict, system: str, messages: list[dict], task: str = "") -> str:
        """Why this provider is not tried for this call ("" = try it). The last few requests and tokens of
        each daily budget are kept for animation scene plans, which have no Mac fallback."""
        reserved = task != RESERVED_TASK  # animation may use everything
        keep_voice = reserved and task != VOICE_FIX_TASK  # voice fixes may use their own reserve

        def cap(budget: int, anim: int, voice: int) -> int:
            # never more than a tenth kept for animation, a fifth for voice fixes
            kept = (min(anim, budget // 10) if reserved else 0) + (
                min(voice, budget // 5) if keep_voice else 0
            )
            return budget - kept

        req_cap = cap(
            p["daily_requests"], self.s.animation_reserve_requests, self.s.voice_fix_reserve_requests
        )
        tok_cap = cap(p["daily_tokens"], self.s.animation_reserve_tokens, self.s.voice_fix_reserve_tokens)
        why = " (rest kept for animation" + (" and voice fixes)" if keep_voice else ")")
        if not p["enabled"]:
            return "off"
        if not key_set(self.s, p["kind"]):
            return "no key"
        until = parked_until(self.db_path, p["id"])
        if until:
            return f"parked until {db.ist_clock(until)}"
        if p["daily_requests"] and used.get("requests", 0) >= req_cap:
            return "today's request budget used" + (why if reserved else "")
        if p["daily_tokens"] and used.get("tokens", 0) + _estimate_tokens(system, messages) > tok_cap:
            return "today's token budget used" + (why if reserved else "")
        return ""

    def _try(self, p, system, messages, schema, temp, task, video_id, notes):
        usage = Usage()
        started = time.monotonic()
        model = p.get("model") or ""
        set_now(self.db_path, {"provider": p["id"], "task": task, "video_id": video_id, "since": _now()})
        try:
            client = make_client(p, self.s, self.db_path, self.factories)
            model = client.model
            out = client.structured(system, messages, schema, temp, usage)
        except LLMError as e:
            reason = str(e)[:2000]
            if isinstance(e, CloudLimit):
                wait = e.retry_after_s if e.retry_after_s else DEFAULT_PARK_MIN * 60
                until = min(
                    _now() + timedelta(seconds=min(wait, 86_400)), next_reset() + timedelta(minutes=5)
                )
                park(self.db_path, p["id"], until, "limit reached")
            elif isinstance(e, CloudTimeout):
                park(
                    self.db_path,
                    p["id"],
                    _now() + timedelta(minutes=DEFAULT_PARK_MIN),
                    "not answering (busy)",
                )
            elif isinstance(e, CloudAuth):
                park(self.db_path, p["id"], _now() + timedelta(minutes=AUTH_PARK_MIN), "key rejected")
            notes.append(f"{p['id']}: {reason}")
            log.warning("AI writer %s failed for %s: %s", p["id"], task, reason)
            record(self.db_path, provider=p["id"], model=model, task=task, video_id=video_id,
                   requests=max(usage.requests, 1), tokens_in=usage.tokens_in, tokens_out=usage.tokens_out,
                   seconds=round(time.monotonic() - started, 1), ok=False, note=reason,
                   request=_request_text(system, messages), response=_replies_text(usage.replies, reason))  # fmt: skip
            return None
        finally:
            set_now(self.db_path, None)
        record(self.db_path, provider=p["id"], model=model, task=task, video_id=video_id,
               requests=usage.requests, tokens_in=usage.tokens_in, tokens_out=usage.tokens_out,
               seconds=round(time.monotonic() - started, 1), ok=True,
               note="; ".join(notes + usage.notes)[:2000],
               request=_request_text(system, messages), response=_replies_text(usage.replies))  # fmt: skip
        return out

    def _on_mac(self, system, messages, schema, temperature, task, video_id, notes):
        started = time.monotonic()
        model = getattr(self.mac, "model", "") or getattr(getattr(self.mac, "base", None), "model", "")
        set_now(self.db_path, {"provider": "mac", "task": task, "video_id": video_id, "since": _now()})
        self._mac_used = True
        try:
            out = self.mac.structured(system, messages, schema, temperature)
        except LLMError as e:
            record(self.db_path, provider="mac", model=model, task=task, video_id=video_id,
                   seconds=round(time.monotonic() - started, 1), ok=False,
                   note="; ".join([*notes, str(e)])[:2000],
                   request=_request_text(system, messages), response=_replies_text([], str(e)))  # fmt: skip
            raise
        finally:
            set_now(self.db_path, None)
        record(self.db_path, provider="mac", model=model, task=task, video_id=video_id,
               seconds=round(time.monotonic() - started, 1), ok=True, note="; ".join(notes)[:2000],
               request=_request_text(system, messages),
               response=out.model_dump_json(indent=1)[:MAX_TEXT])  # fmt: skip
        return out

    def unload(self) -> None:
        """Free the Mac model only if it was used — asking Ollama to unload a model that isn't loaded loads it."""
        if self._mac_used:
            self.mac.unload()
            self._mac_used = False


def test_provider(settings, p: dict, factories: dict | None = None) -> dict:
    """One tiny request to check a key and model (portal Test button). Recorded like any call."""

    class Ping(BaseModel):
        ok: bool

    started = time.monotonic()
    if p["kind"] == "mac":
        return {"ok": True, "message": "the Mac model is used through Ollama — no key needed"}
    if not key_set(settings, p["kind"]):
        return {"ok": False, "message": f"no {p['kind'].upper()}_API_KEY in .env"}
    usage = Usage()
    model = p.get("model") or ""
    try:
        client = make_client(p, settings, settings.db_path, factories)
        model = client.model
        client.structured("You check connections.", [{"role": "user", "content": 'Reply {"ok": true}'}],
                          Ping, 0, usage)  # fmt: skip
    except LLMError as e:
        record(settings.db_path, provider=p["id"], model=model, task="test", requests=max(usage.requests, 1),
               seconds=round(time.monotonic() - started, 1), ok=False, note=str(e)[:300])  # fmt: skip
        return {"ok": False, "message": str(e)[:300]}
    unpark(settings.db_path, p["id"])
    secs = round(time.monotonic() - started, 1)
    record(settings.db_path, provider=p["id"], model=model, task="test", requests=usage.requests,
           tokens_in=usage.tokens_in, tokens_out=usage.tokens_out, seconds=secs, ok=True)  # fmt: skip
    return {"ok": True, "message": f"{p['id']} works ({model}, {secs}s)"}
