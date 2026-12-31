import pytest

from src import desks
from src.audio.align import Word
from src.db import Channel
from src.planner.schema import Scene
from src.render import slides


def ch(slug, **kw):
    return Channel(slug=slug, name=slug, **kw)


def test_desk_per_channel_and_override():
    assert desks.desk_for(ch("auto_junction")).key == "auto_specs"
    assert desks.desk_for(ch("cyber_kavach")).key == "cyber_alert"
    assert desks.desk_for(ch("something-new")).key == "general"
    assert desks.desk_for(ch("auto_junction", desk="finance")).key == "finance"
    assert desks.desk_for(ch("main-en", content_type="story")) is None


def test_slide_numbers_must_be_said_in_the_line():
    line = "Nexon EV की कीमत ₹12.49 लाख है और रेंज 489 km है"
    sc = Scene(kind="stat", heading="Nexon EV", value="₹16.99 लाख", label="कीमत")  # invented price
    assert desks.tidy(sc, line).kind == "clip"
    ok = Scene(kind="stat", heading="Nexon EV", value="₹12.49 लाख", label="कीमत")
    assert desks.tidy(ok, line).kind == "stat"
    table = Scene(
        kind="compare",
        heading="Spec",
        columns=["", "Nexon"],
        rows=[["Range", "489 km"], ["Price", "₹12.49 लाख"], ["Battery", "45 kWh"]],
    )
    assert desks.tidy(table, line).rows == [["Range", "489 km"], ["Price", "₹12.49 लाख"]]  # 45 not said
    assert desks.tidy(table.model_copy(update={"rows": table.rows[2:]}), line).kind == "clip"


def test_plan_scenes_rules():
    desk = desks.DESKS["auto_specs"]
    lines = [f"line {i} with points" for i in range(8)]
    bullets = Scene(kind="bullets", heading="Key points", items=["one point", "two points"])
    out = desks.plan_scenes(lines, [bullets] * 8, desk)
    kinds = [s.kind for s in out]
    assert kinds[0] == "clip"  # the hook line is footage
    assert all(
        not (a != "clip" and b != "clip" and c != "clip")
        for a, b, c in zip(kinds, kinds[1:], kinds[2:], strict=False)
    )
    assert sum(k != "clip" for k in kinds) <= int(8 * desk.slide_share)
    alert = Scene(kind="alert", heading="Scam", items=["a sign", "another sign"])
    assert desks.plan_scenes(["x", "y"], [alert, alert], desk)[1].kind == "clip"  # not an auto desk kind
    assert desks.plan_scenes(["x"], [alert], None) == [None]


def test_reveal_times_follow_the_words():
    words = [Word("Nexon", 10.2, 10.5), Word("कीमत", 11.5, 11.8), Word("रेंज", 13.0, 13.3)]
    t = slides.reveal_times(["header row", "कीमत ₹12", "रेंज 489"], 10.0, 6.0, words)
    assert t[0] == 0.0 and t[1] == pytest.approx(1.5) and t[2] == pytest.approx(3.0)
    even = slides.reveal_times(["a", "b", "c"], 0.0, 6.0, [])
    assert even == sorted(even) and even[-1] <= 5.3


def test_slide_page_escapes_and_hides_unrevealed():
    sc = {"kind": "bullets", "heading": "<b>x</b>", "items": ["one", "two"]}
    html = slides.page(sc, (1080, 1920), {"accent": "#22d3ee", "bg": ("#000", "#111")}, 1)
    assert "&lt;b&gt;" in html and "e.dataset.u>=1" in html


@pytest.mark.skipif(not any(slides.Path(p).exists() for p in slides.CHROME_PATHS if p), reason="no Chrome")
def test_slide_clip_renders(tmp_path):
    from src.media import probe

    sc = {"kind": "steps", "heading": "बैटरी बचाएँ", "items": ["Settings खोलें", "Battery Saver ऑन"]}
    out = slides.slide_clip(
        sc, 2.0, (540, 960), {"accent": "#fff", "bg": ("#000", "#111")}, [], 0.0, tmp_path / "s.mp4"
    )
    meta = probe(out)
    assert (meta.width, meta.height) == (540, 960)


def test_invented_numbers_get_one_repair_then_fall_back_to_footage():
    desk = desks.DESKS["auto_specs"]
    lines = ["hook line", "QC1 में 1.5 kWh बैटरी और 80 km रेंज है", "बाकी बातें"]
    invented = Scene(kind="stat", heading="QC1 रेंज", value="120 km", label="रेंज")
    asked = []

    def repair(scene, said):
        asked.append(desks.said_numbers(said))
        return Scene(kind="stat", heading="QC1 रेंज", value="80 km", label="एक चार्ज में")

    out = desks.plan_scenes(lines, [None, invented, None], desk, repair)
    assert out[1].kind == "stat" and out[1].value == "80 km"
    assert any("80 km" in n for n in asked[0])
    still_wrong = desks.plan_scenes(lines, [None, invented, None], desk, lambda s, t: invented)
    assert still_wrong[1].kind == "clip"


def test_units_and_scale_must_match_what_is_said():
    line = "इसकी कीमत ₹1.2 लाख है और 12% ज़्यादा रेंज मिलती है"
    assert (
        desks.tidy(Scene(kind="stat", heading="कीमत", value="₹1.2 करोड़", label="कीमत"), line).kind == "clip"
    )
    assert desks.tidy(Scene(kind="stat", heading="कीमत", value="₹1.2 लाख", label="कीमत"), line).kind == "stat"
    assert desks.tidy(Scene(kind="stat", heading="रेंज", value="12 km", label="रेंज"), line).kind == "clip"


def test_long_text_is_dropped_not_cut_and_labels_are_checked():
    line = "Nexon EV की कीमत ₹12.49 लाख है"
    long_value = Scene(kind="stat", heading="कीमत", value="₹12.49 लाख ex showroom दिल्ली में", label="कीमत")
    assert desks.tidy(long_value, line).kind == "clip"  # never shown as a bare "₹12.49"
    invented_label = Scene(kind="stat", heading="Nexon", value="₹12.49 लाख", label="2025 की कीमत")
    assert desks.tidy(invented_label, line).label == ""


def test_slide_text_goes_through_the_safety_rules(monkeypatch):
    monkeypatch.setattr(desks, "check_text", lambda t: ["blocked"] if "guaranteed" in t else [])
    line = "SIP से guaranteed रिटर्न नहीं मिलता, जोखिम समझिए"
    bad = Scene(kind="bullets", heading="SIP", items=["guaranteed रिटर्न", "SIP जोखिम"])
    assert desks.tidy(bad, line).kind == "clip"
    assert "guaranteed" in desks.scene_text(bad)


def test_never_a_slide_on_the_last_line():
    desk = desks.DESKS["auto_specs"]
    lines = ["hook", "QC1 की 80 km रेंज और 1.5 kWh बैटरी", "बाकी", "Chetak 123 km और iQube 100 km"]
    kinds = desks.choose_slides(lines, [None] * 4, desk)
    assert kinds[0] is None and kinds[-1] is None and kinds[1] is not None


def test_reworded_line_loses_its_slide():
    from src.agents.post_maker import apply_rewrites

    stat = {"kind": "stat", "value": "₹1.2 लाख", "label": "कीमत"}
    script = {
        "segments": [{"narration": "a", "scene": None}, {"narration": "कीमत ₹1.2 लाख है", "scene": stat}]
    }
    out = apply_rewrites(script, "short", {1: "कीमत काफी कम है"})  # the number is gone: footage instead
    assert out["segments"][1]["scene"] is None
    out = apply_rewrites(script, "short", {1: "इसकी कीमत सिर्फ ₹1.2 लाख है"})  # still says it: slide stays
    assert out["segments"][1]["scene"]["value"] == "₹1.2 लाख"


def test_content_verify_reads_slide_text():
    from src.agents.content_verify import collect_fields
    from src.db import Video

    seg = {"kind": "b_roll", "narration": "x", "visual_prompt": "v", "motion_prompt": "m", "stock_query": "q",
           "scene": {"kind": "bullets", "heading": "Scam", "items": ["one", "two"]}}  # fmt: skip
    v = Video(
        id=1,
        format="short",
        plan={},
        script={"title": "t", "description": "d", "hashtags": [], "segments": [seg]},
    )
    assert "Scam | one | two" in collect_fields(v)["segment1.slide"]


def test_chrome_failure_never_reuses_an_old_drawing(tmp_path, monkeypatch):
    out = tmp_path / "s0.png"
    out.write_bytes(b"x" * 5000)  # a drawing from an earlier run
    monkeypatch.setattr(slides, "chrome", lambda: "/usr/bin/false")
    with pytest.raises(slides.MediaError):
        slides.shoot("<html></html>", out, (100, 100))
    assert not out.exists()


def test_table_cells_must_be_said():
    line = "चेतक और iQube की तुलना में QC1 45 km रेंज और 1.5 kWh बैटरी देता है, इसमें GPS भी है"
    table = Scene(
        kind="compare",
        heading="QC1 vs Chetak",
        columns=["", "QC1", "Chetak"],
        rows=[["रेंज", "45 km", "नहीं"], ["GPS", "हाँ", "नहीं"], ["बैटरी", "1.5 kWh", "1.5 kWh"]],
    )
    out = desks.tidy(table, line)
    assert out.kind != "compare"  # guessed yes/no cells never make a table
    if out.kind != "clip":  # whatever is still shown is only what was said
        assert "नहीं" not in desks.scene_text(out) and "हाँ" not in desks.scene_text(out)


def test_table_values_stay_under_their_own_model():
    line = "Nexon EV की कीमत ₹12.49 लाख और रेंज 465 km है, जबकि Punch EV ₹9.99 लाख में 421 km देती है"
    right = Scene(kind="compare", heading="Nexon vs Punch", columns=["", "Nexon EV", "Punch EV"],
                  rows=[["कीमत", "₹12.49 लाख", "₹9.99 लाख"], ["रेंज", "465 km", "421 km"]])  # fmt: skip
    assert desks.tidy(right, line).kind == "compare"
    swapped = right.model_copy(
        update={"rows": [["कीमत", "₹9.99 लाख", "₹12.49 लाख"], ["रेंज", "421 km", "465 km"]]}
    )
    assert desks.tidy(swapped, line).kind == "clip"


def test_scale_words_can_never_be_dropped_or_changed():
    assert not desks._numbers_ok("₹6.2 लाख", "रक्षा के लिए 6.2 लाख करोड़ रुपये")
    assert not desks._numbers_ok("₹12.49", "कीमत 12.49 लाख रुपये")
    assert not desks._numbers_ok("16.99 lakhs", "कीमत 16.99 करोड़")
    assert desks._numbers_ok("₹9.99 लाख", "सिर्फ़ ₹9.99 लाख।")
    assert desks._numbers_ok("70%", "70 फ़ीसदी लोग")


def test_a_slide_survives_a_rewording_that_keeps_its_facts():
    from src.desks import slide_survives
    from src.planner.schema import Scene

    slide = Scene(kind="bullets", heading="रेंज", items=["Activa e: 102 km रेंज", "QC1 80 km रेंज"])
    assert slide_survives(slide, "Activa e: की रेंज एक सौ दो किलोमीटर है और QC1 की रेंज अस्सी किलोमीटर है।")
    assert slide_survives(slide.model_dump(), "Activa e: की रेंज 102 km है और QC1 की रेंज 80 km है।")
    assert not slide_survives(slide, "Activa e: की रेंज काफी अच्छी है और QC1 भी ठीक है।")  # numbers gone
    assert not slide_survives(Scene(kind="clip"), "anything")
    assert not slide_survives(None, "anything")


def test_a_slide_does_not_survive_a_bigger_or_rescaled_number():
    from src.desks import slide_survives
    from src.planner.schema import Scene

    def stat(value):
        return Scene(kind="stat", value=value, label="रेंज")

    assert not slide_survives(stat("₹1.2 लाख"), "बजट ₹1.2 लाख करोड़ है")
    assert not slide_survives(stat("5 सीटें"), "इसमें 15 सीटें हैं")
    assert not slide_survives(stat("12 km"), "रेंज 112 km है")
    assert not slide_survives(stat("12 km"), "रेंज एक सौ बारह किलोमीटर है")
    assert not slide_survives(stat("20"), "यह बीस हज़ार गुना है")
    assert not slide_survives(stat("6 एयरबैग"), "इसमें छह सौ एयरबैग")
    assert slide_survives(stat("6 एयरबैग"), "इसमें छह एयरबैग मिलते हैं")
    assert slide_survives(stat("102 km"), "इसकी रेंज एक सौ दो किलोमीटर है")


def test_a_compare_slide_survives_only_with_the_values_under_the_right_model():
    from src.desks import slide_survives
    from src.planner.schema import Scene

    table = Scene(
        kind="compare",
        heading="कीमत",
        columns=["", "Nexon", "Punch"],
        rows=[["कीमत", "₹12.49 लाख", "₹9.99 लाख"], ["रेंज", "325 km", "421 km"]],
    )
    right = "Nexon की कीमत ₹12.49 लाख, रेंज 325 km और Punch की कीमत ₹9.99 लाख, रेंज 421 km है"
    swapped = "Nexon की कीमत ₹12.49 लाख, रेंज 421 km और Punch की कीमत ₹9.99 लाख, रेंज 325 km है"
    assert slide_survives(table, right)
    assert not slide_survives(table, swapped)


def test_a_compare_table_needs_every_compared_thing_named_in_the_line():
    from src.desks import tidy
    from src.planner.schema import Scene

    table = Scene(
        kind="compare",
        heading="लिक्विडिटी क्रंच क्या है?",
        columns=["", "बैंकों की स्थिति", "RBI की निगरानी"],
        rows=[
            ["पैसे का स्थान", "लोन पर दिए जाते हैं", "लगातार नज़र रखता है"],
            ["सुरक्षा", "तिजोरी में नहीं", "रिजर्व पर नज़र"],
        ],
    )
    line = "देखो, बैंक सारा कैश तिजोरी में भरकर नहीं रखते, बल्कि उसे दूसरों को लोन पर देते हैं।"
    assert tidy(table, line).kind != "compare"


def test_slides_drawn_at_the_same_time_never_share_a_chrome_profile(tmp_path, monkeypatch):
    """Live case: two slides drawn in parallel shared slides/.chrome and the second Chrome exited."""
    from src.render import slides

    used = []

    def fake_shoot(html, out, size, profile=None):
        used.append((out.parent, profile))
        out.write_bytes(b"x" * 2000)
        return out

    monkeypatch.setattr(slides, "shoot", fake_shoot)
    a, b = tmp_path / "s1_states", tmp_path / "s2_states"
    for w in (a, b):
        w.mkdir()
        slides._shoot_all(["<p>1</p>", "<p>2</p>"], w, (1080, 1920))
    assert all(profile.parent == work for work, profile in used)  # each slide has its own profiles
    assert not {p for w, p in used if w == a} & {p for w, p in used if w == b}


def test_a_slide_state_gets_one_retry_with_a_fresh_profile(tmp_path, monkeypatch):
    from src.media import MediaError
    from src.render import slides

    calls = []

    def flaky(html, out, size, profile=None):
        calls.append(profile)
        if len(calls) == 1:
            raise MediaError("Chrome didn't draw s0.png")
        out.write_bytes(b"x" * 2000)
        return out

    monkeypatch.setattr(slides, "shoot", flaky)
    work = tmp_path / "s_states"
    work.mkdir()
    assert slides._shoot_all(["<p>1</p>"], work, (1080, 1920))[0].exists()
    assert len(calls) == 2
