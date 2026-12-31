"""Deterministic checks all content must pass (plan §6). Never left to the model alone."""

import itertools
import re

from src.planner.schema import Segment, VideoScript

WORDS_PER_SECOND = 2.6  # ~155 wpm, typical for short-form voice-over
SEGMENT_MIN_S, SEGMENT_MAX_S = 4.0, 9.0  # plan: switch every 5–8 s; small tolerance for TTS pacing
RUNTIME_S = {"short": (25.0, 60.0), "long": (480.0, 960.0)}

# The twin must never pose as a regulated professional or a news anchor.
RESTRICTED_PERSONAS = [
    r"\b(i am|i'm|as) (a|an|your) (doctor|physician|surgeon|nurse|pharmacist|dentist|therapist|psychiatrist)\b",
    r"\b(i am|i'm|as) (a|an|your) (lawyer|attorney|solicitor|legal advisor)\b",
    r"\b(i am|i'm|as) (a|an|your) (financial|investment) (advisor|adviser|planner)\b",
    r"\b(i am|i'm|as) (a|an|your) (certified|licensed|registered) \w+",
    r"\bbreaking news\b",
    r"\b(this is|i'm|i am) (reporting )?live from\b",
    r"\bmedical advice\b(?! is not)",
    r"\b(guaranteed|risk[- ]free) (returns?|profits?|income)\b",
    r"\byou should (buy|sell|short) (this|these|the) (stock|share|coin|token)s?\b",
    # Hindi / Hinglish
    r"मैं\s*(एक\s*|आपका\s*|आपकी\s*)?(डॉक्टर|वकील|वित्तीय\s*सलाहकार|फ़ाइनेंशियल\s*एडवाइज़र|फाइनेंशियल\s*एडवाइजर)",
    r"(ब्रेकिंग\s*न्यूज़|ब्रेकिंग\s*न्यूज)",
    r"(गारंटीड\s*रिटर्न|पक्का\s*मुनाफ़ा|पक्का\s*मुनाफा|गारंटी\s*से\s*कमाई)",
]
_PERSONA_RE = [re.compile(p, re.IGNORECASE) for p in RESTRICTED_PERSONAS]


def estimate_seconds(text: str) -> float:
    return len(text.split()) / WORDS_PER_SECOND


# Code read aloud: JSON keys, brackets, URLs, HTTP headers, snake_case names, function calls. The voice
# can't say them and voice QA fails the whole video (#173: a JSON body in a Tech Jugad chapter).
_CODE_RE = re.compile(
    r'"[A-Za-z_]\w*"\s*:'  # "contents":
    r"|[{}\[\]<>`]"  # brackets, backticks
    r"|https?://|www\."  # URLs
    r"|\b[a-z]+(?:[-\u2010\u2011][a-z]+)+:\s*\S"  # x-goog-api-key: … (also with Unicode hyphens)
    r"|\b[a-z]+_[a-z_]+\b"  # snake_case
    r"|\b\w+\(\)"  # call()
)


def code_problems(text: str) -> list[str]:
    if m := _CODE_RE.search(text):
        return [
            f"the voice-over reads code aloud (“{m.group(0)}”) — say what to do in plain words; code, JSON, "
            "URLs and key names belong on screen, never in the narration"
        ]
    return []


def check_text(text: str) -> list[str]:
    return (
        policy_problems(text)
        + code_problems(text)
        + [
            f"restricted persona / claim: “{m.group(0)}” — the presenter is never a "
            "doctor, lawyer, financial advisor or news anchor"
            for rx in _PERSONA_RE
            if (m := rx.search(text))
        ]
    )


def check_word_budget(text: str, lo: int, hi: int) -> list[str]:
    n = len(text.split())
    if lo <= n <= hi:
        return []
    return [
        f"the narration is {n} words — it must be {lo}–{hi} words ({lo // 13}–{hi // 13} sentences of 10–16 words)"
    ]


def check_community(text: str, poll_question: str, poll_options: list[str]) -> list[str]:
    problems = check_text(f"{text} {poll_question}")
    if re.search(r"\[(avatar|b_roll|hook)\]|camera move|b-roll", text, re.IGNORECASE):
        problems.append("this is a text post — no video directions like [avatar], b_roll or camera moves")
    words = len(text.split())
    if not 25 <= words <= 150:
        problems.append(f"the post is {words} words — keep it 25–150 words")
    if poll_options and not 2 <= len(poll_options) <= 5:
        problems.append(f"{len(poll_options)} poll options — YouTube polls take 2–5")
    if any(len(o) > 65 for o in poll_options):
        problems.append("poll options must be at most 65 characters")
    if bool(poll_question.strip()) != bool(poll_options):
        problems.append("give both a poll_question and poll_options, or neither")
    if "\n" in poll_question.strip():
        problems.append("poll_question must be one line (options go in poll_options)")
    return problems


def check_segments(segs: list[Segment], min_segments: int = 4, twin: bool = True) -> list[str]:
    """`twin`: presenter videos open on the face and alternate avatar / b_roll. Faceless videos are
    all b_roll, but every segment is a different moving shot (never a static slideshow)."""
    problems: list[str] = []
    if len(segs) < min_segments:
        problems.append(f"only {len(segs)} segments — need at least {min_segments} segments")
    if twin:
        if segs and segs[0].kind != "avatar":
            problems.append("the first segment must be 'avatar' (open on the presenter's face)")
        for i, (a, b) in enumerate(itertools.pairwise(segs), start=1):
            if a.kind == b.kind:
                problems.append(f"segments {i} and {i + 1} are both '{a.kind}' — they must alternate")
    elif any(s.kind != "b_roll" for s in segs):
        problems.append("faceless videos have no presenter — every segment must be b_roll")
    for i, seg in enumerate(segs, start=1):
        secs = estimate_seconds(seg.narration)
        if not SEGMENT_MIN_S <= secs <= SEGMENT_MAX_S:
            problems.append(
                f"segment {i} narration is ~{secs:.1f}s ({len(seg.narration.split())} words) — "
                f"keep each segment {SEGMENT_MIN_S:.0f}–{SEGMENT_MAX_S:.0f}s (12–20 words)"
            )
        if seg.kind == "b_roll" and (not seg.visual_prompt.strip() or not seg.motion_prompt.strip()):
            problems.append(f"segment {i} is b_roll but has no visual_prompt / motion_prompt")
    problems += check_text(" ".join(s.narration for s in segs))
    return problems


def check_script(script: VideoScript, fmt: str = "short", twin: bool = True) -> list[str]:
    """Returns human-readable violations; an empty list means the script may proceed."""
    problems = check_segments(script.segments, twin=twin)
    lo, hi = RUNTIME_S[fmt]
    total = sum(estimate_seconds(s.narration) for s in script.segments)
    if not lo <= total <= hi:
        problems.append(f"total runtime ~{total:.0f}s — a {fmt} video must be {lo:.0f}–{hi:.0f}s")
    problems += check_text(f"{script.title} {script.description}")
    return problems


def policy_problems(text: str) -> list[str]:
    """Content Verify's hard rules, applied while writing so the writer rewords the line right away
    instead of the whole video being blocked an hour later."""
    from src.safety.policy import scan

    return [
        f"remove “{f.match}” ({f.category.replace('_', ' ')} is not allowed on this channel) — rephrase without it"
        for f in scan({"text": text})
        if f.severity == "hard"
    ]
