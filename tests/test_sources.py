"""On-screen sources: official-page screenshots and our own article cards (growth plan, 30 Dec)."""

from src import desks, research
from src.planner.schema import Scene
from src.render.slides import page

FACTS = [
    {"fact": "Tata sold 2,400 Nexon EVs in November", "site": "autocarindia.com",
     "url": "https://www.autocarindia.com/x", "kind": "news"},
    {"fact": "The PM-Kisan scheme pays ₹6,000 a year to farmers", "site": "pib.gov.in",
     "url": "https://pib.gov.in/PressRelease.aspx?id=1", "kind": "news"},
]  # fmt: skip
THEME = {"accent": "#E53935", "bg": ("#0b1020", "#1b2540"), "tag": "Yojana Mitra", "lang": "hi",
         "date": "30 दिसंबर 2026"}  # fmt: skip


def test_only_government_and_free_licence_pages_are_shot():
    assert desks.official("https://pib.gov.in/PressRelease.aspx?id=1")
    assert desks.official("https://pmkisan.gov.in/")
    assert desks.official("https://en.wikipedia.org/wiki/Tata_Nexon")
    assert desks.official("https://www.rbi.org.in/x")
    assert not desks.official("https://timesofindia.indiatimes.com/x")
    assert not desks.official("https://www.ndtv.com/x")
    assert not desks.official("https://gov.in.fake-news.com/x")
    assert desks.source_label("https://en.wikipedia.org/wiki/X", "en.wikipedia.org").endswith(
        "(CC BY-SA 4.0)"
    )


def test_a_line_is_matched_to_the_fact_whose_number_it_says():
    assert research.backing_fact("किसानों को हर साल ₹6,000 मिलते हैं", FACTS)["site"] == "pib.gov.in"
    assert research.backing_fact("इसके 3 फायदे हैं और 2026 में शुरू", FACTS) is None  # counts / years
    assert research.fact_needles(FACTS[1])[:2] == ["6,000", "6000"]  # numbers first, then names


def test_source_spots_prefer_official_pages_and_skip_the_hook_and_the_end():
    lines = ["किसानों को हर साल ₹6,000 मिलते हैं", "नवंबर में 2,400 नेक्सॉन ईवी बिकीं", "बीच की बात",
             "बीच की बात", "किसानों को हर साल ₹6,000 मिलते हैं", "सब्सक्राइब करें"]  # fmt: skip
    clips = [Scene() for _ in lines]
    spots = desks.source_spots(lines, clips, FACTS, 2)
    assert [i for i, _ in spots] == [4, 1]  # official first; never line 0 or the last line
    assert desks.source_spots(lines, clips, FACTS, 1) == [(4, FACTS[1])]
    slides = [Scene(kind="bullets") if i in (2, 3) else Scene() for i in range(len(lines))]
    assert 4 not in [i for i, _ in desks.source_spots(lines, slides, FACTS, 2)]  # no 3 cards in a row


def test_cards_keep_their_source_but_never_a_url_unless_they_show_the_page():
    line = "किसानों को हर साल ₹6,000 मिलते हैं"
    card = Scene(kind="article", heading="किसानों को ₹6,000 हर साल", items=["हर साल पैसे मिलते हैं"],
                 label="pib.gov.in", source_url="https://pib.gov.in/x")  # fmt: skip
    kept = desks.tidy(card, line)
    assert kept.kind == "article" and kept.label == "pib.gov.in" and kept.source_url == ""
    shot = desks.tidy(card.model_copy(update={"kind": "page"}), line)
    assert shot.kind == "page" and shot.source_url == "https://pib.gov.in/x"
    invented = desks.tidy(card.model_copy(update={"heading": "किसानों को ₹9,000 हर साल"}), line)
    assert invented.kind == "clip"  # a number the line doesn't say: no card, footage instead


def test_article_card_names_the_source_and_the_page_frame_embeds_the_screenshot(tmp_path):
    art = {"kind": "article", "heading": "किसानों को ₹6,000", "items": ["हर साल"], "label": "pib.gov.in"}
    html = page(art, (1080, 1920), THEME, 1)
    assert "जानकारी: pib.gov.in" in html and "Yojana Mitra डेस्क" in html and "30 दिसंबर 2026" in html
    png = tmp_path / "p.png"
    png.write_bytes(b"\x89PNG fake")
    shot = {"kind": "page", "heading": "किसानों को ₹6,000", "label": "pib.gov.in",
            "source_url": "https://pib.gov.in/x", "shot": str(png)}  # fmt: skip
    html = page(shot, (1080, 1920), THEME, 1)
    assert "data:image/png;base64," in html and "स्रोत: pib.gov.in" in html and "pib.gov.in</span>" in html
