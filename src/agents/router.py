"""Trend router: every shared trend goes to at most ONE channel — the one whose niche fits it best.

Shared trends are the ones no single channel asked for: Google Trends spikes and YouTube chart
videos. (A channel's own niche searches and RSS feeds already belong to it.) Sending a trend to
one channel only is the main guard against several of your channels covering the same story,
which YouTube reads as a duplicate-content network.

Your keywords decide first: a title matching a channel's `topic_exclude` never goes there, one
matching its `topic_include` goes there without asking the model. The rest are judged by the LLM
in batches against each channel's niche; a fit below MIN_FIT goes nowhere.
"""

from pydantic import BaseModel, Field

from src.db import Channel

MIN_FIT = 6
BATCH = 30

SYSTEM = """You route trending stories to the right YouTube channel of a network. Each channel has one niche.
Send each story to the ONE channel whose viewers would most want a video about it, or "none" when it fits
no channel well (celebrity gossip, sports scores, crime or politics with no useful angle for any niche).
Be strict: a channel only gets a story its niche is clearly about. Score the fit 0–10."""


class Route(BaseModel):
    n: int = Field(description="the story's number")
    channel: str = Field(description="a channel id from the list, or none")
    fit: int = Field(ge=0, le=10, description="how well it fits that channel's niche")


class Routes(BaseModel):
    routes: list[Route]


def _matches(words: list[str], text: str) -> bool:
    low = text.lower()
    return any(w.strip().lower() in low for w in words if w.strip())


def card(ch: Channel) -> str:
    line = f"- {ch.slug}: “{ch.name}” — {ch.niche or 'general'}"
    if ch.topic_include:
        line += f" (topics like: {', '.join(ch.topic_include[:8])})"
    return line


def route(llm, texts: list[str], chans: list[Channel]) -> list[tuple[str, float]]:
    """(channel slug or "none", fit) for each text, in order."""
    out: list[tuple[str, float] | None] = [None] * len(texts)
    ask: list[int] = []
    for i, text in enumerate(texts):
        allowed = [c for c in chans if not _matches(c.topic_exclude, text)]
        sure = [c for c in allowed if _matches(c.topic_include, text)]
        if len(sure) == 1:
            out[i] = (sure[0].slug, 10.0)
        elif not allowed:
            out[i] = ("none", 0.0)
        else:
            ask.append(i)
    by_slug = {c.slug: c for c in chans}
    for start in range(0, len(ask), BATCH):
        batch = ask[start : start + BATCH]
        listing = "\n".join(f"[{n}] {texts[i]}" for n, i in enumerate(batch, start=1))
        prompt = (
            "Channels:\n" + "\n".join(card(c) for c in chans) + "\n\nStories:\n" + listing
            + "\n\nReturn one route per story number."
        )  # fmt: skip
        result = llm.structured(SYSTEM, [{"role": "user", "content": prompt}], Routes, temperature=0)
        for r in result.routes:
            if not 1 <= r.n <= len(batch):
                continue
            i = batch[r.n - 1]
            ch = by_slug.get(r.channel)
            ok = ch is not None and r.fit >= MIN_FIT and not _matches(ch.topic_exclude, texts[i])
            out[i] = (ch.slug, float(r.fit)) if ok else ("none", float(r.fit))
    return [o or ("none", 0.0) for o in out]
