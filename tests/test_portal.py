import json

import pytest
from fastapi.testclient import TestClient

from src import db
from src.db import VideoStatus
from src.portal.api import create_app
from tests.factories import make_plan, make_script


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def make_item(settings, status, fmt="short", **artifacts):
    with db.session(settings.db_path) as ses:
        topic = db.add_topic(ses, f"topic {status}", settings.niche, sources=["yt1"])
        db.upsert_trend(ses, db.TrendItem(yt_id="yt1", title="Viral thing", published_at=db.utcnow()))
        v = db.create_video(ses, topic.id, fmt, make_plan(fmt).model_dump())
        db.set_video_status(ses, v.id, status, script=make_script().model_dump(), artifacts=artifacts)
        return v.id


def test_overview_shows_items_needing_you_and_agent_health(client, settings):
    make_item(settings, VideoStatus.blocked)
    with db.session(settings.db_path) as ses:
        ses.add(db.AgentRun(agent="planning", ok=False, summary="crashed"))
    data = client.get("/api/overview").json()
    assert data["counts"] == {"blocked": 1}
    assert data["needs_you"][0]["status"] == "blocked"
    planning = next(a for a in data["agents"] if a["name"] == "planning")
    assert planning["failures_24h"] == 1 and planning["last"]["summary"] == "crashed"
    assert {a["name"] for a in data["agents"]} >= {"content_verify", "uploader"}


def test_content_list_filter_and_detail(client, settings, tmp_path):
    report = settings.data_path / "r.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text('{"passed": false, "reasons": ["x"]}')
    vid = make_item(settings, VideoStatus.blocked, verify_report=str(report))
    make_item(settings, VideoStatus.verified, fmt="long")

    assert client.get("/api/content", params={"format": "long"}).json()["total"] == 1
    assert client.get("/api/content", params={"q": "laptop"}).json()["total"] == 2

    d = client.get(f"/api/content/{vid}").json()
    assert d["verify_report"]["reasons"] == ["x"]
    assert [e["status"] for e in d["events"]] == ["planned", "blocked"]
    assert d["trend_sources"][0]["title"] == "Viral thing"
    assert d["files"]["verify_report"] == str(report)


def test_file_endpoint_only_serves_data_dir(client, settings, tmp_path):
    inside = settings.data_path / "videos" / "a.txt"
    inside.parent.mkdir(parents=True)
    inside.write_text("hello")
    assert client.get("/api/file", params={"path": str(inside)}).text == "hello"
    outside = tmp_path / "secret.txt"
    outside.write_text("no")
    assert client.get("/api/file", params={"path": str(outside)}).status_code == 404
    assert (
        client.get("/api/file", params={"path": str(settings.data_path / ".." / "secret.txt")}).status_code
        == 404
    )


def test_actions_are_logged_as_you(client, settings):
    blocked = make_item(settings, VideoStatus.blocked)
    waiting = make_item(settings, VideoStatus.awaiting_approval)
    assert "unblocked" in client.post(f"/api/content/{blocked}/unblock").json()["message"]
    assert "approved" in client.post(f"/api/content/{waiting}/approve").json()["message"]
    assert client.post(f"/api/content/{waiting}/unblock").status_code == 409
    with db.session(settings.db_path) as ses:
        last = ses.exec(db.select(db.VideoEvent).order_by(db.VideoEvent.id.desc())).first()
        assert (last.status, last.actor) == ("approved", "you (portal)")
        assert ses.get(db.Video, blocked).status == VideoStatus.verified


def test_retry_and_skip(client, settings):
    failed = make_item(settings, VideoStatus.failed)
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, failed, VideoStatus.failed, error="voice QA: segment 2 too noisy")
    assert "verified stage" in client.post(f"/api/content/{failed}/retry").json()["message"]
    blocked = make_item(settings, VideoStatus.blocked)
    assert "planned stage" in client.post(f"/api/content/{blocked}/retry").json()["message"]
    assert client.post(f"/api/content/{blocked}/skip").status_code == 200
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, failed).status == VideoStatus.verified
        assert ses.get(db.Video, blocked).status == VideoStatus.rejected


def test_retry_rewrites_a_script_that_reads_code_aloud(client, settings):
    vid = make_item(settings, VideoStatus.failed)
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
        v.script = {
            "title": "t",
            "chapters": [
                {"title": "c", "segments": [{"narration": 'बॉडी में JSON लिखिए जिसमें "contents": "role" हो।'}]}
            ],
        }
        ses.add(v)
        ses.commit()
        db.set_video_status(ses, vid, VideoStatus.failed, error="voice QA: segment 1: word error rate 79%")
    assert "planned stage" in client.post(f"/api/content/{vid}/retry").json()["message"]


def test_settings_roundtrip_validates_and_hides_secrets(client, settings, tmp_path, monkeypatch):
    from src.portal import settings_store

    env = tmp_path / ".env"
    env.write_text("TREND_INTERVAL_HOURS=6\nYOUTUBE_API_KEY=secret\n")
    monkeypatch.setattr(settings_store, "_env_path", lambda: env)
    monkeypatch.setattr(settings_store, "current", lambda: settings)
    view = client.get("/api/settings").json()
    assert "secret" not in json.dumps(view["fields"]) and set(view["secrets"].values()) <= {True, False}
    keys = {f["key"] for f in view["fields"]}
    assert "trend_interval_hours" in keys and not keys & {
        "shorts_per_day",
        "languages",
        "hi_voice",
    }  # per channel now
    client.post("/api/settings", json={"trend_interval_hours": 3, "ollama_model": "qwen3:8b"})
    text = env.read_text()
    assert (
        "TREND_INTERVAL_HOURS=3" in text
        and "OLLAMA_MODEL=qwen3:8b" in text
        and "YOUTUBE_API_KEY=secret" in text
    )
    assert client.post("/api/settings", json={"trend_interval_hours": "lots"}).status_code == 400
    assert client.post("/api/settings", json={"youtube_api_key": "x"}).status_code == 400
    assert client.post("/api/settings", json={"shorts_per_day": 3}).status_code == 400


def test_topics_add_boost_skip_and_stats(client, settings):
    r = client.post(
        "/api/topics", json={"title": "How to use Gemini in Gmail", "format": "short", "language": "hi"}
    )
    tid = r.json()["id"]
    assert (
        client.post("/api/topics", json={"title": "How to use Gemini in Gmail", "language": "hi"}).status_code
        == 409
    )
    assert client.get("/api/topics", params={"language": "hi"}).json()[0]["id"] == tid
    client.post(f"/api/topics/{tid}/skip")
    assert client.get("/api/topics", params={"status": "skipped"}).json()[0]["id"] == tid
    make_item(settings, VideoStatus.published)
    st = client.get("/api/stats").json()
    assert {"output_by_day", "funnel", "agents", "trend_tags"} <= st.keys()
    assert next(f for f in st["funnel"] if f["stage"] == "published")["items"] == 1
    assert len(st["output_by_day"]) == 14


def test_logs_are_limited_to_known_files(client):
    assert client.get("/api/logs/manager").status_code == 200
    assert client.get("/api/logs/secrets").status_code == 404  # only the four known log files


def test_community_post_link_marks_posted_and_shows_link(client, settings):
    post = make_item(settings, VideoStatus.awaiting_approval, fmt="community")
    video = make_item(settings, VideoStatus.verified)
    assert (
        client.post(f"/api/content/{post}/link", params={"url": "https://evil.example/x"}).status_code == 400
    )
    assert client.post(f"/api/content/{video}/link", params={"url": "https://youtu.be/x"}).status_code == 409
    url = "https://www.youtube.com/post/UgkxAbc123"
    assert client.post(f"/api/content/{post}/link", params={"url": url}).status_code == 200
    detail = client.get(f"/api/content/{post}").json()
    assert detail["status"] == "published" and detail["youtube_url"] == url
    assert [p["url"] for p in detail["publications"]] == [url]


def test_locked_settings_return_409_while_a_cycle_runs(client, settings, tmp_path, monkeypatch):
    import fcntl

    from src.portal import settings_store

    env = tmp_path / ".env"
    env.write_text("TREND_INTERVAL_HOURS=6\n")
    monkeypatch.setattr(settings_store, "_env_path", lambda: env)
    monkeypatch.setattr(settings_store, "current", lambda: settings)
    settings.data_path.mkdir(parents=True, exist_ok=True)
    with (settings.data_path / "manager.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # what the Manager holds during a cycle
        view = client.get("/api/settings").json()
        by_key = {f["key"]: f for f in view["fields"]}
        assert view["run"]["running"] and by_key["ollama_model"]["locked"]
        assert (
            by_key["trend_interval_hours"]["applies"] == "next"
            and not by_key["trend_interval_hours"]["locked"]
        )
        r = client.post("/api/settings", json={"ollama_model": "other:1b"})
        assert r.status_code == 409 and "cycle is running" in r.json()["detail"]
        # an unchanged locked value sent along with a real change is fine
        same = settings.ollama_model
        assert (
            client.post("/api/settings", json={"ollama_model": same, "trend_interval_hours": 4}).status_code
            == 200
        )
        assert client.get("/api/run-state").json()["running"]
        fcntl.flock(lock, fcntl.LOCK_UN)
    assert client.post("/api/settings", json={"ollama_model": "other:1b"}).status_code == 200
    assert not client.get("/api/run-state").json()["running"]


def test_ai_writer_endpoints(client, settings):
    view = client.get("/api/ai").json()
    assert view["enabled"] is False and view["providers"][-1]["id"] == "mac"
    order = [view["providers"][-1], *view["providers"][:-1]]
    r = client.post("/api/ai/config", json={"enabled": True, "providers": order})
    assert r.status_code == 200 and "next AI call" in r.json()["message"]
    view = client.get("/api/ai").json()
    assert view["enabled"] and view["providers"][0]["id"] == "mac"
    assert client.post("/api/ai/config", json={"providers": [{"kind": "x"}]}).status_code == 400
    assert client.post("/api/ai/test/nope").status_code == 404
    r = client.post("/api/ai/test/gemini")  # no key in the test settings
    assert r.status_code == 502 and "GEMINI_API_KEY" in r.json()["detail"]
    assert client.post("/api/ai/unpark/gemini").status_code == 200


def test_published_feed_pages_newest_first(client, settings):
    from datetime import timedelta

    ids = []
    for n in range(3):
        with db.session(settings.db_path) as ses:
            topic = db.add_topic(ses, f"feed topic {n}", settings.niche)
            vid = db.create_video(ses, topic.id, "short", make_plan("short").model_dump()).id
            db.set_video_status(ses, vid, VideoStatus.published, script=make_script().model_dump())
        with db.session(settings.db_path) as ses:
            ses.add(db.Publication(video_id=vid, platform="youtube", status="published",
                                   url=f"https://youtube.com/shorts/abcdef{n}",
                                   published_at=db.utcnow() - timedelta(hours=10 - n), views=n))  # fmt: skip
            ses.commit()
        ids.append(vid)
    folder = settings.videos_path / f"{ids[2]:05d}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "final.mp4").write_bytes(b"x")
    page = client.get("/api/published", params={"sort": "recent", "limit": 2}).json()
    assert page["total"] == 3 and [i["id"] for i in page["items"]] == [ids[2], ids[1]]
    assert page["items"][0]["file"].endswith("final.mp4") and page["items"][1]["file"] is None
    assert page["items"][0]["youtube_id"] == "abcdef2"
    rest = client.get("/api/published", params={"sort": "recent", "limit": 2, "offset": 2}).json()
    assert [i["id"] for i in rest["items"]] == [ids[0]]


def test_ai_call_details_and_filters(client, settings):
    from src import ai_writer

    ai_writer.record(settings.db_path, provider="gemini", model="g", task="write", video_id=None, ok=True,
                     tokens_in=10, tokens_out=5, request=ai_writer._request_text("sys", [{"role": "user", "content": "hi"}]),
                     response='{"text": "ok"}')  # fmt: skip
    ai_writer.record(settings.db_path, provider="mac", task="fact check", ok=False, note="boom")
    page = client.get("/api/ai/calls", params={"ok": False}).json()
    assert page["total"] == 1 and page["items"][0]["note"] == "boom" and "gemini" in page["providers"]
    first = client.get("/api/ai/calls", params={"provider": "gemini"}).json()["items"][0]
    detail = client.get(f"/api/ai/calls/{first['id']}").json()
    assert detail["request"]["system"] == "sys" and detail["response"] == '{"text": "ok"}'
    assert detail["tokens_in"] == 10 and detail["tokens_out"] == 5
    assert client.get("/api/ai/calls", params={"q": "boom"}).json()["total"] == 1
    assert client.get("/api/ai/calls/9999").status_code == 404


def test_ai_page_shows_only_current_errors_in_plain_words(client, settings):
    from src import ai_writer

    ai_writer.record(
        settings.db_path, provider="gemini", task="write", ok=False, note="Groq: key rejected (401)"
    )
    ai_writer.record(settings.db_path, provider="gemini", task="write", ok=True)  # fixed since
    ai_writer.record(settings.db_path, provider="groq:openai/gpt-oss-120b", task="write", ok=False,
                     note='Gemini: limit reached ({ "error": { "code": 429 } })')  # fmt: skip
    by = {p["id"]: p for p in client.get("/api/ai").json()["providers"]}
    assert by["gemini"]["last_error"] is None
    err = by["groq:openai/gpt-oss-120b"]["last_error"]
    assert err["kind"] == "limit" and err["short"].startswith("Limit reached") and err["id"]


def test_published_per_day_counts_uploads_by_channel_and_format(client, settings):
    short_id = make_item(settings, VideoStatus.published)
    long_id = make_item(settings, VideoStatus.approved, fmt="long")  # topic titles must differ per item
    failed_id = make_item(settings, VideoStatus.rendered)
    with db.session(settings.db_path) as ses:
        ses.add(
            db.Publication(
                video_id=short_id, platform="youtube", status="published", published_at=db.utcnow()
            )
        )
        ses.add(
            db.Publication(video_id=long_id, platform="youtube", status="published", published_at=db.utcnow())
        )
        ses.add(db.Publication(video_id=failed_id, platform="youtube", status="failed"))
        channel = ses.get(db.Video, short_id).channel
    days = client.get("/api/stats").json()["published_by_day"]
    assert len(days) == 14
    today = days[-1]
    assert today["total_short"] == 1 and today["total_long"] == 1
    assert today[f"short_{channel}"] == 1 and today[f"long_{channel}"] == 1
    assert all(d["total_short"] == 0 and d["total_long"] == 0 for d in days[:-1])
