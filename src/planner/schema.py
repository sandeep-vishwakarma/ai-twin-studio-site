"""Structured outputs the agents ask the local LLM for (Ollama JSON-schema mode)."""

from typing import Literal

from pydantic import BaseModel, Field

Format = Literal["short", "long", "community"]


# --- Identification agent ---------------------------------------------------------


class TopicCandidate(BaseModel):
    title: str = Field(description="Our own original working title (never copy a trending title)")
    angle: str = Field(description="One sentence: the specific, useful takeaway for our viewer")
    why_trending: str = Field(description="Which pattern in the trending list this rides on, in one sentence")
    format: Format = Field(
        description="short = one quick idea; long = needs depth/steps; community = poll/question"
    )
    niche_fit: int = Field(ge=0, le=10, description="How well it fits the channel niche, 0–10")
    source_ids: list[int] = Field(description="Numbers [n] of the trending items that inspired it")


class TopicCandidates(BaseModel):
    topics: list[TopicCandidate]


# --- Planning agent -----------------------------------------------------------------


class ContentPlan(BaseModel):
    working_title: str
    hook: str = Field(description="The first sentence the viewer hears / reads")
    angle: str
    key_points: list[str] = Field(description="3–6 concrete points the content must deliver, in order")
    target_seconds: int = Field(description="short: 30–55; long: 480–900; community: 0")
    chapters: list[str] = Field(description="long only: 6–10 chapter titles in order; empty otherwise")
    thumbnail_text: str = Field(description="long only: 2–4 punchy words for the thumbnail; empty otherwise")
    thumbnail_image_prompt: str = Field(
        description="long only: image prompt for the thumbnail background (no text, no logos, no real people)"
    )
    call_to_action: str


# --- Post Maker agent ---------------------------------------------------------------


class Narration(BaseModel):
    """What the LLM writes; code splits `sentences` into timed segments (planner.segmenter)."""

    title: str = Field(description="Platform title, max 70 characters, honest")
    description: str = Field(description="2–3 sentence description")
    hashtags: list[str] = Field(description="3–6 hashtags without the # sign")
    sentences: list[str] = Field(description="The spoken script, one sentence per item, 10–16 words each")


class ChapterNarration(BaseModel):
    sentences: list[str] = Field(
        description="The spoken text of this chapter, one sentence per item, 10–16 words each"
    )


class Shot(BaseModel):
    visual_prompt: str = Field(
        description="One striking still image: subject, setting, lighting, style. No text, logos, real people."
    )
    motion_prompt: str = Field(description="One camera move and one subject motion")


class Shots(BaseModel):
    shots: list[Shot] = Field(description="Exactly one shot per numbered narration line, in order")


class Segment(BaseModel):
    kind: Literal["avatar", "b_roll"] = Field(
        description="avatar = the presenter on camera; b_roll = animated visuals with voice-over"
    )
    narration: str = Field(description="Exactly what is spoken during this segment, 12–20 words")
    visual_prompt: str = Field(
        description="b_roll only: a detailed still-image prompt for the keyframe (subject, setting, "
        "lighting, style, composition, no text or logos). Empty string for avatar."
    )
    motion_prompt: str = Field(
        description="b_roll only: how the keyframe should move (camera move + subject motion). "
        "Empty string for avatar."
    )


class VideoScript(BaseModel):
    """A short, or a long video flattened into one segment list for voicing."""

    title: str = Field(description="Platform title, max 70 characters, no clickbait lies")
    description: str = Field(description="2–3 sentence description")
    hashtags: list[str] = Field(description="3–6 hashtags without the # sign")
    segments: list[Segment]


class Chapter(BaseModel):
    title: str
    segments: list[Segment]


class LongScript(BaseModel):
    title: str
    description: str
    hashtags: list[str]
    chapters: list[Chapter]

    def flatten(self) -> VideoScript:
        return VideoScript(
            title=self.title,
            description=self.description,
            hashtags=self.hashtags,
            segments=[seg for ch in self.chapters for seg in ch.segments],
        )


class CommunityPost(BaseModel):
    text: str = Field(description="The post, 40–120 words, conversational, ends with a question")
    poll_question: str = Field(description="Optional poll question; empty string for none")
    poll_options: list[str] = Field(description="2–4 short poll options; empty list for none")
