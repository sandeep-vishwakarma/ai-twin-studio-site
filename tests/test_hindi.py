"""Hindi (Hinglish, Devanagari) lane: text handling, safety rules, lanes through the agents."""

import pytest

from src import db
from src.agents.content_verify import ContentVerifyAgent
from src.agents.planning import PlanningAgent
from src.agents.uploader import UploaderAgent, build_metadata
from src.db import VideoStatus
from src.languages import LANGS
from src.planner.guardrails import check_text
from src.planner.segmenter import pack, sentences, speakable
from src.safety.policy import scan
from tests.factories import make_plan, make_script

HINDI = "क्या आप जानते हैं कि चैटजीपीटी में एक छुपी हुई सेटिंग है। इसे ऑन करते ही जवाब बेहतर हो जाते हैं।"


def test_speakable_keeps_hindi_vowel_signs_and_drops_emoji():
    assert speakable(HINDI + " 🚀🔥") == HINDI
    assert "ि" in speakable("सेटिंग") and "्" in speakable("ज़्यादा")


def test_danda_splits_sentences():
    assert len(sentences(HINDI)) == 2
    assert " ".join(pack(HINDI)).split() == HINDI.split()


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("ये ट्रिक बच्चों के लिए है", "children"),
        ("नाबालिग यूज़र्स", "children"),
        ("सट्टा ऐप से पैसे जीतें", "gambling_money_games"),
        ("गेम खेलकर पैसे कमाओ", "gambling_money_games"),
        ("क्रैक वर्ज़न फ्री में", "illegal_activity"),
        ("किसी का अकाउंट हैक करके देखें", "illegal_activity"),
        ("अश्लील वीडियो", "nudity_sexual"),
        ("आत्महत्या", "violence"),
        ("bachchon ke liye", "children"),
        ("satta app", "gambling_money_games"),
    ],
)
def test_hindi_hard_rules(text, category):
    assert any(f.category == category and f.severity == "hard" for f in scan({"t": text})), text


def test_hindi_tech_text_is_clean_and_persona_rules_apply():
    assert not [f for f in scan({"t": HINDI}) if f.severity == "hard"]
    assert check_text("नमस्ते, मैं एक डॉक्टर हूँ")
    assert check_text("इसमें गारंटीड रिटर्न है")
    assert not check_text(HINDI)


def test_planning_fills_each_language_lane(make_ctx, settings):
    settings.languages = ["en", "hi"]
    settings.shorts_per_day, settings.long_per_week, settings.community_per_week = 1, 0, 0
    settings.hi_shorts_per_day, settings.hi_long_per_week = 1, 0
    with db.session(settings.db_path) as ses:
        db.add_topic(ses, "English idea", settings.niche, format="short", score=5)
        db.add_topic(
            ses, "English idea", settings.niche, format="short", score=5, language="hi"
        )  # same title ok
    from tests.fakes import FakeLLM

    llm = FakeLLM(ContentPlan=[make_plan(), make_plan()])
    agent = PlanningAgent(make_ctx(llm=llm))
    assert agent.run().produced == 1  # rotation: one channel's batch at a time
    assert (
        "Indian viewers" in llm.calls[0][1][0]["content"]
    )  # Daily News World (aiguru-hi) is priority 1, planned first
    assert agent.run().produced == 0  # its batch is still being made
    with db.session(settings.db_path) as ses:
        for v in ses.exec(db.select(db.Video)).all():
            v.status = db.VideoStatus.rendered  # made: the next channel's turn
            ses.add(v)
        ses.commit()
    assert agent.run().produced == 1
    with db.session(settings.db_path) as ses:
        assert sorted(v.language for v in ses.exec(db.select(db.Video)).all()) == ["en", "hi"]


def test_hindi_upload_goes_to_hindi_channel_with_hindi_tags(make_ctx, settings, tmp_path):
    from tests.fakes import FakePublisher

    final = tmp_path / "f.mp4"
    final.write_bytes(b"x")
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump(), "hi").id
        db.set_video_status(
            ses,
            vid,
            VideoStatus.approved,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final)},
        )
    en_pub, hi_pub = FakePublisher(), FakePublisher()
    ctx = make_ctx()
    ctx.overrides.pop("youtube_publisher")
    ctx.overrides["youtube_publisher"] = en_pub
    ctx.overrides["youtube_publisher:aiguru-hi"] = hi_pub  # each channel has its own sign-in
    UploaderAgent(ctx).run()
    assert en_pub.uploads == [] and hi_pub.uploads[0]["language"] == "hi"
    assert hi_pub.uploads[0]["synthetic"]  # AI voice → declared
    assert LANGS["hi"].disclosure not in hi_pub.uploads[0]["description"]  # description line is opt-in


def test_verify_requires_the_lane_disclosure(make_ctx, settings):
    from src import channels

    channels.update(settings, "aiguru-hi", {"enabled": True})  # switched-off channels are not worked on
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, "short", make_plan().model_dump(), "hi")
        db.set_video_status(ses, v.id, VideoStatus.scripted, script=make_script().model_dump())
        assert LANGS["hi"].disclosure in build_metadata(ses.get(db.Video, v.id), True)[1]
        assert LANGS["hi"].disclosure not in build_metadata(ses.get(db.Video, v.id))[1]  # off by default
    ContentVerifyAgent(make_ctx()).run()
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, v.id).status == VideoStatus.verified
