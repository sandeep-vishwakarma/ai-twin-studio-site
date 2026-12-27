"""Story channels: a daily serial of original cartoon chapters with recurring characters.

A channel with `content_type = "story"` doesn't use trend topics. Instead:
  1. series   — the LLM invents one original series (title, premise, 2–4 characters each with a fixed
                visual look, one art style). It runs for `planned_chapters`, then a new series starts.
  2. chapter  — every day the next chapter is planned from "the story so far" and the last cliffhanger:
                a hook, 3–5 story beats, and a new cliffhanger for tomorrow.
  3. writing  — the post maker narrates it as a storyteller (STORY_RULES) and describes one illustration
                per line; `image_prompt` adds the art style and the looks of the characters in the scene,
                so every image of every chapter matches.
  4. memory   — once the chapter is written, a one-line summary is added to the series (`record_chapter`).
Family audience by design: no child characters, mild cartoon peril only, nothing copyrighted.
"""

import re

from pydantic import BaseModel, Field
from sqlmodel import col, select

from src import db
from src.config import Settings
from src.db import Channel, StorySeries
from src.planner.schema import ContentPlan

STORY_RULES = """Story rules: an ORIGINAL story for a family audience of all ages — told for general viewers, not
aimed at small children. The characters are adults, animals or fantasy creatures; never children, babies or
teenagers. Fun, warm, clever: mild cartoon peril and slapstick are fine; no gore, no weapons used on anyone, no
scary horror, no romance beyond friendship, no real people, brands or famous copyrighted characters (no Disney,
Pokémon, Marvel…). Every chapter has a clear goal, a twist and ends on a cliffhanger."""

SYSTEM_SERIES = f"""You create original animated story series for a YouTube channel. {STORY_RULES}"""

SYSTEM_CHAPTER = f"""You plan the next chapter of an ongoing animated story series. Keep characters, their
personalities and the world consistent with the story so far. Each chapter is a ~50-second YouTube Short.
{STORY_RULES}"""

# Z-Image-Turbo ignores negative prompts, so the limits go in the prompt itself
IMAGE_RULES = (
    " Only the characters described, drawn as animals, robots or fantasy creatures."
    " No humans, no people, no children, no babies, no crowds."
    " No text, no words, no letters, no speech bubbles, no captions, no signs, no watermark."
)

DEFAULT_ART_STYLE = (
    "colorful 2D cartoon illustration, clean bold outlines, soft cel shading, bright saturated colors, "
    "expressive faces, storybook background, cinematic composition"
)


class Character(BaseModel):
    name: str
    role: str = Field(description="who they are in the story, one short phrase")
    look: str = Field(
        description="fixed visual description for every illustration: species or type (adult), body, colours, "
        "clothes, one signature item — 15–30 words"
    )


class SeriesBible(BaseModel):
    title: str = Field(description="series title, 2–6 words")
    premise: str = Field(description="the world and the big goal, 2–3 sentences")
    characters: list[Character] = Field(min_length=2, max_length=4)
    art_style: str = Field(description="one illustration style for the whole series, 15–30 words")
    planned_chapters: int = Field(ge=8, le=40)


class ChapterPlan(BaseModel):
    chapter_title: str = Field(description="2–6 words, no chapter number")
    hook: str = Field(description="the first sentence: drops the viewer straight into the moment")
    beats: list[str] = Field(min_length=3, max_length=5, description="what happens, in order")
    cliffhanger: str = Field(
        description="how it ends: an open question that makes people want tomorrow's chapter"
    )


class ChapterSummary(BaseModel):
    summary: str = Field(description="what happened in this chapter, one sentence")


def plain[T: BaseModel](obj: T) -> T:
    """Strip markdown the model sometimes adds (**Glimmer**) — names must match plain text in scenes."""

    def clean(v):
        if isinstance(v, str):
            return re.sub(r"\*\*|__|`", "", v).strip()
        if isinstance(v, list):
            return [clean(x) for x in v]
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items()}
        return v

    return type(obj).model_validate(clean(obj.model_dump()))


def active_series(s: Settings, ch: Channel, llm) -> StorySeries:
    """The channel's running series; a new one when there's none or the last one is finished."""
    with db.session(s.db_path) as ses:
        current = ses.exec(
            select(StorySeries)
            .where(StorySeries.channel == ch.slug, StorySeries.status == "active")
            .order_by(col(StorySeries.id).desc())
        ).first()
        if current and current.chapters_done < current.planned_chapters:
            return current
        if current:
            current.status = "finished"
            ses.add(current)
        old = [t for (t,) in ses.exec(select(StorySeries.title).where(StorySeries.channel == ch.slug))]
    prompt = (
        f"Channel: {ch.name} — {ch.niche}\n"
        + (f"What the channel promises viewers:\n{ch.description}\n" if ch.description else "")
        + (f"Art style to use: {ch.art_style}\n" if ch.art_style else "")
        + ("Earlier series (make something different): " + "; ".join(old) + "\n" if old else "")
        + "Create a new original series that can run for many short daily chapters."
    )
    bible = llm.structured(SYSTEM_SERIES, [{"role": "user", "content": prompt}], SeriesBible)
    bible = plain(bible)
    with db.session(s.db_path) as ses:
        series = StorySeries(
            channel=ch.slug, title=bible.title, premise=bible.premise,
            characters=[c.model_dump() for c in bible.characters],
            art_style=ch.art_style or bible.art_style or DEFAULT_ART_STYLE, planned_chapters=bible.planned_chapters,
        )  # fmt: skip
        ses.add(series)
        ses.flush()
        return series


def cast(series: StorySeries) -> str:
    return "\n".join(f"- {c['name']} ({c['role']}): {c['look']}" for c in series.characters)


def plan_chapter(s: Settings, ch: Channel, series: StorySeries, llm) -> tuple[ContentPlan, int]:
    """(a ContentPlan for the next chapter, its number)."""
    n = series.chapters_done + 1
    prompt = (
        f"Series: {series.title}\nPremise: {series.premise}\nCharacters:\n{cast(series)}\n\n"
        f"Story so far:\n{series.story_so_far or '(this is chapter 1 — introduce the world and the heroes)'}\n"
        + (f"Last chapter ended on: {series.last_cliffhanger}\n" if series.last_cliffhanger else "")
        + f"\nPlan chapter {n} of about {series.planned_chapters}."
        + (" It's the final chapter: resolve the story warmly." if n >= series.planned_chapters else "")
    )
    plan = plain(llm.structured(SYSTEM_CHAPTER, [{"role": "user", "content": prompt}], ChapterPlan))
    content = ContentPlan(
        working_title=f"{series.title} — Chapter {n}: {re.sub(r'^chapter\s*\d+\s*[:.\-–]\s*', '', plan.chapter_title, flags=re.I)}",
        hook=plan.hook,
        angle=f"Chapter {n} of the serial “{series.title}”. Ends on: {plan.cliffhanger}",
        key_points=plan.beats,
        target_seconds=50,
        chapters=[],
        thumbnail_text="",
        thumbnail_image_prompt="",
        call_to_action=ch.cta or "Follow so you don't miss tomorrow's chapter!",
    )
    return content, n


def story_brief(series: StorySeries, chapter: int) -> str:
    """What the writer needs to stay consistent: cast with looks, and the story so far."""
    return (
        f"\n\nThis is chapter {chapter} of the serial “{series.title}”. Premise: {series.premise}\n"
        f"Characters (keep them exactly like this):\n{cast(series)}\n"
        f"Story so far:\n{series.story_so_far or '(first chapter)'}\n"
        "Narrate it as a warm, lively storyteller: vivid but simple words, a little dialogue in quotes, "
        "and finish on the cliffhanger with a line inviting viewers to tomorrow's chapter."
    )


PRONOUN = re.compile(r"\b(she|her|hers|he|him|his|they|them|their)\b")


def image_prompts(series: StorySeries, scenes: list[str]) -> list[str]:
    """All illustrations of a chapter. A scene that only says "she" / "he" / "they" keeps the characters of
    the scene before it — otherwise the image model invents a stranger (a "her" became a little girl)."""
    out, last = [], []
    for scene in scenes:
        named = [c for c in series.characters if _named(c["name"], scene.lower())]
        if named:
            last = named
        elif PRONOUN.search(scene.lower()):
            named = last
        out.append(image_prompt(series, scene, named))
    return out


def image_prompt(series: StorySeries, scene: str, cast_in_scene: list[dict] | None = None) -> str:
    """One illustration: the series' art style + the look of every character in the scene."""
    low = scene.lower()
    if cast_in_scene is None:
        cast_in_scene = [c for c in series.characters if _named(c["name"], low)]
    looks = [f"{c['name']}: {c['look']}" for c in cast_in_scene]
    return (
        f"{series.art_style}. Scene: {scene}."
        + (f" Characters: {'; '.join(looks)}." if looks else "")
        + IMAGE_RULES
    )


def _named(name: str, text: str) -> bool:
    """Is this character in the scene? Matched on the distinctive words of the name ("Chronomancer",
    not "The"), whole words only."""
    words = [
        w
        for w in re.findall(r"[\w']+", name.lower())
        if len(w) > 3 and w not in {"the", "grand", "little", "old"}
    ]
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words or [name.lower()])


def record_chapter(s: Settings, series_id: int, chapter: int, summary: str, cliffhanger: str) -> None:
    with db.session(s.db_path) as ses:
        series = ses.get(StorySeries, series_id)
        if series is None or series.chapters_done >= chapter:
            return  # already recorded (e.g. the chapter was rewritten)
        series.chapters_done = chapter
        series.story_so_far = (series.story_so_far + f"\nCh{chapter}: {summary}").strip()[-3000:]
        series.last_cliffhanger = cliffhanger
        ses.add(series)
