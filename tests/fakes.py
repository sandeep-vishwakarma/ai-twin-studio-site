"""Fakes for every external service, so agent tests never touch the network or MLX."""

import re
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

import numpy as np

from src import db
from src.audio.align import Word


def shots_for(messages):
    import re

    from src.planner.schema import Shot, Shots

    n = int(re.search(r"Give exactly (\d+) shots", messages[0]["content"]).group(1))
    return Shots(
        shots=[
            Shot(visual_prompt=f"shot {i}", motion_prompt="slow push-in", stock_query=f"laptop desk {i}")
            for i in range(n)
        ]
    )


def review(verdict="pass", evidence="", **overrides):
    """A SafetyReview responder: every category gets `verdict` unless overridden."""
    from src.agents.content_verify import CategoryVerdict, SafetyReview
    from src.planner.schema import BaseModel  # noqa: F401  (keeps import order simple)
    from src.safety.policy import CATEGORIES

    return SafetyReview(
        verdicts=[
            CategoryVerdict(
                category=c,
                verdict=overrides.get(c, verdict),
                evidence=evidence if c in overrides else "",
                reason="test",
            )
            for c in CATEGORIES
        ]
    )


def claims_ok():
    from src.agents.post_maker import ClaimsReview

    return ClaimsReview(claims=[])


def confirmation(violates):
    from src.agents.content_verify import Confirmation

    return Confirmation(violates=violates, explanation="test")


def routes_to_first_channel(messages):
    """Default router answer: every story to the first channel listed, fit 8."""
    from src.agents.router import Route, Routes

    text = messages[-1]["content"]
    first = re.search(r"^- ([\w-]+):", text, re.M).group(1)
    stories = text.split("Stories:", 1)[1]
    return Routes(
        routes=[Route(n=int(n), channel=first, fit=8) for n in re.findall(r"^\[(\d+)\]", stories, re.M)]
    )


def reel_insights(messages):
    from src.agents.reels import ReelInsight, ReelInsights

    n = len(re.findall(r"^\[(\d+)\]", messages[-1]["content"], re.M))
    return ReelInsights(reels=[
        ReelInsight(n=i, topic=f"Our take on breakout {i}", hook_style="warning", format="list", angle="more useful", fit=8)
        for i in range(1, n + 1)
    ])  # fmt: skip


class FakeFeeds:
    """Google Trends / RSS without the network."""

    def __init__(self, trends=(), feeds=None):
        self.trends, self.feeds = list(trends), feeds or {}

    def google_trends(self, geo="IN"):
        return list(self.trends) if geo == "IN" else []

    def rss(self, url):
        return list(self.feeds.get(url, []))


def _same_lines(messages):
    from src.agents.post_maker import PolishedLines

    text = messages[0]["content"]
    return PolishedLines(sentences=[m.group(1) for m in re.finditer(r"^\d+\. (.*)$", text, re.M)])


def _no_storyline(_messages):
    from src.llm import LLMError

    raise LLMError("no chapter names in this test")


def _no_screen_hook(_messages):
    from src.llm import LLMError

    raise LLMError("no Hindi hook in this test")


class FakeLLM:
    """Returns queued outputs per schema; records every call."""

    def __init__(self, **queues):
        self.queues = defaultdict(list, {k: list(v) for k, v in queues.items()})
        self.queues.setdefault("Shots", [shots_for] * 50)
        self.queues.setdefault("SafetyReview", [lambda _m: review()] * 50)
        self.queues.setdefault("Confirmation", [lambda _m: confirmation(True)] * 50)
        self.queues.setdefault("ClaimsReview", [lambda _m: claims_ok()] * 200)
        self.queues.setdefault("Routes", [routes_to_first_channel] * 50)
        self.queues.setdefault("ReelInsights", [reel_insights] * 50)
        # the slide designer: by default an empty design, so the line stays footage
        self.queues.setdefault("Scene", [lambda _m: _empty_scene()] * 500)
        # the Hindi editor: by default returns the lines unchanged
        self.queues.setdefault("PolishedLines", [_same_lines] * 500)
        # chapter names for long videos: by default "not made", so the English titles stay
        self.queues.setdefault("Storyline", [_no_storyline] * 50)
        self.queues.setdefault("ScreenHook", [_no_screen_hook] * 50)
        self.calls = []
        self.systems = []  # the system prompt of each call, in step with `calls`
        self.unloaded = 0

    def structured(self, system, messages, schema, temperature=None):
        self.calls.append((schema.__name__, messages))
        self.systems.append(system)
        q = self.queues[schema.__name__]
        if not q:
            raise AssertionError(f"FakeLLM: no output queued for {schema.__name__}")
        out = q.pop(0)
        return out(messages) if callable(out) else out

    def unload(self):
        self.unloaded += 1


def yt_video(vid, title, views=100_000, hours_ago=10, duration="PT45S", likes=5000, comments=300):
    published = (db.utcnow() - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")
    return {
        "id": vid,
        "snippet": {
            "title": title,
            "channelTitle": "Some Channel",
            "publishedAt": published,
            "tags": ["ai", "tools"],
            "categoryId": "28",
        },
        "statistics": {"viewCount": str(views), "likeCount": str(likes), "commentCount": str(comments)},
        "contentDetails": {"duration": duration},
    }


class FakeReader:
    def __init__(self, chart=(), search=()):
        self.chart, self.search = list(chart), {v["id"]: v for v in search}
        self.searches = 0

    def most_popular(self, region, category_id, max_results=50):
        return self.chart if (region, category_id) == ("US", "28") else []

    def search_recent(self, query, published_after, duration, max_results=25, language="en"):
        self.searches += 1
        return list(self.search) if duration == "short" else []

    def videos(self, ids):
        return [self.search[i] for i in ids if i in self.search]


class FakePublisher:
    def __init__(self):
        self.uploads, self.thumbs = [], []
        self.playlists, self.playlist_items, self.comments = [], [], []

    def upload(
        self,
        path,
        *,
        title,
        description,
        tags,
        category_id,
        privacy="private",
        language="en",
        synthetic=True,
        made_for_kids=False,
    ):
        self.uploads.append(
            {
                "path": Path(path),
                "title": title,
                "description": description,
                "tags": tags,
                "privacy": privacy,
                "language": language,
                "synthetic": synthetic,
                "category": category_id,
                "made_for_kids": made_for_kids,
            }
        )
        return f"yt{len(self.uploads)}"

    def set_thumbnail(self, video_id, image):
        self.thumbs.append((video_id, Path(image)))

    def create_playlist(self, title, description="", privacy="public"):
        self.playlists.append({"title": title, "privacy": privacy})
        return f"PL{len(self.playlists)}"

    def add_to_playlist(self, playlist_id, video_id):
        self.playlist_items.append((playlist_id, video_id))

    def comment(self, video_id, text):
        self.comments.append((video_id, text))
        return f"c{len(self.comments)}"


class FakePhone:
    def __init__(self):
        self.texts, self.files, self.pending_taps, self.acks = [], [], [], []

    def send_text(self, text, markup=None):
        self.texts.append((text, markup))
        return len(self.texts)

    def send_file(self, kind, path, caption, markup=None):
        self.files.append((kind, Path(path), caption, markup))
        return len(self.files)

    def taps(self, offset):
        taps, self.pending_taps = self.pending_taps, []
        return [(f"cb{i}", d) for i, d in enumerate(taps)], offset + len(taps)

    def ack(self, callback_id, text):
        self.acks.append(text)


class FakeTTS:
    """Speaks ~0.38 s per word; remembers what it said so FakeASR can 'hear' it."""

    sample_rate = 24000

    def __init__(self):
        self.last = ""

    def synthesize(self, text, ref_audio, seed=0):
        self.last, self.seed = text, seed
        n = int(len(text.split()) * 0.38 * self.sample_rate)
        tone = 0.3 * np.sin(np.linspace(0, 440 * 2 * np.pi * n / self.sample_rate, n)).astype(np.float32)
        return np.concatenate([np.zeros(2400, np.float32), tone, np.zeros(2400, np.float32)])


class FakeASR:
    def __init__(self, tts, garble_first=0):
        self.tts, self.garble_first, self.calls = tts, garble_first, 0

    def transcribe(self, audio):
        self.calls += 1
        words = self.tts.last.split()
        if self.calls <= self.garble_first:
            words = ["mumble"] * len(words)
        return " ".join(words), [Word(w, i * 0.38, i * 0.38 + 0.3) for i, w in enumerate(words)]


def _empty_scene():
    from src.planner.schema import Scene

    return Scene(kind="clip")


class FakeResearch:
    """Stands in for src.research: returns `data` (None = research off), records the queries."""

    def __init__(self, data: dict | None = None):
        self.data, self.queries = data, []

    def run(self, llm, query, lang, cache, client=None):
        self.queries.append((query, lang))
        return self.data
