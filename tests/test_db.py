import pytest

from src import db
from src.db import VideoStatus


@pytest.fixture
def dbp(tmp_path):
    return tmp_path / "studio.db"


def test_topics_are_deduplicated_by_fingerprint(dbp):
    with db.session(dbp) as s:
        assert db.add_topic(s, "5 AI Tools for Coders!", "tech")
        assert db.add_topic(s, "5 ai tools  for coders", "tech") is None
        assert db.recent_topic_titles(s) == ["5 AI Tools for Coders!"]


def test_video_status_flow_merges_artifacts(dbp):
    with db.session(dbp) as s:
        vid = db.create_video(s, None).id
    with db.session(dbp) as s:
        db.set_video_status(s, vid, "scripted", script={"segments": []}, artifacts={"script": "a.json"})
    with db.session(dbp) as s:
        db.set_video_status(s, vid, VideoStatus.voiced, artifacts={"voice": "a.wav"})
    with db.session(dbp) as s:  # fresh session: proves the JSON column change was persisted
        v = s.get(db.Video, vid)
        assert v.status == VideoStatus.voiced
        assert v.artifacts == {"script": "a.json", "voice": "a.wav"}
        assert v.script == {"segments": []}
        assert db.status_counts(s) == {"voiced": 1}
        assert [x.id for x in db.videos_with_status(s, VideoStatus.voiced)] == [vid]


def test_unknown_status_rejected(dbp):
    with db.session(dbp) as s:
        vid = db.create_video(s, None).id
        with pytest.raises(ValueError):
            db.set_video_status(s, vid, "viral")


def test_replace_twin_assets(dbp):
    asset = {"kind": "face_loop", "path": "x.mp4", "source": "s.mp4", "start_s": 0, "duration_s": 9}
    with db.session(dbp) as s:
        db.replace_twin_assets(s, [asset])
    with db.session(dbp) as s:
        db.replace_twin_assets(s, [asset, {**asset, "path": "y.mp4", "meta": {"fps": 25}}])
    with db.session(dbp) as s:
        assets = db.twin_assets(s, "face_loop")
        assert [a.path for a in assets] == ["x.mp4", "y.mp4"]
        assert assets[1].meta == {"fps": 25}


def test_status_changes_are_logged_with_actor(dbp):
    with db.session(dbp) as s:
        vid = db.create_video(s, None).id
        with db.acting_as("post_maker"):
            db.set_video_status(s, vid, "scripted")
        with db.acting_as("content_verify"):
            db.set_video_status(s, vid, "blocked", error="children (hard) in title")
    with db.session(dbp) as s:
        events = s.exec(db.select(db.VideoEvent).where(db.VideoEvent.video_id == vid)).all()
        assert [(e.status, e.actor) for e in events] == [
            ("planned", "system"),
            ("scripted", "post_maker"),
            ("blocked", "content_verify"),
        ]
        assert events[-1].note == "children (hard) in title"


def test_script_edited_in_place_is_saved(dbp):
    """Live bug: a cleaned script was mutated in place, passed back, and silently not saved."""
    with db.session(dbp) as s:
        vid = db.create_video(s, None).id
        db.set_video_status(s, vid, "scripted", script={"segments": [{"narration": "faster! 💻"}]})
    with db.session(dbp) as s:
        v = s.get(db.Video, vid)
        script = v.script
        script["segments"][0]["narration"] = "faster!"
        db.set_video_status(s, vid, "scripted", script=script)
    with db.session(dbp) as s:
        assert s.get(db.Video, vid).script["segments"][0]["narration"] == "faster!"
