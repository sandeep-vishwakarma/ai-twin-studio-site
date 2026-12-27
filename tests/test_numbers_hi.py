from src.agents.post_maker import spoken_numbers
from src.audio.align import wer
from src.planner.numbers_hi import spoken_hindi, words


def test_words():
    assert words(0) == "शून्य"
    assert words(99) == "निन्यानवे"
    assert words(2026) == "दो हज़ार छब्बीस"
    assert words(1_699_000) == "सोलह लाख निन्यानवे हज़ार"
    assert words(12_000_000) == "एक करोड़ बीस लाख"


def test_the_line_that_failed_voice_qa():
    line = "आईओनिक पे १६.९९ लाख में आएगा, ई-स्विफ्ट ८.९९ लाख, टिगोर इवी १०.४९ लाख।"
    assert spoken_hindi(line) == (
        "आईओनिक पे सोलह लाख निन्यानवे हज़ार में आएगा, ई-स्विफ्ट आठ लाख निन्यानवे हज़ार, टिगोर इवी दस लाख उनचास हज़ार।"
    )


def test_units_rupees_percent_and_decimals():
    assert spoken_hindi("₹500 से शुरू") == "पाँच सौ रुपये से शुरू"
    assert spoken_hindi("52 kWh बैटरी, 800V") == "बावन किलोवाट-आवर बैटरी, आठ सौ वोल्ट"
    assert spoken_hindi("ब्याज 8.25% है") == "ब्याज आठ दशमलव दो पाँच प्रतिशत है"
    assert spoken_hindi("1,50,000 तक") == "एक लाख पचास हज़ार तक"


def test_model_names_keep_their_digits():
    assert spoken_hindi("Kia EV6 और iPhone15") == "Kia EV6 और iPhone15"


def test_voice_check_accepts_digits_whisper_writes():
    said = spoken_hindi("कीमत ₹16.99 लाख है")
    assert wer(said, "कीमत 16,99,000 रुपये है", "hi") == 0


def test_script_rewritten_only_when_needed():
    script = {"segments": [{"narration": "2026 में लॉन्च"}, {"narration": "नमस्ते"}]}
    out = spoken_numbers(script, "short")
    assert out["segments"][0]["narration"] == "दो हज़ार छब्बीस में लॉन्च"
    assert script["segments"][0]["narration"] == "2026 में लॉन्च"  # input untouched
    assert spoken_numbers(out, "short") is None
