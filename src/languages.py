"""What differs per language (writing style, fonts, captions, Whisper, Kokoro, disclosure wording).

Channels (src/channels.py) each pick a language; everything else about a channel (niche, volume,
voice, intro, priority) lives on the channel. Hindi is Hinglish written in Devanagari for an Indian
audience. Add a language by adding a Lang entry here.
"""

from dataclasses import dataclass

from src.config import Settings


@dataclass(frozen=True)
class Lang:
    code: str  # YouTube defaultLanguage / defaultAudioLanguage
    name: str
    audience: str
    writing_style: str  # appended to the writer's system prompt
    kokoro_lang: str  # Kokoro lang_code: a = US English, h = Hindi
    caption_font: str
    ai_label: str  # permanent on-screen label (IT Rules 2026)
    disclosure: str  # description line
    trend_region: str
    trend_queries: tuple[str, ...]
    search_language: str  # YouTube search relevanceLanguage
    cta: str = "Follow for more"  # end-screen overlay
    thumb_font: str = "/System/Library/Fonts/Supplemental/Arial Black.ttf"


LANGS: dict[str, Lang] = {
    "en": Lang(
        code="en",
        name="English",
        audience="global English-speaking viewers",
        writing_style="Write in clear, simple English.",
        kokoro_lang="a",
        caption_font="Arial Black",
        ai_label="AI-generated voice · stock footage",
        disclosure=(
            "AI-generated content: this video uses an AI voice (or an AI digital twin of the creator) and "
            "AI-assisted editing. Stock footage from Pixabay / Pexels."
        ),
        trend_region="US",
        trend_queries=(),  # uses settings.trend_queries
        search_language="en",
        cta="Follow for more AI tips",
    ),
    "hi": Lang(
        code="hi",
        name="Hindi (Hinglish)",
        audience="Indian viewers who speak Hindi and use everyday English tech words",
        writing_style=(
            "Write conversational Hinglish the way Indian tech creators speak: Hindi sentences that keep common "
            "English tech words (app, setting, feature, phone, ChatGPT). Write EVERYTHING in Devanagari script, "
            "including those English words (ऐप, सेटिंग, फ़ीचर, फ़ोन, चैटजीपीटी) — the voice reads Devanagari. "
            "Use friendly आप. Shot descriptions and stock search words stay in English."
        ),
        kokoro_lang="h",
        caption_font="Kohinoor Devanagari",
        ai_label="AI आवाज़ · AI-generated voice",
        disclosure=(
            "यह वीडियो AI आवाज़ और AI-सहायता से बनाया गया है। AI-generated content: AI voice and AI-assisted "
            "editing. Stock footage from Pixabay / Pexels."
        ),
        trend_region="IN",
        trend_queries=("AI tools hindi", "ChatGPT hindi", "mobile tips hindi", "tech tips hindi"),
        search_language="hi",
        cta="ऐसे और टिप्स के लिए फ़ॉलो करें",
        thumb_font="/System/Library/Fonts/Kohinoor.ttc",
    ),
}


def lang(code: str) -> Lang:
    return LANGS.get(code, LANGS["en"])


def whisper_model(s: Settings, code: str) -> str:
    return s.hi_whisper_model if code == "hi" else s.whisper_model


def max_wer(s: Settings, code: str) -> float:
    return s.hi_max_wer if code == "hi" else s.max_wer
