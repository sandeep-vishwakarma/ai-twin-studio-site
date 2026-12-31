"""Free stock video for faceless videos — Pixabay (default) or Pexels.

Both libraries are free for commercial use without attribution (we still record credits).
Every candidate clip's description (tags / page title) is screened with the Content Verify
rules, so clips described as showing children, violence, nudity etc. are never downloaded.
You still watch the finished video before it is published.
"""

import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from src.safety.policy import scan

BLOCKED_FOR_STOCK = {"children", "nudity_sexual", "violence", "gambling_money_games", "illegal_activity"}


class StockError(RuntimeError):
    pass


@dataclass
class StockClip:
    id: int
    page_url: str
    author: str
    duration: float
    width: int
    height: int
    file_url: str
    tags: str = ""
    source: str = "pexels"

    @property
    def description(self) -> str:
        """Page slug words (…/video/woman-typing-on-a-laptop-3205624/) plus the library's tags."""
        slug = self.page_url.rstrip("/").rsplit("/", 1)[-1]
        return f"{re.sub(r'-?\d+$', '', slug).replace('-', ' ')} {self.tags}".strip()


def _target_short_side(f: dict, portrait: bool) -> int:
    """1080p, except a landscape clip in a Short: it is shown 1080 px wide (scaled down from 1280 at 720p,
    from 1920 at 1080p), so 720p looks the same there and downloads about half the bytes."""
    landscape = f["width"] > f["height"]
    return 720 if portrait and landscape and f["width"] >= 1080 else 1080


def pick_file(files: list[dict], portrait: bool) -> dict | None:
    """The rendition closest to the size the video needs (avoids downloading 4K)."""
    sized = [f for f in files if f.get("width") and f.get("height") and f.get("link")]
    good = [f for f in sized if min(f["width"], f["height"]) >= 720]
    if not good:
        return None
    return min(
        good,
        key=lambda f: (
            abs(min(f["width"], f["height"]) - _target_short_side(f, portrait)),
            (f["height"] > f["width"]) != portrait,
        ),
    )


_STOP = {"a", "an", "the", "of", "on", "in", "with", "and", "for", "to", "at", "your", "its", "is", "screen"}
# Camera / mood words say how a shot looks, not what is in it — a tag match on them isn't a real match.
_STOP |= {
    "closeup",
    "close",
    "modern",
    "sleek",
    "stylized",
    "stylised",
    "morning",
    "light",
    "lighting",
    "animation",
    "animated",
    "view",
    "shot",
    "background",
    "footage",
    "beautiful",
    "slow",
    "motion",
    "side",
    "top",
    "dark",
    "bright",
    "glowing",
    "cinematic",
    "abstract",
    "concept",
    "icon",
    "scene",
}


def relevance(query: str, clip: StockClip) -> int:
    """How many meaningful words of the shot description the clip's tags / title contain."""
    words = {w for w in re.findall(r"[a-z]+", query.lower()) if w not in _STOP and len(w) > 2}
    have = set(re.findall(r"[a-z]+", clip.description.lower()))
    return len(words & have)


# Footage that's fine on Pixabay but wrong for this channel: bodies, medical exams, underwear, injury.
AVOID_TAGS = {
    "patient",
    "abdomen",
    "belly",
    "chest",
    "torso",
    "shirtless",
    "underwear",
    "lingerie",
    "bikini",
    "swimsuit",
    "massage",
    "surgery",
    "injection",
    "syringe",
    "wound",
    "injury",
    "hospital bed",
    "medical examination",
    "medical-examination",
    "electrode",
    "x-ray",
    "operation",
    "skin",
    "body",
    # raw chroma-key footage looks broken in a finished video
    "green-screen",
    "green screen",
    "greenscreen",
    "chroma",
    "chroma-key",
}


def is_safe(clip: StockClip) -> bool:
    words = {w.strip() for w in re.split(r"[,\s]+", clip.description.lower()) if w.strip()}
    if words & AVOID_TAGS or any(t in clip.description.lower() for t in AVOID_TAGS if " " in t or "-" in t):
        return False
    hits = scan({"stock": clip.description})
    return not [f for f in hits if f.severity == "hard" and f.category in BLOCKED_FOR_STOCK]


class StockLibrary:
    source = "stock"

    def __init__(self, cache_dir: Path, http: httpx.Client):
        self.cache_dir = cache_dir
        self.http = http

    def search(self, query: str, portrait: bool, min_seconds: float) -> list[StockClip]:
        raise NotImplementedError

    def _search(self, query: str, portrait: bool, min_seconds: float) -> list[StockClip]:
        """search() with a per-run memo: broadening and fallbacks repeat queries, and Pixabay allows
        100 requests a minute."""
        memo = self.__dict__.setdefault("_memo", {})
        key = (query.lower(), portrait, round(min(min_seconds, 4), 1))
        if key not in memo:
            memo[key] = self.search(query, portrait, min_seconds)
        return memo[key]

    def find(
        self, query: str, portrait: bool, min_seconds: float, exclude: set[int], fallback: str
    ) -> StockClip:
        """Best unused safe clip for `query`. A clip must have at least one of the searched words in its
        tags (search engines return loosely related results — bees for "torque converter"); if the
        line's words find nothing that matches, the channel's own niche footage is used (`fallback`,
        comma-separated queries), then any safe clip. Ranked by tag match, orientation, length."""
        words = query.split()
        own = dict.fromkeys(a for a in (query, " ".join(words[:2]), words[0] if words else "") if a)
        fallbacks = list(dict.fromkeys(f.strip() for f in fallback.split(",") if f.strip()))

        def rank(c: StockClip, q: str = "") -> tuple:
            return (
                relevance(query, c),
                relevance(q, c),
                (c.height > c.width) == portrait,
                c.duration >= min_seconds,
            )

        for q in own:  # the line's own words, matched in the tags
            fresh = [
                c for c in self._search(q, portrait, min_seconds)
                if c.id not in exclude and is_safe(c) and relevance(q, c) > 0
            ]  # fmt: skip
            if fresh:
                return max(fresh, key=rank)
        for q in fallbacks:  # this channel's niche footage instead of something random
            fresh = [c for c in self._search(q, portrait, min_seconds) if c.id not in exclude and is_safe(c)]
            if fresh:
                return max(fresh, key=lambda c, q=q: rank(c, q))
        # every fresh clip for these words is already used: reuse the best-matching safe one rather than stall
        for q in dict.fromkeys([query, *fallbacks]):
            safe = [c for c in self._search(q, portrait, min_seconds) if is_safe(c)]
            if safe:
                return max(safe, key=lambda c, q=q: rank(c, q))
        raise StockError(f"no suitable stock clip for “{query}”")

    def download(self, clip: StockClip, attempts: int = 3) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"{clip.source}_{clip.id}_{min(clip.width, clip.height)}p.mp4"
        if path.exists() and path.stat().st_size > 0:
            return path
        for other in self.cache_dir.glob(f"{clip.source}_{clip.id}_*p.mp4"):  # same clip, other size
            if other.stat().st_size > 0:
                return other
        tmp = path.with_suffix(".part")
        for attempt in range(1, attempts + 1):
            try:
                with self.http.stream("GET", clip.file_url, timeout=httpx.Timeout(30, read=120)) as r:
                    r.raise_for_status()
                    with tmp.open("wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                tmp.rename(path)
                return path
            except httpx.HTTPError as e:
                tmp.unlink(missing_ok=True)
                if attempt == attempts:
                    raise StockError(
                        f"download of {clip.source} clip {clip.id} failed: {type(e).__name__}"
                    ) from e
                time.sleep(3 * attempt)
        raise AssertionError("unreachable")

    def _get(self, url: str, params: dict) -> httpx.Response:
        limited = 0
        attempt = 0
        while True:
            attempt += 1
            try:
                resp = self.http.get(url, params=params)
            except httpx.HTTPError as e:
                if attempt >= 3:
                    raise StockError(f"{self.source} search failed: {type(e).__name__}") from e
                time.sleep(2 * attempt)
                continue
            # Per-minute limits (Pixabay: 100 / minute): a long video's 70+ searches hit it every time,
            # and giving up for the cycle meant starting over — and hitting it again — 30 minutes later.
            if resp.status_code == 429 and limited < 3:
                limited += 1
                time.sleep(_retry_after(resp))
                continue
            return resp

    def _check(self, resp: httpx.Response) -> dict:
        if resp.status_code == 429:
            raise StockError(f"{self.source} rate limit reached — will retry next cycle")
        if resp.status_code in (400, 401, 403):
            raise StockError(f"{self.source} rejected the API key ({resp.status_code}) — check .env")
        resp.raise_for_status()
        return resp.json()


def _retry_after(resp: httpx.Response) -> float:
    """Seconds to wait before retrying a 429: the server's Retry-After / X-RateLimit-Reset, else a minute."""
    for header in ("retry-after", "x-ratelimit-reset"):
        try:
            return min(max(float(resp.headers[header]), 1.0), 65.0)
        except (KeyError, ValueError):
            continue
    return 61.0


class Pixabay(StockLibrary):
    """https://pixabay.com/api/docs/#api_search_videos — free key, 100 requests / minute."""

    source = "pixabay"
    API = "https://pixabay.com/api/videos/"

    def __init__(self, api_key: str, cache_dir: Path, client: httpx.Client | None = None):
        if not api_key and client is None:
            raise StockError("PIXABAY_API_KEY is not set — get a free key at https://pixabay.com/api/docs/")
        super().__init__(cache_dir, client or httpx.Client(timeout=60, follow_redirects=True))
        self.api_key = api_key

    def search(self, query: str, portrait: bool, min_seconds: float) -> list[StockClip]:
        data = self._check(
            self._get(
                self.API,
                params={
                    "key": self.api_key,
                    "q": query[:100],
                    "video_type": "film",
                    "safesearch": "true",
                    "per_page": 20,
                    "order": "popular",
                },
            )
        )
        clips = []
        for h in data.get("hits", []):
            renditions = [
                {"width": v.get("width"), "height": v.get("height"), "link": v.get("url")}
                for v in (h.get("videos") or {}).values()
            ]
            f = pick_file(renditions, portrait)
            if f is None or h.get("duration", 0) < min(min_seconds, 4):
                continue
            clips.append(
                StockClip(
                    id=h["id"],
                    page_url=h.get("pageURL", ""),
                    author=h.get("user", ""),
                    duration=float(h.get("duration", 0)),
                    width=f["width"],
                    height=f["height"],
                    file_url=f["link"],
                    tags=h.get("tags", ""),
                    source=self.source,
                )
            )
        return clips


class Pexels(StockLibrary):
    """https://www.pexels.com/api/ — (new keys paused as of Dec 2026; kept for existing keys)."""

    source = "pexels"
    API = "https://api.pexels.com/videos/search"

    def __init__(self, api_key: str, cache_dir: Path, client: httpx.Client | None = None):
        if not api_key and client is None:
            raise StockError("PEXELS_API_KEY is not set")
        super().__init__(
            cache_dir,
            client or httpx.Client(headers={"Authorization": api_key}, timeout=60, follow_redirects=True),
        )

    def search(self, query: str, portrait: bool, min_seconds: float) -> list[StockClip]:
        data = self._check(
            self._get(
                self.API,
                params={
                    "query": query,
                    "orientation": "portrait" if portrait else "landscape",
                    "size": "medium",
                    "per_page": 15,
                },
            )
        )
        clips = []
        for v in data.get("videos", []):
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"]
            f = pick_file(files, portrait)
            if f is None or v.get("duration", 0) < min(min_seconds, 4):
                continue
            clips.append(
                StockClip(
                    id=v["id"],
                    page_url=v.get("url", ""),
                    author=v.get("user", {}).get("name", ""),
                    duration=float(v.get("duration", 0)),
                    width=f["width"],
                    height=f["height"],
                    file_url=f["link"],
                    source=self.source,
                )
            )
        return clips


def stock_library(settings) -> StockLibrary:
    cache = settings.data_path / "stock"
    if settings.stock_provider == "pexels":
        return Pexels(settings.pexels_api_key, cache)
    return Pixabay(settings.pixabay_api_key, cache)


PLACEHOLDERS = {"n/a", "na", "none", "null", "nil", "-", "--", "no clip", "not applicable", "slide", "tbd"}
_FILLER = {
    "a",
    "an",
    "the",
    "of",
    "with",
    "and",
    "showing",
    "shows",
    "for",
    "on",
    "in",
    "to",
    "clean",
    "minimalist",
    "simple",
    "modern",
    "information",
    "info",
    "slide",
    "slides",
    "card",
    "graphic",
    "text",
    "high-level",
    "bullet",
    "bullets",
    "points",
    "including",
    "features",
    "comparing",
    "comparison",
    "list",
    "screen",
    "background",
    "style",
}


def clip_query(stock_query: str | None, visual_prompt: str | None = "", default: str = "technology") -> str:
    """A usable footage search: the line's stock_query unless it is a placeholder ("N/A", "none"), else the
    main words of the picture description, else `default`."""
    q = (stock_query or "").strip().strip(".\"'")
    if q and q.lower() not in PLACEHOLDERS:
        return q
    words = [w.strip(".,:;'\"()") for w in (visual_prompt or "").split()]
    words = [w for w in words if w and w.lower() not in _FILLER and not w.lower().startswith("'")]
    return " ".join(words[:3]) or default
