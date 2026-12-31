"""Chapter-wise storyline for long videos: where the chapters start, which lines carry the
"in this video" map and the closing recap, and the on-screen chapter marks (a title card when a
chapter begins, a small "3/6 · name" label in the corner while it runs).

The marks are subtitle events (burned in with the captions), so they cost no extra render time.
"""

import pysubs2

WORDS = {
    "hi": {"agenda": "इस वीडियो में", "recap": "आज की बात", "chapter": "अध्याय"},
    "en": {"agenda": "In this video", "recap": "Quick recap", "chapter": "Chapter"},
}
CARD_S = 2.8  # how long the chapter title card stays up
TAG_AFTER_S = 3.0  # the corner label starts once the card (or the opening hook) is gone
END_CARD_S = 2.6  # the call-to-action end card owns the last seconds
MIN_SLIDE_S = 4.0  # a line shorter than this is too quick for a list of chapters
MAX_RECAP = 6
RECAP_READ_S = 9.0  # shorter than this, the recap also covers a neighbouring line


def words(language: str) -> dict:
    return WORDS.get(language, WORDS["en"])


def chapter_starts(timeline: dict, counts: list[int]) -> list[float]:
    """Start time of each chapter (the first is always 0), from how many lines each chapter has."""
    segs = timeline["segments"]
    starts, i = [], 0
    for n in counts:
        if i >= len(segs):
            break
        starts.append(0.0 if not starts else float(segs[i]["start"]))
        i += n
    return starts


def agenda_index(durations: list[float], first_chapter: int, intro_index: int | None) -> int | None:
    """The line for the "in this video" map: inside chapter 1, after the hook and the channel intro,
    long enough to show the list."""
    first = max(1, (intro_index if intro_index is not None else 0) + 1)
    return next(
        (i for i in range(first, min(first_chapter, len(durations))) if durations[i] >= MIN_SLIDE_S), None
    )


def recap_index(durations: list[float], counts: list[int], last_is_recap: bool) -> int | None:
    """The line for the recap: the recap chapter's first line, else one of the closing lines (never
    the very last, which carries the end card)."""
    n = len(durations)
    if last_is_recap and counts and counts[-1] >= 2:
        k = n - counts[-1]
        if durations[k] >= MIN_SLIDE_S:
            return k
    return next((i for i in (n - 2, n - 3) if i > 0 and durations[i] >= MIN_SLIDE_S), None)


def recap_items(recaps: list[str], skip_last: bool) -> list[str]:
    """At most MAX_RECAP one-line takeaways, spread over the whole video."""
    items = [r for r in (recaps[:-1] if skip_last else recaps) if r.strip()]
    if len(items) <= MAX_RECAP:
        return items
    step = (len(items) - 1) / (MAX_RECAP - 1)
    return [items[round(k * step)] for k in range(MAX_RECAP)]


def _ass_colour(hex_color: str) -> str:
    h = (hex_color or "").lstrip("#")
    if len(h) != 6:
        h = "FFD400"
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&"


def add_chapter_marks(
    subs: pysubs2.SSAFile,
    size: tuple[int, int],
    marks: list[tuple[float, str]],
    duration: float,
    font: str,
    color: str = "#FFD400",
    language: str = "hi",
) -> pysubs2.SSAFile:
    """A title card at the start of chapters 2…n ("अध्याय 3 / 6", the name, progress dots) and the
    current chapter in the top-right corner for the rest of it."""
    if len(marks) < 2:
        return subs
    w, h = size
    total = len(marks)
    accent = _ass_colour(color)
    subs.styles["ChapterCard"] = pysubs2.SSAStyle(
        fontname=font,
        fontsize=round(h * 0.075),
        bold=True,
        primarycolor=pysubs2.Color(255, 255, 255),
        outlinecolor=pysubs2.Color(10, 14, 30, 40),  # with borderstyle 3 this is the box
        backcolor=pysubs2.Color(0, 0, 0, 255),
        borderstyle=3,
        outline=22,
        shadow=0,
        alignment=pysubs2.Alignment.MIDDLE_CENTER,
        marginl=round(w * 0.1),
        marginr=round(w * 0.1),
    )
    subs.styles["ChapterTag"] = pysubs2.SSAStyle(
        fontname=font,
        fontsize=round(h * 0.03),
        bold=True,
        primarycolor=pysubs2.Color(255, 255, 255),
        outlinecolor=pysubs2.Color(0, 0, 0, 120),
        backcolor=pysubs2.Color(0, 0, 0, 255),
        borderstyle=3,
        outline=6,
        shadow=0,
        alignment=pysubs2.Alignment.TOP_RIGHT,
        marginr=round(w * 0.03),
        marginv=round(h * 0.012),
    )
    word = words(language)["chapter"]
    small = round(h * 0.034)
    for i, (start, label) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < total else max(start, duration - END_CARD_S)
        if i > 0:
            dots = "".join("●" if k <= i else "○" for k in range(total))
            text = (
                r"{\fad(250,300)}"
                + f"{{\\fs{small}\\c{accent}}}{word} {i + 1} / {total}{{\\r}}\\N{label}"
                + f"\\N{{\\fs{small}\\c{accent}}}{dots}"
            )
            subs.append(pysubs2.SSAEvent(
                start=round(start * 1000), end=round(min(start + CARD_S, end) * 1000), text=text, style="ChapterCard",
            ))  # fmt: skip
        tag_from = start + TAG_AFTER_S
        if end - tag_from > 1.0:
            subs.append(pysubs2.SSAEvent(
                start=round(tag_from * 1000), end=round(end * 1000),
                text=r"{\fad(300,200)}" + f"{{\\c{accent}}}{i + 1}/{total}{{\\r}} · {label}", style="ChapterTag",
            ))  # fmt: skip
    return subs
