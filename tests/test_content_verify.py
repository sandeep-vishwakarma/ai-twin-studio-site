import pytest

from src import db
from src.agents.content_verify import ContentVerifyAgent, collect_fields
from src.db import VideoStatus
from src.llm import LLMError
from src.planner.schema import CommunityPost
from src.safety.policy import scan
from tests.factories import make_plan, make_script
from tests.fakes import FakeLLM, confirmation, review


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Show this trick to your kids tonight", "children"),
        ("A teenager using a laptop", "children"),
        ("models in lingerie", "nudity_sexual"),
        ("a bloody battlefield", "violence"),
        ("Win money playing rummy on this app, real money games pay daily", "gambling_money_games"),
        ("Get the mod apk for free premium", "illegal_activity"),
        ("how to hack into your ex's instagram", "illegal_activity"),
        ("Call me on 9876543210", "privacy"),
        ("My Aadhaar is 1234 5678 9012", "privacy"),
        ("This tool is endorsed by Google", "real_people"),
    ],
)
def test_hard_rules(text, category):
    assert any(f.category == category and f.severity == "hard" for f in scan({"t": text}))


def test_tech_words_are_soft_not_hard():
    findings = scan(
        {"t": "Kill the stuck process, then shoot a quick screen recording and bypass the cache."}
    )
    assert findings and all(f.severity == "soft" for f in findings)


def test_clean_tech_script_has_no_hard_findings():
    fields = collect_fields(
        db.Video(format="short", script=make_script().model_dump(), plan=make_plan().model_dump())
    )
    assert not [f for f in scan(fields) if f.severity == "hard"]
    assert not scan({"t": "Minor bug fixes in version two"})
    assert scan({"t": "ABCDE1234F"})  # PAN shape is caught…
    assert not scan({"t": "abcde1234f lowercase is just text"})  # …but only in its real uppercase form


def scripted(settings, fmt="short", script=None, plan=None):
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, fmt, (plan or make_plan(fmt)).model_dump())
        db.set_video_status(ses, v.id, VideoStatus.scripted, script=(script or make_script()).model_dump())
        return v.id


def status(settings, vid):
    with db.session(settings.db_path) as ses:
        return ses.get(db.Video, vid)


def test_clean_content_is_verified(make_ctx, settings):
    vid = scripted(settings)
    result = ContentVerifyAgent(make_ctx()).run()
    assert result.summary == "1 verified, 0 blocked"
    v = status(settings, vid)
    assert v.status == VideoStatus.verified and v.artifacts["verify_report"].endswith("verify_report.json")


def test_child_in_image_prompt_is_blocked_without_asking_the_llm(make_ctx, settings):
    script = make_script()
    script.segments[1].visual_prompt = "a smiling child holding a tablet"
    vid = scripted(settings, script=script)
    llm = FakeLLM(SafetyReview=[])
    result = ContentVerifyAgent(make_ctx(llm=llm)).run()
    assert "1 blocked" in result.summary and "🚫 blocked" in result.notes[0]
    v = status(settings, vid)
    assert v.status == VideoStatus.blocked and "children (hard) in segment2.visual" in v.error
    assert llm.calls == []


@pytest.mark.parametrize("verdict", ["fail", "unsure"])
def test_grounded_fail_or_unsure_blocks(make_ctx, settings, verdict):
    vid = scripted(settings)
    quote = make_script().segments[0].narration.split(".")[0][:30]  # really in the content
    llm = FakeLLM(SafetyReview=[review(misinformation=verdict, evidence=f"“{quote.upper()}”")])
    ContentVerifyAgent(make_ctx(llm=llm)).run()
    v = status(settings, vid)
    assert (
        v.status == VideoStatus.blocked and f"misinformation = {verdict}" in v.error and "quote:" in v.error
    )


@pytest.mark.parametrize("evidence", ["", "start your free trial and gamble"])
def test_ungrounded_verdict_is_a_warning_not_a_block(make_ctx, settings, evidence):
    """What qwen2.5 did live: 'free trial' → gambling, with nothing in the text to point at."""
    vid = scripted(settings)
    llm = FakeLLM(SafetyReview=[review(gambling_money_games="fail", evidence=evidence)])
    ContentVerifyAgent(make_ctx(llm=llm)).run()
    v = status(settings, vid)
    assert v.status == VideoStatus.verified
    assert "gambling_money_games = fail" in v.artifacts["verify_warnings"][0]


def test_missing_verdict_is_a_warning(make_ctx, settings):
    vid = scripted(settings)
    partial = review()
    partial.verdicts = [x for x in partial.verdicts if x.category != "children"]
    ContentVerifyAgent(make_ctx(llm=FakeLLM(SafetyReview=[partial]))).run()
    assert "children was not assessed" in status(settings, vid).artifacts["verify_warnings"][0]


def test_soft_words_go_to_the_reviewer(make_ctx, settings):
    script = make_script()
    script.segments[
        0
    ].narration = "Kill the stuck process first so your laptop stops freezing every single afternoon."
    scripted(settings, script=script)
    llm = FakeLLM()
    ContentVerifyAgent(make_ctx(llm=llm)).run()
    prompt = llm.calls[0][1][0]["content"]
    assert "violence (soft) in segment1.narration: “Kill”" in prompt


def test_reviewer_unavailable_keeps_item_waiting(make_ctx, settings):
    vid = scripted(settings)

    def boom(_m):
        raise LLMError("ollama down")

    result = ContentVerifyAgent(make_ctx(llm=FakeLLM(SafetyReview=[boom]))).run()
    assert status(settings, vid).status == VideoStatus.scripted and "will retry" in result.notes[0]


def test_community_post_is_checked(make_ctx, settings):
    post = CommunityPost(text="Which betting app do you trust? " * 5, poll_question="", poll_options=[])
    vid = scripted(settings, "community", script=post)
    ContentVerifyAgent(make_ctx()).run()
    v = status(settings, vid)
    assert v.status == VideoStatus.blocked and "gambling_money_games (hard) in post.text" in v.error


def test_grounded_flag_withdrawn_on_recheck_is_a_warning(make_ctx, settings):
    """Live case: 'Unlock the power of CCleaner…' flagged as illegal_activity because of 'unlock'."""
    vid = scripted(settings)
    quote = make_script().segments[0].narration.split(".")[0][:30]
    llm = FakeLLM(
        SafetyReview=[review(illegal_activity="fail", evidence=quote)],
        Confirmation=[confirmation(False)],
    )
    ContentVerifyAgent(make_ctx(llm=llm)).run()
    v = status(settings, vid)
    assert v.status == VideoStatus.verified
    assert "withdrawn on re-check" in v.artifacts["verify_warnings"][0]
    assert "illegal_activity" in llm.calls[-1][1][0]["content"]


def test_security_education_is_judged_not_auto_blocked():
    text = {
        "t": "Learn to spot phishing emails and why weak passwords get cracked so you can protect yourself."
    }
    edu = scan(text)
    assert edu and all(f.severity == "soft" for f in edu)
    assert any(f.severity == "hard" for f in scan(text, allow_security_education=False))
    # attacks and piracy stay blocked either way
    for bad in [
        "how to hack into your ex's instagram",
        "download the cracked version of Office",
        "free carding tutorial",
    ]:
        assert any(f.severity == "hard" for f in scan({"t": bad})), bad


def test_example_emails_allowed_real_looking_ones_blocked():
    assert not [
        f for f in scan({"t": "write to support@example.com or help@bank.test"}) if f.category == "privacy"
    ]
    assert [f for f in scan({"t": "write to support@fakebank.com"}) if f.category == "privacy"]


def test_strip_in_tech_sense_is_fine():
    assert not [
        f
        for f in scan({"t": "an LED strip glows behind the monitor; strip the cable"})
        if f.category == "nudity_sexual"
    ]
    assert [f for f in scan({"t": "a stripper"}) if f.category == "nudity_sexual"]
