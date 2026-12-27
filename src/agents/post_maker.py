"""Agent 3 — Post Maker: turns content plans into finished assets.

planned  → scripted : short script, long script (chapter by chapter), community post, thumbnail
(Content Verify then moves scripted → verified | blocked)
verified → voiced   : cloned voice + Whisper QA + timeline + captions (shorts and long videos)
voiced   → rendered : faceless mode — Pixabay/Pexels stock shot per segment + captions + AI label (render/compose.py);
                      twin mode — lip-sync renderer not built yet

The LLM writes plain sentences; code splits them into timed avatar / B-roll segments
(planner.segmenter) and the LLM then writes one shot per B-roll line. Everything passes the
deterministic guardrails; on violations the LLM gets the list and another attempt.
"""

import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from src import channels, db, desks, learning, progress, research, stories
from src.agents.base import Agent, AgentResult
from src.agents.thumbnail import render_thumbnail
from src.audio.voice import VoiceQAError, voice_script
from src.db import Channel, VideoStatus
from src.languages import LANGS, max_wer
from src.llm import LLMError
from src.media import MediaError
from src.planner.guardrails import (
    WORDS_PER_SECOND,
    check_community,
    check_script,
    check_text,
    check_word_budget,
    estimate_seconds,
)
from src.planner.numbers_hi import spoken_hindi
from src.planner.schema import (
    Chapter,
    ChapterNarration,
    CommunityPost,
    ContentPlan,
    LongScript,
    Narration,
    Scene,
    Segment,
    Shots,
    VideoScript,
)
from src.planner.segmenter import pack, speakable
from src.render.compose import SIZES, grab_frame, music_track, render_video, segment_durations
from src.render.presenter import load as load_presenter
from src.render.slides import slide_clip
from src.services.stock import StockError

log = logging.getLogger(__name__)

FIX_ATTEMPTS = 2
LONG_TARGET_S, LONG_MIN_S = 600, 480  # long videos: aim for 10 min, never under 8 (mid-roll ads need 8+)
RECAP_TITLE = "Quick recap"
SHOTS_PER_REQUEST = 6

RULES = """Hard rules: the presenter is never a doctor, lawyer, financial advisor or news anchor, gives no
medical, legal or investment advice, never promises income or returns, and never invents
statistics, features, prices or quotes. Original content only. Never mention or show children or kids.
Any sample email, website or phone number must be an obvious placeholder (name@example.com, example.com).
Cybersecurity topics are taught defensively: how to recognise and protect against an attack, never how
to attack someone else."""

SYSTEM_VOICEOVER = f"""You write spoken voice-over for a YouTube channel presented by an AI digital twin of the channel
owner (videos are labelled AI-assisted). Niche: {{niche}}. Audience: {{audience}}.
Language: {{style}}
Write for the ear: one sentence per item, 10–16 words each, plain words, no emojis, no lists read
aloud, no stage directions or labels, numbers and symbols spelled the way they are spoken.
Be concrete and accurate: give steps a viewer can follow (where to click, what to type). Only name
products and features you are sure exist and describe them modestly. No superlatives ("best",
"instantly", "guaranteed") and no numbers you can't back up.
{RULES}"""

SYSTEM_POLISH = """You are the Hindi script editor of a YouTube explainer channel. Rewrite each numbered line so it
sounds like a friendly, experienced Indian presenter talking to the viewer: natural everyday spoken Hindi in
Devanagari, short clear sentences, active voice. English words Indians really say (app, OTP, battery, price,
online, update) are fine. Fix awkward literal translations, wrong words and made-up idioms; never write an
English idiom in Devanagari ("डॉल फॉल फॉर इट" is wrong). Keep the meaning, every fact, every name and every
number exactly — same digits, unit and scale. Same number of lines in the same order: the first line stays the
hook and the last stays the call to action."""


class PolishedLines(BaseModel):
    sentences: list[str] = Field(description="The rewritten lines, same count and order as given")


SYSTEM_CLAIMS = """You are a careful fact-checker for short educational tech videos. List each factual
claim in the script (what a product does, a feature, a number, a how-to step). Mark it "solid" if it
is widely known and correct, "shaky" if it is vague, exaggerated, outdated or you are not sure, and
"wrong" if it is false. Be strict: when in doubt, mark it shaky. List at most 8 claims — the most
important ones — and keep each field to one short sentence."""

CLAIMS_WITH_FACTS = """
The context ends with verified facts from today's news and Wikipedia. Judge claims about a named product,
company, scheme, place or person against them: a specific spec, feature, comparison ("lighter than X",
"better brakes than Y"), price, date or result that the verified facts do not state is "shaky" — even if it
sounds plausible — and its fix is to use a verified fact instead or to drop the claim. General advice and
how-to steps that don't depend on such specifics can be "solid"."""

SYSTEM_SHOTS = """You are a visual director. For each numbered voice-over line, describe one B-roll shot that
illustrates it: a striking still image (subject, setting, lighting, style; vertical-friendly
composition) and how it moves (one camera move, one subject motion). Never include on-screen text,
logos, brand marks, real or famous people. Always write the shot fields and stock_query in English,
even when the voice-over is in another language."""

SYSTEM_SLIDE = """You design one information slide for a YouTube explainer, like a TV news graphic. Text in the
same language and script as the voice-over, very short: heading at most 6 words, each item at most 7 words, at
most 4 items; compare at most 3 columns × 4 rows (first column header empty, rows = [feature, value, value]).
Every item is a short phrase taken from the voice-over: shorten it, never change its meaning. Keep each number
with exactly what the voice-over says it measures (a daily trip of 30 km is not a 30 km range). No logos, no
emojis, no made-up numbers, nothing the voice-over doesn't say."""

SYSTEM_STORY_VOICEOVER = f"""You are the storyteller of a YouTube channel of animated story serials. Channel niche:
{{niche}}. Audience: {{audience}}. Language: {{style}}
Write for the ear: one sentence per item, 10–16 words each, vivid and simple, no emojis, no stage directions or
labels, numbers spelled the way they are spoken. Show, don't explain: action, feelings, a little dialogue in quotes.
{stories.STORY_RULES}"""

SYSTEM_STORY_SHOTS = """You are the illustrator of an animated story serial. For each numbered narration line, describe
ONE illustration of that exact moment: which characters (by name) are in it and what they do, the setting, mood,
lighting and camera angle (vertical-friendly composition), and one slow camera move. Never on-screen text, logos,
real or famous people, children or babies. stock_query: 2–4 plain English words summing up the scene.
Always write the shot fields in English, even when the narration is in another language."""

SYSTEM_COMMUNITY = f"""You write YouTube Community tab posts (plain text, optionally with a poll) for a channel in this
niche: {{niche}}. Audience: {{audience}}. Language: {{style}} A post is 40–120 words, conversational, and ends with a
question that invites comments. A poll has one question and 2–5 short options.
{RULES}"""


class Claim(BaseModel):
    sentence: int = Field(description="1-based number of the sentence the claim is in")
    claim: str
    verdict: Literal["solid", "shaky", "wrong"]
    fix: str = Field(description="for shaky/wrong: what an accurate, modest version would say; else empty")


class ClaimsReview(BaseModel):
    claims: list[Claim] = Field(max_length=12)


class Rephrased(BaseModel):
    sentence: str = Field(description="the rewritten line, same meaning, easy to read aloud")


SYSTEM_REPHRASE = """You fix voice-over lines that a text-to-speech voice keeps mispronouncing. Rewrite the line
so it is easy to say and to hear: write squashed names as separate words or describe them ("the free site
Have I Been Pwned"), spell out symbols and numbers as words, avoid acronyms and rare brand names where a
plain description works, keep it one sentence of similar length and the same meaning. {style}"""


def spoken_form(text: str) -> str:
    """Mechanical fixes for what TTS / Whisper mangle: 'HaveIBeenPwned' → 'Have I Been Pwned',
    '&' → 'and', '%' → ' percent'. Normal words and ordinary brand names (YouTube, iPhone) stay."""

    def split(m: re.Match) -> str:
        word = m.group(0)
        parts = re.findall(r"[A-Z][a-z]+|[A-Z]+(?![a-z])|[a-z]+|\d+", word)
        return " ".join(parts) if sum(c.isupper() for c in word) >= 3 else word

    text = re.sub(r"\b[A-Za-z]*[a-z][A-Z][A-Za-z]*\b", split, text)
    text = text.replace("&", " and ").replace("%", " percent")
    return " ".join(text.split())


def add_intro(script: dict, fmt: str, intro: str) -> dict | None:
    """The script with your intro spoken right after the opening hook line (the hook stays first:
    it's what keeps viewers watching). None if it already has it."""
    segs = script["segments"] if fmt == "short" else script["chapters"][0]["segments"]
    if not segs or any(s["narration"].strip() == intro for s in segs[:3]):
        return None
    script = json.loads(json.dumps(script))
    segs = script["segments"] if fmt == "short" else script["chapters"][0]["segments"]
    segs.insert(1, {**segs[0], "narration": intro})  # same shot style as the hook
    return script


def spoken_numbers(script: dict, fmt: str) -> dict | None:
    """The Hindi script with every number written as it is spoken ("₹16.99 लाख" → "सोलह लाख निन्यानवे
    हज़ार रुपये"): the cloned Hindi voice garbles digits. Captions follow, so they match the voice.
    None if nothing changed."""
    script = json.loads(json.dumps(script))
    segs = script["segments"] if fmt == "short" else [s for c in script["chapters"] for s in c["segments"]]
    changed = False
    for seg in segs:
        new = spoken_hindi(seg["narration"])
        if new != seg["narration"]:
            seg["narration"], changed = new, True
    return script if changed else None


def brand_for(ch: Channel, script: dict | None) -> dict | None:
    """What render_video draws for the channel: the name in the corner, a name card while the intro
    line is spoken, and name + handle on the end card. None when the channel turned it off."""
    if not ch.show_name_bug:
        return None
    intro = channels.intro(ch)
    segs = (script or {}).get("segments") or [
        s for c in (script or {}).get("chapters", []) for s in c["segments"]
    ]
    intro_index = next((i for i, s in enumerate(segs) if intro and s["narration"].strip() == intro), None)
    logo = ch.logo_path if ch.logo_path and Path(ch.logo_path).is_file() else ""
    return {
        "name": ch.name,
        "handle": ch.handle,
        "color": ch.accent_color,
        "intro_index": intro_index,
        "logo": logo,
    }


def apply_rewrites(script: dict, fmt: str, rewritten: dict[int, str]) -> dict:
    """Write new narration (by flattened segment index) back into a short or long script dict."""
    script = json.loads(json.dumps(script))
    segs = script["segments"] if fmt == "short" else [s for ch in script["chapters"] for s in ch["segments"]]
    for i, text in rewritten.items():
        segs[i]["narration"] = text
        if not desks.slide_survives(segs[i].get("scene"), text):
            segs[i]["scene"] = None  # its slide was checked against the old wording: footage instead
    return script


def chapter_title(raw: str) -> str:
    """'Chapter 3: Setting it up (60 seconds)' → 'Setting it up' (YouTube chapter labels stay clean)."""
    pattern = r"^(chapter\s*\d+\s*[:.\-–]\s*)|\s*\(\d+\s*(sec|secs|seconds|min|mins|minutes)\)\s*$"
    return re.sub(pattern, "", raw, flags=re.IGNORECASE).strip() or raw


def _shot_problems(shots: Shots, expected: int) -> list[str]:
    problems = []
    if len(shots.shots) != expected:
        problems.append(f"give exactly {expected} shots, one per line — you gave {len(shots.shots)}")
    # A slide needs no picture description, but every line keeps a stock_query: the footage used if
    # the slide can't be shown (e.g. a number on it isn't in the voice-over).
    empty = [
        i
        for i, s in enumerate(shots.shots, start=1)
        if not s.stock_query.strip() or (s.scene.kind == "clip" and not s.visual_prompt.strip())
    ]
    if empty:
        problems.append(
            f"shots {empty} are missing stock_query (needed even for slides) or a clip's visual_prompt — fill them"
        )
    for i, s in enumerate(shots.shots, start=1):  # same hard safety rules as the narration
        problems += [
            f"shot {i}: {p}" for p in check_text(f"{s.visual_prompt} {s.motion_prompt} {s.stock_query}")
        ]
    return problems


class ScriptError(RuntimeError):
    pass


_CONTINUES = {"से", "के", "की", "का", "को", "में", "ने", "पर", "तक", "और", "लेकिन", "कि", "वाले", "वाली"}


def mend_lines(sentences: list[str], max_words: int = 30) -> list[str]:
    """A sentence the model broke across two lines ("…ऐप-आधारित फीचर्स" / "से यूज़र…") is voiced and
    captioned as two broken halves: join a line to the one before when it can't start a sentence (it
    opens with a postposition or a lower-case word) and the line before doesn't end one."""
    out: list[str] = []
    for line in (s.strip() for s in sentences):
        if not line:
            continue
        first = line.split()[0].strip(",") if line.split() else ""
        starts_mid = first in _CONTINUES or (first[:1].isalpha() and first[:1].islower() and first.isascii())
        open_end = out and not out[-1].rstrip().endswith(("।", "!", "?", ".", "॥"))
        if open_end and starts_mid and len(out[-1].split()) + len(line.split()) <= max_words:
            out[-1] = f"{out[-1].rstrip()} {line}"
            continue
        out.append(line)
    return out


_META = re.compile(
    r"\b(visuals?|footage|b-?roll|script|voice-?over|ai-assisted|this short|shots? of|icons?)\b",
    re.IGNORECASE,
)


def description_problems(text: str) -> list[str]:
    """A description speaks to the viewer; small models sometimes describe the video instead
    ("Visuals of bank buildings and digital transaction icons.")."""
    if m := _META.search(text or ""):
        return [
            f"the description talks about the video ('{m.group(0)}') — write it to the viewer: what "
            "they will learn and why it matters"
        ]
    if len((text or "").split()) < 8:
        return ["the description is too short — 2–3 sentences for the viewer"]
    return []


def _latin_names(text: str) -> set[str]:
    """Product, brand and app names written in Latin script ("UPI", "Nexon", "QC1"): the Hindi editor
    must keep them."""
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]+", text)}


class PostMakerAgent(Agent):
    name = "post_maker"

    @property
    def twin(self) -> bool:
        return self.s.presenter_mode == "twin"

    lang = LANGS["en"]  # set per item: the language of the item's channel
    channel: Channel | None = None  # set per item: the channel it's made for
    _facts: list[dict] | None = None  # set per item: verified facts (None = research off / fiction)
    _folder: Path | None = None  # set per item: where its training pairs are recorded
    _learned = ""  # set per item: examples that worked + lessons (learning.prompt_block)

    def _system(self, template: str) -> str:
        ch = self.channel
        story = bool(ch and ch.content_type == "story")
        if story:  # serial cartoon chapters: a storyteller and an illustrator instead of explainer + B-roll
            template = {SYSTEM_VOICEOVER: SYSTEM_STORY_VOICEOVER, SYSTEM_SHOTS: SYSTEM_STORY_SHOTS}.get(
                template, template
            )
        text = template.format(
            niche=(ch and ch.niche) or self.s.niche,
            audience=(ch and ch.audience) or self.lang.audience,
            style=channels.writing_style(ch) if ch else self.lang.writing_style,
        )
        desk = desks.desk_for(ch)
        if desk and template == SYSTEM_VOICEOVER:
            text += desk.writer_block()
        elif desk and template == SYSTEM_SHOTS:
            text += desk.director_block()
        if ch and ch.description:
            text += (
                f"\nThe channel describes itself to viewers as:\n{ch.description.strip()}\nStay true to that."
            )
        if (
            template in (SYSTEM_VOICEOVER, SYSTEM_STORY_VOICEOVER)
            and ch
            and channels.voice_ref(self.s, ch)
            and not story
        ):
            name = ch.presenter_name.strip()
            text += (
                "\nThe voice-over is read in the channel owner's own voice"
                + (
                    f" ({name}); don't introduce yourself — a short intro is added automatically"
                    if name
                    else ""
                )
                + ". Speak in the first person, but avoid gendered first-person verb forms in Hindi "
                "(prefer आइए देखते हैं / हम देखेंगे over मैं दिखाऊँगा)."
            )
        return text

    def _write[T: BaseModel](
        self, system: str, prompt: str, schema: type[T], check: Callable[[T], list[str]]
    ) -> T:
        """Generate, run the guardrails, and feed violations back until it passes."""
        messages = [{"role": "user", "content": prompt}]
        problems: list[str] = []
        for _ in range(FIX_ATTEMPTS + 1):
            out = self.ctx.llm.structured(system, messages, schema)
            problems = check(out)
            if not problems:
                if self._folder is not None:  # training data once you approve this video
                    learning.record_pair(self._folder, schema.__name__, system, prompt, out.model_dump_json())
                return out
            messages += [
                {"role": "assistant", "content": out.model_dump_json()},
                {
                    "role": "user",
                    "content": "That fails these checks:\n"
                    + "\n".join(f"- {p}" for p in problems)
                    + "\nReturn the full corrected JSON.",
                },
            ]
        raise ScriptError("still fails guardrails: " + "; ".join(problems))

    def _brief(self, plan: ContentPlan) -> str:
        points = "\n".join(f"- {p}" for p in plan.key_points)
        facts = research.brief_block(self._facts) if self._facts is not None else ""
        return (
            f"Title: {plan.working_title}\nHook: {plan.hook}\nAngle: {plan.angle}\n"
            f"Key points:\n{points}\nCall to action: {plan.call_to_action}{facts}"
        )

    def _number_problems(self, texts: list[str], what: str = "sentence") -> list[str]:
        """Numbers the verified facts don't back (empty when research is off)."""
        if self._facts is None:
            return []
        out = []
        for i, text in enumerate(texts, start=1):
            if bad := research.unsupported_numbers(text, self._facts):
                out.append(
                    f"{what} {i} states {', '.join(bad)}, which is not in the verified facts — use a number "
                    "from the list, or make the point without a number"
                )
        return out

    def _unbacked(self, text: str) -> list[str]:
        return research.unsupported_numbers(text, self._facts) if self._facts is not None else []

    def _ground(self, sentences: list[str], context: str, ends: bool = True) -> list[str]:
        """Every number in the script must come from the fact sheet: flagged sentences are rewritten
        once; any that still state an unbacked number are cut — except the hook (first) and the call to
        action (last), which are rewritten without the number instead."""
        if self._facts is None or not any(self._unbacked(x) for x in sentences):
            return sentences
        numbered = "\n".join(f"{i}. {x}" for i, x in enumerate(sentences, start=1))
        notes = "\n".join(f"- {p}" for p in self._number_problems(sentences))
        try:
            fixed = self._write(
                self._system(SYSTEM_VOICEOVER),
                f"{context}\n\nScript:\n{numbered}\n\nNumber check:\n{notes}\n\n"
                f"Return all {len(sentences)} sentences in order, rewriting only the flagged ones. Keep every "
                "other sentence exactly as it is.",
                ChapterNarration,
                lambda c: check_text(" ".join(c.sentences)),
            )
            if len(fixed.sentences) == len(sentences):  # a rewrite that drops or adds lines is ignored
                sentences = fixed.sentences
        except (LLMError, ScriptError):
            pass
        last = len(sentences) - 1
        kept = []
        for i, x in enumerate(sentences):
            if not self._unbacked(x):
                kept.append(x)
            elif ends and i in (0, last) and (plain := self._without_numbers(x, context)):
                kept.append(plain)  # the hook / the call to action: kept, without the number
        if len(kept) < len(sentences):
            log.info("cut %d sentence(s) with numbers the sources don't back", len(sentences) - len(kept))
        return kept

    def _without_numbers(self, sentence: str, context: str) -> str:
        """One line rewritten without the numbers the facts don't back ("" if that fails)."""
        bad = self._unbacked(sentence)
        try:
            out = self._write(
                self._system(SYSTEM_VOICEOVER),
                f"{context}\n\nRewrite this voice-over line so it no longer states {', '.join(bad)} (not in "
                f"the verified facts). Keep its job in the script and its language.\n\nLine: {sentence}",
                Rephrased,
                lambda r: check_text(r.sentence) + [f"still states {n}" for n in self._unbacked(r.sentence)],
            )
            return out.sentence.strip()
        except (LLMError, ScriptError):
            return ""

    def _safe_title(self, title: str, plan: ContentPlan) -> str:
        """A title can't promise a number the sources don't back: reworded without it, else the plan's
        working title, else the number (with its लाख/करोड़/unit) cut out."""
        if not self._unbacked(title):
            return title
        for option in (self._without_numbers(title, self._brief(plan)), plan.working_title.strip("*_# ")):
            if option and not self._unbacked(option):
                return option.strip()
        scale = r"(?:\s*(?:लाख|करोड़|करोड|हज़ार|हजार|अरब|lakh|crore|million|billion|%|प्रतिशत|km|kmph))*"
        cut = re.sub(r"[₹]?\s?\d[\d,.]*" + scale, "", title)
        cut = re.sub(r"(?<!\S)(?:लाख|करोड़|करोड|हज़ार|हजार|अरब)(?!\S)", "", cut)  # amounts in words
        return re.sub(r"\s+", " ", cut).strip(" -–:|,") or plan.working_title

    def _backed(self, text: str) -> str:
        """`text` (a title or description) with sentences that state unbacked numbers removed."""
        if self._facts is None or not self._unbacked(text):
            return text
        parts = re.split(r"(?<=[.!?।])\s+", text)
        return " ".join(p for p in parts if not self._unbacked(p)).strip()

    def _polish(self, sentences: list[str], lo: int, hi: int) -> list[str]:
        """Hindi channels: one editing pass for natural spoken Hindi. Code checks the editor kept every
        line, every number and the length; otherwise the lines stay as they were."""
        if not (self.s.hindi_polish and self.channel and self.channel.language == "hi"):
            return sentences
        if self.channel.content_type == "story" or len(sentences) < 2:
            return sentences

        def nums(text: str) -> list[tuple[float, str]]:
            return sorted((v, "" if u.startswith("?") else u) for v, u, _ in research.values(text))

        def check(out: PolishedLines) -> list[str]:
            problems = check_text(" ".join(out.sentences))
            if len(out.sentences) != len(sentences):
                return [*problems, f"return exactly {len(sentences)} lines, one per numbered line"]
            for i, (old, new) in enumerate(zip(sentences, out.sentences, strict=True), start=1):
                if nums(old) != nums(new):
                    problems.append(f"line {i} changed a number — keep every number exactly as given")
                if not 4 <= len(new.split()) <= 24:
                    problems.append(f"line {i} should be 4–24 words")
                if lost := _latin_names(old) - _latin_names(new):
                    problems.append(f"line {i} dropped {', '.join(sorted(lost))} — keep every name")
            problems += check_word_budget(" ".join(out.sentences), lo, hi)
            return problems

        numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(sentences, start=1))
        try:
            out = self._write(SYSTEM_POLISH, f"Lines:\n{numbered}", PolishedLines, check)
        except (LLMError, ScriptError):
            return sentences
        return [s.strip() for s in out.sentences]

    def _research(self, video: db.Video, plan: ContentPlan) -> list[dict] | None:
        """The topic's fact sheet (news + Wikipedia), cached in the video folder for a day."""
        query = plan.working_title
        if video.topic_id:
            with db.session(self.s.db_path) as ses:
                topic = ses.get(db.Topic, video.topic_id)
            query = topic.title if topic and topic.title else query
        progress.write(self._folder, "writing", 0, 1, "researching the topic (news + Wikipedia)")
        try:
            data = self.ctx.research.run(
                self.ctx.llm, query, self.channel.language, self._folder / "research.json"
            )
        except Exception as e:
            log.warning("research for video %s failed: %s", video.id, e)
            return None
        if data is None:
            log.warning("research for video %s unavailable — numbers not held to a fact sheet", video.id)
            return None
        return list(data.get("facts") or [])

    def _segments(self, sentences: list[str], topic: str, first_index: int = 0) -> list[Segment]:
        """Code builds the structure: 12–20-word chunks alternating avatar / b_roll (global order),
        then the LLM writes one shot per b_roll chunk."""
        chunks = pack(" ".join(speakable(s) for s in sentences))
        if self.twin:
            kinds = ["avatar" if (first_index + i) % 2 == 0 else "b_roll" for i in range(len(chunks))]
        else:  # faceless: every segment is voice-over on its own stock shot
            kinds = ["b_roll"] * len(chunks)
        broll = [c for c, k in zip(chunks, kinds, strict=True) if k == "b_roll"]
        shots = []
        # In batches: a long chapter can have ~25 lines, and one giant answer gets cut off at the
        # model's output limit ("EOF while parsing"). Six shots per request stays well inside it.
        for start in range(0, len(broll), SHOTS_PER_REQUEST):
            batch = broll[start : start + SHOTS_PER_REQUEST]
            expected = len(batch)
            lines = "\n".join(f"{n}. {c}" for n, c in enumerate(batch, start=1))
            shots += self._write(
                self._system(SYSTEM_SHOTS),
                f"Video topic: {topic}\n\nVoice-over lines:\n{lines}\n\nGive exactly {expected} shots.",
                Shots,
                lambda s, k=expected: _shot_problems(s, k),
            ).shots
        # The desk's rules decide which of the director's slides reach the screen (numbers said in the
        # line, variety, slide share); everything else stays real footage.
        # what is said around each b_roll line (its real neighbours, also in presenter videos)
        where = [j for j, k in enumerate(kinds) if k == "b_roll"]
        said = [" ".join(chunks[max(0, j - 1) : j + 2]) for j in where]
        scenes = iter(
            desks.plan_scenes(
                broll, [s.scene for s in shots], desks.desk_for(self.channel), self._design_slide, said
            )
        )
        it = iter(shots)
        segs = []
        for chunk, kind in zip(chunks, kinds, strict=True):
            shot = next(it) if kind == "b_roll" else None
            scene = next(scenes) if kind == "b_roll" else None
            segs.append(
                Segment(
                    kind=kind,
                    narration=chunk,
                    # a slide line may come without a picture description: footage is its fallback
                    visual_prompt=(shot.visual_prompt.strip() or shot.stock_query) if shot else "",
                    motion_prompt=(shot.motion_prompt.strip() or "slow push-in") if shot else "",
                    stock_query=shot.stock_query if shot else "",
                    scene=scene if scene is not None and scene.kind != "clip" else None,
                )
            )
        return segs

    def _design_slide(self, kind: str, said: str) -> Scene | None:
        """One focused call per slide: the slide designer gets the kind, an example of its shape and
        the exact numbers it may use (only numbers spoken in these lines)."""
        desk = desks.desk_for(self.channel)
        nums = desks.said_numbers(said)
        rule = (
            f"Numbers you may use, exactly as written: {', '.join(nums)}. No other numbers."
            if nums
            else "These lines say no numbers, so the slide has no digits at all."
        )
        use = {**desks.SLIDE_USES, **(desk.guides if desk else {})}.get(kind, "")
        example = json.dumps(desks.EXAMPLES.get(kind, {}), ensure_ascii=False)
        try:
            return self.ctx.llm.structured(
                SYSTEM_SLIDE,
                [{"role": "user", "content": (
                    f"Voice-over:\n{said}\n\nMake a '{kind}' slide ({use}).\n{rule}\n"
                    f"Example of the shape (different content): {example}"
                )}],
                Scene,
            )  # fmt: skip
        except LLMError:
            return None

    def _fit_length(
        self, sentences: list[str], lo: int, hi: int, context: str, rounds: int = FIX_ATTEMPTS + 1
    ) -> list[str]:
        """Small models stop early and won't lengthen on request, so ask for *more sentences*
        (inserted before the closing call to action) instead of a rewrite; trim from the middle if long."""
        sentences = list(sentences)
        for _ in range(rounds):
            n = len(" ".join(sentences).split())
            if n >= lo:
                break
            k = max(2, -(-(round((lo + hi) / 2) - n) // 13))
            so_far = "\n".join(sentences)
            more = self._write(
                self._system(SYSTEM_VOICEOVER),
                f"{context}\n\nThe voice-over so far:\n{so_far}\n\n"
                f"Write {k} MORE sentences (10–16 words each) that add concrete detail on the key points. "
                "They go before the final call to action. Don't repeat what is already said.",
                ChapterNarration,
                lambda c: check_text(" ".join(c.sentences)),
            )
            sentences[-1:-1] = [x for x in more.sentences if not self._unbacked(x)]
        while len(" ".join(sentences).split()) > hi and len(sentences) > 3:
            del sentences[-2]  # keep the hook (first) and the call to action (last)
        if problems := check_word_budget(" ".join(sentences), lo, hi):
            raise ScriptError("; ".join(problems))
        return sentences

    def _fact_pass(self, sentences: list[str], context: str) -> list[str]:
        """The fact-check round, then the number check against the verified facts."""
        return self._ground(self._claims_pass(sentences, context), context)

    def _claims_pass(self, sentences: list[str], context: str) -> list[str]:
        """One fact-check round: shaky/wrong claims are rewritten before anything is voiced.
        A 7–8B model is not an oracle, so this reduces errors rather than proving accuracy —
        you still review every video before it is published."""
        if self.channel and self.channel.content_type == "story":
            return sentences  # fiction: nothing to fact-check
        numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(sentences, start=1))
        try:
            review = self._claims(numbered, context)
        except LLMError:  # a fact-check that can't produce valid output must not sink the video
            return sentences
        bad = [c for c in review.claims if c.verdict != "solid" and 1 <= c.sentence <= len(sentences)]
        if not bad:
            return sentences
        notes = "\n".join(
            f"- sentence {c.sentence} ({c.verdict}): {c.claim} → {c.fix or 'make it accurate'}"
            for c in bad[:8]
        )
        try:
            fixed = self._write(
                self._system(SYSTEM_VOICEOVER),
                f"{context}\n\nScript:\n{numbered}\n\nA fact-check found these problems:\n{notes}\n\n"
                f"Return all {len(sentences)} sentences in order, rewriting only the flagged ones so they are "
                "accurate and modest. Keep every other sentence exactly as it is.",
                ChapterNarration,
                lambda c: check_text(" ".join(c.sentences)),
            )
        except (LLMError, ScriptError):
            return sentences
        return fixed.sentences or sentences

    def _claims(self, numbered: str, context: str) -> ClaimsReview:
        return self.ctx.llm.structured(
            SYSTEM_CLAIMS + (CLAIMS_WITH_FACTS if self._facts else ""),
            [{"role": "user", "content": f"{context}\n\nScript:\n{numbered}"}],
            ClaimsReview,
            temperature=0,
        )

    def write_short(self, plan: ContentPlan) -> VideoScript:
        prompt = (
            "Write the voice-over for a 35–50 second YouTube Short: 7–9 sentences, opening with the hook "
            f"and ending with the call to action.\n\n{self._brief(plan)}{self._learned}"
        )
        narr = self._write(
            self._system(SYSTEM_VOICEOVER),
            prompt,
            Narration,
            lambda n: check_text(f"{n.title} {n.description} {' '.join(n.sentences)}"),
        )
        narr.title = self._safe_title(narr.title, plan)
        if description_problems(narr.description):  # a note about the video, not for the viewer
            narr.description = " ".join(x.strip() for x in (plan.hook, plan.angle) if x and x.strip())
        narr.description = self._backed(narr.description)
        sentences = self._fact_pass(narr.sentences, self._brief(plan))
        sentences = self._fit_length(sentences, 80, 140, self._brief(plan))
        sentences = mend_lines(self._polish(mend_lines(sentences), 80, 140))
        script = VideoScript(
            title=narr.title,
            description=narr.description,
            hashtags=narr.hashtags,
            segments=self._segments(sentences, plan.working_title),
        )
        if problems := check_script(script, "short", self.twin):
            raise ScriptError("short script fails guardrails: " + "; ".join(problems))
        return script

    def _top_up(self, plan: ContentPlan, chapters: list[Chapter], n_segments: int) -> list[Chapter]:
        """If the chapters fall short of a long video's minimum, add a recap chapter sized to the gap
        (instead of failing an hour of work)."""
        total_s = sum(estimate_seconds(s.narration) for c in chapters for s in c.segments)
        if total_s >= LONG_MIN_S or any(c.title == RECAP_TITLE for c in chapters):
            return chapters
        need = round((LONG_MIN_S + 20 - total_s) * WORDS_PER_SECOND)
        covered = "\n".join(f"- {c.title}" for c in chapters)
        part = self._write(
            self._system(SYSTEM_VOICEOVER),
            f"{self._brief(plan)}\n\nThe video covered these chapters:\n{covered}\n\n"
            f"Write a final chapter “{RECAP_TITLE}”: about {need} words ({max(4, need // 13)} sentences) that "
            "recap the most useful points with one concrete example each, then end with the call to action.",
            ChapterNarration,
            lambda c: check_text(" ".join(c.sentences)),
        )
        sentences = self._fit_length(
            self._ground(part.sentences, self._brief(plan)),
            need,
            round(need * 1.5),
            self._brief(plan),
            rounds=6,
        )
        segs = self._segments(sentences, f"{plan.working_title} — recap", first_index=n_segments)
        return [*chapters, Chapter(title=RECAP_TITLE, segments=segs)]

    def write_long(self, plan: ContentPlan, folder: Path | None = None) -> LongScript:
        """Chapter by chapter: small local models write better in short pieces. Each finished chapter
        is saved to chapters_partial.json, so a retry resumes instead of rewriting everything."""
        n_ch = max(len(plan.chapters), 1)
        words = round(max(plan.target_seconds, LONG_TARGET_S) / n_ch * WORDS_PER_SECOND)
        min_words = max(round(words * 0.8), -(-LONG_MIN_S * WORDS_PER_SECOND // n_ch))  # chapters must add up
        partial = folder / "chapters_partial.json" if folder else None
        chapters: list[Chapter] = []
        if partial and partial.exists():
            try:
                saved = [Chapter.model_validate(c) for c in json.loads(partial.read_text())]
                chapters = [
                    c for c, t in zip(saved, plan.chapters, strict=False) if c.title == chapter_title(t)
                ]
            except (ValueError, TypeError):
                chapters = []
        n_segments = sum(len(c.segments) for c in chapters)
        for n, raw_title in enumerate(plan.chapters, start=1):
            title = chapter_title(raw_title)
            if n <= len(chapters):
                continue  # already written on an earlier attempt
            progress.write(
                folder,
                "writing",
                n - 1,
                len(plan.chapters),
                f"writing chapter {n}/{len(plan.chapters)}: {title}",
            )
            done = "\n".join(f"{i}. {c.title}" for i, c in enumerate(chapters, start=1)) or "(none yet)"
            prompt = (
                f"We are writing the voice-over of an 8–15 minute YouTube video.\n\n{self._brief(plan)}\n\n"
                f"Chapters already written:\n{done}\n\n"
                f"Now write chapter {n} of {len(plan.chapters)}: “{title}” — about {words} words "
                f"({max(4, words // 13)} sentences)."
                + (" Open with the hook." if n == 1 else " Continue naturally; don't re-introduce the video.")
                + (" End with the call to action." if n == len(plan.chapters) else "")
                + self._learned
            )
            part = self._write(
                self._system(SYSTEM_VOICEOVER),
                prompt,
                ChapterNarration,
                lambda c: check_text(" ".join(c.sentences)),
            )
            chapter_sentences = self._fit_length(
                self._fact_pass(part.sentences, f"{self._brief(plan)}\nChapter: {title}"),
                round(min_words),
                round(max(words * 1.4, min_words * 1.3)),
                f"{self._brief(plan)}\nChapter: {title}",
                rounds=6,  # chapters need ~200 words; small models add a few sentences per round
            )
            chapter_sentences = mend_lines(
                self._polish(
                    mend_lines(chapter_sentences), round(min_words), round(max(words * 1.4, min_words * 1.3))
                )
            )
            segs = self._segments(
                chapter_sentences, f"{plan.working_title} — {title}", first_index=n_segments
            )
            n_segments += len(segs)
            chapters.append(Chapter(title=title, segments=segs))
            if partial:
                partial.write_text(
                    json.dumps([c.model_dump() for c in chapters], ensure_ascii=False, indent=2)
                )
        chapters = self._top_up(plan, chapters, n_segments)
        if partial:
            partial.write_text(json.dumps([c.model_dump() for c in chapters], ensure_ascii=False, indent=2))
        script = LongScript(
            title=self._safe_title(plan.working_title.strip("*_# ").strip(), plan),
            description="\n\n".join(
                [
                    *([] if self._number_problems([plan.hook]) else [plan.hook]),
                    "\n".join(f"• {p}" for p in plan.key_points if not self._number_problems([p])),
                ]
            ),
            hashtags=[],
            chapters=chapters,
        )
        if problems := check_script(script.flatten(), "long", self.twin):
            raise ScriptError("long script fails guardrails: " + "; ".join(problems))
        return script

    def write_community(self, plan: ContentPlan) -> CommunityPost:
        prompt = f"Write one YouTube Community post (with a poll if it fits).\n\n{self._brief(plan)}{self._learned}"
        return self._write(
            self._system(SYSTEM_COMMUNITY),
            prompt,
            CommunityPost,
            lambda p: check_community(p.text, p.poll_question, p.poll_options),
        )

    def make(self, video: db.Video) -> None:
        self.channel = channels.of_video(self.s, video)
        self.lang = channels.language(self.channel)
        self._folder = self.ctx.item_dir(video.id)
        (self._folder / "training_pairs.jsonl").unlink(missing_ok=True)  # fresh pairs for this attempt
        self._learned = learning.prompt_block(self.s, video.format, self.channel.slug)
        if other := video.artifacts.get("rewrite_for_similarity"):  # the duplicate guard sent it back
            with db.session(self.s.db_path) as ses:
                prev = ses.get(db.Video, other)
            title = ((prev.script or {}).get("title") if prev else "") or f"#{other}"
            self._learned += (
                f"\n\nA draft for this topic came out almost the same as another video of ours (“{title}”). "
                "Take a clearly different angle: different examples, different structure, different opening "
                "line and different wording throughout. Never reuse its sentences."
            )
        plan = ContentPlan.model_validate(video.plan)
        series = None
        if self.channel.content_type == "story" and (sid := video.artifacts.get("series_id")):
            with db.session(self.s.db_path) as ses:
                series = ses.get(db.StorySeries, sid)
            if series:
                self._learned += stories.story_brief(
                    series, video.artifacts.get("chapter", series.chapters_done + 1)
                )
        self._facts = None
        if (
            self.channel.content_type != "story"
            and video.format in ("short", "long")
            and self.s.research_enabled
        ):
            self._facts = self._research(video, plan)
        progress.write(
            self.ctx.item_dir(video.id),
            "writing",
            0,
            max(len(plan.chapters), 1) if video.format == "long" else 1,
            "writing the script",
        )
        folder = self.ctx.item_dir(video.id)
        artifacts: dict[str, str] = {}
        if video.format == "short":
            script = self.write_short(plan)
        elif video.format == "long":
            script = self.write_long(plan, folder)
            artifacts["thumbnail"] = str(render_thumbnail(plan.thumbnail_text, folder / "thumbnail.jpg"))
            artifacts["thumbnail_prompt"] = plan.thumbnail_image_prompt
        else:
            script = self.write_community(plan)
        path = folder / "script.json"
        path.write_text(script.model_dump_json(indent=2))
        if self._facts is not None and (folder / "research.json").is_file():
            artifacts["research"] = str(folder / "research.json")  # sources go into the description
        if series:  # the serial remembers this chapter, so tomorrow's continues from it
            stories.record_chapter(
                self.s, series.id, video.artifacts.get("chapter", series.chapters_done + 1),
                "; ".join(plan.key_points)[:400], video.artifacts.get("cliffhanger", ""),
            )  # fmt: skip
        with db.session(self.s.db_path) as ses:
            db.set_video_status(
                ses,
                video.id,
                VideoStatus.scripted,
                script=script.model_dump(),
                artifacts={"script": str(path), **artifacts},
            )

    def voice(self, video: db.Video) -> None:
        ch = channels.of_video(self.s, video)
        code = ch.language
        script = (
            VideoScript.model_validate(video.script)
            if video.format == "short"
            else LongScript.model_validate(video.script).flatten()
        )
        own = channels.voice_ref(self.s, ch) if not self.twin else None
        changes = {}
        if (
            own
            and (intro := channels.intro(ch))
            and (with_intro := add_intro(video.script, video.format, intro))
        ):
            video.script = changes["script"] = with_intro
            script = (
                VideoScript.model_validate(with_intro)
                if video.format == "short"
                else LongScript.model_validate(with_intro).flatten()
            )
        if code == "hi" and (spoken := spoken_numbers(video.script, video.format)):
            video.script = changes["script"] = spoken
            script = (
                VideoScript.model_validate(spoken)
                if video.format == "short"
                else LongScript.model_validate(spoken).flatten()
            )
        res = voice_script(
            script,
            self.s.twin_path / "voice_ref.wav" if self.twin else own,
            self.ctx.item_dir(video.id),
            self.ctx.tts_for(ch),
            self.ctx.asr_for(ch),
            max_wer(self.s, code),
            self.s.tts_attempts,
            code,
            on_progress=lambda i, n: progress.write(
                self.ctx.item_dir(video.id), "voicing", i, n, f"voicing section {i + 1}/{n} + quality check"
            ),
            rephrase=lambda text, attempt: self._rephrase(text, attempt, ch),
        )
        # Chapter start times for the long-video description (YouTube chapters need 0:00 first).
        if video.format == "long":
            segs = json.loads(res.timeline.read_text())["segments"]
            starts, i = [], 0
            for ch in LongScript.model_validate(video.script).chapters:
                starts.append((0.0 if not starts else segs[i]["start"], ch.title))
                i += len(ch.segments)
            res_artifacts = {**res.artifacts(), "chapters": starts}
        else:
            res_artifacts = res.artifacts()
        # which voice this video really has — decides the YouTube synthetic-media declaration
        res_artifacts["voice_source"] = "twin" if self.twin else "own" if own else "ai"
        if res.rewritten:  # lines the voice couldn't say were reworded — keep script and captions in sync
            changes["script"] = apply_rewrites(video.script, video.format, res.rewritten)
            self.ctx.llm.unload()  # the rewriter loaded the LLM; free memory for the next voice / render
            changes["note"] = "reworded for the voice: " + "; ".join(
                f"line {i + 1} → “{text}”" for i, text in res.rewritten.items()
            )
        with db.session(self.s.db_path) as ses:
            db.set_video_status(ses, video.id, VideoStatus.voiced, artifacts=res_artifacts, **changes)

    def _rephrase(self, text: str, attempt: int, ch: Channel) -> str | None:
        """A new wording for a line that failed voice QA: mechanical fix first, then the LLM."""
        if attempt == 0:
            return spoken_hindi(spoken_form(text)) if ch.language == "hi" else spoken_form(text)
        try:
            out = self.ctx.llm.structured(
                SYSTEM_REPHRASE.format(style=channels.writing_style(ch)),
                [{"role": "user", "content": f"The voice keeps getting this line wrong:\n{text}\n\n"
                  + ("Use simpler, more common words than last time." if attempt > 1 else "")}],
                Rephrased,
            ).sentence  # fmt: skip
        except LLMError:
            return None
        new = spoken_form(speakable(out))
        if ch.language == "hi":
            new = spoken_hindi(new)
        n_old, n_new = len(text.split()), len(new.split())
        if check_text(new) or not (n_old * 0.4 <= n_new <= n_old * 1.8 + 3):
            return None
        return new

    def _recently_used_clips(self, days: int = 60) -> set[int]:
        """Stock clip ids used on any channel of the network in the last `days`, so footage never
        repeats across your channels (YouTube reads reused clips as recycled content)."""
        from datetime import timedelta

        since = db.utcnow() - timedelta(days=days)
        used: set[int] = set()
        with db.session(self.s.db_path) as ses:
            recent = ses.exec(db.select(db.Video).where(db.Video.updated_at >= since)).all()
        for v in recent:
            if "stock_credits" not in v.artifacts:
                continue
            try:
                credits = json.loads(Path(v.artifacts["stock_credits"]).read_text())
                used |= {c["id"] for c in credits if "id" in c}  # slides have no stock id
            except (OSError, ValueError, KeyError):
                continue
        return used

    def render(self, video: db.Video) -> None:
        """Faceless video: one safe stock clip per segment, cut to the voice timeline, captions + AI label."""
        folder = self.ctx.item_dir(video.id)
        timeline = json.loads((folder / "timeline.json").read_text())
        portrait = video.format == "short"
        ch = channels.of_video(self.s, video)
        if ch.content_type == "story":
            clips, credits = self._illustrations(video, folder, timeline)
        else:
            clips, credits = self._stock_clips(video, folder, timeline, portrait)
        n_segs = len(timeline["segments"])
        self._compose(video, folder, timeline, clips, credits, ch, n_segs)

    def _illustrations(self, video: db.Video, folder: Path, timeline: dict) -> tuple[list[Path], list[dict]]:
        """Story channels: one cartoon illustration per line, consistent characters and art style."""
        from src.render.illustrate import illustrate

        with db.session(self.s.db_path) as ses:
            series = ses.get(db.StorySeries, video.artifacts.get("series_id") or 0)
        segs = timeline["segments"]
        scenes = [seg.get("visual_prompt") or seg["narration"] for seg in segs]
        prompts = (
            stories.image_prompts(series, scenes)
            if series
            else [f"{stories.DEFAULT_ART_STYLE}. Scene: {sc}.{stories.IMAGE_RULES}" for sc in scenes]
        )
        self.ctx.llm.unload()  # free memory for the image model
        clips = illustrate(
            self.s, folder, video.id, timeline, segment_durations(timeline), prompts, video.format,
            on_progress=lambda i, n, what: progress.write(folder, "rendering", i, n * 2, f"{what} {i + 1}/{n}"),
        )  # fmt: skip
        credits = [
            {
                "segment": seg["index"],
                "source": "ai-illustration (Z-Image-Turbo, Apache-2.0)",
                "id": f"img:{video.id}:{k}",
                "prompt": p,
            }
            for k, (seg, p) in enumerate(zip(segs, prompts, strict=True))
        ]
        return clips, credits

    def _stock_clips(
        self, video: db.Video, folder: Path, timeline: dict, portrait: bool
    ) -> tuple[list[Path], list[dict]]:
        used = self._recently_used_clips()  # every video gets fresh footage
        clips, credits = [], []
        n_segs = len(timeline["segments"])
        words = self._words(folder)
        ch = channels.of_video(self.s, video)
        desk = desks.desk_for(ch)
        for k, (seg, seconds) in enumerate(
            zip(timeline["segments"], segment_durations(timeline), strict=True)
        ):
            scene = seg.get("scene") or {}
            if desk and scene.get("kind", "clip") != "clip":
                progress.write(folder, "rendering", k, n_segs * 2, f"drawing slide {k + 1}/{n_segs}")
                theme = {"accent": ch.accent_color or "#FFD400", "bg": desk.bg, "tag": ch.name}
                out = folder / "slides" / f"slide_{k:03d}.mp4"
                try:
                    clips.append(
                        slide_clip(scene, seconds, SIZES[video.format], theme, words, seg["start"], out)
                    )
                    credits.append({"segment": seg["index"], "source": "slide", "kind": scene["kind"]})
                    continue
                except (MediaError, OSError) as e:  # a slide that can't be drawn: its stock footage instead
                    log.warning("slide %s for video %s failed, using footage: %s", k, video.id, e)
            progress.write(folder, "rendering", k, n_segs * 2, f"finding stock clip {k + 1}/{n_segs}")
            query = (
                seg.get("stock_query") or " ".join(seg.get("visual_prompt", "").split()[:3]) or "technology"
            )
            clip = self.ctx.stock.find(query, portrait, seconds, used, fallback="technology abstract")
            used.add(clip.id)
            clips.append(self.ctx.stock.download(clip))
            credits.append(
                {
                    "segment": seg["index"],
                    "query": query,
                    "source": clip.source,
                    "id": clip.id,
                    "page": clip.page_url,
                    "author": clip.author,
                    "description": clip.description,
                }
            )
        return clips, credits

    @staticmethod
    def _words(folder: Path) -> list:
        from src.audio.align import Word

        path = folder / "words.json"
        return [Word(**w) for w in json.loads(path.read_text())] if path.exists() else []

    def _compose(self, video, folder, timeline, clips, credits, ch, n_segs) -> None:
        lane = channels.language(ch)
        hook = (video.script or {}).get("title", "")
        presenter = None
        if ch.presenter_enabled and ch.content_type != "story":
            presenter = load_presenter(self.s.data_path / "twin" / "presenter")
            if presenter is None:
                log.warning("%s: presenter is on but data/twin/presenter/cutouts has no neutral.png", ch.slug)
        final = render_video(
            folder,
            clips,
            video.format,
            label=lane.ai_label if self.s.onscreen_ai_label else "",
            font=lane.caption_font,
            hook=hook if len(hook) <= 70 else "",
            cta=channels.cta(ch),
            brand=brand_for(ch, video.script),
            music=music_track(self.s.data_path / "music", video.id),
            music_db=self.s.background_music_volume,
            presenter=presenter,
            on_progress=lambda i, n, what: progress.write(
                folder,
                "rendering",
                n_segs + i,
                n_segs * 2 + 1,
                f"{what} {min(i + 1, n)}/{n}" if i < n else what,
            ),
        )
        (folder / "stock_credits.json").write_text(json.dumps(credits, indent=2))
        artifacts: dict = {
            "final_video": str(final),
            "stock_credits": str(folder / "stock_credits.json"),
            "preview": str(grab_frame(final, min(3.2, timeline["duration"] / 2), folder / "preview.jpg")),
        }
        # AI-made presenter photos make the video synthetic media on YouTube ("none" also clears an
        # earlier render's value, since artifacts are merged)
        artifacts["presenter"] = (
            ("ai" if presenter.synthetic else "photo") if presenter is not None else "none"
        )
        if video.format == "long":  # thumbnail background = a frame from the opening shot
            plan = ContentPlan.model_validate(video.plan)
            # clean footage (before captions / label) for the thumbnail background
            frame = grab_frame(folder / "render" / "visuals.mp4", 1.5, folder / "thumb_bg.jpg")
            artifacts["thumbnail"] = str(
                render_thumbnail(plan.thumbnail_text, folder / "thumbnail.jpg", frame, lane.thumb_font)
            )
        with db.session(self.s.db_path) as ses:
            db.set_video_status(
                ses,
                video.id,
                VideoStatus.rendered,
                artifacts=artifacts,
                note=f"{len(clips)} stock shots, {timeline['duration']:.0f}s",
            )

    def run(self) -> AgentResult:
        made, failed, notes = 0, 0, []
        # Finish what's already started first (voice → render), then write new scripts:
        # a verified video shouldn't wait an hour behind a brand-new long script.
        voiced = 0
        stopped = channels.stopped(self.s)  # paused / switched-off channels: nothing is made for them
        with db.session(self.s.db_path) as ses:
            to_voice = [
                v
                for v in db.videos_with_status(ses, VideoStatus.verified)
                if v.format != "community" and v.channel not in stopped
            ]
        if to_voice and self.twin and not (self.s.twin_path / "voice_ref.wav").exists():
            notes.append(
                f"{len(to_voice)} script(s) waiting for your digital twin — record seeds and run `twin ingest`"
            )
        elif to_voice:
            self.ctx.llm.unload()  # free memory for the MLX voice models
            for v in to_voice:
                try:
                    self.voice(v)
                    voiced += 1
                except db.StatusLocked as e:  # you skipped / it was published meanwhile: drop the late result
                    notes.append(f"#{v.id}: {e}")
                except VoiceQAError as e:
                    failed += 1
                    with db.session(self.s.db_path) as ses:
                        db.set_video_status(ses, v.id, VideoStatus.failed, error=f"voice QA: {e}")
                    notes.append(f"#{v.id} voice failed: {e}")

        rendered = 0
        with db.session(self.s.db_path) as ses:
            to_render = [
                v for v in db.videos_with_status(ses, VideoStatus.voiced) if v.channel not in stopped
            ]
        if to_render and self.twin:
            notes.append(
                f"{len(to_render)} voiced video(s) waiting for the twin renderer (lip-sync, not built yet)"
            )
        elif to_render and not getattr(self.s, f"{self.s.stock_provider}_api_key"):
            key = f"{self.s.stock_provider.upper()}_API_KEY"
            notes.append(f"{len(to_render)} voiced video(s) waiting for stock footage — add {key} to .env")
        else:
            for v in to_render:
                try:
                    self.render(v)
                    rendered += 1
                except db.StatusLocked as e:  # you skipped / it was published meanwhile: drop the late result
                    notes.append(f"#{v.id}: {e}")
                except StockError as e:  # rate limit / nothing found: keep it voiced and retry next cycle
                    notes.append(f"#{v.id} render postponed: {e}")
                except MediaError as e:
                    failed += 1
                    with db.session(self.s.db_path) as ses:
                        db.set_video_status(ses, v.id, VideoStatus.failed, error=f"render: {e}"[:2000])
                    notes.append(f"#{v.id} render failed: {e}"[:300])

        with db.session(self.s.db_path) as ses:
            planned = [v for v in db.videos_with_status(ses, VideoStatus.planned) if v.channel not in stopped]
        for v in planned:
            try:
                self.make(v)
                made += 1
            except db.StatusLocked as e:
                notes.append(f"#{v.id}: {e}")
            except (ScriptError, LLMError) as e:
                failed += 1
                with db.session(self.s.db_path) as ses:
                    db.set_video_status(ses, v.id, VideoStatus.failed, error=f"post maker: {e}")
                notes.append(f"#{v.id} script failed: {e}")
        return AgentResult(
            ok=failed == 0,
            summary=f"{made} written, {voiced} voiced, {rendered} rendered, {failed} failed",
            produced=made + voiced + rendered,
            notes=notes,
        )
