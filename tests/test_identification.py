from datetime import UTC, datetime

from src import db
from src.agents.identification import IdentificationAgent, momentum, parse_duration, to_trend
from src.planner.schema import TopicCandidate, TopicCandidates
from tests.fakes import FakeLLM, FakeReader, yt_video


def test_parse_duration():
    assert parse_duration("PT45S") == 45
    assert parse_duration("PT1H2M3S") == 3723
    assert parse_duration("P1DT1M") == 86460
    assert parse_duration("garbage") == 0


def test_momentum_rewards_speed_and_engagement():
    fast = momentum(100_000, 1000, 100, hours=2)[2]
    slow = momentum(100_000, 1000, 100, hours=200)[2]
    engaged = momentum(100_000, 10_000, 1000, hours=200)[2]
    assert fast > slow and engaged > slow


def test_to_trend_marks_shorts():
    now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    raw = yt_video("a", "Short one", duration="PT58S")
    raw["snippet"]["publishedAt"] = "2026-12-25T02:00:00Z"
    t = to_trend(raw, "chart:US:28", now)
    assert t.is_short and t.duration_s == 58 and t.views_per_hour == 10_000


def candidate(title, fit=8, fmt="short", src=(1,)):
    return TopicCandidate(
        title=title, angle="a", why_trending="w", format=fmt, niche_fit=fit, source_ids=list(src)
    )


def test_agent_builds_library_from_trends(make_ctx, settings):
    reader = FakeReader(
        chart=[yt_video("c1", "Chart hit", views=900_000, duration="PT12M")],
        search=[yt_video("s1", "Viral AI short"), yt_video("s2", "Another short", views=5000)],
    )
    llm = FakeLLM(
        TopicCandidates=[
            TopicCandidates(
                topics=[
                    candidate("3 free AI tools for students", src=(1, 2)),
                    candidate("Celebrity gossip", fit=2),  # off-niche → dropped
                    candidate("Local AI deep dive", fmt="long", src=(3,)),
                    candidate("3 Free AI Tools for Students!"),  # duplicate → dropped
                ]
            )
        ]
    )
    with db.session(settings.db_path) as ses:
        db.add_topic(ses, "Old covered topic", settings.niche)

    result = IdentificationAgent(make_ctx(youtube_reader=reader, llm=llm)).run()

    assert result.produced == 2
    assert "3 trending videos (2 shorts)" in result.summary
    assert llm.calls[0][0] == "Routes"  # the shared chart trend is routed to one channel first
    messages = next(m for name, m in llm.calls if name == "TopicCandidates")
    assert "Old covered topic" in messages[0]["content"]
    assert messages[0]["content"].index("Chart hit") < messages[0]["content"].index("Another short")
    with db.session(settings.db_path) as ses:
        topics = {t.title: t for t in ses.exec(db.select(db.Topic)).all()}
        assert topics["3 free AI tools for students"].sources == ["c1", "s1"]
        assert topics["Local AI deep dive"].format == "long"
        assert all(t.analysed_at for t in ses.exec(db.select(db.TrendItem)).all())

    # second run: trends refreshed, nothing new to analyse → no LLM call
    IdentificationAgent(make_ctx(youtube_reader=reader, llm=FakeLLM())).run()


def test_spam_and_unsafe_trends_are_not_analysed(settings):
    from src.agents.identification import pick_for_analysis

    def item(title, source="search:main-en:AI tools", score=5.0):
        return db.TrendItem(
            yt_id=title,
            title=title,
            published_at=datetime(2026, 1, 1, tzinfo=UTC),
            source=source,
            score=score,
        )

    items = [
        item("🎁Random lucky winner s9 ultra camera"),
        item("FREE iPhone giveaway"),
        item("Kids react to ChatGPT"),
        item("3 ChatGPT prompts that save hours", score=4),
        item("Gadget unboxing", source="chart:US:28", score=9),  # routed to main-en below
    ]
    from src import channels

    items[-1].channel = "main-en"  # the router sent this chart trend to main-en
    picked = [it.title for it in pick_for_analysis(items, channels.get(settings, "main-en"), n=5)]
    assert picked == ["Gadget unboxing", "3 ChatGPT prompts that save hours"]


def test_search_plan_is_lean_and_budget_reserves_uploads(make_ctx, settings):
    plan = IdentificationAgent.search_plan(
        [(q, "en", f"search:main-en:{q}") for q in "abcde"]
        + [(q, "hi", f"search:aiguru-hi:{q}") for q in "wxyz"]
    )
    assert len(plan) == 9 + 4  # every query short, first two per channel also medium
    agent = IdentificationAgent(make_ctx())
    assert agent.scan_budget_ok()[0]
    with db.session(settings.db_path) as ses:  # search.list has its own bucket (100 calls/day)
        db.quota_spend(ses, settings.youtube_daily_searches - 3, "search")
    ok, left, needed = agent.scan_budget_ok()
    assert not ok and left == 3 and needed > 3
    with db.session(settings.db_path) as ses:  # uploads never touch the search bucket
        assert db.quota_used(ses, "upload") == 0
    result = agent.run()
    assert "scan postponed" in result.summary
