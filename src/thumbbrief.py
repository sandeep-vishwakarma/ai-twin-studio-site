"""Thumbnail brief: the AI writes the hook / label / number / background subject / pose for a video's
thumbnail; this module checks it with code before anything is drawn (src/render/thumbs)."""

import re

from src.planner.schema import ThumbBrief
from src.safety import policy

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
LATIN = re.compile(r"[A-Za-z]")
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
# numbers the narration says in words (the voice script spells them out): "चौबीस घंटे" = 24
HINDI_NUMBERS = dict(enumerate(
    ["शून्य", "एक", "दो", "तीन", "चार", "पांच", "छह", "सात", "आठ", "नौ", "दस", "ग्यारह", "बारह", "तेरह", "चौदह", "पंद्रह", "सोलह", "सत्रह", "अठारह", "उन्नीस", "बीस", "इक्कीस", "बाईस", "तेईस", "चौबीस", "पच्चीस", "छब्बीस", "सत्ताईस", "अट्ठाईस", "उनतीस", "तीस"]
)) | {40: "चालीस", 50: "पचास", 60: "साठ", 70: "सत्तर", 80: "अस्सी", 90: "नब्बे", 100: "सौ", 1000: "हज़ार"}  # fmt: skip


def _spoken(n: int) -> list[str]:
    """How the narration may say `n` in words: "चौबीस", "पांच सौ", "दो हज़ार"."""
    if n in HINDI_NUMBERS:
        return [HINDI_NUMBERS[n]]
    for unit, word in ((1000, "हज़ार"), (100, "सौ")):
        if n % unit == 0 and n // unit in HINDI_NUMBERS:
            return [f"{HINDI_NUMBERS[n // unit]} {word}"]
    return []


def _said(n: str, script: str, digits: set[str]) -> bool:
    n = n.replace(",", "")
    if n in digits:
        return True
    if not n.isdigit():
        return False
    flat = script.replace("ँ", "ं").replace("हजार", "हज़ार")  # पाँच = पांच, हजार = हज़ार
    return any(w in flat for w in _spoken(int(n)))


MAX_WORDS, MAX_CHARS = 5, 34


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", text.strip()) if w]


def _norm(text: str) -> str:
    return re.sub(r"[^\w\u0900-\u097F]+", " ", text.lower()).strip()


def check_brief(brief: ThumbBrief, language: str, title: str, script: str) -> list[str]:
    """Problems with the brief ([] = fine). `language` is the channel's language code ("hi", "en", …)."""
    problems: list[str] = []
    hook = brief.hook.strip()
    words = _words(hook)
    if not 2 <= len(words) <= MAX_WORDS - 1 or len(hook) > MAX_CHARS:
        problems.append(f"hook must be 2–4 words and ≤ {MAX_CHARS} characters: {hook!r}")
    if language == "hi" and not DEVANAGARI.search(hook):
        problems.append("hook must be written in Hindi (Devanagari) for a Hindi channel")
    if language == "en" and DEVANAGARI.search(hook):
        problems.append("hook must be in English for an English channel")
    if hook and _norm(hook) in _norm(title):
        problems.append("hook repeats the title — it must add something new")
    if len(_words(brief.kicker)) > 3:
        problems.append("kicker must be at most 3 words")
    said = {n.replace(",", "") for n in NUM.findall(script)}
    for field in (hook, brief.kicker, brief.number):
        for n in NUM.findall(field):
            if not _said(n, script, said):
                problems.append(
                    f"number {n} is not said in the video — never put an unsaid number on a thumbnail"
                )
    findings = policy.scan(
        {"thumbnail.hook": hook, "thumbnail.kicker": brief.kicker, "thumbnail.visual": brief.visual}
    )
    problems += [f"safety: {f}" for f in findings if f.severity == "hard"]
    return problems


def fallback_brief(title: str) -> ThumbBrief:
    """Safe hook when the AI's brief fails twice: the first 3 words of the title."""
    words = _words(re.sub(r"[:|–—-].*$", "", title)) or _words(title)
    return ThumbBrief(hook=" ".join(words[:3]), visual=title, pose="smile")


SYSTEM = (
    "You design YouTube thumbnails that people click, for an Indian channel. Fill the brief.\n"
    "- hook: 2–4 words, in the SAME language and script as the video ({lang}). It must make the viewer "
    "curious and add to the title, never repeat it. Truthful: the video must deliver it. No ALL-CAPS Hindi.\n"
    "- number: only a number that is literally said in the script (copy it), else empty.\n"
    "- kicker: optional tiny label (≤ 3 words).\n"
    "- visual: in English, the single object/scene that makes the topic obvious at a glance (no logos, "
    "no real people, no movie posters).\n"
    "- pose: your expression — smile (good news, how-to), shocked (surprising fact, scam, big reveal), "
    'pointing ("look at this", a tip), thinking (a question, comparison), worried (loss, problem), '
    "serious (news, warning).\n"
    "Channel: {channel} — {niche}."
)


def write_brief(
    llm, channel_name: str, niche: str, language: str, title: str, script: str, fallback: bool = True
) -> ThumbBrief | None:
    """Ask the AI writer for a brief; one rewrite with the problems; then the safe fallback
    (or None with `fallback=False`: try again later)."""
    lang = {"hi": "Hindi, Devanagari script", "en": "English"}.get(language, language)
    system = SYSTEM.format(lang=lang, channel=channel_name, niche=niche)
    messages = [{"role": "user", "content": f"Title: {title}\n\nScript:\n{script[:4000]}"}]
    for _ in range(2):
        try:
            brief = llm.structured(system, messages, ThumbBrief)
        except Exception:
            break
        problems = check_brief(brief, language, title, script)
        if not problems:
            return brief
        messages += [
            {"role": "assistant", "content": brief.model_dump_json()},
            {"role": "user", "content": "Fix these problems and answer again:\n- " + "\n- ".join(problems)},
        ]
    return fallback_brief(title) if fallback else None
