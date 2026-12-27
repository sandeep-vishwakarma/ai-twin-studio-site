"""Deterministic split of narration into 12–20-word segments (5–8 s each).

Small local models can't reliably count words, so the LLM writes plain sentences and
this module builds the segment structure the guardrails require.
"""

import itertools
import re
import unicodedata

MIN_WORDS, MAX_WORDS, MERGE_MAX = 11, 20, 23  # 11 words ≈ 4.2 s, inside the 4–9 s guardrail

# Hindi words that continue a phrase — a segment must not start with one ("बिना OTP" / "के भी…").
_CONTINUES = {"से", "के", "की", "का", "को", "में", "ने", "पर", "तक", "भी", "ही", "है", "हैं", "था", "थी"}
_SENTENCE = re.compile(r"(?<=[.!?।])\s+")  # । = Hindi full stop (danda)
_HASHTAG = re.compile(r"(?<!\w)#\w+")


def speakable(text: str) -> str:
    """Remove what a voice can't say: emojis and other symbols (Kokoro read "💻🚀" as "lap to proc it"),
    hashtags, markdown and stray bullets. Letters, digits and normal punctuation stay."""
    text = _HASHTAG.sub("", text)
    kept = [
        ch
        for ch in text
        # Not "Mn" as a category: Hindi vowel signs and the virama (ि ं ्) are Mn and must stay.
        if unicodedata.category(ch) not in ("So", "Sk", "Cs", "Co")
        and ch not in "*_~`|<>[]{}•"
        and ch not in "\u200d\ufe0f\ufe0e\u20e3"  # emoji joiners / variation selectors / keycap
    ]
    text = " ".join("".join(kept).split())
    # List markers the writer sometimes leaves in ("1. Birdsong is… 2.") — spoken they're nonsense.
    # A bare "N." / "N)" counts as a marker at the start or right after a sentence end, or at the very end.
    text = re.sub(r"(^|(?<=[.!?।]) )\d{1,2}[.)](?= |$)", "", text)
    text = re.sub(r"(?<=[.!?।]) \d{1,2}[.)]$", "", text)
    return re.sub(r"\s+([.,!?;:।])", r"\1", " ".join(text.split()))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(" ".join(text.split())) if s.strip()]


def _split_long(sentence: str) -> list[str]:
    """Break a sentence longer than MAX_WORDS at commas, else into even word runs."""
    words = sentence.split()
    if len(words) <= MAX_WORDS:
        return [sentence]
    clauses = [c.strip() for c in re.split(r"(?<=[,;:—])\s+", sentence) if c.strip()]
    if len(clauses) > 1 and all(len(c.split()) <= MAX_WORDS for c in clauses):
        return clauses
    n = -(-len(words) // MAX_WORDS)  # ceil
    size = -(-len(words) // n)
    cuts, last = [], 0
    for k in range(1, n):  # cut near each even point, at a clause start where there is one
        ideal = k * size
        near = [c for c in range(max(last + 4, ideal - 5), min(len(words) - 3, ideal + 6))
                if c - last <= MAX_WORDS and _clause_start(words, c) is not None]  # fmt: skip
        best = min(near, key=lambda c: (_clause_start(words, c), abs(c - ideal)), default=ideal)
        cuts.append(best)
        last = best
    bounds = [0, *cuts, len(words)]
    return [" ".join(words[a:b]) for a, b in itertools.pairwise(bounds) if a < b]


_CLAUSE = {"और", "लेकिन", "पर", "ताकि", "जिससे", "क्योंकि", "तो", "जब", "अगर", "जो", "but", "and", "so",
           "because", "which", "when", "if", "while"}  # fmt: skip


def _clause_start(words: list[str], c: int) -> int | None:
    """How good a place to start a new piece words[c] is: 0 = a clause starts here ("…है कि | …",
    "| ताकि …"), 1 = an ordinary word, None = never (it continues the phrase: "| के भी …")."""
    word = words[c].strip(",").lower()
    if word in _CONTINUES:
        return None
    if word in _CLAUSE or words[c - 1].strip(",") in ("कि", "that") or words[c - 1][-1] in ",;:—":
        return 0
    if word in _HELPERS:  # the verb goes on: "ट्रैक | कर सकते हैं"
        return 2
    if words[c - 1].strip(",") in _PHRASE_ENDS:  # a phrase just ended: "की मदद से | आप …"
        return 0
    return 1


_HELPERS = {"कर", "करें", "करना", "करते", "करता", "करती", "सकते", "सकता", "सकती", "सकें", "रहा", "रही", "रहे",
            "गया", "गई", "गए", "दिया", "दी", "लिया", "ली", "जाता", "जाती", "जाते", "जाएगा", "जाएगी", "हो",
            "होता", "होती", "होते", "होगा", "होगी", "लें", "दें", "चाहिए"}  # fmt: skip
_PHRASE_ENDS = {"से", "में", "पर", "को", "लिए", "बाद", "तक", "साथ", "ज़रिए", "जरिए", "तरह"}


def _halve(words: list[str]) -> list[str]:
    """Split in two at the sentence (else clause) boundary nearest the middle, keeping both
    halves long enough; only cut mid-phrase when there is no such boundary."""
    mid, floor = len(words) // 2, MIN_WORDS  # both halves must be full segments, or the merge loop never ends
    for marks in (".!?।", ",;:—"):  # । = the Hindi full stop
        cuts = [i + 1 for i, w in enumerate(words) if w[-1] in marks and floor <= i + 1 <= len(words) - floor]
        if cuts:
            mid = min(cuts, key=lambda c: abs(c - len(words) / 2))
            break
    else:  # no boundary: cut where a phrase ends ("…की मदद से | आप…"), never inside "ट्रैक | कर सकते हैं"
        ok = [c for c in range(floor, len(words) - floor + 1) if _clause_start(words, c) is not None]
        if ok:
            mid = min(ok, key=lambda c: (_clause_start(words, c), abs(c - len(words) / 2)))
    return [" ".join(words[:mid]), " ".join(words[mid:])]


def pack(text: str) -> list[str]:
    """Split the narration into segments of MIN–MAX words (MERGE_MAX at most) where the cuts sound
    natural: at sentence ends first, then commas and clause starts, then phrase ends — never just
    before "के / से" or a helper verb ("ट्रैक | कर सकते हैं"). All cut points are chosen together, so
    one awkward sentence length can't force a cut mid-phrase when moving a boundary earlier avoids it."""
    words = " ".join(sentences(text)).split()
    n = len(words)
    if n <= MERGE_MAX:
        return [" ".join(words)] if words else []

    def cut_cost(c: int) -> float:  # cost of starting a new segment at words[c]
        prev = words[c - 1]
        if prev[-1] in ".!?।":
            return 0.0
        if prev[-1] in ",;:—":
            return 1.0
        score = _clause_start(words, c)
        return 60.0 if score is None else (1.5, 6.0, 10.0)[score]

    inf = float("inf")
    best = [inf] * (n + 1)
    back = [0] * (n + 1)
    best[0] = 0.0
    for i in range(MIN_WORDS, n + 1):
        for size in range(MIN_WORDS, MERGE_MAX + 1):
            j = i - size
            if j < 0 or best[j] == inf:
                continue
            over = max(0, size - MAX_WORDS)  # 21–23 words only when it saves a bad cut
            cost = best[j] + (cut_cost(j) if j else 0.0) + 0.02 * (size - 15) ** 2 + 0.5 * over
            if cost < best[i]:
                best[i], back[i] = cost, j
    if best[n] == inf:  # can't happen for n > MERGE_MAX, but never lose words
        return [" ".join(words)]
    bounds, i = [n], n
    while i:
        i = back[i]
        bounds.append(i)
    bounds.reverse()
    return [" ".join(words[a:b]) for a, b in itertools.pairwise(bounds)]
