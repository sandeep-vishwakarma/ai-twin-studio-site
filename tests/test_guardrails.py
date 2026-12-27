from src.planner.guardrails import check_script
from tests.factories import make_script


def test_valid_script_passes():
    assert check_script(make_script()) == []


def test_must_open_on_avatar_and_alternate():
    s = make_script()
    s.segments[0].kind = "b_roll"
    s.segments[0].visual_prompt = s.segments[0].motion_prompt = "x"
    problems = check_script(s)
    assert any("first segment" in p for p in problems)
    assert any("must alternate" in p for p in problems)


def test_segment_length_and_total_runtime():
    assert any("keep each segment" in p for p in check_script(make_script(words=30)))
    assert any("total runtime" in p for p in check_script(make_script(n_segments=4, words=12)))


def test_b_roll_needs_prompts():
    s = make_script()
    s.segments[1].visual_prompt = ""
    assert any("no visual_prompt" in p for p in check_script(s))


def test_restricted_personas_blocked():
    for phrase in [
        "As a doctor I recommend",
        "I'm your financial advisor",
        "Breaking news tonight",
        "guaranteed returns every month",
        "I am a licensed therapist",
    ]:
        s = make_script()
        s.segments[2].narration = phrase + " " + s.segments[2].narration
        assert any("restricted persona" in p for p in check_script(s)), phrase


def test_harmless_mentions_allowed():
    s = make_script()
    s.description = "Ask your doctor before changing anything; this is not medical advice is not given."
    assert not any("restricted persona" in p for p in check_script(s))


def test_writer_checks_include_hard_safety_rules():
    from src.planner.guardrails import check_text

    problems = check_text("This trick is great for kids and families.")
    assert any("kids" in p and "children" in p for p in problems)
    assert not check_text("Learn to spot phishing emails before you click.")  # security education is fine
