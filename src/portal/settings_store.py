"""Read and update the network-wide settings you can change from the portal (written to .env).
Per-channel settings (language, priority, volume, voice, intro) live in the Channels page instead.

Only the keys in EDITABLE can be changed, every value is validated by the Settings model
before anything is written, and secrets (API keys, tokens) are never sent to the browser.
Agents pick up changes on their next run (each Manager cycle starts a fresh process).
"""

import json
import re
from pathlib import Path
from typing import Any

from src.config import PROJECT_ROOT, Settings, get_settings

# key → (label, kind, help). kind: str | int | float | bool | choice:<a|b> | list | languages
EDITABLE: dict[str, tuple[str, str, str]] = {
    "niche": ("Default niche", "str", "Used by channels that don't set their own niche (Channels page)"),
    "youtube_privacy": (
        "Upload privacy",
        "choice:private|unlisted|public",
        "Start private; public when you trust it",
    ),
    "presenter_mode": ("Presenter", "choice:faceless|twin", "faceless = AI voice + stock footage"),
    "daily_compute_hours": (
        "Mac production hours per day",
        "float",
        "Shared between channels in your priority order (Channels page); lower it to keep the Mac free",
    ),
    "hindi_polish": (
        "Hindi polish pass",
        "bool",
        "One extra editing pass on Hindi scripts for natural spoken Hindi (no literal translations or "
        "English idioms in Devanagari). Numbers, facts and length are checked unchanged.",
    ),
    "research_enabled": (
        "Research facts before writing",
        "bool",
        "Explainer videos search today's news and Wikipedia first; every number said in the video must come "
        "from those sources (others are rewritten or cut), and the sources go in the description.",
    ),
    "upload_backlog_limit": (
        "Upload backlog limit",
        "int",
        "0 = never stop making videos when the YouTube upload quota runs out (they queue and upload after "
        "the reset, in channel priority). A number pauses new videos once that many are waiting.",
    ),
    "work_minutes_short": (
        "Mac minutes per Short",
        "float",
        "Working time (write, check, voice, render) — the scheduler plans with it",
    ),
    "work_minutes_long": ("Mac minutes per long video", "float", ""),
    "ollama_model": ("AI brain (Ollama model)", "str", "e.g. qwen3:8b — must be pulled in Ollama"),
    "ollama_idle_minutes": (
        "Unload the AI brain after idle minutes",
        "float",
        "Frees ~8 GB this long after the last AI step (2 = soon; 10 = Ollama's usual)",
    ),
    "trend_interval_hours": (
        "Hours between trend scans",
        "float",
        "Each scan uses ~1,000 of 10,000 daily API units",
    ),
    "max_wer": ("English voice check strictness", "float", "Max word error rate per section (0.15 = 15%)"),
    "hi_max_wer": ("Hindi voice check strictness", "float", ""),
    "allow_security_education": (
        "Allow ethical-hacking / security education",
        "bool",
        "Phishing, scams, cracked passwords explained defensively → AI reviewer decides instead of auto-block",
    ),
    "description_ai_disclosure": (
        "AI line in the description",
        "bool",
        "“AI-generated content: …” in every description. YouTube's synthetic-content flag is always set",
    ),
    "onscreen_ai_label": (
        "On-screen AI label",
        "bool",
        "Corner text on the video. YouTube's synthetic-content flag + description disclosure are always on",
    ),
    "background_music_volume": (
        "Background music volume (dB)",
        "float",
        "Only if you put tracks in data/music/; −24 is subtle",
    ),
}
# When a change takes effect. Settings in .env are read when a process starts, so "next" = from the next cycle.
# "locked" settings would change a step half-way (the Mac writer model, voice checks, how videos are drawn):
# they can't be changed while a cycle is running (the portal greys them out, the API answers 409).
APPLIES: dict[str, str] = {
    "niche": "next",
    "youtube_privacy": "next",
    "presenter_mode": "locked",
    "daily_compute_hours": "next",
    "hindi_polish": "next",
    "research_enabled": "next",
    "upload_backlog_limit": "next",
    "work_minutes_short": "next",
    "work_minutes_long": "next",
    "ollama_model": "locked",
    "trend_interval_hours": "next",
    "max_wer": "locked",
    "hi_max_wer": "locked",
    "allow_security_education": "next",
    "description_ai_disclosure": "next",
    "onscreen_ai_label": "locked",
    "background_music_volume": "locked",
}


class Locked(ValueError):
    """A locked setting was changed while a cycle is running."""


SECRET_KEYS = {
    "youtube_api_key",
    "pixabay_api_key",
    "pexels_api_key",
    "telegram_bot_token",
    "telegram_chat_id",
    "gemini_api_key",
    "groq_api_key",
}


def _env_path() -> Path:
    return PROJECT_ROOT / ".env"


def current() -> Settings:
    get_settings.cache_clear()
    return get_settings()


def run_state(s: Settings | None = None) -> dict:
    from src import progress

    s = s or current()
    return progress.run_state(s.data_path, s.videos_path)


def read() -> dict[str, Any]:
    s = current()
    state = run_state(s)
    fields = []
    for key, (label, kind, help_) in EDITABLE.items():
        applies = APPLIES.get(key, "next")
        fields.append({
            "key": key, "label": label, "kind": kind, "help": help_, "value": getattr(s, key),
            "applies": applies, "locked": applies == "locked" and state["running"],
        })  # fmt: skip
    return {
        "run": state,
        "fields": fields,
        "secrets": {k: bool(getattr(s, k, "")) for k in sorted(SECRET_KEYS)},  # set / not set only
    }


def _encode(kind: str, value: Any) -> str:
    if kind in ("list", "languages"):
        return json.dumps(list(value), ensure_ascii=False)
    if isinstance(value, str) and (" " in value or "," in value or "&" in value):
        return json.dumps(value, ensure_ascii=False)
    return str(value).lower() if isinstance(value, bool) else str(value)


def update(changes: dict[str, Any]) -> dict[str, Any]:
    """Validate everything first, then rewrite only the changed lines of .env."""
    unknown = set(changes) - set(EDITABLE)
    if unknown:
        raise ValueError(f"not editable here: {', '.join(sorted(unknown))}")
    s = current()
    base = s.model_dump()
    locked = sorted(k for k, v in changes.items() if APPLIES.get(k) == "locked" and v != base.get(k))
    if locked and run_state(s)["running"]:
        names = ", ".join(EDITABLE[k][0] for k in locked)
        raise Locked(f"a cycle is running — {names} can be changed when it finishes")
    candidate = {**base, **changes}
    validated = Settings.model_validate(
        {k: v for k, v in candidate.items() if k in Settings.model_fields}, strict=False
    )

    path = _env_path()
    text = path.read_text() if path.exists() else ""
    for key in changes:
        line = f"{key.upper()}={_encode(EDITABLE[key][1], getattr(validated, key))}"
        pattern = re.compile(rf"^{key.upper()}=.*$", re.MULTILINE)
        text = pattern.sub(line, text) if pattern.search(text) else text.rstrip("\n") + f"\n{line}\n"
    path.write_text(text)
    return read()
