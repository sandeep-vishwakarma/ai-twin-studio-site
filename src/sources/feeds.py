"""Google Trends' daily trending searches and any RSS / Atom feed, parsed into plain items.

Network failures never break a scan: a feed that can't be read returns [] and is logged.
"""

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

import httpx

log = logging.getLogger(__name__)

GOOGLE_TRENDS_RSS = "https://trends.google.com/trending/rss?geo={geo}"
HT = "{https://trends.google.com/trending/rss}"
ATOM = "{http://www.w3.org/2005/Atom}"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh) AI-Twin-Studio/1.0 (+trend research)"}


@dataclass
class FeedItem:
    source: str
    title: str
    url: str = ""
    summary: str = ""
    traffic: int = 0
    published_at: datetime | None = None

    @property
    def key(self) -> str:
        return self.url or f"{self.source}|{self.title.lower()}"


def _text(el, tag: str) -> str:
    found = el.find(tag)
    return (found.text or "").strip() if found is not None and found.text else ""


def _clean(html: str, limit: int = 400) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())[:limit]


def _date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _traffic(value: str) -> int:
    """'2,000+' / '20K+' / '1M+' → number."""
    m = re.match(r"([\d.,]+)\s*([KkMm]?)", value or "")
    if not m:
        return 0
    n = float(m.group(1).replace(",", ""))
    return int(n * {"k": 1e3, "m": 1e6}.get(m.group(2).lower(), 1))


def fetch(url: str, client: httpx.Client | None = None) -> bytes | None:
    try:
        with client or httpx.Client(timeout=20, follow_redirects=True, headers=UA) as c:
            r = c.get(url)
            r.raise_for_status()
            return r.content
    except httpx.HTTPError as e:
        log.warning("feed %s unavailable: %s", url, e)
        return None


def parse(xml: bytes, source: str) -> list[FeedItem]:
    """RSS 2.0 (incl. Google Trends' extra fields) or Atom."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        log.warning("feed %s is not valid XML: %s", source, e)
        return []
    items: list[FeedItem] = []
    for it in root.iter("item"):
        news = it.find(f"{HT}news_item")
        items.append(FeedItem(
            source=source,
            title=_text(it, "title"),
            url=_text(it, "link") or (_text(news, f"{HT}news_item_url") if news is not None else ""),
            summary=_clean(_text(it, "description") or (_text(news, f"{HT}news_item_title") if news is not None else "")),
            traffic=_traffic(_text(it, f"{HT}approx_traffic")),
            published_at=_date(_text(it, "pubDate")),
        ))  # fmt: skip
    for entry in root.iter(f"{ATOM}entry"):
        link = entry.find(f"{ATOM}link")
        items.append(FeedItem(
            source=source,
            title=_text(entry, f"{ATOM}title"),
            url=link.get("href", "") if link is not None else "",
            summary=_clean(_text(entry, f"{ATOM}summary") or _text(entry, f"{ATOM}content")),
            published_at=_date(_text(entry, f"{ATOM}updated") or _text(entry, f"{ATOM}published")),
        ))  # fmt: skip
    return [i for i in items if i.title]


def google_trends(geo: str = "IN", client: httpx.Client | None = None) -> list[FeedItem]:
    xml = fetch(GOOGLE_TRENDS_RSS.format(geo=geo), client)
    return parse(xml, f"gtrends:{geo}") if xml else []


def rss(url: str, client: httpx.Client | None = None) -> list[FeedItem]:
    xml = fetch(url, client)
    return parse(xml, f"rss:{url}") if xml else []
