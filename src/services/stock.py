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


def pick_file(files: list[dict], portrait: bool) -> dict | None:
    """The rendition closest to 1080p on the short side (avoids downloading 4K)."""
    sized = [f for f in files if f.get("width") and f.get("height") and f.get("link")]
    good = [f for f in sized if min(f["width"], f["height"]) >= 720]
    if not good:
        return None
    return min(
        good, key=lambda f: (abs(min(f["width"], f["height"]) - 1080), (f["height"] > f["width"]) != portrait)
    )


_STOP = {"a", "an", "the", "of", "on", "in", "with", "and", "for", "to", "at", "your", "its", "is", "screen"}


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

    def find(
        self, query: str, portrait: bool, min_seconds: float, exclude: set[int], fallback: str
    ) -> StockClip:
        """Best unused safe clip for `query`, broadening the search if nothing fits. Ranked by how well
        its tags match the shot, then the requested orientation, then length (to avoid looping)."""
        words = query.split()
        for q in dict.fromkeys(
            a for a in (query, " ".join(words[:2]), words[0] if words else "", fallback) if a
        ):
            fresh = [c for c in self.search(q, portrait, min_seconds) if c.id not in exclude and is_safe(c)]
            if fresh:
                return max(
                    fresh,
                    key=lambda c: (
                        relevance(query, c),
                        (c.height > c.width) == portrait,
                        c.duration >= min_seconds,
                    ),
                )
        raise StockError(f"no suitable stock clip for “{query}”")

    def download(self, clip: StockClip, attempts: int = 3) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"{clip.source}_{clip.id}_{min(clip.width, clip.height)}p.mp4"
        if path.exists() and path.stat().st_size > 0:
            return path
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
        for attempt in range(1, 4):
            try:
                return self.http.get(url, params=params)
            except httpx.HTTPError as e:
                if attempt == 3:
                    raise StockError(f"{self.source} search failed: {type(e).__name__}") from e
                time.sleep(2 * attempt)
        raise AssertionError("unreachable")

    def _check(self, resp: httpx.Response) -> dict:
        if resp.status_code == 429:
            raise StockError(f"{self.source} rate limit reached — will retry next cycle")
        if resp.status_code in (400, 401, 403):
            raise StockError(f"{self.source} rejected the API key ({resp.status_code}) — check .env")
        resp.raise_for_status()
        return resp.json()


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
