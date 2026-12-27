from types import SimpleNamespace

import pytest

from src import channels
from src.agents.uploader import is_synthetic
from src.audio.align import wer


def test_voice_ref_per_channel_needs_own_mode_and_a_sample(settings):
    settings.twin_path.mkdir(parents=True, exist_ok=True)
    en = channels.get(settings, "main-en")
    assert en.voice_mode == "ai" and channels.voice_ref(settings, en) is None  # AI voice by default
    channels.update(settings, "main-en", {"voice_mode": "own"})
    channels.update(settings, "aiguru-hi", {"voice_mode": "own"})
    assert channels.voice_ref(settings, channels.get(settings, "main-en")) is None  # no recording yet
    (settings.twin_path / "voice_ref.wav").write_bytes(b"x")
    (settings.twin_path / "voice_ref_hi.wav").write_bytes(b"x")
    assert channels.voice_ref(settings, channels.get(settings, "main-en")).name == "voice_ref.wav"
    assert channels.voice_ref(settings, channels.get(settings, "aiguru-hi")).name == "voice_ref_hi.wav"
    # a channel's own delivery clip wins over the main sample for its language
    own_clip = settings.twin_path / "voice_ref_cyber.wav"
    own_clip.write_bytes(b"x")
    channels.update(settings, "aiguru-hi", {"voice_ref": str(own_clip)})
    assert channels.voice_ref(settings, channels.get(settings, "aiguru-hi")) == own_clip


def test_changing_language_needs_a_voice_sample_and_sets_old_ideas_aside(settings):
    from src import db

    settings.twin_path.mkdir(parents=True, exist_ok=True)
    channels.update(settings, "main-en", {"voice_mode": "own"})
    with db.session(settings.db_path) as ses:
        db.add_topic(ses, "An English idea", settings.niche, language="en", channel="main-en")
    with pytest.raises(ValueError, match="record a sample"):
        channels.update(settings, "main-en", {"language": "hi"})
    (settings.twin_path / "voice_ref_hi.wav").write_bytes(b"x")
    msg = channels.update(settings, "main-en", {"language": "hi"})
    assert "1 unused en idea(s) set aside" in msg and channels.get(settings, "main-en").language == "hi"
    with pytest.raises(ValueError):
        channels.update(settings, "main-en", {"language": "fr"})


def test_new_channels_are_hindi_and_priority_order_is_kept(settings):
    from src import db

    channels.all_channels(settings)
    with db.session(settings.db_path) as ses:
        ses.add(db.Channel(slug="cyber-kavach", name="Cyber Kavach", niche="cyber safety"))
    assert channels.get(settings, "cyber-kavach").language == "hi"
    channels.update(settings, "aiguru-hi", {"enabled": "true"})
    channels.reorder(settings, ["cyber-kavach", "aiguru-hi", "main-en"])
    assert [c.slug for c in channels.active(settings)] == ["cyber-kavach", "aiguru-hi", "main-en"]
    channels.update(settings, "cyber-kavach", {"paused_reason": "testing"})
    assert "cyber-kavach" not in [c.slug for c in channels.active(settings)]


def test_only_own_voice_uploads_skip_the_synthetic_declaration():
    assert not is_synthetic(SimpleNamespace(artifacts={"voice_source": "own"}))
    assert is_synthetic(SimpleNamespace(artifacts={"voice_source": "ai"}))
    assert is_synthetic(SimpleNamespace(artifacts={"voice_source": "twin"}))
    assert is_synthetic(SimpleNamespace(artifacts={}))  # older videos: unknown → declared


def test_wer_ignores_contractions_and_joined_names():
    assert wer("I'm here, I'll open ChatGPT.", "I am here, I will open chat GPT.") == 0
    assert wer("the cat sat", "the dog sat") > 0.3


def test_upload_in_own_voice_is_not_declared_synthetic(make_ctx, settings, tmp_path):
    from src import db
    from src.agents.uploader import UploaderAgent
    from src.db import VideoStatus
    from tests.factories import make_plan, make_script

    final = tmp_path / "f.mp4"
    final.write_bytes(b"x")
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
        db.set_video_status(
            ses,
            vid,
            VideoStatus.approved,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final), "voice_source": "own"},
        )
    ctx = make_ctx()
    UploaderAgent(ctx).run()
    assert ctx.overrides["youtube_publisher"].uploads[0]["synthetic"] is False


def test_intro_goes_right_after_the_hook_once():
    from src.agents.post_maker import add_intro

    seg = {
        "kind": "b_roll",
        "narration": "Hook line.",
        "visual_prompt": "v",
        "motion_prompt": "m",
        "stock_query": "q",
    }
    short = {"segments": [seg, {**seg, "narration": "Point one."}]}
    out = add_intro(short, "short", "Hey everyone, I'm Sandeep.")
    assert [s["narration"] for s in out["segments"]] == [
        "Hook line.",
        "Hey everyone, I'm Sandeep.",
        "Point one.",
    ]
    assert out["segments"][1]["stock_query"] == "q" and len(short["segments"]) == 2  # original untouched
    assert add_intro(out, "short", "Hey everyone, I'm Sandeep.") is None  # never twice
    long = {"chapters": [{"title": "a", "segments": [seg]}, {"title": "b", "segments": [seg]}]}
    out = add_intro(long, "long", "नमस्ते दोस्तों, मेरा नाम संदीप है।")
    assert len(out["chapters"][0]["segments"]) == 2 and len(out["chapters"][1]["segments"]) == 1


def test_voicing_in_own_voice_adds_the_intro(make_ctx, settings):
    from src import db
    from src.agents.post_maker import PostMakerAgent
    from src.db import VideoStatus
    from tests.factories import make_plan, make_script

    settings.twin_path.mkdir(parents=True, exist_ok=True)
    (settings.twin_path / "voice_ref.wav").write_bytes(b"x")
    settings.presenter_mode = "faceless"
    channels.update(
        settings,
        "main-en",
        {"voice_mode": "own", "presenter_name": "Sandeep", "intro": "Hey everyone, I'm {name}."},
    )
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
        db.set_video_status(ses, vid, VideoStatus.verified, script=make_script().model_dump())
        v = ses.get(db.Video, vid)
    from tests.fakes import FakeASR, FakeTTS

    tts = FakeTTS()
    PostMakerAgent(make_ctx(tts=tts, asr=FakeASR(tts))).voice(v)
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.script["segments"][1]["narration"] == "Hey everyone, I'm Sandeep."
        assert v.artifacts["voice_source"] == "own"
