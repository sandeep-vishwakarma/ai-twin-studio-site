import plistlib

from src import autopilot, db
from src.agents.manager import Manager
from src.db import VideoStatus
from tests.factories import make_plan, make_script


def test_job_specs_are_valid_launchd_plists(settings):
    specs = autopilot.job_specs(settings, every_minutes=20)
    assert set(specs) == {"manager", "approvals", "portal"}
    assert specs["manager"]["StartInterval"] == 1200 and specs["approvals"]["StartInterval"] == 60
    assert specs["portal"]["KeepAlive"] is True
    for spec in specs.values():
        assert spec["ProgramArguments"][0].endswith("twin")
        assert spec["EnvironmentVariables"]["PATH"].split(":")[0] in spec["ProgramArguments"][0]
        plistlib.loads(plistlib.dumps(spec))  # serialisable


def test_quick_pass_uploads_after_tap_and_reports_once(make_ctx, settings, tmp_path):
    final = tmp_path / "final.mp4"
    final.write_bytes(b"mp4")
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
        db.set_video_status(
            ses,
            vid,
            VideoStatus.rendered,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final)},
        )
    ctx = make_ctx()
    m = Manager(ctx)
    phone, yt = ctx.overrides["notifier"], ctx.overrides["youtube_publisher"]

    m.quick()  # sends it for approval
    assert len(phone.files) == 1 and yt.uploads == []
    phone.pending_taps = [f"approve:{vid}"]
    m.quick()  # tap → upload in the same pass
    assert len(yt.uploads) == 1 and yt.uploads[0]["privacy"] == "private"
    assert any("published" in t for t, _ in phone.texts)
    m.quick()  # nothing new: no second upload, no repeated report
    assert len(yt.uploads) == 1


def test_quick_pass_runs_during_a_long_cycle_but_not_twice_at_once(make_ctx, settings, tmp_path):
    final = tmp_path / "f.mp4"
    final.write_bytes(b"x")
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
        db.set_video_status(
            ses,
            vid,
            VideoStatus.rendered,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final)},
        )
    m = Manager(make_ctx())
    with m._exclusive():  # a long production cycle holds the manager lock
        assert any("sent 1 item" in r for r in Manager(make_ctx()).quick())
    with m._exclusive(name="publish"):  # another quick pass is mid-way
        assert Manager(make_ctx()).quick() == []


def test_same_report_is_not_resent(make_ctx):
    m = Manager(make_ctx())
    phone = m.ctx.overrides["notifier"]
    for _ in range(3):
        m.report = ["⚠️ planning: library has only 0/3 community ideas"]
        m._send_report()
    assert len(phone.texts) == 1


def test_cycle_waits_for_a_quick_pass_instead_of_failing(make_ctx):
    import threading
    import time

    holder = Manager(make_ctx())
    released = threading.Event()

    def hold():
        with holder._exclusive():
            time.sleep(1.5)
        released.set()

    threading.Thread(target=hold).start()
    time.sleep(0.2)
    Manager(make_ctx()).cycle(wait_s=10)  # would raise CycleBusy if it didn't wait
    assert released.is_set()


def test_daily_digest_once_per_evening(make_ctx):
    from datetime import datetime

    m = Manager(make_ctx())
    phone = m.ctx.overrides["notifier"]
    assert not m.daily_digest(datetime(2026, 12, 25, 18, 0))  # too early
    assert m.daily_digest(datetime(2026, 12, 25, 21, 0))
    assert not m.daily_digest(datetime(2026, 12, 25, 22, 0))  # already sent today
    assert "Daily digest" in phone.texts[-1][0] and "API used today" in phone.texts[-1][0]


def test_failed_send_is_retried_next_pass(make_ctx, settings, tmp_path):
    final = tmp_path / "f.mp4"
    final.write_bytes(b"x")
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump()).id
        db.set_video_status(
            ses,
            vid,
            VideoStatus.rendered,
            script=make_script().model_dump(),
            artifacts={"final_video": str(final)},
        )
    m = Manager(make_ctx())
    phone = m.ctx.overrides["notifier"]
    real = phone.send_file
    phone.send_file = lambda *a, **k: (_ for _ in ()).throw(OSError("Broken pipe"))
    assert m.request_approvals() == 0
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, vid).status == VideoStatus.rendered  # still ready, not lost
    phone.send_file = real
    assert m.request_approvals() == 1
