"""Word-highlighted .ass captions for 1080x1920 shorts (burned in by the compositor)."""

from pathlib import Path

import pysubs2

from src.audio.align import Word

MAX_WORDS_PER_CHUNK = 3
BREAK_GAP_S = 0.35  # a pause this long starts a new caption chunk
HIGHLIGHT = r"{\c&H00D7FF&}"  # ASS colours are &HBBGGRR& — this is a warm yellow
RESET = r"{\r}"


def chunk_words(words: list[Word], max_words: int = MAX_WORDS_PER_CHUNK) -> list[list[Word]]:
    chunks: list[list[Word]] = []
    for w in words:
        cur = chunks[-1] if chunks else None
        if (
            cur is None
            or len(cur) >= max_words
            or cur[-1].text.endswith((".", "!", "?", ",", ":", ";", "।"))
            or w.start - cur[-1].end > BREAK_GAP_S
        ):
            chunks.append([w])
        else:
            cur.append(w)
    return chunks


def build_captions(
    words: list[Word], width: int = 1080, height: int = 1920, font: str = "Arial Black"
) -> pysubs2.SSAFile:
    subs = pysubs2.SSAFile()
    subs.info.update({"PlayResX": str(width), "PlayResY": str(height), "WrapStyle": "0"})
    subs.styles["Default"] = pysubs2.SSAStyle(
        fontname=font,
        fontsize=round(height * 0.046),
        primarycolor=pysubs2.Color(255, 255, 255),
        outlinecolor=pysubs2.Color(0, 0, 0),
        backcolor=pysubs2.Color(0, 0, 0, 128),
        bold=True,
        outline=6,
        shadow=2,
        alignment=pysubs2.Alignment.BOTTOM_CENTER,
        marginv=round(height * 0.27),  # sits above the platform's caption / button overlay
    )
    for chunk in chunk_words(words):
        for i, w in enumerate(chunk):
            end = chunk[i + 1].start if i + 1 < len(chunk) else w.end
            if end <= w.start:
                continue
            text = " ".join(f"{HIGHLIGHT}{c.text}{RESET}" if j == i else c.text for j, c in enumerate(chunk))
            subs.append(pysubs2.SSAEvent(start=round(w.start * 1000), end=round(end * 1000), text=text))
    return subs


def write_captions(words: list[Word], out: Path) -> Path:
    build_captions(words).save(str(out))
    return out
