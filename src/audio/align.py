"""Text normalisation, WER, and mapping Whisper word timings onto the script's own words.

Captions show the script's spelling and punctuation (Whisper may write "AI" as "A.I."
or mishear a product name) but use Whisper's timing. Words Whisper missed share the
time span around them evenly.
"""

import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

import jiwer

from src.planner.numbers_hi import spoken_hindi


@dataclass
class Word:
    text: str
    start: float
    end: float

    def shifted(self, offset: float) -> "Word":
        return Word(self.text, round(self.start + offset, 3), round(self.end + offset, 3))

    def to_dict(self) -> dict:
        return asdict(self)


NUKTA = "\u093c"  # फ़ / फ, ज़ / ज: Whisper and writers use it inconsistently
_LATIN = re.compile(r"^[a-z0-9']+$")


def norm_token(token: str) -> str:
    # Keep the whole Devanagari block: Python's \w doesn't count vowel signs (ो ि ्) as letters.
    return re.sub(r"[^\w\u0900-\u097F']+", "", token.lower()).replace(NUKTA, "").strip("'।")


# A voice may say "I am" for "I'm" (and Whisper writes what it heard) — same words, not an error.
CONTRACTIONS = {
    "i'm": "i am", "i'll": "i will", "i've": "i have", "i'd": "i would", "you're": "you are",
    "you'll": "you will", "you've": "you have", "we're": "we are", "we'll": "we will", "they're": "they are",
    "it's": "it is", "that's": "that is", "there's": "there is", "here's": "here is", "let's": "let us",
    "don't": "do not", "doesn't": "does not", "didn't": "did not", "can't": "cannot", "won't": "will not",
    "isn't": "is not", "aren't": "are not", "wasn't": "was not", "haven't": "have not", "shouldn't": "should not",
}  # fmt: skip


def normalise(text: str) -> str:
    # Dashes and slashes join words in writing ("pets—wildlife") but are spoken as a break, and
    # Whisper writes them as two words — split them so the comparison matches what was said.
    text = re.sub(r"[—–/]", " ", text.replace("’", "'"))
    text = " ".join(CONTRACTIONS.get(w.lower().strip(".,!?;:\"'"), w) for w in text.split())
    # "ChatGPT" / "chat GPT", "YouTube" / "You Tube": split joined names on both sides so either spelling matches
    text = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return " ".join(t for t in (norm_token(w) for w in text.split()) if t)


def wer(reference: str, hypothesis: str, language: str = "en") -> float:
    ref, hyp = normalise(reference), normalise(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    if language != "hi":
        return float(jiwer.wer(ref, hyp or "<empty>"))
    # Whisper writes Hindi numbers as digits ("16,99,000") where the script spells them out
    ref, hyp = normalise(spoken_hindi(reference)), normalise(spoken_hindi(hypothesis))
    return _hinglish_wer(ref.split(), hyp.split())


def _hinglish_wer(ref: list[str], hyp: list[str]) -> float:
    """Word error rate for Hinglish. Whisper writes English loanwords in Latin letters ("Google Drive")
    while our scripts spell them in Devanagari (गूगल ड्राइव) — the same speech. A run of Latin words
    lined up against a similar-length run of Devanagari words is counted as correct."""
    errors = 0
    for op, i1, i2, j1, j2 in SequenceMatcher(None, ref, hyp, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        n_ref, n_hyp = i2 - i1, j2 - j1
        loanwords = op == "replace" and all(_LATIN.match(w) for w in hyp[j1:j2]) and abs(n_ref - n_hyp) <= 1
        if not loanwords:
            errors += max(n_ref, n_hyp)
    return errors / len(ref)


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
