"""Chapter-wise storyline for long videos: chapter marks, map + recap slides, Hindi chapter names."""

from types import SimpleNamespace

import pysubs2

from src.agents.post_maker import PostMakerAgent, Storyline
from src.render import storyline as sl
from src.render.slides import page, units
from tests.fakes import FakeLLM

TIMELINE = {"segments": [{"start": t} for t in (0, 5, 11, 20, 26, 33, 40, 48)], "duration": 55}


def test_chapter_starts_follow_the_lines_of_each_chapter():
    assert sl.chapter_starts(TIMELINE, [3, 2, 3]) == [0.0, 20.0, 33.0]


def test_map_goes_after_the_intro_and_recap_before_the_end_card():
    durations = [5, 6, 9, 6, 7, 7, 8, 7]
    assert sl.agenda_index(durations, first_chapter=3, intro_index=0) == 1
    assert sl.agenda_index(durations, first_chapter=3, intro_index=1) == 2
    assert sl.agenda_index([5, 2, 3], first_chapter=3, intro_index=None) is None  # lines too short
    assert sl.recap_index(durations, [3, 2, 3], last_is_recap=True) == 5  # the recap chapter's first line
    assert sl.recap_index(durations, [3, 2, 3], last_is_recap=False) == 6  # never the last line


def test_recap_keeps_at_most_six_points_spread_over_the_video():
    recaps = [f"r{i}" for i in range(10)]
    got = sl.recap_items(recaps, skip_last=True)
    assert len(got) == sl.MAX_RECAP and got[0] == "r0" and got[-1] == "r8"


def test_chapter_cards_and_corner_label():
    subs = pysubs2.SSAFile()
    marks = [(0.0, "शुरुआत"), (20.0, "कानूनी ढाँचा"), (33.0, "सीख")]
    sl.add_chapter_marks(subs, (1920, 1080), marks, 55.0, "Arial", "#22c55e", "hi")
    cards = [e for e in subs if e.style == "ChapterCard"]
    tags = [e for e in subs if e.style == "ChapterTag"]
    assert [c.start for c in cards] == [20000, 33000]  # chapter 1 is introduced by the map instead
    assert "अध्याय 2 / 3" in cards[0].text and "कानूनी ढाँचा" in cards[0].text and "●●○" in cards[0].text
    assert tags[0].start == 3000 and tags[0].end == 20000 and "1/3" in tags[0].text
    assert tags[-1].end == round((55.0 - sl.END_CARD_S) * 1000)  # clear of the end card


def test_map_slide_lists_every_chapter_in_two_columns():
    scene = {"kind": "agenda", "heading": "इस वीडियो में", "items": [f"भाग {i}" for i in range(7)]}
    html = page(scene, (1920, 1080), {"accent": "#22c55e", "bg": ["#000000", "#111111"]}, 1)
    assert 'class="list two"' in html and html.count('class="u num"') == 7
    assert units(scene) == scene["items"]  # revealed one by one


def _video():
    seg = lambda t: {"kind": "b_roll", "narration": t, "visual_prompt": "v", "motion_prompt": ""}  # noqa: E731
    chapters = [
        {"title": f"Part {i}", "segments": [seg(f"line {i} a"), seg(f"line {i} b")]} for i in range(3)
    ]
    return SimpleNamespace(id=1, language="hi", artifacts={}, script={
        "title": "t", "description": "d", "hashtags": [], "chapters": chapters})  # fmt: skip


def test_chapter_names_are_made_in_hindi_and_checked(make_ctx):
    english = Storyline.model_validate({"chapters": [{"label": "Start", "recap": "Something"}] * 3})
    hindi = Storyline.model_validate({"chapters": [{"label": "शुरुआत", "recap": "पहली बात"}] * 3})
    llm = FakeLLM(Storyline=[english, hindi])
    story = PostMakerAgent(make_ctx(llm=llm))._storyline(_video())
    assert story["labels"] == ["शुरुआत"] * 3 and story["recaps"] == ["पहली बात"] * 3
    assert "Devanagari" in llm.calls[1][1][-1]["content"]  # the first answer was sent back to be fixed
    assert llm.unloaded  # memory freed before the footage is fetched


def test_english_titles_stay_when_names_cannot_be_made(make_ctx):
    story = PostMakerAgent(make_ctx(llm=FakeLLM()))._storyline(_video())
    assert story["labels"] == ["Part 0", "Part 1", "Part 2"] and story["recaps"] == []


def test_a_short_recap_line_is_followed_by_the_full_list(make_ctx):
    from src.render import slides

    scene = {"kind": "recap", "heading": "आज की बात", "items": ["a", "b", "c"], "all": True}
    html = page(scene, (1920, 1080), {"accent": "#22c55e", "bg": ["#000000", "#111111"]}, 10_000)
    assert ">=10000)" in html  # every item is shown at once (none waits to be revealed)
    agent = PostMakerAgent(make_ctx())
    video = _video()
    video.script["chapters"][-1]["segments"].append(dict(video.script["chapters"][-1]["segments"][0]))
    segs = [({"index": i + 1}, d) for i, d in enumerate([5, 6, 6, 6, 6, 6, 6])]
    story = {"labels": ["क", "ख", "ग"], "recaps": ["एक", "दो", "तीन"], "language": "hi"}
    ch = SimpleNamespace(show_name_bug=False)
    out = agent._story_slides(video, ch, {}, segs, story)
    kinds = [(s.get("scene") or {}).get("kind") for s, _ in out]
    assert kinds[1] == "agenda" and kinds[4:6] == ["recap", "recap"] and out[5][0]["scene"]["all"]
    assert slides.units(out[4][0]["scene"]) == ["एक", "दो", "तीन"]


def test_code_is_never_read_aloud():
    from src.planner.guardrails import check_text

    line = 'हेडर में लिखें x-goog-api-key: आपका Gemini कुंजी, और बॉडी में "contents":"role" डालें।'
    assert any("reads code aloud" in p for p in check_text(line))
    for bad in ("खोलें https://aistudio.google.com", "फ़ंक्शन get_reply() चलाएँ", "{ text } भेजें"):
        assert check_text(bad), bad
    assert not check_text("अपनी Gemini API key को request के header में डालें, फिर सवाल भेजें।")
    assert not check_text("ई-मेल और वन-टाइम पासवर्ड किसी से साझा न करें।")
