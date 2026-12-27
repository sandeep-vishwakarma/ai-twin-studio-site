"""Cross-channel duplicate guard: YouTube penalises networks that upload near-identical scripts.

Each new script's narration is compared with every script written in the last 60 days on any
channel of the network, using 5-word shingles (overlapping runs of 5 words) and Jaccard overlap.
Two genuinely different scripts on the same topic share well under 10%; a light rewrite of the
same script shares 40%+.
"""

import re
from datetime import timedelta

from sqlmodel import col, select

from src import db
from src.config import Settings

SIMILAR = 0.3  # share of 5-word runs in common above which a script counts as a near-copy
LOOKBACK_DAYS = 60
_WORD = re.compile(r"[\wऀ-ॿ]+")


def narration(script: dict | None) -> str:
    """All spoken text of a short, a long video or a community post."""
    script = script or {}
    if "text" in script:  # community post
        return " ".join(
            [script.get("text", ""), script.get("poll_question", ""), *script.get("poll_options", [])]
        )
    segs = script.get("segments") or [s for ch in script.get("chapters", []) for s in ch.get("segments", [])]
    return " ".join(s.get("narration", "") for s in segs)


def shingles(text: str, k: int = 5) -> set[tuple[str, ...]]:
    words = _WORD.findall(text.lower())
    return {tuple(words[i : i + k]) for i in range(max(0, len(words) - k + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def most_similar(s: Settings, video: db.Video) -> tuple[int | None, float]:
    """(id of the closest other script on any channel, overlap 0–1)."""
    mine = shingles(narration(video.script))
    if not mine:
        return None, 0.0
    since = db.utcnow() - timedelta(days=LOOKBACK_DAYS)
    with db.session(s.db_path) as ses:
        others = ses.exec(
            select(db.Video.id, db.Video.script).where(
                db.Video.id != video.id,
                db.Video.created_at >= since,
                col(db.Video.script).is_not(None),
            )
        ).all()
    best_id, best = None, 0.0
    for vid, script in others:
        score = jaccard(mine, shingles(narration(script)))
        if score > best:
            best_id, best = vid, score
    return best_id, round(best, 3)
