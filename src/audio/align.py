"""Text normalisation, WER, and mapping Whisper word timings onto the script's own words.

Captions show the script's spelling and punctuation (Whisper may write "AI" as "A.I."
or mishear a product name) but use Whisper's timing. Words Whisper missed share the
time span around them evenly.
"""

import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

import jiwer


@dataclass
class Word:
    text: str
    start: float
    end: float

    def shifted(self, offset: float) -> "Word":
        return Word(self.text, round(self.start + offset, 3), round(self.end + offset, 3))

    def to_dict(self) -> dict:
        return asdict(self)


def norm_token(token: str) -> str:
    return re.sub(r"[^\w']+", "", token.lower()).strip("'")


def normalise(text: str) -> str:
    return " ".join(t for t in (norm_token(w) for w in text.split()) if t)


def wer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalise(reference), normalise(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return float(jiwer.wer(ref, hyp or "<empty>"))


def align_words(script_text: str, heard: list[Word]) -> list[Word]:
    tokens = script_text.split()
    if not tokens:
        return []
    if not heard:
        return [Word(t, 0.0, 0.0) for t in tokens]
    a = [norm_token(t) for t in tokens]
    b = [norm_token(w.text) for w in heard]
    out: list[Word | None] = [None] * len(tokens)
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                out[i1 + k] = Word(tokens[i1 + k], heard[j1 + k].start, heard[j1 + k].end)
        elif op in ("replace", "delete"):
            if j2 > j1:
                lo, hi = heard[j1].start, heard[j2 - 1].end
            else:  # nothing heard here: squeeze into the gap between neighbours
                lo = heard[j1 - 1].end if j1 > 0 else heard[0].start
                hi = heard[j1].start if j1 < len(heard) else heard[-1].end
                hi = max(hi, lo)
            step = (hi - lo) / (i2 - i1)
            for k in range(i2 - i1):
                out[i1 + k] = Word(tokens[i1 + k], round(lo + k * step, 3), round(lo + (k + 1) * step, 3))
        # "insert" = Whisper heard extra words not in the script; captions ignore them
    return [w for w in out if w is not None]
