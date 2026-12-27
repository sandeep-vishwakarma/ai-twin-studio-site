import pytest

from src.planner.segmenter import MAX_WORDS, MERGE_MAX, MIN_WORDS, pack, sentences, speakable


def words(n, w="word"):
    return " ".join([w] * n)


def test_sentences_split_on_terminal_punctuation():
    assert sentences("One two. Three four!  Five?") == ["One two.", "Three four!", "Five?"]


@pytest.mark.parametrize(
    "text",
    [
        # typical small-model output: many short sentences
        " ".join(f"{words(5)}." for _ in range(20)),
        # one run-on sentence
        words(57) + ".",
        # run-on with commas
        ", ".join(words(9) for _ in range(6)) + ".",
        # short tail and short head
        f"Hi. {words(15)}. {words(15)}. Bye.",
        # mixed
        f"{words(3)}. {words(19)}. {words(2)}. {words(14)}. {words(11)}. {words(25)}.",
    ],
)
def test_every_chunk_fits_the_segment_window(text):
    chunks = pack(text)
    assert " ".join(chunks).split() == " ".join(text.split()).split()  # nothing lost or reordered
    for c in chunks:
        assert MIN_WORDS <= len(c.split()) <= MERGE_MAX, (len(c.split()), chunks)


def test_prefers_sentence_boundaries():
    s1, s2 = f"{words(14, 'a')}.", f"{words(14, 'b')}."
    assert pack(f"{s1} {s2}") == [s1, s2]


def test_single_short_text_stays_whole():
    assert pack("Too short.") == ["Too short."]
    assert all(len(c.split()) <= MAX_WORDS for c in pack(words(40)))


def test_halving_prefers_sentence_boundary():
    """Live bug: 'Are you tired ... studying? These' | '3 free AI tools ...' — cut mid-sentence."""
    text = (
        "Are you tired of spending endless hours on homework and studying? "
        "These three free AI tools can save you time and boost your productivity."
    )
    a, b = pack(text)
    assert a.endswith("studying?") and b.startswith("These")


def test_speakable_strips_emoji_hashtags_and_markdown():
    """Live bug: Kokoro read '💻🚀' as 'lap to proc it' and failed the voice QA."""
    assert speakable("See your PC run faster! 💻🚀") == "See your PC run faster!"
    assert speakable("Try **ChatGPT** today 👍🏽 #AItools #tech") == "Try ChatGPT today"
    assert speakable("It's 5 tools — free, 100% legal.") == "It's 5 tools — free, 100% legal."


def test_speakable_removes_list_markers_but_keeps_real_numbers():
    """Live case: '1. Birdsong is a complex mix of sounds, tones, and patterns. 2.' failed the voice check."""
    assert speakable("1. Birdsong is a complex mix of sounds, tones, and patterns. 2.") == (
        "Birdsong is a complex mix of sounds, tones, and patterns."
    )
    assert speakable("Step one. 2) Open settings.") == "Step one. Open settings."
    assert speakable("Try these 5 tools in version 2.") == "Try these 5 tools in version 2."
    assert (
        speakable("It costs 10 dollars. Then 3 more steps follow.")
        == "It costs 10 dollars. Then 3 more steps follow."
    )
