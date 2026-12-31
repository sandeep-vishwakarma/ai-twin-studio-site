"""While videos are in the production line, cycles run back to back instead of waiting 30 minutes."""

import pytest

from src import db
from src.agents.manager import CycleBusy, Manager


def _video(settings, status):
    with db.session(settings.db_path) as ses:
        v = db.Video(format="short", plan={}, language="hi", channel="aiguru-hi", status=status)
        ses.add(v)
        ses.commit()
        return v.id


def _advance(settings, vid, status):
    with db.session(settings.db_path) as ses:
        db.set_video_status(ses, vid, status)


def _manager(make_ctx, steps):
    """A Manager whose cycle() runs the given steps (one per call) instead of the real agents."""
    m = Manager(make_ctx())
    calls = iter(steps)

    def cycle():
        next(calls)()
        return ["cycle"]

    m.cycle = cycle
    return m


def test_runs_back_to_back_until_the_line_is_empty(make_ctx, settings):
    vid = _video(settings, db.VideoStatus.verified)
    order = [db.VideoStatus.voiced, db.VideoStatus.rendered]
    m = _manager(make_ctx, [lambda s=s: _advance(settings, vid, s) for s in order] + [lambda: None])
    pauses = []
    reports = list(m.run_while_busy(pause_s=60, sleep=pauses.append))
    # voiced (still in the line) → rendered (moved, line empty) → a cycle that finds nothing to do
    assert len(reports) == 3 and pauses == [60, 60]


def test_single_cycle_when_nothing_is_being_made(make_ctx, settings):
    m = _manager(make_ctx, [lambda: None])
    pauses = []
    assert len(list(m.run_while_busy(sleep=pauses.append))) == 1 and pauses == []


def test_a_stuck_video_does_not_spin(make_ctx, settings):
    _video(settings, db.VideoStatus.verified)  # in the line, but no cycle moves it
    m = _manager(make_ctx, [lambda: None] * 10)
    pauses = []
    assert len(list(m.run_while_busy(sleep=pauses.append))) == 2 and pauses == [60]


def test_cap_on_cycles_per_run(make_ctx, settings):
    vid = _video(settings, db.VideoStatus.planned)
    flip = [db.VideoStatus.scripted, db.VideoStatus.planned] * 10
    m = _manager(make_ctx, [lambda s=s: _advance(settings, vid, s) for s in flip])
    assert len(list(m.run_while_busy(max_cycles=5, sleep=lambda _s: None))) == 5


def test_busy_lock_after_the_first_cycle_ends_the_run(make_ctx, settings):
    vid = _video(settings, db.VideoStatus.verified)
    m = Manager(make_ctx())
    calls = {"n": 0}

    def cycle():
        calls["n"] += 1
        if calls["n"] == 1:
            _advance(settings, vid, db.VideoStatus.voiced)
            return ["first"]
        raise CycleBusy("portal is running one")

    m.cycle = cycle
    assert list(m.run_while_busy(sleep=lambda _s: None)) == [["first"]]


def test_busy_lock_on_the_first_cycle_still_raises(make_ctx, settings):
    m = Manager(make_ctx())

    def cycle():
        raise CycleBusy("busy")

    m.cycle = cycle
    with pytest.raises(CycleBusy):
        list(m.run_while_busy(sleep=lambda _s: None))
