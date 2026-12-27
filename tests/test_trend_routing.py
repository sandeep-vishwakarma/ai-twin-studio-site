"""Phase 1 trends: Google Trends / RSS signals, routing shared trends to one channel, trending reels."""

from datetime import UTC, datetime, timedelta

from src import channels, db, learning
from src.agents.identification import IdentificationAgent
from src.agents.reels import ReelsAgent, breakout_score, playbook
from src.agents.router import Route, Routes, route
from src.sources.feeds import FeedItem, parse
from tests.fakes import FakeFeeds, FakeLLM, FakeReader, yt_video

GT = b"""<?xml version="1.0"?>
<rss xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel>
<item><title>upi fraud new rule</title><ht:approx_traffic>20K+</ht:approx_traffic>
<pubDate>Fri, 25 Dec 2026 10:00:00 +0000</pubDate>
<ht:news_item><ht:news_item_title>RBI tightens UPI checks</ht:news_item_title><ht:news_item_url>https://x.in/a</ht:news_item_url></ht:news_item></item>
</channel></rss>"""
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>ISRO launch window opens</title><link href="https://isro.example/1"/><updated>2026-12-25T08:00:00Z</updated>
<summary>&lt;p&gt;PSLV ready&lt;/p&gt;</summary></entry></feed>"""


def _three_channels(settings):
    channels.all_channels(settings)
    with db.session(settings.db_path) as ses:
        ses.add(db.Channel(slug="cyber-kavach", name="Cyber Kavach", niche="cyber safety & scam alerts",
                           topic_include=["upi fraud", "otp scam"], topic_exclude=["cricket"], priority_rank=2))  # fmt: skip
        ses.add(db.Channel(slug="antariksh", name="Antariksh Vigyan", niche="space & science", priority_rank=3,
                           rss_feeds=["https://isro.example/feed"]))  # fmt: skip
    channels.update(settings, "aiguru-hi", {"enabled": True})


def test_feed_parser_reads_google_trends_and_atom():
    gt = parse(GT, "gtrends:IN")[0]
    assert (gt.title, gt.traffic, gt.url, gt.summary) == (
        "upi fraud new rule",
        20000,
        "https://x.in/a",
        "RBI tightens UPI checks",
    )
    assert gt.published_at == datetime(2026, 12, 25, 10, tzinfo=UTC)
    atom = parse(ATOM, "rss:x")[0]
    assert (
        atom.title == "ISRO launch window opens" and atom.summary == "PSLV ready" and atom.url.endswith("/1")
    )
    assert parse(b"not xml", "rss:bad") == []


def test_router_uses_keywords_first_then_the_llm_and_one_channel_each(settings):
    _three_channels(settings)
    active = channels.active(settings)
    llm = FakeLLM(
        Routes=[
            Routes(routes=[Route(n=1, channel="antariksh", fit=9), Route(n=2, channel="aiguru-hi", fit=3)])
        ]
    )
    out = route(
        llm,
        ["UPI fraud alert: new OTP scam", "Chandrayaan 4 lands", "Celebrity wedding", "cricket UPI fraud"],
        active,
    )
    assert out[0] == ("cyber-kavach", 10.0)  # include keyword: no LLM needed
    assert out[1] == ("antariksh", 9.0)
    assert out[2] == ("none", 3.0)  # fit below 6 goes nowhere
    assert out[3][0] != "cyber-kavach"  # its exclude keyword wins over the include
    assert len(llm.calls) == 1


def test_identification_collects_signals_routes_them_and_writes_topics(make_ctx, settings):
    _three_channels(settings)
    now = datetime.now(UTC)
    feeds = FakeFeeds(
        trends=[FeedItem("gtrends:IN", "otp scam on whatsapp", traffic=50000, published_at=now)],
        feeds={
            "https://isro.example/feed": [
                FeedItem(
                    "rss:https://isro.example/feed",
                    "Gaganyaan test flight",
                    url="https://isro.example/g",
                    published_at=now,
                )
            ]
        },
    )
    from src.planner.schema import TopicCandidates
    from tests.test_identification import candidate

    llm = FakeLLM(
        TopicCandidates=[TopicCandidates(topics=[candidate(f"Idea {i} for this channel") for i in range(3)])]
        * 5
    )
    agent = IdentificationAgent(make_ctx(feeds=feeds, llm=llm, youtube_reader=FakeReader()))
    assert agent.collect_signals() == 2
    assert agent.collect_signals() == 0  # seen before: not added twice
    agent.route_shared()
    with db.session(settings.db_path) as ses:
        sig = {s.title: s.channel for s in ses.exec(db.select(db.Signal))}
    assert sig == {"otp scam on whatsapp": "cyber-kavach", "Gaganyaan test flight": "antariksh"}
    agent.extract_topics()
    prompts = [m[0]["content"] for name, m in llm.calls if name == "TopicCandidates"]
    assert any("otp scam on whatsapp" in p and "Cyber Kavach" in p for p in prompts)
    assert not any("otp scam" in p and "Antariksh" in p for p in prompts)  # one channel only
    with db.session(settings.db_path) as ses:
        assert all(s.analysed_at for s in ses.exec(db.select(db.Signal)))


def test_breakout_score_prefers_small_channels_beating_their_size():
    small = breakout_score(200_000, 9000, 500, age_h=10, subscribers=5_000, accel=1)
    big = breakout_score(200_000, 9000, 500, age_h=10, subscribers=5_000_000, accel=1)
    assert small[1] == 40 and big[1] == 0.04 and small[2] > big[2]
    assert (
        breakout_score(1000, 10, 1, 10, 1000, accel=2)[2] > breakout_score(1000, 10, 1, 10, 1000, accel=1)[2]
    )


def test_reels_scan_keeps_fresh_hindi_shorts_and_makes_topics_for_one_channel(make_ctx, settings):
    _three_channels(settings)
    channels.update(settings, "cyber-kavach", {"benchmark_channels": "@scamwatch"})
    hours_ago = lambda h: (datetime.now(UTC) - timedelta(hours=h)).isoformat().replace("+00:00", "Z")  # noqa: E731

    def short(vid, title, views, published, duration="PT40S", channel="UCsmall"):
        v = yt_video(vid, title, views=views, duration=duration)
        v["snippet"].update(publishedAt=published, channelId=channel, description="")
        return v

    vids = {
        "r1": short("r1", "UPI स्कैम से कैसे बचें", 300_000, hours_ago(8)),
        "r2": short("r2", "English only scam video", 300_000, hours_ago(8)),  # not Hindi
        "r3": short("r3", "पुराना वीडियो", 300_000, hours_ago(24 * 9)),  # too old
        "r4": short("r4", "लंबा वीडियो", 300_000, hours_ago(8), duration="PT12M"),  # not a Short
    }

    class Reader(FakeReader):
        def channel_info(self, ref):
            return {"id": "UCbench", "title": "Scam Watch", "uploads": "UUbench", "subscribers": 10_000}

        def playlist_videos(self, playlist_id, max_results=25):
            return list(vids)

        def subscribers(self, ids):
            return {i: 6_000 for i in ids}

        def videos(self, ids):
            return [vids[i] for i in ids if i in vids]

    ctx = make_ctx(youtube_reader=Reader())
    result = ReelsAgent(ctx).run()
    with db.session(settings.db_path) as ses:
        reels = {r.yt_id: r for r in ses.exec(db.select(db.TrendingReel))}
        topics = list(ses.exec(db.select(db.Topic).where(db.Topic.channel == "cyber-kavach")))
    assert set(reels) == {"r1"} and reels["r1"].channel == "cyber-kavach" and reels["r1"].outlier == 50
    assert reels["r1"].hook_style == "warning" and reels["r1"].status == "used"
    assert topics and topics[0].sources == ["r1"] and "Breakout Short" in topics[0].why_trending
    assert "1 new topics" in result.summary
    assert "🔥 Cyber Kavach" in " ".join(result.notes)  # 50× its creator's size on a top-3 channel
    # second scan soon after: not due again yet
    assert ReelsAgent(ctx).run().summary.startswith("0 new")


def test_playbook_goes_into_the_channels_writing_prompt(settings):
    channels.all_channels(settings)
    with db.session(settings.db_path) as ses:
        for i in range(4):
            ses.add(db.TrendingReel(yt_id=f"p{i}", channel="main-en", title="t", published_at=db.utcnow(),
                                    hook_style="myth_vs_fact" if i < 3 else "question", format="list", score=5))  # fmt: skip
    assert "myth vs fact (3)" in playbook(settings, "main-en")
    assert "myth vs fact" in learning.prompt_block(settings, "short", "main-en")
    assert playbook(settings, "aiguru-hi") == ""


def test_portal_reel_buttons(settings):
    from fastapi.testclient import TestClient

    from src.portal.api import create_app

    client = TestClient(create_app(settings))
    channels.all_channels(settings)
    with db.session(settings.db_path) as ses:
        reel = db.TrendingReel(yt_id="rz", channel="main-en", source_channel_id="UCcreator", source_channel="Creator",
                               title="3 settings", published_at=db.utcnow(), score=4, angle="faster")  # fmt: skip
        ses.add(reel)
        ses.flush()
        rid = reel.id
    assert client.get("/api/reels?channel=main-en").json()[0]["url"].endswith("/shorts/rz")
    assert client.post(f"/api/reels/{rid}/make").status_code == 200
    with db.session(settings.db_path) as ses:
        t = ses.exec(db.select(db.Topic).where(db.Topic.channel == "main-en")).one()
        assert t.sources == ["rz"] and t.status == db.TopicStatus.idea
    client.post(f"/api/reels/{rid}/benchmark")
    assert channels.get(settings, "main-en").benchmark_channels == ["UCcreator"]
    assert client.post(f"/api/reels/{rid}/nope").status_code == 400
