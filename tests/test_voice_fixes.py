import json

from src.agents.post_maker import chapter_title, hindi_acronyms
from src.audio.voice import _cached_section, write_wav


def test_latin_acronyms_spelt_in_devanagari():
    assert hindi_acronyms("जगह SIP यानी प्लान") == "जगह एसआईपी यानी प्लान"
    assert hindi_acronyms("UPI और EMI") == "यूपीआई और ईएमआई"
    assert hindi_acronyms("NASA का मिशन") == "नासा का मिशन"
    assert hindi_acronyms("YouTube पर AI") == "YouTube पर एआई"  # mixed-case names stay


def test_dotted_devanagari_acronym_loses_dots():
    text = "की जगह एस.आई.पी. यानी सिस्टमैटिक प्लान चुनें।"
    assert hindi_acronyms(text) == "की जगह एसआईपी यानी सिस्टमैटिक प्लान चुनें।"
    assert hindi_acronyms("यह सही है। अब आगे") == "यह सही है। अब आगे"  # sentence stops untouched


def test_chapter_title_drops_template_placeholders():
    assert chapter_title("{time_stamp} - Introduction: The Power of Consistency") == (
        "Introduction: The Power of Consistency"
    )
    assert chapter_title("Chapter 2: Why SIP works (60 seconds)") == "Why SIP works"


def test_reworded_section_is_reused_on_retry(tmp_path):
    import numpy as np

    wav, meta = tmp_path / "seg_06.wav", tmp_path / "seg_06.json"
    write_wav(wav, np.zeros(2400, dtype=np.float32), 24000)
    meta.write_text(json.dumps({"narration": "new words", "source": "script line", "voice": "v",
                                "wer": 0.1, "attempts": 2, "sample_rate": 24000, "words": []}))  # fmt: skip
    assert _cached_section(meta, wav, "script line", 0.3, "v") is not None
    assert _cached_section(meta, wav, "new words", 0.3, "v") is not None
    assert _cached_section(meta, wav, "something else", 0.3, "v") is None


def test_voice_fix_unloads_the_llm_straight_away(make_ctx):
    from types import SimpleNamespace

    from src.agents.post_maker import PostMakerAgent, Rephrased
    from tests.fakes import FakeLLM

    llm = FakeLLM(Rephrased=[Rephrased(sentence="एक आसान नई लाइन जो साफ़ बोली जाए")])
    agent = PostMakerAgent(make_ctx(llm=llm))
    ch = SimpleNamespace(language="hi", slug="paisa-gyan", niche="", description="", writing_style="")
    import src.channels as channels

    orig = channels.writing_style
    channels.writing_style = lambda _ch: ""
    try:
        agent._rephrase("एक कठिन लाइन जो बार बार गलत बोली गई", 1, ch)
    finally:
        channels.writing_style = orig
    assert llm.unloaded == 1  # not left idle beside the voice models for Ollama's 10 minutes


def test_ollama_idle_time_comes_from_settings(settings):
    from src.llm import get_mac_llm

    settings.ollama_idle_minutes = 2
    llm = get_mac_llm(settings)
    assert getattr(llm, "base", llm).keep_alive == "2m"
