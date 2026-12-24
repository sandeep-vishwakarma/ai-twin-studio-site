from src.planner.schema import Segment, VideoScript

WORDS = [
    "open",
    "source",
    "models",
    "now",
    "run",
    "on",
    "a",
    "laptop",
    "so",
    "you",
    "can",
    "test",
    "ideas",
    "privately",
    "without",
    "paying",
    "for",
    "every",
    "single",
    "request",
    "you",
    "make",
]


def narration(n: int = 15, offset: int = 0) -> str:
    return " ".join(WORDS[(offset + k) % len(WORDS)] for k in range(n)) + "."


def make_script(n_segments: int = 6, words: int = 15) -> VideoScript:
    segs = []
    for i in range(n_segments):
        kind = "avatar" if i % 2 == 0 else "b_roll"
        segs.append(
            Segment(
                kind=kind,
                narration=narration(words, i),
                visual_prompt="a glowing laptop on a desk at night, cinematic, 9:16"
                if kind == "b_roll"
                else "",
                motion_prompt="slow push-in, screen light flickers" if kind == "b_roll" else "",
            )
        )
    return VideoScript(
        title="Run AI models on your laptop",
        description="How and why.",
        hashtags=["ai", "tech"],
        segments=segs,
    )


def make_plan(fmt: str = "short", chapters: int = 0):
    from src.planner.schema import ContentPlan

    return ContentPlan(
        working_title="Run AI models on your laptop",
        hook="Your laptop can run AI with no internet.",
        angle="Local models are private and free to try.",
        key_points=["what local models are", "how to install one", "when to use them"],
        target_seconds={"short": 45, "long": 600, "community": 0}[fmt],
        chapters=[f"Chapter {i}" for i in range(1, chapters + 1)],
        thumbnail_text="AI WITHOUT INTERNET" if fmt == "long" else "",
        thumbnail_image_prompt="a laptop glowing in a dark room" if fmt == "long" else "",
        call_to_action="Follow for more practical AI tips.",
    )


def make_narration(n_sentences: int = 8, words: int = 13, persona: str = ""):
    from src.planner.schema import Narration

    sents = [narration(words, i).rstrip(".") + "." for i in range(n_sentences)]
    if persona:
        sents[1] = f"{persona} {sents[1]}"
    return Narration(
        title="Run AI models on your laptop",
        description="How and why.",
        hashtags=["ai", "tech"],
        sentences=sents,
    )
