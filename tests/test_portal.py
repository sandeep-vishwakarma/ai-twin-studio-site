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
