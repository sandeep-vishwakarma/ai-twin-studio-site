from datetime import timedelta

from src import db, progress
from src.db import VideoStatus
from src.portal import eta
from tests.factories import make_plan, make_script


def video_at(settings, status, fmt="short"):
    with db.session(settings.db_path) as ses:
        v = db.create_video(ses, None, fmt, make_plan(fmt).model_dump())
        if status != "planned":
            db.set_video_status(ses, v.id, status, script=make_script().model_dump())
        return v.id


def test_durations_learned_from_history(settings):
    vid = video_at(settings, "planned")
    with db.session(settings.db_path) as ses:
        t0 = db.utcnow()
        for i, st in enumerate(["planned", "scripted", "verified"]):
            ses.add(db.VideoEvent(video_id=vid, status=st, actor="test", at=t0 + timedelta(seconds=100 * i)))
    d = eta.learned_durations(settings)
    assert d["short"]["writing"] == 100 and d["short"]["verifying"] == 100
    assert d["long"]["voicing"] == eta.DEFAULTS["long"]["voicing"]  # no history → default


def test_live_progress_drives_the_estimate(settings):
    vid = video_at(settings, "planned", "long")
    folder = settings.videos_path / f"{vid:05d}"
    folder.mkdir(parents=True, exist_ok=True)
    progress.write(folder, "writing", 6, 8, "writing chapter 7/8: Ethics")
    line = eta.production_line(settings)
    item = line["items"][0]
    assert item["current"] == "writing" and item["live"] and item["detail"].startswith("writing chapter 7/8")
    assert item["steps"][0]["state"] == "current" and item["overall"] > 0.1
    assert item["ready_for_approval_at"] > line["now"] and item["on_youtube_at"] is None


def test_waiting_for_you_and_approved(settings):
    waiting = video_at(settings, VideoStatus.awaiting_approval)
    approved = video_at(settings, VideoStatus.approved)
    items = {i["id"]: i for i in eta.production_line(settings)["items"]}
    assert "your Approve" in items[waiting]["detail"] and items[waiting]["ready_for_approval_at"] is None
    assert items[approved]["on_youtube_at"] is not None


def test_community_posts_skip_voice_and_render(settings):
    vid = video_at(settings, "planned", "community")
    item = next(i for i in eta.production_line(settings)["items"] if i["id"] == vid)
    assert [s["key"] for s in item["steps"]] == ["writing", "verifying", "sending", "approval"]


def test_production_endpoint(settings):
    from fastapi.testclient import TestClient

    from src.portal.api import create_app

    video_at(settings, "verified")
    data = TestClient(create_app(settings)).get("/api/production").json()
    assert data["items"][0]["current"] == "voicing" and "durations" in data


def test_outlier_history_is_clamped(settings):
    vid = video_at(settings, "planned")
    with db.session(settings.db_path) as ses:
        t0 = db.utcnow()
        ses.add(db.VideoEvent(video_id=vid, status="verified", actor="t", at=t0))
        ses.add(
            db.VideoEvent(video_id=vid, status="voiced", actor="t", at=t0 + timedelta(hours=7))
        )  # a night of retries
    assert eta.learned_durations(settings)["short"]["voicing"] == eta.DEFAULTS["short"]["voicing"] * 3


def test_long_silent_step_stays_live_while_its_process_runs(settings):
    import json
    import os

    vid = video_at(settings, VideoStatus.voiced, "long")
    folder = settings.videos_path / f"{vid:05d}"
    folder.mkdir(parents=True, exist_ok=True)
    stale = (db.utcnow() - timedelta(minutes=8)).isoformat()
    (folder / "progress.json").write_text(
        json.dumps(
            {
                "stage": "rendering",
                "done": 284,
                "total": 285,
                "detail": "encoding final video",
                "updated_at": stale,
                "pid": os.getpid(),
            }
        )
    )
    item = eta.production_line(settings)["items"][0]
    assert item["live"] and "encoding final video" in item["detail"] and "8 min ago" in item["detail"]
    (folder / "progress.json").write_text(
        json.dumps(
            {
                "stage": "rendering",
                "done": 284,
                "total": 285,
                "detail": "x",
                "updated_at": stale,
                "pid": 999999,
            }
        )
    )
    assert not eta.production_line(settings)["items"][0]["live"]  # process gone → really waiting
