import itertools
import json

from src import db
from src.agents.content_verify import ContentVerifyAgent
from src.agents.planning import PlanningAgent
from src.agents.post_maker import PostMakerAgent
from src.db import VideoStatus
from src.planner.schema import ChapterNarration, CommunityPost, LongScript
from tests.factories import make_narration, make_plan
from tests.fakes import FakeASR, FakeLLM, FakeTTS


def seed_ideas(settings, **per_format):
    with db.session(settings.db_path) as ses:
        for fmt, n in per_format.items():
            for i in range(n):
                db.add_topic(ses, f"{fmt} idea {i}", settings.niche, format=fmt, score=float(i))


def test_planning_fills_quotas_with_best_ideas(make_ctx, settings):
    seed_ideas(settings, short=3, long=1)  # no community ideas
    llm = FakeLLM(ContentPlan=[make_plan("short"), make_plan("short"), make_plan("long", 6)])
    result = PlanningAgent(make_ctx(llm=llm)).run()

    assert result.produced == 3  # 2 shorts/day + 1 long/week
    assert any("0/3 community" in n for n in result.notes)
    with db.session(settings.db_path) as ses:
        used = [
            t.title for t in ses.exec(db.select(db.Topic).where(db.Topic.status == db.TopicStatus.planned))
        ]
        assert sorted(used) == ["long idea 0", "short idea 1", "short idea 2"]  # highest scores
    assert PlanningAgent(make_ctx(llm=FakeLLM())).run().produced == 0  # quotas met


def planned(settings, fmt, plan):
    with db.session(settings.db_path) as ses:
        return db.create_video(ses, None, fmt, plan.model_dump()).id


def test_post_maker_short_retries_guardrails_then_voices(make_ctx, settings):
    vid = planned(settings, "short", make_plan())
    llm = FakeLLM(Narration=[make_narration(persona="As a doctor"), make_narration()])
    settings.twin_path.mkdir(parents=True)
    (settings.twin_path / "voice_ref.wav").write_bytes(b"x")
    tts = FakeTTS()

    ctx = make_ctx(llm=llm, tts=tts, asr=FakeASR(tts))
    assert "1 written, 0 voiced" in PostMakerAgent(ctx).run().summary  # not voiced before verification
    assert "1 verified" in ContentVerifyAgent(ctx).run().summary
    result = PostMakerAgent(ctx).run()

    assert result.ok and "0 written, 1 voiced" in result.summary
    assert "restricted persona" in llm.calls[1][1][-1]["content"]
    shot_calls = [c for c in llm.calls if c[0] == "Shots"]
    assert len(shot_calls) == 1 and "Give exactly" in shot_calls[0][1][0]["content"]
    assert llm.unloaded == 1  # Ollama freed before the voice models load
    assert any("renderer" in n for n in result.notes)
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.voiced and {"script", "voice", "captions"} <= v.artifacts.keys()
        kinds = [s["kind"] for s in v.script["segments"]]
        assert kinds[0] == "avatar" and all(a != b for a, b in itertools.pairwise(kinds))
        assert all(s["visual_prompt"] for s in v.script["segments"] if s["kind"] == "b_roll")


def test_post_maker_long_writes_chapters_and_thumbnail(make_ctx, settings):
    vid = planned(settings, "long", make_plan("long", chapters=8))
    chapter = ChapterNarration(sentences=make_narration(n_sentences=14).sentences)  # ~182 words ≈ 70 s
    llm = FakeLLM(ChapterNarration=[chapter] * 8)

    result = PostMakerAgent(make_ctx(llm=llm)).run()

    assert "1 written" in result.summary
    chapter_calls = [c for c in llm.calls if c[0] == "ChapterNarration"]
    assert (
        "Chapter 3" in chapter_calls[2][1][0]["content"]
        and "2. Chapter 2" in chapter_calls[2][1][0]["content"]
    )
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.scripted
        script = LongScript.model_validate(v.script)
        assert len(script.chapters) == 8
        kinds = [s.kind for s in script.flatten().segments]  # alternation holds across chapter borders
        assert all(a != b for a, b in itertools.pairwise(kinds))
        from PIL import Image

        assert Image.open(v.artifacts["thumbnail"]).size == (1280, 720)


def test_post_maker_community_and_failure_handling(make_ctx, settings):
    ok = planned(settings, "community", make_plan("community"))
    bad = planned(settings, "short", make_plan())
    # What qwen2.5 actually produced in the live test: video directions leaked into a text post.
    leaky = CommunityPost(
        text="[avatar] Which AI tool do you use? Camera move: zoom in. " * 4,
        poll_question="Pick one\n- A\n- B",
        poll_options=list("ABCDEF"),
    )
    good = CommunityPost(
        text="Which AI tool do you reach for first when a deadline is close? "
        "Tell me in the comments and vote below so I know what to cover next week.",
        poll_question="Pick one",
        poll_options=["A", "B"],
    )
    llm = FakeLLM(
        CommunityPost=[leaky, good],
        Narration=[make_narration(n_sentences=3)],
        ChapterNarration=[ChapterNarration(sentences=["Short."])] * 3,  # never long enough
    )
    result = PostMakerAgent(make_ctx(llm=llm)).run()
    assert not result.ok and "1 failed" in result.summary
    feedback = next(m for name, m in llm.calls[1:] if name == "CommunityPost")[-1]["content"]
    assert "video directions" in feedback and "6 poll options" in feedback and "one line" in feedback
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, ok).status == VideoStatus.scripted
        failed = ses.get(db.Video, bad)
        assert failed.status == VideoStatus.failed and "the narration is" in failed.error
    assert json.loads((settings.videos_path / f"{ok:05d}" / "script.json").read_text())["poll_options"] == [
        "A",
        "B",
    ]


def test_fact_pass_rewrites_shaky_claims_before_voicing(make_ctx, settings):
    from src.agents.post_maker import Claim, ClaimsReview

    vid = planned(settings, "short", make_plan())
    narr = make_narration()
    fixed = ChapterNarration(
        sentences=[*narr.sentences[:-1], "Razer Cortex can close background apps while you play."]
    )
    llm = FakeLLM(
        Narration=[narr],
        ClaimsReview=[
            ClaimsReview(
                claims=[
                    Claim(
                        sentence=8,
                        claim="Razer Cortex updates games",
                        verdict="shaky",
                        fix="it can close background apps while gaming",
                    )
                ]
            )
        ],
        ChapterNarration=[fixed],
    )
    PostMakerAgent(make_ctx(llm=llm)).run()
    rewrite_prompt = next(m for name, m in llm.calls if name == "ChapterNarration")[0]["content"]
    assert "sentence 8 (shaky)" in rewrite_prompt
    with db.session(settings.db_path) as ses:
        text = " ".join(s["narration"] for s in ses.get(db.Video, vid).script["segments"])
    assert "close background apps" in text


def test_empty_shots_are_sent_back():
    from src.agents.post_maker import _shot_problems
    from src.planner.schema import Shot, Shots

    ok = Shots(shots=[Shot(visual_prompt="a laptop", motion_prompt="push in", stock_query="laptop desk")])
    empty = Shots(shots=[Shot(visual_prompt="", motion_prompt="", stock_query="")])
    assert _shot_problems(ok, 1) == []
    assert "missing stock_query" in _shot_problems(empty, 1)[0]
    assert "exactly 2 shots" in _shot_problems(ok, 2)[0]


def test_fact_check_failure_does_not_sink_the_video(make_ctx, settings):
    """Live case: qwen3 returned truncated JSON for a long chapter's ClaimsReview and the video failed."""
    from src.llm import LLMError

    vid = planned(settings, "short", make_plan())

    def broken(_m):
        raise LLMError("qwen3:8b returned invalid ClaimsReview: EOF while parsing")

    llm = FakeLLM(Narration=[make_narration()], ClaimsReview=[broken])
    result = PostMakerAgent(make_ctx(llm=llm)).run()
    assert "1 written" in result.summary
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, vid).status == VideoStatus.scripted


def test_shots_are_requested_in_small_batches(make_ctx, settings):
    """Live bug: a 25-line chapter asked for 25 shots at once → reply cut off → long video failed."""
    settings.presenter_mode = "faceless"
    llm = FakeLLM()
    pm = PostMakerAgent(make_ctx(llm=llm))
    segs = pm._segments(make_narration(n_sentences=30).sentences, "topic")
    shot_calls = [m for name, m in llm.calls if name == "Shots"]
    assert len(segs) > 12 and len(shot_calls) == -(-len(segs) // 6)
    assert all(s.visual_prompt and s.stock_query for s in segs)


def test_long_video_resumes_from_saved_chapters(make_ctx, settings):
    from src.llm import LLMError

    vid = planned(settings, "long", make_plan("long", chapters=8))
    chapter = ChapterNarration(sentences=make_narration(n_sentences=14).sentences)

    def boom(_m):
        raise LLMError("model fell over")

    llm = FakeLLM(ChapterNarration=[chapter] * 5 + [boom])  # dies while writing chapter 6
    PostMakerAgent(make_ctx(llm=llm)).run()
    folder = settings.videos_path / f"{vid:05d}"
    assert len(json.loads((folder / "chapters_partial.json").read_text())) == 5
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, VideoStatus.planned, note="retry")
    llm2 = FakeLLM(ChapterNarration=[chapter] * 3)  # only the 3 missing chapters are written
    PostMakerAgent(make_ctx(llm=llm2)).run()
    assert sum(1 for name, _ in llm2.calls if name == "ChapterNarration") == 3
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.scripted and len(LongScript.model_validate(v.script).chapters) == 8


def test_short_long_video_gets_a_recap_chapter_instead_of_failing(make_ctx, settings):
    """Live case: 8 chapters added up to ~432 s (< 480 s minimum) and the whole video failed."""
    vid = planned(settings, "long", make_plan("long", chapters=8))
    short_chapter = ChapterNarration(sentences=make_narration(n_sentences=10).sentences)  # ~130 words
    llm = FakeLLM(ChapterNarration=[short_chapter] * 60)
    PostMakerAgent(make_ctx(llm=llm)).run()
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.scripted, v.error
        script = LongScript.model_validate(v.script)
    from src.planner.guardrails import estimate_seconds

    assert sum(estimate_seconds(s.narration) for s in script.flatten().segments) >= 480


def test_long_plan_with_one_chapter_is_sent_back():
    """Live case: #6's plan had a single 'Chapter 1 … (30 seconds)' — the video could never reach 8 minutes."""
    from src.agents.planning import check_plan

    bad = make_plan("long", chapters=1)
    assert any("6–10 chapter" in p for p in check_plan(bad, "long"))
    assert check_plan(make_plan("long", chapters=8), "long") == []


def test_planning_retries_a_bad_long_plan(make_ctx, settings):
    seed_ideas(settings, long=1)
    settings.shorts_per_day = settings.community_per_week = 0
    llm = FakeLLM(ContentPlan=[make_plan("long", chapters=1), make_plan("long", chapters=8)])
    assert PlanningAgent(make_ctx(llm=llm)).run().produced == 1
    assert "6–10 chapter" in llm.calls[1][1][-1]["content"]


def test_chapter_titles_are_cleaned():
    from src.agents.post_maker import chapter_title

    assert chapter_title("Chapter 1: Introduction to AI (30 seconds)") == "Introduction to AI"
    assert chapter_title("Why it matters") == "Why it matters"


def test_apply_rewrites_short_and_long():
    from src.agents.post_maker import apply_rewrites

    short = {"segments": [{"narration": "a"}, {"narration": "b"}]}
    assert apply_rewrites(short, "short", {1: "B"})["segments"][1]["narration"] == "B"
    assert short["segments"][1]["narration"] == "b"  # the original isn't modified
    long = {
        "chapters": [
            {"segments": [{"narration": "a"}]},
            {"segments": [{"narration": "b"}, {"narration": "c"}]},
        ]
    }
    assert apply_rewrites(long, "long", {2: "C"})["chapters"][1]["segments"][1]["narration"] == "C"


def test_long_chapters_are_kept_under_the_runtime_limit(make_ctx, settings):
    """Live case: #134 wrote chapters that added up to 1104 s (> 960 s) and failed after an hour."""
    from src.planner.guardrails import RUNTIME_S, estimate_seconds

    vid = planned(settings, "long", make_plan("long", chapters=8))
    wordy = ChapterNarration(sentences=make_narration(n_sentences=40).sentences)  # far over budget
    llm = FakeLLM(ChapterNarration=[wordy] * 60)
    PostMakerAgent(make_ctx(llm=llm)).run()
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        assert v.status == VideoStatus.scripted, v.error
        script = LongScript.model_validate(v.script)
    total = sum(estimate_seconds(s.narration) for s in script.flatten().segments)
    assert RUNTIME_S["long"][0] <= total <= RUNTIME_S["long"][1]
