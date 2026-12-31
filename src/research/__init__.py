"""Researcher: facts from the web before a script is written, so videos say what sources say.

1. Gather: Bing News RSS (direct article links → article text via trafilatura), Google News RSS
   (headlines from Indian publishers, in the channel's language) and Wikipedia (English + the channel's
   language). Free, no keys. Failures never break a video: a source that can't be read is skipped.
2. Fact sheet: the LLM lists short facts, each citing the source it came from.
3. Code checks every fact against its source: each number in a fact must appear in that source's text
   (same value, same unit), and a fact without numbers must share most of its words with the source.
   Facts that fail are dropped — the model can't add a number the source doesn't have.
4. The writer gets the sheet; `unsupported_numbers` then flags any number in the script that isn't in it.

Only the topic's search words leave this Mac (as search queries); nothing about you or the channel.
"""

import json
import logging
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urlparse
from xml.etree import ElementTree as ET

import httpx
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 (Macintosh) AI-Twin-Studio/1.0 (+topic research)"}
WIKI_UA = {"User-Agent": "AI-Twin-Studio/1.0 (personal research tool; local use)"}
CACHE_HOURS = 24
MAX_ARTICLES = 4
DOC_CHARS = 1600  # of each source in the fact-sheet prompt (the 8B model's context is limited)
SKIP_SITES = ("youtube.com", "facebook.com", "instagram.com", "x.com", "twitter.com", "msn.com")


@dataclass
class Doc:
    site: str
    url: str
    title: str
    text: str
    date: str = ""
    kind: str = "news"  # news | headline | wiki


class Fact(BaseModel):
    fact: str = Field(
        description="One short fact (max 25 words), in English, numbers copied exactly as written"
    )
    source: int = Field(description="The number of the source this fact comes from")


class FactSheet(BaseModel):
    facts: list[Fact] = Field(description="8–20 facts, most useful first")


SYSTEM_FACTS = (
    "You are a careful news researcher. From the numbered sources, list facts a short explainer video "
    "about the topic can use. Rules: only facts the source explicitly states; copy every number exactly as "
    "written in the source with its unit and scale (₹, lakh, crore, km, kWh, %); one fact per item, short; "
    "cite the source number; prefer specific, recent facts — prices, dates, specs, counts, official names, "
    "steps; skip opinions, rumours and predictions; never combine numbers from different sources."
)


# --- gathering ---------------------------------------------------------------------------------------


def _site(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _clean(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html or "").split())


def _items(xml: bytes) -> list[ET.Element]:
    try:
        return list(ET.fromstring(xml).iter("item"))
    except ET.ParseError:
        return []


def _get(client: httpx.Client, url: str, **kw) -> httpx.Response | None:
    try:
        r = client.get(url, **kw)
        r.raise_for_status()
        return r
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        log.info("research: %s unavailable: %s", url[:120], e)
        return None


def bing_news(client: httpx.Client, query: str, n: int = 8) -> list[Doc]:
    r = _get(client, f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss&setlang=en-IN&cc=IN")
    docs = []
    for it in _items(r.content if r else b"")[:n]:
        link = it.findtext("link") or ""
        url = parse_qs(urlparse(link).query).get("url", [link])[0]
        title, desc = it.findtext("title") or "", _clean(it.findtext("description") or "")
        if title and url.startswith("http") and not _site(url).endswith(SKIP_SITES):
            docs.append(Doc(_site(url), url, title, f"{title}. {desc}", it.findtext("pubDate") or ""))
    return docs


def google_news(client: httpx.Client, query: str, lang: str = "hi", n: int = 10) -> list[Doc]:
    """Headlines (Google's links don't lead to the article without a browser, so the headline is the text)."""
    hl = lang if lang in ("hi", "en", "mr", "ta", "te", "bn", "gu", "kn", "ml") else "en"
    r = _get(client, f"https://news.google.com/rss/search?q={quote_plus(query)}&hl={hl}&gl=IN&ceid=IN:{hl}")
    docs = []
    for it in _items(r.content if r else b"")[:n]:
        title = it.findtext("title") or ""
        src = it.find("source")
        site = (src.get("url") if src is not None else "") or ""
        name = (src.text if src is not None else "") or _site(site)
        if title and not (_site(site) or name).endswith(SKIP_SITES):
            headline = title.rsplit(" - ", 1)[0] if name and title.endswith(name) else title
            docs.append(
                Doc(_site(site) or name, site or it.findtext("link") or "", headline, headline,
                    it.findtext("pubDate") or "", "headline")
            )  # fmt: skip
    return docs


def wikipedia(client: httpx.Client, query: str, lang: str = "en", n: int = 1) -> list[Doc]:
    api = f"https://{lang}.wikipedia.org/w/api.php"
    r = _get(client, api, params={"action": "query", "list": "search", "srsearch": query, "srlimit": n,
                                  "format": "json"}, headers=WIKI_UA)  # fmt: skip
    try:
        hits = r.json()["query"]["search"] if r else []
    except (ValueError, KeyError):
        return []
    docs = []
    for hit in hits[:n]:
        page = _get(client, api, params={"action": "query", "prop": "extracts", "explaintext": 1, "exchars": 6000,
                                         "titles": hit["title"], "format": "json"}, headers=WIKI_UA)  # fmt: skip
        try:
            text = next(iter(page.json()["query"]["pages"].values())).get("extract", "") if page else ""
        except (ValueError, KeyError, StopIteration):
            text = ""
        if text:
            url = f"https://{lang}.wikipedia.org/wiki/{quote_plus(hit['title'].replace(' ', '_'))}"
            docs.append(Doc(f"{lang}.wikipedia.org", url, hit["title"], text, "", "wiki"))
    return docs


def article_text(client: httpx.Client, url: str) -> str:
    r = _get(client, url)
    if r is None or "html" not in r.headers.get("content-type", "html"):
        return ""
    try:
        import trafilatura

        return trafilatura.extract(r.text, include_comments=False, include_tables=True) or ""
    except Exception as e:
        log.info("research: can't extract %s: %s", url[:120], e)
        return ""


def gather(query: str, lang: str = "hi", client: httpx.Client | None = None) -> list[Doc]:
    """News articles (full text), headlines and Wikipedia for `query`, best first."""
    own = client is None
    client = client or httpx.Client(timeout=15, follow_redirects=True, headers=UA)
    try:
        news = bing_news(client, query)
        for d in news[:MAX_ARTICLES]:
            body = article_text(client, d.url)
            if len(body) > 300:
                d.text = f"{d.title}. {body}"
        articles = [d for d in news if len(d.text) > 300][:MAX_ARTICLES]
        heads = google_news(client, query, lang)[:8]
        wiki = wikipedia(client, query, "en") + (wikipedia(client, query, lang) if lang != "en" else [])
    finally:
        if own:
            client.close()
    seen, docs = set(), []
    for d in [*articles, *wiki, *heads]:
        key = d.url or d.title
        if key not in seen:
            seen.add(key)
            docs.append(d)
    return docs


# --- checking facts against sources ------------------------------------------------------------------

_MULT = {"thousand": 1e3, "lakh": 1e5, "million": 1e6, "crore": 1e7, "billion": 1e9,
         "hundred-billion": 1e11, "trillion": 1e12}  # fmt: skip
_MONEY = re.compile(r"(₹|\brs\.?|\binr|रु\.?|रुपये|रुपए|रुपया|rupees?)\s*$", re.I)
_MONEY_AFTER = re.compile(r"^\s*(रुपये|रुपए|रुपया|rupees?|rs\b|inr\b)", re.I)
_NAME_BEFORE = re.compile(r"(?:^|\s)([A-Za-z]*[A-Z][A-Za-z]*)\s$")  # "iPhone 17", "Windows 11", "Gen 2"
_SCALE_WORDS = {"लाख", "करोड", "करोड़", "हजार", "हज़ार", "lakh", "crore", "million", "billion", "अरब"}


@dataclass(frozen=True)
class Num:
    value: float
    kind: str  # a unit ("km", "percent", …), "money", or "" (a bare number)
    written: str
    bare: bool  # no scale, unit or currency: a count, a year, a name part
    year: bool  # a bare 4-digit 1900–2100
    name: bool  # part of a name ("iPhone 17") or a time ("2:30")


def numbers(text: str) -> list[Num]:
    """Each number in `text` with its value (scale applied) and kind. Unknown words after a number are not
    units ("3 ways", "2026 the"); "per cent" is percent."""
    from src.desks import _DEVANAGARI, _parse

    text = re.sub(r"\bper\s*cent\b|\bpc\b", "percent", text.translate(_DEVANAGARI), flags=re.I)
    out, pos = [], 0
    for num, scale, unit, written in _parse(text):
        try:
            v = float(num)
        except ValueError:
            continue
        span = written.lstrip("₹")  # digits + scale/unit words, as they appear in the text
        at = text.find(span, pos)
        before, after = (text[max(0, at - 12) : at], text[at + len(span) :]) if at >= 0 else ("", "")
        pos = at + 1 if at >= 0 else pos
        if unit.startswith("?"):  # "100 open": not a unit, and not part of how the number is written
            written = (
                written.rsplit(" ", 1)[0] if " " in written.strip() else re.sub(r"[A-Za-z]+$", "", written)
            )
        for sc in scale.split():
            v *= _MULT.get(sc, 1)
        unit = "" if unit.startswith("?") else unit
        money = (
            written.startswith("₹")
            or bool(re.search(r"रुपये|रुपए|रुपया|rupee|\brs\b|\binr\b", written, re.I))
            or bool(_MONEY.search(before))
            or bool(_MONEY_AFTER.match(after))
        )
        kind = unit or ("money" if money else "")
        bare = not scale and not kind
        year = bare and v.is_integer() and 1900 <= v <= 2100 and len(num) == 4
        name = bare and (bool(_NAME_BEFORE.search(before)) or before.endswith(":") or after.startswith(":"))
        out.append(Num(v, kind, written.strip(" ,"), bare, year, name))
    return out


def values(text: str) -> list[tuple[float, str, str]]:
    """(value, kind, as written) for each number in `text`."""
    return [(n.value, n.kind, n.written) for n in numbers(text)]


def _backs(fact: Num, said: Num, tolerance: float = 0.0) -> bool:
    """Does a number in a fact back a number in a script / fact? Years match only exactly; a unit or
    currency must agree (a script may leave the unit off: "रेंज 80 है" for "80 km")."""
    if said.kind and fact.kind != said.kind:
        return False
    if fact.year or said.year:
        return fact.value == said.value
    return abs(fact.value - said.value) <= max(tolerance * abs(fact.value), 1e-9)


def _words(text: str) -> set[str]:
    text = unicodedata.normalize("NFC", text.lower())
    return {w for w in re.findall(r"[a-z]{4,}|[\u0900-\u097f]{3,}", text)}


def _latin_names(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]+", text)}


def _mostly_devanagari(text: str) -> bool:
    dev = len(re.findall(r"[\u0900-\u097f]", text))
    return dev > len(re.findall(r"[A-Za-z]", text))


def checked(facts: list[Fact], docs: list[Doc]) -> list[dict]:
    """Facts that hold up against the source they cite: each number is in that source (same value and
    kind), and the words match — for a Hindi source, the English fact must share its names (Tata, Nexon)."""
    out, seen = [], set()
    for f in facts:
        if not 1 <= f.source <= len(docs) or not f.fact.strip():
            continue
        doc = docs[f.source - 1]
        src = numbers(doc.text)
        if any(not n.name and not any(_backs(s, n) for s in src) for n in numbers(f.fact)):
            continue  # a number the source doesn't have
        if _mostly_devanagari(doc.text) and not _mostly_devanagari(f.fact):
            # an English fact from a Hindi source: its numbers (checked above) or its names must match
            names = {w.lower() for w in re.findall(r"\b[A-Z][A-Za-z0-9]+", f.fact)}
            shared = names & _latin_names(doc.text)
            if not numbers(f.fact) and not shared:
                continue
        else:
            words = _words(f.fact)
            if words and len(words & _words(doc.text)) < 0.5 * len(words):
                continue  # not what the source says
        key = f.fact.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {"fact": f.fact.strip(), "site": doc.site, "url": doc.url, "date": doc.date, "kind": doc.kind}
        )
    return out


def fact_sheet(llm, topic: str, docs: list[Doc]) -> list[dict]:
    if not docs:
        return []
    listing = "\n\n".join(
        f"[{i}] {d.site} ({d.date[:16] or 'undated'}): {d.text[:DOC_CHARS]}"
        for i, d in enumerate(docs, start=1)
    )
    sheet = llm.structured(
        SYSTEM_FACTS,
        [{"role": "user", "content": f"Topic: {topic}\n\nSources:\n{listing}"}],
        FactSheet,
        temperature=0,
    )
    return checked(sheet.facts, docs)


def run(llm, query: str, lang: str, cache: Path, client: httpx.Client | None = None) -> dict | None:
    """Research for one topic, cached for a day at `cache` (a JSON file). None when it couldn't be done
    (no source reachable, or the fact sheet failed) — then the script isn't held to a fact sheet; an
    empty `facts` list means research worked and found nothing to back numbers with."""
    if cache.is_file():
        try:
            data = json.loads(cache.read_text())
            fresh = time.time() - float(data.get("at", 0)) < CACHE_HOURS * 3600
            if fresh and data.get("query") == query and data.get("lang") == lang:
                return data
        except (ValueError, AttributeError, TypeError):
            pass
    docs = gather(query, lang, client)
    if not docs:
        log.warning("research: no source reachable for %r", query)
        return None
    try:
        facts = fact_sheet(llm, query, docs)
    except Exception as e:
        log.warning("research: fact sheet for %r failed: %s", query, e)
        return None
    data = {
        "query": query,
        "lang": lang,
        "at": time.time(),
        "when": datetime.now(UTC).isoformat(timespec="seconds"),
        "facts": facts,
        "sources": [asdict(d) | {"text": d.text[:400]} for d in docs],
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return data


# --- using the sheet ---------------------------------------------------------------------------------


def brief_block(facts: list[dict], limit: int = 20) -> str:
    """The fact sheet for the writer's prompt."""
    if not facts:
        return (
            "\n\nResearch found no verified numbers for this topic: don't state specific prices, specs, "
            "dates, percentages or statistics — explain without them."
        )
    lines = "\n".join(f"{i}. {f['fact']} ({f['site']})" for i, f in enumerate(facts[:limit], start=1))
    return (
        "\n\nVerified facts from today's news and Wikipedia (sources in brackets). Every number you say "
        "must come from this list with the same value and unit — say it in the script's language, "
        "rounding is fine ('लगभग 91 हज़ार' for 90,708). If a point needs a number that isn't here, make "
        "the point without it. Never invent prices, specs, dates or statistics.\n" + lines
    )


def unsupported_numbers(sentence: str, facts: list[dict], year: int | None = None) -> list[str]:
    """Numbers in a script sentence that the fact sheet doesn't back. Small counts ("3 तरीके"), the
    current and last year, model names ("iPhone 17", "5G") and clock times need no source; rounding within
    3% is fine. Amounts in words ("डेढ़ लाख") are flagged so the writer uses digits the check can see."""
    year = year or datetime.now(UTC).year
    known = [n for f in facts for n in numbers(f["fact"])]
    bad = []
    for n in numbers(sentence):
        if n.name or (n.bare and not n.year and n.value <= 10 and n.value.is_integer()):
            continue
        if n.year and n.value in (year, year - 1):
            continue
        if not any(_backs(k, n, 0 if n.year else 0.03) for k in known):
            bad.append(n.written)
    words = sentence.split()
    scale = {x.replace("\u093c", "") for x in _SCALE_WORDS}

    def is_scale(word: str) -> bool:
        return word.strip(".,।!?").replace("\u093c", "") in scale

    for i, w in enumerate(words):  # "डेढ़ लाख", "दो सौ करोड़": an amount without digits
        if not is_scale(w) or (i and is_scale(words[i - 1])):  # "₹1.2 लाख करोड़": judged at "लाख"
            continue
        prev = words[i - 1] if i else ""
        if not re.search(r"\d", prev.translate(str.maketrans("०१२३४५६७८९", "0123456789"))):
            bad.append(f"{prev} {w}".strip())
    return bad


_PLAIN = {"india", "indian", "government", "scheme", "the", "and", "with", "from", "this", "that", "for",
          "new", "will", "has", "have", "are", "was", "its", "per", "year", "years", "crore", "lakh", "rs"}  # fmt: skip


def _names(text: str) -> set[str]:
    """Distinctive Latin words (MSME, Nexon, CGTMSE, UPI) — Hindi scripts keep these in Latin letters."""
    return {w for w in _latin_names(text) if len(w) >= 3 and w not in _PLAIN and not w.isdigit()}


def backing_fact(line: str, facts: list[dict]) -> dict | None:
    """The fact the line states, for an on-screen source: one whose number the line says (not a small
    count or a year), else one sharing two distinctive names with it (or one rare acronym like CGTMSE)."""
    said = [n for n in numbers(line) if not n.year and not n.name and not (n.bare and n.value <= 10)]
    for f in facts or []:
        if any(_backs(k, s, 0.03) for k in numbers(f.get("fact", "")) for s in said):
            return f
    names = _names(line)
    best, score = None, 0
    for f in facts or []:
        shared = names & _names(f.get("fact", ""))
        points = len(shared) + sum(1 for w in shared if len(w) >= 5)
        if len(shared) >= 2 or any(len(w) >= 5 for w in shared):
            if points > score:
                best, score = f, points
    return best


def fact_needles(fact: dict) -> list[str]:
    """What to look for on the source page: the fact's numbers as written ("6,000", "6000") first, then
    its distinctive words — the page text holding most of them gets the highlight."""
    out = []
    for n in numbers(fact.get("fact", "")):
        if n.year or (n.bare and n.value <= 10):
            continue
        digits = re.search(r"\d[\d,]*(?:\.\d+)?", n.written)
        if digits:
            out += [digits.group(0), digits.group(0).replace(",", "")]
    words = [
        w for w in re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", fact.get("fact", "")) if w.lower() not in _PLAIN
    ]
    return list(dict.fromkeys(x for x in out + words if len(x) >= 2))


def credits(data: dict, script: str = "", limit: int = 4) -> list[str]:
    """Source lines for the description: the sources of the facts whose numbers the script says (or, when
    the script says none, the first few facts' sources)."""
    facts = data.get("facts") or []
    # small counts ("3 तरीके") and years say nothing about where a fact came from
    said = [n for n in (numbers(script) if script else []) if not n.year and not (n.bare and n.value <= 10)]
    used = [f for f in facts if any(_backs(n, s, 0.03) for n in numbers(f["fact"]) for s in said)]
    seen, out = set(), []
    for f in used or facts:
        if f.get("site") and f["site"] not in seen and f.get("url", "").startswith("http"):
            seen.add(f["site"])
            out.append(f"{f['site']}: {f['url']}")
        if len(out) >= limit:
            break
    return out
