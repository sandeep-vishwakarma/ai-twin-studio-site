"""The learning loop: every outcome makes the next video better.

Signals collected per item:
  * your decision — approved / published, or rejected with a reason (Telegram buttons / portal)
  * automatic checks — guardrail fixes, Content Verify blocks, voice-QA failures
  * YouTube performance — views, likes, comments (analytics agent)

How they're used (no training needed — works from the first video):
  * examples()   — the best-performing scripts are shown to the writer as examples to follow
  * lessons()    — recurring problems become explicit instructions in the writing prompts
  * topic_boost()— topics like your winners get boosted, topics like your rejects get pushed down

And, once enough approved scripts exist, `src/finetune.py` trains a LoRA on them (MLX) and only
switches to it if it beats the current model on held-out prompts.
"""

import json
import math
import re
from collections import Counter
from datetime import timedelta
from pathlib import Path

from sqlmodel import col, select

from src import db
from src.config import Settings
from src.db import VideoStatus

REJECT_REASONS = {
    "boring": "Boring / weak hook",
    "inaccurate": "Inaccurate or vague claims",
    "off_topic": "Off-topic for the channel",
    "bad_visuals": "Visuals don't match",
    "bad_voice": "Voice or pronunciation",
    "too_long": "Too long / slow",
    "other": "Other",
}

# reason → instruction the writer gets while the problem keeps recurring
LESSON_FOR_REASON = {
    "boring": "Open with a surprising, concrete hook in the first sentence and give a specific example in every point.",
    "inaccurate": "Only state facts you are certain of; prefer well-known features and say exactly where to tap or click.",
    "off_topic": "Stay strictly inside the channel niche — practical AI tools, software and tech tips.",
    "bad_visuals": "Describe concrete, filmable shots (hands on a phone, a laptop screen, a desk) — avoid abstract imagery.",
    "bad_voice": "Avoid abbreviations, symbols and unusual names that are hard to read aloud; spell numbers as words.",
    "too_long": "Be tighter: one idea per sentence, no filler, no repeating a point.",
}
LESSON_FOR_FAILURE = {
    "voice qa": "Avoid symbols, emojis and acronyms in narration — they are often mispronounced.",
    "children": "Never mention or show children or kids.",
    "illegal_activity": "Teach cybersecurity defensively; never explain how to attack someone else.",
    "privacy": "Use placeholder contact details only (name@example.com).",
    "the narration is": "Write the full requested length — count your sentences before answering.",
}
STOPWORDS = set(
    [
        "a",
        "an",
        "the",
        "to",
        "of",
        "in",
        "on",
        "for",
        "and",
        "or",
        "with",
        "your",
        "you",
        "how",
        "why",
        "what",
        "is",
        "are",
        "be",
        "this",
        "that",
        "from",
        "by",
        "at",
        "it",
    ]
)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zऀ-ॿ]+", text.lower()) if w not in STOPWORDS and len(w) > 2}


def performance(pub: db.Publication) -> float | None:
    """Views per day since publishing, boosted a little by likes and comments. None until measured."""
    if pub.views is None or not pub.published_at:
        return None
    days = max((db.utcnow() - pub.published_at).total_seconds() / 86400, 0.5)
    engagement = ((pub.likes or 0) + 2 * (pub.comments or 0)) / max(pub.views, 1)
    return round(pub.views / days * (1 + 5 * min(engagement, 0.2)), 2)


def outcomes(s: Settings, days: int = 60) -> list[dict]:
    """One row per finished item: status, reason, score, title, format, language, channel."""
    since = db.utcnow() - timedelta(days=days)
    with db.session(s.db_path) as ses:
        videos = ses.exec(select(db.Video).where(db.Video.updated_at >= since)).all()
        pubs = {
            p.video_id: p
            for p in ses.exec(select(db.Publication).where(db.Publication.platform == "youtube"))
        }
    rows = []
    for v in videos:
        if v.status not in (
            VideoStatus.published,
            VideoStatus.approved,
            VideoStatus.rejected,
            VideoStatus.failed,
            VideoStatus.blocked,
        ):
            continue
        pub = pubs.get(v.id)
        rows.append({
            "id": v.id, "format": v.format, "language": v.language, "channel": v.channel,
            "status": v.status.value,
            "title": (v.script or {}).get("title") or (v.plan or {}).get("working_title", ""),
            "reason": v.reject_reason, "error": v.error or "", "score": performance(pub) if pub else None,
            "views": pub.views if pub else None, "likes": pub.likes if pub else None,
            "comments": pub.comments if pub else None, "url": pub.url if pub else None,
        })  # fmt: skip
    return rows


def examples(s: Settings, fmt: str, channel: str, k: int = 2) -> list[str]:
    """Narration of the best approved/published scripts in this lane, best first."""
    with db.session(s.db_path) as ses:
        good = ses.exec(
            select(db.Video).where(
                db.Video.format == fmt,
                db.Video.channel == channel,
                col(db.Video.status).in_([VideoStatus.published, VideoStatus.approved]),
            )
        ).all()
        pubs = {p.video_id: p for p in ses.exec(select(db.Publication))}
    ranked = sorted(
        good,
        key=lambda v: (performance(pubs[v.id]) if v.id in pubs and pubs[v.id].views else -1, v.id),
        reverse=True,
    )
    out = []
    for v in ranked[:k]:
        segs = (v.script or {}).get("segments") or [
            s_ for ch in (v.script or {}).get("chapters", []) for s_ in ch["segments"]
        ]
        text = " ".join(seg["narration"] for seg in segs)[:900]
        if text:
            out.append(f"“{(v.script or {}).get('title', '')}”: {text}")
    return out


def lessons(s: Settings, channel: str | None = None, days: int = 30, min_count: int = 1) -> list[str]:
    """Instructions distilled from recent rejections and failures (most frequent first)."""
    rows = [r for r in outcomes(s, days) if channel in (None, r["channel"])]
    counts: Counter = Counter()
    for r in rows:
        if r["reason"] in LESSON_FOR_REASON:
            counts[LESSON_FOR_REASON[r["reason"]]] += 2  # your judgement weighs double
        err = r["error"].lower()
        for needle, lesson in LESSON_FOR_FAILURE.items():
            if needle in err:
                counts[lesson] += 1
    return [lesson for lesson, n in counts.most_common(6) if n >= min_count]


def topic_boost(s: Settings, title: str, channel: str) -> float:
    """0.7–1.3 multiplier: closer to topics that did well (or you approved) → higher, closer to rejects → lower."""
    words = _words(title)
    if not words:
        return 1.0
    pull = 0.0
    for r in outcomes(s, 90):
        if r["channel"] != channel:
            continue
        overlap = len(words & _words(r["title"])) / max(len(words), 1)
        if not overlap:
            continue
        if r["status"] == "rejected" and r["reason"] in ("off_topic", "boring", None):
            pull -= overlap
        elif r["status"] in ("published", "approved"):
            pull += overlap * (1 + math.log10(1 + (r["score"] or 0)))
    return round(min(1.3, max(0.7, 1 + 0.15 * pull)), 3)


def prompt_block(s: Settings, fmt: str, channel: str) -> str:
    """Text appended to the writer's prompt: what worked, what to avoid."""
    parts = []
    if ex := examples(s, fmt, channel):
        parts.append("Scripts that worked well on this channel (match their style and quality, not their topic):\n"
                     + "\n".join(f"- {e}" for e in ex))  # fmt: skip
    from src.agents.reels import playbook

    if pb := playbook(s, channel):
        parts.append(pb)
    if ls := lessons(s, channel):
        parts.append("Lessons from earlier videos — follow them:\n" + "\n".join(f"- {line}" for line in ls))
    return ("\n\n" + "\n\n".join(parts)) if parts else ""


# --- training data for fine-tuning ------------------------------------------------------


def record_pair(folder: Path, kind: str, system: str, prompt: str, output: str) -> None:
    """Keep the final accepted (prompt → output) of each writing step. Becomes training data once
    you approve the video."""
    with (folder / "training_pairs.jsonl").open("a") as f:
        f.write(
            json.dumps(
                {"kind": kind, "system": system, "prompt": prompt, "output": output}, ensure_ascii=False
            )
            + "\n"
        )
