"""Desks: one specialist team per channel nature (tech how-to, cyber alerts, cars, finance, …).

A desk is what makes Auto Junction write and look like a car channel and Cyber Kavach like a scam-alert
channel: its own script formats (beat sheets), writing rules, the visuals it may use (spec tables, stat
cards, alert cards, …), stock-footage vocabulary and slide colours. All desks share the same pipeline and
loaded models; the desk only changes the instructions and the visual grammar.

A channel's desk is `Channel.desk` (set in the portal); empty = the default for its slug or content type.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from src.audio.align import norm_token
from src.db import Channel
from src.planner.guardrails import check_text
from src.planner.schema import Scene

SLIDE_KINDS = ("title", "bullets", "stat", "compare", "steps", "checklist", "alert", "quote", "timeline")
SOURCE_KINDS = (
    "article",
    "page",
)  # our own article card / a screenshot of an official page (code places them)
SCENE_KINDS = ("clip", *SLIDE_KINDS)


@dataclass(frozen=True)
class Desk:
    key: str
    title: str  # shown in the portal
    writer: str  # extra writing rules for this kind of channel
    formats: tuple[str, ...]  # beat sheets that work in this niche
    scenes: tuple[str, ...]  # scene kinds the visual director may use (clip is always allowed)
    stock_hints: str  # how to search stock footage for this niche
    avoid: str = ""  # footage / visuals to never use
    slide_share: float = 0.55  # at most this share of segments are slides (the rest real footage)
    min_share: float = 0.3  # at least this share, picked from the most informative lines
    fact_policy: str = (
        "numbers"  # numbers = every on-screen number must be in the script line | blocking (step B)
    )
    bg: tuple[str, str] = ("#0b1020", "#1b2540")  # slide background gradient
    guides: dict = field(default_factory=dict)  # what each slide kind is for, in this desk's words

    def writer_block(self) -> str:
        beats = "\n".join(f"- {f}" for f in self.formats)
        return (
            f"\nYou are the {self.title} desk's script writer.\n{self.writer}\n"
            f"Pick the structure that fits the topic best:\n{beats}"
        )

    def director_block(self) -> str:
        kinds = ", ".join(k for k in self.scenes if k != "clip")
        uses = "\n".join(f"- {k}: {v}" for k, v in {**SLIDE_USES, **self.guides}.items() if k in self.scenes)
        return (
            f"\nYou direct visuals for the {self.title} desk, like an experienced presenter's explainer. "
            "For every line also choose `scene`: either kind=clip (real stock footage that shows the line) or "
            f"an information slide when the line carries facts the viewer should SEE ({kinds}).\n{uses}\n"
            "Slide text is in the same language and script as the voice-over line, very short (headings "
            "≤ 6 words, items ≤ 7 words, at most 4 items, compare at most 3 columns × 4 rows). Only put "
            "numbers on a slide that are said in that same line — never invent or round a number. "
            "Use a slide where it explains better than footage (numbers, comparisons, steps, warning "
            "signs); use clip for scene-setting, emotion and action. Line 1 is always a clip.\n"
            f"Stock footage for this channel: {self.stock_hints}"
            + (f" Never show: {self.avoid}." if self.avoid else "")
        )


SLIDE_USES = {
    "title": "a big heading (+ optional one-line subtitle in items[0]) to open a section",
    "bullets": "2–4 key points the line lists",
    "stat": "one big number (value, with its unit/₹) + label: what it measures",
    "compare": "a table: columns = the things compared (first column header empty), rows = [feature, value…]",
    "steps": "numbered steps the viewer follows, in order",
    "checklist": "things to check / documents needed / signs, as ticks",
    "alert": "a warning card: heading = the danger, items = what to watch for",
    "quote": "one short memorable line (items[0]) and who said it (label)",
    "timeline": "dated milestones, each item 'year/date: event'",
    "article": "a news-style headline in OUR words (heading, at most 8 words) and one short supporting line "
    "(items[0]) — never a publication's name, never quoted as if a newspaper wrote it",
}

# Pages whose screenshots may be shown (government and public-domain / free-licence sites). News sites
# never: their text, photos and design are the publisher's — they get our own article card instead.
OFFICIAL_SITES = (
    "gov.in", "nic.in", "rbi.org.in", "nasa.gov", "who.int", "un.org", "worldbank.org", "wikipedia.org",
)  # fmt: skip
SOURCE_LIMIT = {"short": 1, "long": 4}  # source scenes per video: evidence, not someone else's content


def official(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url or "").hostname or "").lower()
    return bool(host) and any(host == d or host.endswith("." + d) for d in OFFICIAL_SITES)


def source_label(url: str, site: str) -> str:
    """The credit under a screenshot / on an article card (Wikipedia needs its licence named)."""
    return f"{site} (CC BY-SA 4.0)" if "wikipedia.org" in (url or "") else site


DESKS: dict[str, Desk] = {
    d.key: d
    for d in [
        Desk(
            key="general",
            title="General explainer",
            writer="Explain one useful idea clearly with a concrete example.",
            formats=("Hook question → 3 clear points → one-line recap → call to action",),
            scenes=("clip", "title", "bullets", "stat", "steps"),
            stock_hints="concrete, literal footage of the thing named in the line.",
        ),
        Desk(
            key="tech_howto",
            min_share=0.5,  # own slides over generic stock (growth plan, 30 Dec)
            title="Tech how-to",
            writer=(
                "Teach a trick the viewer can try right now: exact menu names, the order of taps, what "
                "they'll see. Name the phone/app setting precisely. No hype."
            ),
            formats=(
                "Problem → the trick in numbered steps → result → bonus tip → call to action",
                "Myth vs fact: the common belief → what actually works → steps",
                "Before/after: the annoying situation → 3 steps → the fixed situation",
            ),
            scenes=("clip", "title", "steps", "bullets", "checklist", "compare", "stat"),
            stock_hints="close-ups of hands using a smartphone or laptop, screens glowing, desks, gadgets, Indian users.",
            avoid="brand logos as the subject, fake app screenshots",
            guides={"steps": "the exact taps / menu path, one per item (e.g. 'Settings → Battery')"},
        ),
        Desk(
            key="cyber_alert",
            min_share=0.5,  # own slides over generic stock (growth plan, 30 Dec)
            title="Cyber safety",
            writer=(
                "Protect the viewer: how the scam works (no step a criminal could copy), the warning signs, "
                "exactly what to do and the official help (1930 helpline, cybercrime.gov.in). Calm, serious, "
                "never fear-mongering. Example numbers, links and messages are obvious placeholders."
            ),
            formats=(
                "Scam alert: what's happening → how the trick works → 3 warning signs → what to do now",
                "Do / don't: the risky habit → 3 do's → 3 don'ts → where to report",
                "Rule change: what changed (with date) → how it affects you → what to do",
            ),
            scenes=("clip", "alert", "checklist", "steps", "bullets", "stat", "title"),
            stock_hints="phones with notifications, worried person reading a message, padlocks, code on screens, bank cards, dark moody lighting.",
            avoid="hacker-in-hoodie clichés with weapons, real bank or app logos",
            slide_share=0.6,
            bg=("#1a0b10", "#2a1219"),
            guides={
                "alert": "the scam's name as heading; items = the warning signs",
                "checklist": "what to do right now (block, report to 1930, change PIN…)",
            },
        ),
        Desk(
            key="science",
            min_share=0.35,  # own slides over generic stock (growth plan, 30 Dec)
            title="Space & science",
            writer=(
                "Make the viewer feel wonder, then explain simply with one everyday comparison for every "
                "big number (e.g. 'as fast as …'). Mission names, dates and agencies must be exact."
            ),
            formats=(
                "Mystery: the question → what scientists found → the simple explanation → what's next",
                "Mission explained: goal → how it works in 3 steps → key numbers → when it happens",
                "Scale: the huge number → comparison you can picture → why it matters",
            ),
            scenes=("clip", "stat", "timeline", "steps", "bullets", "title", "compare"),
            stock_hints="space, rockets launching, planets, galaxies, labs, telescopes, earth from orbit.",
            avoid="sci-fi movie spaceships presented as real",
            bg=("#050816", "#14123a"),
        ),
        Desk(
            key="auto_specs",
            min_share=0.45,  # own slides over generic stock (growth plan, 30 Dec)
            title="Cars & bikes",
            writer=(
                "Talk like a trusted car reviewer for Indian buyers: price (ex-showroom), range or mileage, "
                "battery/engine, features that matter, who should buy it. Only state specs and prices you "
                "were given or are certain of; if a launch or price isn't official say 'expected'."
            ),
            formats=(
                "Spec vs spec: the two/three models → price → range/mileage → battery/engine → verdict",
                "Launch explained: what launched → 3 key specs → price → who it's for",
                "Real-world cost: the price tag → running cost → what you actually pay",
            ),
            scenes=("clip", "compare", "stat", "bullets", "checklist", "title"),
            stock_hints="cars driving on Indian highways and city roads, EV charging, car interiors and dashboards, bikes, showrooms.",
            avoid="toy cars, racing crashes, a different brand's logo in close-up",
            slide_share=0.6,
            bg=("#0a0f1a", "#1d2433"),
            guides={"compare": "spec table: columns = models, rows like ['Price', '₹…', '₹…'], ['Range', …]"},
        ),
        Desk(
            key="business_story",
            min_share=0.45,  # own slides over generic stock (growth plan, 30 Dec)
            title="Business stories",
            writer=(
                "Tell the brand's story like a case study: the problem, the founder's insight, the turning "
                "point, the numbers that prove it, the lesson for the viewer. Revenue and dates must be real."
            ),
            formats=(
                "Rise story: humble start → the insight → turning point → the numbers today → lesson",
                "Strategy breakdown: what they did differently → 3 moves → result → lesson",
            ),
            scenes=("clip", "timeline", "stat", "bullets", "quote", "title", "compare"),
            stock_hints="Indian markets, factories, offices, startups at work, shops, delivery, money counting.",
            bg=("#0b1414", "#13302b"),
        ),
        Desk(
            key="finance",
            min_share=0.5,  # own slides over generic stock (growth plan, 30 Dec)
            title="Personal finance",
            writer=(
                "Educate, never advise: explain the rule or product, show a worked example with simple "
                "numbers, list the risks. Never say buy/sell, never promise returns; past returns are not "
                "guarantees. Mention it's for education, not investment advice."
            ),
            formats=(
                "Money rule: the rule → a worked example → common mistake → what to check",
                "Product explained: what it is → how it works → costs and risks → who it suits",
            ),
            scenes=("clip", "stat", "compare", "checklist", "bullets", "steps", "title"),
            stock_hints="Indian rupee notes, calculators, people planning budgets, bank branches, charts on screens.",
            avoid="stock tickers with real company names, piles of cash flaunting",
            fact_policy="blocking",
            bg=("#08130d", "#123020"),
        ),
        Desk(
            key="gov_schemes",
            min_share=0.5,  # own slides over generic stock (growth plan, 30 Dec)
            title="Government schemes",
            writer=(
                "Help citizens use a scheme: who is eligible, the benefit, documents needed, how to apply "
                "on the official portal (name it exactly), the deadline. The channel is not affiliated with "
                "the government; never ask viewers for Aadhaar, OTP or fees."
            ),
            formats=(
                "Scheme explained: what you get → who is eligible → documents → apply in steps → deadline",
                "Update: what changed → who it affects → what to do now",
            ),
            scenes=("clip", "checklist", "steps", "stat", "bullets", "title"),
            stock_hints="Indian villages and cities, farmers, families, government offices, people filling forms, phones with forms.",
            avoid="politicians, party symbols",
            fact_policy="blocking",
            bg=("#0d1020", "#1f2a52"),
        ),
        Desk(
            key="cinema",
            min_share=0.35,  # own slides over generic stock (growth plan, 30 Dec)
            title="Cinema & OTT",
            writer=(
                "Lively film talk: release, cast, what's interesting, box office only with a source. No "
                "gossip about private lives, no spoilers without warning."
            ),
            formats=(
                "Breakdown: the film/show → 3 things to notice → numbers → verdict question",
                "Box office: the number → compared with others → why",
            ),
            scenes=("clip", "stat", "compare", "bullets", "quote", "title", "timeline"),
            stock_hints="cinema halls, audiences with popcorn, film reels, cameras on set, streaming on TV.",
            avoid="movie posters, film clips, actors' photos",
            slide_share=0.65,
            fact_policy="blocking",
            bg=("#140a14", "#2b1230"),
        ),
        Desk(
            key="world_affairs",
            min_share=0.35,  # own slides over generic stock (growth plan, 30 Dec)
            title="World affairs",
            writer=(
                "Neutral newsroom tone: what happened, why it matters to India, the background, what's next. "
                "Attribute claims ('according to …'). No communal framing, no unverified casualty figures."
            ),
            formats=(
                "Explainer: what happened → background in 3 points → why it matters for India → what's next",
                "Timeline: how we got here, 3–4 dated events → today",
            ),
            scenes=("clip", "timeline", "bullets", "stat", "compare", "title"),
            stock_hints="world maps, globes, city skylines, ports and ships, parliament buildings, newsrooms.",
            avoid="war violence, injured people, flags being burned",
            fact_policy="blocking",
            bg=("#0a1018", "#18283c"),
        ),
    ]
}

DEFAULT_BY_SLUG = {
    "techjugad-in": "tech_howto",
    "cyber_kavach": "cyber_alert",
    "vigyan_rahasya": "science",
    "auto_junction": "auto_specs",
    "vyapar_pulse": "business_story",
    "paisa_gyan": "finance",
    "yojana_mitra": "gov_schemes",
    "cinema_decode": "cinema",
    "aiguru-hi": "world_affairs",
}


def desk_for(ch: Channel | None) -> Desk | None:
    """The channel's specialist desk; None for story channels (they have their own storyteller)."""
    if ch is None or ch.content_type == "story":
        return None
    key = (getattr(ch, "desk", "") or "").strip() or DEFAULT_BY_SLUG.get(ch.slug, "general")
    return DESKS.get(key, DESKS["general"])


# --- scene rules: code, not the model, decides what reaches the screen --------------------------

_DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")

# Scale words are part of the value (₹6.2 लाख ≠ ₹6.2 लाख करोड़): a slide must repeat the voice's scale exactly.
_SCALES = {
    "लाख": "lakh", "लाखों": "lakh", "lakh": "lakh", "lakhs": "lakh", "lac": "lakh", "lacs": "lakh", "l": "lakh",
    "करोड": "crore", "करोडों": "crore", "crore": "crore", "crores": "crore", "cr": "crore",
    "हजार": "thousand", "हजारों": "thousand", "thousand": "thousand", "k": "thousand",
    "अरब": "billion", "billion": "billion", "bn": "billion", "बिलियन": "billion", "b": "billion",
    "खरब": "hundred-billion", "million": "million", "mn": "million", "m": "million", "मिलियन": "million",
    "trillion": "trillion", "ट्रिलियन": "trillion",
}  # fmt: skip
# Units may be left off a slide ("421" for "421 km") but never changed.
_UNITS = {
    "%": "percent", "प्रतिशत": "percent", "फीसदी": "percent", "फीसद": "percent", "percent": "percent",
    "km": "km", "किमी": "km", "किलोमीटर": "km", "kilometre": "km", "kilometer": "km", "kms": "km",
    "kwh": "kwh", "किलोवाट-आवर": "kwh", "kw": "kw", "किलोवाट": "kw", "kg": "kg", "किलो": "kg",
    "gb": "gb", "tb": "tb", "mah": "mah", "mp": "mp", "hp": "hp", "cc": "cc", "w": "watt", "वाट": "watt",
    "km/h": "kmh", "kmph": "kmh", "v": "volt", "वोल्ट": "volt", "hz": "hz",
    "साल": "year", "सालों": "year", "वर्ष": "year", "वर्षों": "year", "years": "year", "year": "year", "yrs": "year",
    "महीने": "month", "months": "month", "दिन": "day", "days": "day", "घंटे": "hour", "hours": "hour",
    "मिनट": "minute", "minutes": "minute", "सेकंड": "second", "seconds": "second", "गुना": "times", "x": "times",
}  # fmt: skip
_CURRENCY = {"रुपये", "रुपए", "रुपया", "rs", "rupees", "inr", "₹"}
_NUMBER = re.compile(
    r"(?<![A-Za-z\d,])(?<!\d\.)\d[\d,]*(?:\.\d+)?"
)  # not the "1" in "QC1"; "Rs.5,000" is read
_TOKEN = re.compile(r"%|[^\s\d,।॥.!?;:()'\"“”‘’|]+")


def _norm_unit(token: str) -> str:
    """Lower-case, no nukta (करोड़ / करोड़ / करोड all match), no trailing punctuation."""
    token = unicodedata.normalize("NFD", token.lower()).replace("\u093c", "")
    return token.strip(".,।॥:;!?")


def _parse(text: str) -> list[tuple[str, str, str, str]]:
    """Each number with what follows it: (number, scale, unit, as written).
    "₹6.2 लाख करोड़" → ("6.2", "lakh crore", "", "₹6.2 लाख करोड़"); "80km।" → ("80", "", "km", "80km").
    An unknown short Latin word right after a number ("L", "cror") is kept literally as its unit, so it
    can't pass as "no unit"."""
    text = text.translate(_DEVANAGARI)
    out = []
    for m in _NUMBER.finditer(text):
        num = m.group(0).replace(",", "")
        scales, unit, end = [], "", m.end()
        rest = text[m.end() : m.end() + 60]
        pos = 0
        for t in _TOKEN.finditer(rest):
            if rest[pos : t.start()].strip():
                break  # punctuation in between: the unit words have ended
            word = _norm_unit(t.group(0))
            if word in _SCALES:
                scales.append(_SCALES[word])
            elif word in _UNITS:
                unit = _UNITS[word]
            elif word in _CURRENCY:
                pass
            elif not scales and not unit and re.fullmatch(r"[a-z]{1,5}", word):
                unit = "?" + word  # an abbreviation we don't know: must match literally
            else:
                break
            end, pos = m.end() + t.end(), t.end()
            if unit:
                break
        start = m.start() - (1 if m.start() and text[m.start() - 1] == "₹" else 0)
        out.append((num, " ".join(scales), unit, text[start:end].strip()))
    return out


def _numbers(text: str) -> set[str]:
    return {n for n, *_ in _parse(text)}


def _numbers_ok(text: str, line: str) -> bool:
    """Every number on the slide is said nearby with the same scale (₹1.2 लाख ≠ ₹1.2 करोड़, and a scale
    can't be dropped) and, if the slide shows a unit, the same unit (a slide may leave "km" off)."""
    said = _parse(line)
    for num, scale, unit, _ in _parse(text):
        if not any(n == num and sc == scale and (not unit or u == unit) for n, sc, u, _ in said):
            return False
    return True


def said_numbers(text: str) -> list[str]:
    """The numbers spoken in `text` exactly as written with their scale and unit, for the slide designer."""
    return list(dict.fromkeys(w for *_, w in _parse(text)))


def scene_text(scene: Scene) -> str:
    """All text a slide puts on screen (for the safety rules and Content Verify)."""
    return " | ".join(
        t for t in [scene.heading, *scene.items, scene.value, scene.label, *scene.columns,
                    *(" ".join(r) for r in scene.rows)] if t
    )  # fmt: skip


# Words too common to show that a slide item comes from the voice-over.
_COMMON = set(
    [
        "है",
        "हैं",
        "और",
        "के",
        "की",
        "का",
        "में",
        "से",
        "को",
        "पर",
        "लिए",
        "यह",
        "ये",
        "वह",
        "वो",
        "आप",
        "आपके",
        "आपका",
        "आपको",
        "हम",
        "कि",
        "भी",
        "तो",
        "ही",
        "एक",
        "कर",
        "करें",
        "करना",
        "होता",
        "होती",
        "होते",
        "हो",
        "जाता",
        "जाती",
        "जाते",
        "नहीं",
        "न",
        "था",
        "थी",
        "थे",
        "the",
        "and",
        "for",
        "with",
        "you",
        "your",
        "are",
        "is",
        "to",
        "of",
        "in",
        "on",
        "a",
        "an",
    ]
)


def _content_words(text: str) -> set[str]:
    words = {norm_token(w) for w in text.split()}
    return {w for w in words if len(w) > 1 and w not in _COMMON and not w.isdigit()}


def _grounded(item: str, line: str) -> bool:
    """A slide item says something the voice-over says: it shares a real word (or a number) with it,
    so the designer can't add advice or facts nobody speaks."""
    return bool(_content_words(item) & _content_words(line)) or bool(_numbers(item) & _numbers(line))


_SCALE_SPOKEN = {"सौ", "हजार", "लाख", "करोड", "अरब", "खरब", "दशमलव"}
_PUNCT = ".,।॥!?;:()'\"“”"


def _says(written: str, line: str, spoken_line: str) -> bool:
    """`written` ("₹12.49 लाख", "102 km", "6") is said in the line as whole words — with the same scale
    and unit, or in the spoken words the voice uses — and not as part of a bigger number ("5" in "15",
    "बीस" in "बीस हज़ार", "छह" in "छह सौ")."""
    from src.planner.numbers_hi import spoken_hindi

    def norm(w: str) -> str:
        return w.strip(_PUNCT).replace("\u093c", "")

    def whole(needle: str, hay: str) -> bool:
        words, want = [norm(w) for w in hay.split()], [norm(w) for w in needle.split()]
        for i in range(len(words) - len(want) + 1):
            if want and words[i : i + len(want)] == want:
                after = words[i + len(want)] if i + len(want) < len(words) else ""
                before = words[i - 1].translate(_DEVANAGARI).replace(",", "") if i else ""
                if after not in _SCALE_SPOKEN and before not in _SCALE_SPOKEN and not before.isdigit():
                    return True
        return False

    written = written.translate(_DEVANAGARI).rstrip("₹ ").strip()
    if not written:
        return True
    said = _parse(line)
    if all(any(n == num and sc == scale and (not unit or u == unit) for n, sc, u, _ in said)
           for num, scale, unit, _ in _parse(written)):  # fmt: skip
        return True
    return whole(spoken_hindi(written), spoken_line)


def slide_survives(scene: "Scene | dict | None", new_line: str) -> bool:
    """A line was reworded for the voice ("…की 102 km है" → "…एक सौ दो किलोमीटर की रेंज है"): its slide
    may stay if the new wording still passes the slide rules (`tidy` keeps all of it), or — for slides
    without a table — still says every number on it (as digits or as the spoken words, never as part of a
    bigger number) and still backs each item. Otherwise the slide goes and footage is shown."""
    from src.planner.numbers_hi import spoken_hindi

    sc = Scene.model_validate(scene) if isinstance(scene, dict) else scene
    if sc is None or sc.kind == "clip":
        return False
    kept = tidy(sc, new_line)
    if kept.kind == sc.kind and scene_text(kept) == scene_text(sc):
        return True
    if sc.kind == "compare" or sc.rows:  # tables must pass the attribution rules on the real line
        return False
    spoken = spoken_hindi(new_line)
    pieces = [sc.heading, *sc.items, sc.value, sc.label]
    if not all(_says(w, new_line, spoken) for p in pieces if p for *_, w in _parse(p)):
        return False
    return all(_content_words(i) & _content_words(new_line) or _parse(i) for i in sc.items)


def _clip(scene: Scene | None) -> Scene:
    return Scene(kind="clip") if scene is None else scene.model_copy(update={"kind": "clip"})


def _short(text: str, words: int) -> str:
    return " ".join(text.split()[:words])


_GENERIC = {"ev", "vs", "the", "new", "नया", "नई", "model", "मॉडल"}


def _attributed(cell: str, column: str, columns: list[str], line: str) -> bool:
    """A table value belongs to its column: in the voice-over its number comes after a mention of that
    column's name and before any other column's ("Nexon ₹12.49 लाख, Punch ₹9.99 लाख"). Values without
    numbers, or that can't be attributed, are judged by the caller."""
    nums = _numbers(cell)
    if not nums:
        return True
    text = line.translate(_DEVANAGARI)
    words = [(m.start(), _norm_unit(m.group(0))) for m in re.finditer(r"[^\s,।॥.!?;:()]+", text)]

    def mentions(col: str) -> list[int]:
        keys = {_norm_unit(w) for w in col.split()} - _GENERIC
        return [pos for pos, w in words if w in keys and len(w) > 1]

    marks = sorted((pos, c) for c in columns if c for pos in mentions(c))
    if not any(c == column for _, c in marks):
        return False
    for m in _NUMBER.finditer(text):
        if m.group(0).replace(",", "") in nums:
            owner = [c for pos, c in marks if pos < m.start()]
            if owner and owner[-1] == column:
                return True
    return False


def _fits(text: str, words: int) -> str:
    """Text that fits, or "" — never cut (a cut can drop the "लाख" after a number)."""
    text = " ".join(str(text or "").split())
    return text if len(text.split()) <= words else ""


def tidy(scene: Scene, line: str) -> Scene:
    """Keep only what fits and is grounded: every number said nearby with the same unit, every item
    sharing words with the voice-over, nothing the safety rules flag. Returns kind=clip when too little
    is left to be worth a slide."""
    if scene.kind == "clip":
        return scene

    def ok(t: str) -> bool:
        return _numbers_ok(t, line)

    heading = h if (h := _fits(scene.heading, 9)) and ok(h) else ""
    items = [t for i in scene.items if (t := _fits(i, 10)) and ok(t) and _grounded(t, line)][:4]
    value = v if (v := _fits(scene.value, 4)) and ok(v) else ""
    label = lb if (lb := _fits(scene.label, 9)) and ok(lb) else ""
    cols = [_fits(c, 4) for c in scene.columns[:4]]
    if not all(ok(c) for c in cols) or not all(cols[1:]):  # every compared thing needs its name
        cols = []
    if cols and not all(_grounded(c, line) for c in cols[1:]):  # …and the voice-over names each of them
        cols = []
    rows = [
        cells
        for r in scene.rows
        if r
        and (cells := [_fits(c, 5) for c in r][: len(cols) or 4])
        and all(ok(c) for c in cells)
        # every value is something the voice-over says (a number or its words) — no "हाँ/नहीं" guesses —
        # and sits under the thing the voice-over says it belongs to (no swapped columns)
        and all(c and _grounded(c, line) for c in cells[1:])
        and all(_attributed(c, col, cols[1:], line) for c, col in zip(cells[1:], cols[1:], strict=False))
    ][:4]
    kind = scene.kind
    if kind == "compare" and len(rows) == 1 and len(cols) >= 3:  # one row isn't a table: list it
        feature, *values = rows[0]
        items = [f"{c}: {v} {feature}".strip() for c, v in zip(cols[1:], values, strict=False) if v and c]
        kind, heading = "bullets", heading or feature
    if kind in SOURCE_KINDS:
        items, cols, rows, value = items[:2], [], [], ""
        label = scene.label  # the source credit is set by code, not the model
    out = scene.model_copy(update={"kind": kind, "heading": heading, "items": items, "value": value,
                                   "label": label, "columns": cols, "rows": rows,
                                   "source_url": scene.source_url if kind == "page" else ""})  # fmt: skip
    enough = {
        "article": bool(heading),
        "page": bool(heading and scene.source_url),
        "title": bool(heading),
        "stat": bool(value and (label or heading)),
        "compare": len(cols) >= 2 and len(rows) >= 2,
        "quote": bool(items),
    }.get(kind, len(items) >= 2 and bool(heading))
    if not enough or check_text(scene_text(out)):
        return _clip(scene)
    return out


# One example per slide kind for the slide designer (shape only — the content comes from the line).
EXAMPLES = {  # placeholders only — real-looking numbers here get copied into slides
    "title": {"kind": "title", "heading": "<6 शब्दों का शीर्षक>", "items": ["<एक लाइन का उप-शीर्षक>"]},
    "bullets": {"kind": "bullets", "heading": "<विषय>", "items": ["<बात 1>", "<बात 2>", "<बात 3>"]},
    "stat": {
        "kind": "stat",
        "heading": "<किसका>",
        "value": "<संख्या + इकाई जैसी बोली गई>",
        "label": "<क्या मापती है>",
    },
    "compare": {
        "kind": "compare",
        "heading": "<A> vs <B>",
        "columns": ["", "<Model A>", "<Model B>"],
        "rows": [["<फ़ीचर 1>", "<A का मान>", "<B का मान>"], ["<फ़ीचर 2>", "<A का मान>", "<B का मान>"]],
    },
    "steps": {
        "kind": "steps",
        "heading": "<क्या करना है>",
        "items": ["<पहला कदम>", "<दूसरा कदम>", "<तीसरा कदम>"],
    },
    "checklist": {"kind": "checklist", "heading": "<तुरंत क्या करें>", "items": ["<काम 1>", "<काम 2>", "<काम 3>"]},
    "alert": {"kind": "alert", "heading": "<स्कैम का नाम>", "items": ["<चेतावनी संकेत 1>", "<संकेत 2>", "<संकेत 3>"]},
    "quote": {"kind": "quote", "items": ["<एक यादगार लाइन>"], "label": "<किसने कहा>"},
    "timeline": {"kind": "timeline", "heading": "<किसका सफ़र>", "items": ["<साल>: <घटना>", "<साल>: <घटना>"]},
    "article": {
        "kind": "article",
        "heading": "<ख़बर जैसी हेडलाइन, हमारे शब्दों में>",
        "items": ["<मुख्य बात एक लाइन में>"],
    },
}

_HINTS = (
    ("compare", r"\bvs\b|मुकाबले|तुलना|जबकि|compared|comparison"),
    ("alert", r"scam|fraud|स्कैम|फ्रॉड|धोखा|ठग|सावधान|warning|ख़तरा|खतरा|हैकर|hacker"),
    ("steps", r"step|स्टेप|खोलें|सेटिंग|settings|टैप|क्लिक|सबसे पहले|फिर .*करें"),
    ("checklist", r"दस्तावेज़|डॉक्यूमेंट|documents|ध्यान रखें|ज़रूर करें|न करें|चेक करें|शिकायत"),
    ("timeline", r"\b(19|20)\d\d\b.*\b(19|20)\d\d\b"),
)


def suggest_kind(line: str, desk: Desk, around: str = "") -> str | None:
    """A slide kind for a line from what it says (numbers → stat / table / bullets, a scam → alert,
    instructions → steps …), limited to the desk's kinds. A comparison word may sit in a neighbouring
    line (`around`) — the numbers must be in this one. None = footage suits it better."""
    low = line.lower().translate(_DEVANAGARI)
    for kind, pattern in _HINTS:
        text = f"{around} {line}".lower() if kind == "compare" else low
        if (
            kind in desk.scenes
            and re.search(pattern, text)
            and (kind != "compare" or len(_numbers(low)) >= 2)
        ):
            return kind
    n = len(_numbers(low))
    if n >= 2 and "bullets" in desk.scenes:
        return "bullets"
    if n == 1 and "stat" in desk.scenes:
        return "stat"
    return None


def choose_slides(lines: list[str], scenes: list[Scene | None], desk: Desk) -> list[str | None]:
    """Which lines become which slide: the director's pick when it's one of the desk's kinds, else what
    the line itself suggests; topped up to `min_share` with lines that carry information, capped at
    `slide_share`, never the first line, never three slides in a row."""
    n = len(lines)
    want: list[str | None] = []
    for i, (line, sc) in enumerate(zip(lines, scenes, strict=True)):
        kind = sc.kind if sc is not None and sc.kind != "clip" and sc.kind in desk.scenes else None
        around = " ".join(lines[max(0, i - 1) : i + 2])
        # never the first line (the hook title sits over it) or the last (the end card does)
        want.append(None if i in (0, len(lines) - 1) else kind or suggest_kind(line, desk, around))

    out: list[str | None] = [None] * n

    def run_ok(i: int) -> bool:  # a slide at i keeps every run of consecutive slides ≤ 2
        left = right = 0
        while i - left - 1 >= 0 and out[i - left - 1]:
            left += 1
        while i + right + 1 < n and out[i + right + 1]:
            right += 1
        return left + right + 1 <= 2

    for i, kind in enumerate(want):  # keep picks in order, breaking long runs
        if kind and run_ok(i):
            out[i] = kind
    filler = next((k for k in ("bullets", "checklist", "steps") if k in desk.scenes), None)
    goal = max(1, round(n * desk.min_share)) if n >= 3 else 0
    for i in sorted(range(1, n - 1), key=lambda i: -len(lines[i].split())):  # most informative lines first
        if sum(1 for k in out if k) >= goal or not filler:
            break
        if not out[i] and run_ok(i):
            out[i] = filler
    cap = int(n * desk.slide_share)
    for i in [i for i, k in enumerate(out) if k][cap:]:
        out[i] = None
    return out


def plan_scenes(
    lines: list[str],
    scenes: list[Scene | None],
    desk: Desk | None,
    design: Callable[[str, str], Scene | None] | None = None,
    said: list[str] | None = None,
) -> list[Scene | None]:
    """The scenes that reach the screen. `choose_slides` decides which lines get which slide kind; the
    director's own slide is used when it's that kind and passes the rules, otherwise `design(kind, said)`
    builds it in a focused call. Every number on a slide must be said in its line or the lines around it
    (a sentence often spans two segments) — `said[i]` when given (presenter videos interleave face
    segments, so the caller knows the real neighbours); a slide that still fails becomes footage."""
    if desk is None:
        return [None] * len(lines)
    if len(scenes) != len(lines):
        raise ValueError(f"{len(scenes)} scenes for {len(lines)} lines")
    kinds = choose_slides(lines, scenes, desk)
    out: list[Scene] = []
    for i, (sc, kind) in enumerate(zip(scenes, kinds, strict=True)):
        sc = sc or Scene()
        if not kind:
            out.append(_clip(sc))
            continue
        context = said[i] if said else " ".join(lines[max(0, i - 1) : i + 2])
        slide = tidy(sc, context) if sc.kind == kind else _clip(sc)
        if slide.kind == "clip" and design:
            made = design(kind, context)
            if made is not None:
                slide = tidy(made.model_copy(update={"kind": kind}), context)
        out.append(slide if slide.kind != "clip" else _clip(sc))
    return out


def source_spots(
    lines: list[str], scenes: list[Scene], facts: list[dict], limit: int
) -> list[tuple[int, dict]]:
    """Up to `limit` lines that state a researched fact, for an on-screen source (official pages first,
    never the first or last line, at least 3 lines apart, and never a third visual card in a row)."""
    from src.research import backing_fact

    if limit <= 0 or not facts:
        return []
    found = [(i, f) for i in range(1, len(lines) - 1) if (f := backing_fact(lines[i], facts))]
    found.sort(key=lambda x: (not official(x[1].get("url", "")), x[0]))
    picks: list[tuple[int, dict]] = []
    for i, f in found:
        if len(picks) >= limit or any(abs(i - j) < 3 for j, _ in picks):
            continue
        left = right = 0
        while i - left - 1 >= 0 and scenes[i - left - 1].kind != "clip":
            left += 1
        while i + right + 1 < len(scenes) and scenes[i + right + 1].kind != "clip":
            right += 1
        if left + right + 1 > 2:
            continue
        picks.append((i, f))
    return picks


def stock_fallbacks(desk: "Desk | None", default: str = "technology abstract") -> str:
    """Comma-separated niche footage searches for when a line's own words find nothing that matches:
    the first few words of each of the desk's stock hints ("cars driving Indian, EV charging, …")."""
    hints = getattr(desk, "stock_hints", "")
    if desk is None or getattr(desk, "key", "") == "general" or not hints:
        return default
    picks = []
    for hint in hints.rstrip(".").split(",")[:4]:
        words = [
            w
            for w in hint.split()
            if w.lower() not in {"of", "the", "a", "an", "on", "in", "with", "and", "at"}
        ]
        if words:
            picks.append(" ".join(words[:3]))
    return ", ".join([*picks, default])
