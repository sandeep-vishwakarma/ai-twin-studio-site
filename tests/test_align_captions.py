import pysubs2
import pytest

from src.audio.align import Word, align_words, normalise, wer
from src.audio.captions import build_captions, chunk_words


def test_normalise_and_wer():
    assert normalise("Hello, World! It's   AI.") == "hello world it is ai"
    assert wer("Hello world", "hello, world") == 0
    assert wer("one two three four", "one two four") == pytest.approx(0.25)
    assert wer("", "") == 0


def test_align_keeps_script_spelling_with_whisper_timing():
    heard = [Word("use", 0.0, 0.3), Word("chat", 0.3, 0.6), Word("gpt", 0.6, 0.9), Word("today", 1.0, 1.4)]
    out = align_words("Use ChatGPT today!", heard)
    assert [w.text for w in out] == ["Use", "ChatGPT", "today!"]
    assert (out[0].start, out[0].end) == (0.0, 0.3)
    assert (out[1].start, out[1].end) == (0.3, 0.9)  # replaced span covers both heard words
    assert (out[2].start, out[2].end) == (1.0, 1.4)


def test_align_fills_missed_words_into_gap():
    heard = [Word("hello", 0.0, 0.5), Word("friends", 1.5, 2.0)]
    out = align_words("hello dear friends", heard)
    assert out[1].text == "dear" and 0.5 <= out[1].start < out[1].end <= 1.5


def test_chunks_break_on_punctuation_and_size():
    words = [
        Word(t, i * 0.3, i * 0.3 + 0.25)
        for i, t in enumerate(["one", "two.", "three", "four", "five", "six"])
    ]
    assert [[w.text for w in c] for c in chunk_words(words)] == [
        ["one", "two."],
        ["three", "four", "five"],
        ["six"],
    ]


def test_captions_highlight_each_word(tmp_path):
    words = [Word("hi", 0.0, 0.4), Word("there", 0.4, 0.9)]
    subs = build_captions(words)
    assert len(subs) == 2
    assert subs[0].text.startswith(r"{\c&H00D7FF&}hi") and subs[1].text.endswith(r"there{\r}")
    out = tmp_path / "c.ass"
    subs.save(str(out))
    assert pysubs2.load(str(out)).info["PlayResY"] == "1920"


def test_hinglish_wer_accepts_latin_loanwords_but_counts_real_errors():
    script = "फ़ोटोज़ के लिए गूगल ड्राइव या अन्य क्लाउड सर्विसेज भी बहतर हैं, उनमें बैकअप ले लो।"
    heard = "फोटोज के लिए Google Drive या अन्य Cloud Services भी बहतर हैं. उनमें Backup ले लो."
    assert wer(script, heard, "hi") == 0  # same speech, different scripts (live case: was 31%)
    assert wer("डर मत करो", "दर मत करो", "hi") == pytest.approx(1 / 3)  # a real mishearing still counts
    assert wer(script, heard) > 0.2  # the English comparison is unchanged


def test_normalise_keeps_devanagari_vowel_signs():
    assert normalise("करो।") == "करो" and normalise("कर") != normalise("करो")


def test_captions_break_on_hindi_full_stop():
    words = [Word(t, i * 0.3, i * 0.3 + 0.25) for i, t in enumerate(["है", "देखो।", "फ़िर", "क्लिक"])]
    assert [[w.text for w in c] for c in chunk_words(words)] == [["है", "देखो।"], ["फ़िर", "क्लिक"]]
