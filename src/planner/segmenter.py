"""Deterministic split of narration into 12–20-word segments (5–8 s each).

Small local models can't reliably count words, so the LLM writes plain sentences and
this module builds the segment structure the guardrails require.
"""

import re

MIN_WORDS, MAX_WORDS, MERGE_MAX = 11, 20, 23  # 11 words ≈ 4.2 s, inside the 4–9 s guardrail

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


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
    return [" ".join(words[i : i + size]) for i in range(0, len(words), size)]


def _halve(words: list[str]) -> list[str]:
    """Split in two at the sentence (else clause) boundary nearest the middle, keeping both
    halves long enough; only cut mid-phrase when there is no such boundary."""
    mid, floor = len(words) // 2, MIN_WORDS  # both halves must be full segments, or the merge loop never ends
    for marks in (".!?", ",;:—"):
        cuts = [i + 1 for i, w in enumerate(words) if w[-1] in marks and floor <= i + 1 <= len(words) - floor]
        if cuts:
            mid = min(cuts, key=lambda c: abs(c - len(words) / 2))
            break
    return [" ".join(words[:mid]), " ".join(words[mid:])]


def pack(text: str) -> list[str]:
    """Greedy-pack sentences into chunks of MIN–MAX words, then rebalance a short tail."""
    pieces = [p for s in sentences(text) for p in _split_long(s)]
    chunks: list[list[str]] = []
    for piece in pieces:
        words = piece.split()
        # Keep filling a chunk until it reaches ~16 words, as long as it stays within MAX_WORDS.
        if chunks and len(chunks[-1]) < MIN_WORDS + 4 and len(chunks[-1]) + len(words) <= MAX_WORDS:
            chunks[-1] += words
        else:
            chunks.append(words)
    # Short pieces left mid-list (e.g. "Here's why." then a 19-word sentence): merge forward or back.
    i = 0
    while i < len(chunks):
        if len(chunks[i]) < MIN_WORDS and len(chunks) > 1:
            j = i + 1 if i + 1 < len(chunks) else i - 1
            lo, hi = sorted((i, j))
            merged = chunks[lo] + chunks[hi]
            chunks[lo : hi + 1] = (
                [merged] if len(merged) <= MERGE_MAX else [w.split() for w in _halve(merged)]
            )
            i = max(lo, 0)
            if len(chunks[i]) >= MIN_WORDS:
                i += 1
            continue
        i += 1
    return [" ".join(c) for c in chunks]
